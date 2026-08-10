"""Measure the query optimisations claimed in the README.

Every number in the README performance table comes from running this script.
Nothing there is estimated, remembered, or copied from a blog post about a
different dataset.

Method, and why each part of it is there:

  * Each variant runs `--repeats` times. The first run of each is discarded as
    warm-up, because the first touch of a table pays for page cache misses that
    have nothing to do with the thing being measured.
  * The **median** of the remaining runs is reported, not the mean. A single
    scheduler hiccup on a laptop moves a mean and does not move a median.
  * Both variants of a comparison run against the same data in the same
    process, alternating, so a background process that slows the machine
    part-way through degrades both arms rather than one.
  * Every query's result is fetched and its row count asserted equal between
    variants. An optimisation that returns different rows is not an
    optimisation, and this is the check that catches it.

Run after a full `dbt build`:

    python analysis/benchmark_duckdb.py --db data/nz_trade.duckdb
"""

from __future__ import annotations

import argparse
import statistics
import time
from pathlib import Path

import duckdb

BENCH_SCHEMA = "bench"


def timed(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[float, int]:
    start = time.perf_counter()
    rows = con.execute(sql).fetchall()
    return time.perf_counter() - start, len(rows)


def measure(
    con: duckdb.DuckDBPyConnection, variants: dict[str, str], repeats: int
) -> dict[str, float]:
    """Run every variant `repeats` times, alternating, and return medians."""
    samples: dict[str, list[float]] = {name: [] for name in variants}
    row_counts: dict[str, int] = {}

    for attempt in range(repeats + 1):
        for name, sql in variants.items():
            elapsed, rows = timed(con, sql)
            if attempt == 0:
                row_counts[name] = rows  # warm-up run, timing discarded
            else:
                samples[name].append(elapsed)
                if rows != row_counts[name]:
                    raise SystemExit(
                        f"{name}: row count changed between runs "
                        f"({row_counts[name]} then {rows})"
                    )

    distinct_counts = set(row_counts.values())
    if len(distinct_counts) != 1:
        raise SystemExit(
            "variants returned different row counts, so they are not "
            f"equivalent and the comparison is meaningless: {row_counts}"
        )

    return {name: statistics.median(values) for name, values in samples.items()}


def build_variant_tables(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(f"create schema if not exists {BENCH_SCHEMA}")

    # As dbt materialises it: exports appended then imports, so roughly grouped
    # by direction and only incidentally ordered by month.
    con.execute(f"""
        create or replace table {BENCH_SCHEMA}.fct_natural_order as
        select * from marts.fct_trade_transactions
    """)

    # Same rows, ordered so that DuckDB's per-row-group min/max statistics can
    # exclude row groups that cannot contain a month being filtered for.
    con.execute(f"""
        create or replace table {BENCH_SCHEMA}.fct_month_sorted as
        select * from marts.fct_trade_transactions
        order by month_start_date, country_key
    """)

    # Deliberately shuffled, so that no row group can be skipped for any month.
    # This is the control for experiment 2: without it there is no way to tell
    # whether ordering does nothing, or whether the natural build order is
    # already capturing the benefit.
    con.execute(f"""
        create or replace table {BENCH_SCHEMA}.fct_shuffled as
        select * from marts.fct_trade_transactions
        order by hash(trade_transaction_key)
    """)


def partner_section_rollup(relation: str, join_dims: bool) -> str:
    """Full-history rollup by partner and commodity section, both directions.

    Scans the whole fact and groups on two high-cardinality-ish attributes,
    which is the shape of every "who do we trade what with" report. Deliberately
    not filtered and not LIMITed to a handful of rows: a query small enough to
    finish in single-digit milliseconds cannot distinguish an optimisation from
    scheduler noise.
    """
    if join_dims:
        return f"""
            select
                dim_country.country_name,
                dim_commodity.hs_section_description,
                fct.trade_direction,
                sum(fct.value_nzd)      as value_nzd,
                sum(fct.trade_balance_nzd) as balance_nzd,
                count(*)                as line_count
            from {relation} as fct
            join marts.dim_country as dim_country
              on fct.country_key = dim_country.country_key
            join marts.dim_commodity as dim_commodity
              on fct.commodity_key = dim_commodity.commodity_key
            group by 1, 2, 3
            order by value_nzd desc
        """
    return f"""
        select
            country_name,
            hs_section_description,
            trade_direction,
            sum(value_nzd)          as value_nzd,
            sum(trade_balance_nzd)  as balance_nzd,
            sum(source_line_count)  as line_count
        from {relation}
        group by 1, 2, 3
        order by value_nzd desc
    """


def single_month_scan(relation: str) -> str:
    """Highly selective month filter — the case row-group pruning exists for.

    One month out of 120. If physical ordering matters anywhere it matters
    here, because a sorted table can discard 119/120ths of its row groups on
    the min/max statistics alone.
    """
    return f"""
        select
            fct.country_key,
            fct.trade_direction,
            sum(fct.value_nzd) as value_nzd
        from {relation} as fct
        where fct.month_start_date = '2023-06-01'
        group by 1, 2
        order by value_nzd desc
    """


def experiments(con: duckdb.DuckDBPyConnection, repeats: int) -> list[dict]:
    results = []

    # -----------------------------------------------------------------------
    # 1. Pre-aggregated mart versus the full fact
    # -----------------------------------------------------------------------
    medians = measure(
        con,
        {
            "before": partner_section_rollup(
                f"{BENCH_SCHEMA}.fct_natural_order", join_dims=True
            ),
            "after": partner_section_rollup(
                "marts.agg_trade_monthly_partner", join_dims=False
            ),
        },
        repeats,
    )
    results.append(
        {
            "name": "Partner x section rollup served from agg_trade_monthly_partner rather than the fact",
            "before_label": "fct_trade_transactions + 2 dimension joins",
            "after_label": "agg_trade_monthly_partner, no joins",
            **medians,
        }
    )

    # -----------------------------------------------------------------------
    # 2. Physical row order and row-group pruning
    # -----------------------------------------------------------------------
    # Shuffled versus sorted: does ordering do anything at all on this table?
    medians = measure(
        con,
        {
            "before": single_month_scan(f"{BENCH_SCHEMA}.fct_shuffled"),
            "after": single_month_scan(f"{BENCH_SCHEMA}.fct_month_sorted"),
        },
        repeats,
    )
    results.append(
        {
            "name": "Single-month scan with the fact ordered by month, versus shuffled",
            "before_label": "rows shuffled, no row group skippable",
            "after_label": "ordered by (month_start_date, country_key)",
            **medians,
        }
    )

    # And the result that decides whether to act: is the order dbt already
    # writes leaving anything on the table?
    medians = measure(
        con,
        {
            "before": single_month_scan(f"{BENCH_SCHEMA}.fct_natural_order"),
            "after": single_month_scan(f"{BENCH_SCHEMA}.fct_month_sorted"),
        },
        repeats,
    )
    results.append(
        {
            "name": "Same scan, natural dbt build order versus explicitly sorted",
            "before_label": "natural build order",
            "after_label": "ordered by (month_start_date, country_key)",
            **medians,
        }
    )

    # -----------------------------------------------------------------------
    # 3. Surrogate key join versus natural string key join
    # -----------------------------------------------------------------------
    surrogate = """
        select
            dim_country.country_name,
            dim_country.region,
            sum(fct.value_nzd) as value_nzd
        from marts.fct_trade_transactions as fct
        join marts.dim_country as dim_country
          on fct.country_key = dim_country.country_key
        where fct.trade_direction = 'Export'
        group by 1, 2
        order by value_nzd desc
    """
    # The same answer reached the way it would be without a dimensional model:
    # join the staging rows to the reference data on the country name itself,
    # and resolve the SCD version with a range predicate at query time. This is
    # what every consumer would have to write, correctly, every time.
    natural = """
        select
            stg.partner_country_name as country_name,
            dim_country.region,
            sum(stg.total_export_value_fob_nzd) as value_nzd
        from staging.stg_stats_nz__exports as stg
        join marts.dim_country as dim_country
          on stg.partner_country_name = dim_country.country_name
         and stg.month_start_date between dim_country.valid_from and dim_country.valid_to
        group by 1, 2
        order by value_nzd desc
    """
    medians = measure(con, {"before": natural, "after": surrogate}, repeats)
    results.append(
        {
            "name": "Integer-hash surrogate key join rather than a string key with a date-range predicate",
            "before_label": "join on country name + valid_from/valid_to range",
            "after_label": "join on country_key",
            **medians,
        }
    )

    # -----------------------------------------------------------------------
    # 4. Incremental strategy: reload three months, not sixty
    # -----------------------------------------------------------------------
    # The work fct_trade_transactions' delete+insert strategy actually performs,
    # measured at the SQL level so it is reproducible from this one script
    # rather than from wall-clock timings of a dbt invocation.
    con.execute(f"""
        create or replace table {BENCH_SCHEMA}.fct_incremental_target as
        select * from marts.fct_trade_transactions
    """)

    full_rebuild = f"""
        create or replace table {BENCH_SCHEMA}.fct_incremental_target as
        select * from marts.fct_trade_transactions
    """
    incremental_reload = f"""
        delete from {BENCH_SCHEMA}.fct_incremental_target
        where month_start_date >= '2024-10-01';
        insert into {BENCH_SCHEMA}.fct_incremental_target
        select * from marts.fct_trade_transactions
        where month_start_date >= '2024-10-01';
    """
    medians = measure(
        con, {"before": full_rebuild, "after": incremental_reload}, repeats
    )
    results.append(
        {
            "name": "Incremental delete+insert of the 3-month lookback rather than rebuilding the fact",
            "before_label": "full rebuild, 120 months",
            "after_label": "delete+insert, 3 months",
            **medians,
        }
    )

    return results


def render(results: list[dict], repeats: int, fact_rows: int, agg_rows: int) -> str:
    lines = [
        "| # | Optimisation | Before | After | Change |",
        "|---|---|---|---|---|",
    ]
    for index, result in enumerate(results, start=1):
        before, after = result["before"], result["after"]
        speedup = before / after if after else float("inf")
        direction = f"{speedup:.1f}x faster" if speedup >= 1 else f"{1 / speedup:.1f}x slower"
        lines.append(
            f"| {index} | {result['name']} "
            f"| {before * 1000:.0f} ms<br><sub>{result['before_label']}</sub> "
            f"| {after * 1000:.0f} ms<br><sub>{result['after_label']}</sub> "
            f"| **{direction}** |"
        )
    lines.append("")
    lines.append(
        f"Median of {repeats} runs after a discarded warm-up, DuckDB "
        f"{duckdb.__version__}, fact {fact_rows:,} rows, aggregate {agg_rows:,} rows."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/nz_trade.duckdb"))
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--out", type=Path, default=Path("docs/performance.md"))
    args = parser.parse_args(argv)

    con = duckdb.connect(str(args.db))
    build_variant_tables(con)

    fact_rows = con.execute(
        "select count(*) from marts.fct_trade_transactions"
    ).fetchone()[0]
    agg_rows = con.execute(
        "select count(*) from marts.agg_trade_monthly_partner"
    ).fetchone()[0]

    results = experiments(con, args.repeats)
    table = render(results, args.repeats, fact_rows, agg_rows)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "# Measured query performance (DuckDB)\n\n"
        "Generated by `analysis/benchmark_duckdb.py`. Regenerate rather than edit.\n\n"
        + table
        + "\n",
        # Explicit: Python on Windows defaults to the locale codepage, which
        # turns any non-ASCII character in the table into mojibake.
        encoding="utf-8",
    )
    print(table)
    print(f"\nwritten to {args.out}")

    con.execute(f"drop schema if exists {BENCH_SCHEMA} cascade")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
