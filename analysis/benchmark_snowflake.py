"""Measure the Snowflake query optimisations claimed in the README.

The Snowflake counterpart of ``benchmark_duckdb.py``. Same discipline — median
of N runs after a discarded warm-up, arms alternating, row counts asserted equal
— plus three things that are specific to a shared cloud warehouse and that a
benchmark run against Snowflake is wrong without:

**The result cache is disabled.** Snowflake returns byte-identical results for a
repeated query straight from the result cache, in single-digit milliseconds,
without touching the warehouse. Leaving it on would produce a benchmark that
measures the cache and reports it as query performance. ``USE_CACHED_RESULT =
FALSE`` is set for the session.

**Partitions scanned is recorded alongside elapsed time.** On a trial account the
wall clock moves when somebody else's workload does; partitions scanned does
not. Where the two disagree, partitions scanned is the honest number, because it
measures how much of the table the optimiser could avoid reading.

**Timings come from INFORMATION_SCHEMA, not ACCOUNT_USAGE.** The ACCOUNT_USAGE
views lag by up to 45 minutes, so a script that queries them immediately after
running a benchmark reads either nothing or the previous run.
``QUERY_HISTORY_BY_SESSION`` is real-time.

Run after `dbt build --target snowflake`:

    set -a; . ./.env; set +a
    python analysis/benchmark_snowflake.py
"""

from __future__ import annotations

import argparse
import os
import statistics
from pathlib import Path

import snowflake.connector
from cryptography.hazmat.primitives import serialization


def connect(role: str, warehouse: str) -> snowflake.connector.SnowflakeConnection:
    key_path = os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"]
    passphrase = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
    with open(os.path.expanduser(key_path), "rb") as handle:
        key = serialization.load_pem_private_key(
            handle.read(), password=passphrase.encode() if passphrase else None
        )
    der = key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        private_key=der,
        role=role,
        warehouse=warehouse,
        database=os.environ.get("SNOWFLAKE_DATABASE", "NZ_TRADE"),
        schema="MARTS",
    )


def run_query(cursor, sql: str) -> tuple[str, int]:
    cursor.execute(sql)
    rows = cursor.fetchall()
    return cursor.sfqid, len(rows)


def query_stats(cursor, query_id: str) -> dict:
    """Real-time execution stats for one query.

    Two sources, because neither alone has both halves:

    * Elapsed time and bytes scanned come from the INFORMATION_SCHEMA query
      history table function. The ACCOUNT_USAGE view of the same name carries
      more columns but lags by up to 45 minutes, so reading it straight after a
      benchmark returns the previous run or nothing at all.
    * Partition pruning comes from GET_QUERY_OPERATOR_STATS. Micro-partition
      counts are not exposed by the INFORMATION_SCHEMA function at all — they
      live on the TableScan operators, under the operator's pruning stats.
    """
    cursor.execute(
        """
        select total_elapsed_time, bytes_scanned
        from table(information_schema.query_history_by_session(result_limit => 100))
        where query_id = %s
        """,
        (query_id,),
    )
    row = cursor.fetchone()
    elapsed_ms, bytes_scanned = (row[0], row[1]) if row else (None, None)

    # The column is OPERATOR_STATISTICS, not OPERATOR_STATS, and the pruning
    # counts sit under a `pruning` object on each TableScan operator.
    cursor.execute(
        """
        select
            sum(operator_statistics:pruning:partitions_scanned::int),
            sum(operator_statistics:pruning:partitions_total::int)
        from table(get_query_operator_stats(%s))
        where operator_type = 'TableScan'
        """,
        (query_id,),
    )
    stats_row = cursor.fetchone()
    scanned, total = (stats_row[0], stats_row[1]) if stats_row else (None, None)

    return {
        "elapsed_ms": elapsed_ms,
        "scanned": scanned,
        "total": total,
        "bytes": bytes_scanned,
    }


def measure(cursor, variants: dict[str, str], repeats: int) -> dict[str, dict]:
    samples: dict[str, list[float]] = {name: [] for name in variants}
    partitions: dict[str, list[int]] = {name: [] for name in variants}
    row_counts: dict[str, int] = {}

    for attempt in range(repeats + 1):
        for name, sql in variants.items():
            query_id, rows = run_query(cursor, sql)
            if attempt == 0:
                row_counts[name] = rows
                continue
            if rows != row_counts[name]:
                raise SystemExit(
                    f"{name}: row count changed between runs "
                    f"({row_counts[name]} then {rows})"
                )
            stats = query_stats(cursor, query_id)
            if stats["elapsed_ms"] is not None:
                samples[name].append(float(stats["elapsed_ms"]))
            if stats["scanned"] is not None:
                partitions[name].append(int(stats["scanned"]))

    if len(set(row_counts.values())) != 1:
        raise SystemExit(
            f"variants returned different row counts, comparison invalid: {row_counts}"
        )

    return {
        name: {
            "elapsed_ms": statistics.median(samples[name]) if samples[name] else None,
            "partitions_scanned": (
                statistics.median(partitions[name]) if partitions[name] else None
            ),
        }
        for name in variants
    }


PARTNER_SECTION_ROLLUP_FACT = """
    select
        c.country_name, m.hs_section_description, f.trade_direction,
        sum(f.value_nzd) as value_nzd, count(*) as line_count
    from marts.fct_trade_transactions f
    join marts.dim_country c on f.country_key = c.country_key
    join marts.dim_commodity m on f.commodity_key = m.commodity_key
    group by 1, 2, 3
    order by value_nzd desc
"""

PARTNER_SECTION_ROLLUP_AGG = """
    select
        country_name, hs_section_description, trade_direction,
        sum(value_nzd) as value_nzd, sum(source_line_count) as line_count
    from marts.agg_trade_monthly_partner
    group by 1, 2, 3
    order by value_nzd desc
"""


def single_month_scan(relation: str) -> str:
    return f"""
        select country_key, trade_direction, sum(value_nzd) as value_nzd
        from {relation}
        where month_start_date = '2023-06-01'
        group by 1, 2
        order by value_nzd desc
    """


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--out", type=Path, default=Path("docs/performance-snowflake.md"))
    parser.add_argument(
        "--skip-sizing",
        action="store_true",
        help="skip the warehouse resize experiment (the only costly one)",
    )
    args = parser.parse_args(argv)

    connection = connect(
        os.environ.get("SNOWFLAKE_ROLE", "TRANSFORMER"),
        os.environ.get("SNOWFLAKE_WAREHOUSE", "TRANSFORMING_WH"),
    )
    cursor = connection.cursor()

    # Without this the benchmark measures Snowflake's result cache.
    cursor.execute("alter session set use_cached_result = false")

    fact_rows = cursor.execute(
        "select count(*) from marts.fct_trade_transactions"
    ).fetchone()[0]
    agg_rows = cursor.execute(
        "select count(*) from marts.agg_trade_monthly_partner"
    ).fetchone()[0]

    results = []

    # 1. Aggregate versus fact -------------------------------------------------
    medians = measure(
        cursor,
        {"before": PARTNER_SECTION_ROLLUP_FACT, "after": PARTNER_SECTION_ROLLUP_AGG},
        args.repeats,
    )
    results.append(
        {
            "name": "Partner x section rollup from agg_trade_monthly_partner rather than the fact",
            "before_label": "fct_trade_transactions + 2 dimension joins",
            "after_label": "agg_trade_monthly_partner, no joins",
            **medians,
        }
    )

    # 2. Clustering ------------------------------------------------------------
    cursor.execute("create schema if not exists bench")
    cursor.execute(
        """
        create or replace table bench.fct_unclustered as
        select * from marts.fct_trade_transactions order by hash(trade_transaction_key)
        """
    )
    cursor.execute(
        """
        create or replace table bench.fct_clustered as
        select * from marts.fct_trade_transactions
        order by month_start_date, country_key
        """
    )
    medians = measure(
        cursor,
        {
            "before": single_month_scan("bench.fct_unclustered"),
            "after": single_month_scan("bench.fct_clustered"),
        },
        args.repeats,
    )
    results.append(
        {
            "name": "Single-month scan with micro-partitions ordered by month, versus shuffled",
            "before_label": "shuffled, no partition pruning possible",
            "after_label": "ordered by (month_start_date, country_key)",
            **medians,
        }
    )

    # 3. Natural build order versus explicitly ordered --------------------------
    medians = measure(
        cursor,
        {
            "before": single_month_scan("marts.fct_trade_transactions"),
            "after": single_month_scan("bench.fct_clustered"),
        },
        args.repeats,
    )
    results.append(
        {
            "name": "Same scan, natural dbt build order versus explicitly ordered",
            "before_label": "natural build order",
            "after_label": "ordered by (month_start_date, country_key)",
            **medians,
        }
    )

    # 4. Warehouse sizing -------------------------------------------------------
    if not args.skip_sizing:
        warehouse = os.environ.get("SNOWFLAKE_WAREHOUSE", "TRANSFORMING_WH")
        sizing = {}
        for size in ("xsmall", "small"):
            cursor.execute(f"alter warehouse {warehouse} set warehouse_size = {size}")
            # Resizing does not drain the local disk cache deterministically, so
            # each size gets its own warm-up inside measure().
            medians = measure(
                cursor, {"arm": PARTNER_SECTION_ROLLUP_FACT}, max(args.repeats - 2, 2)
            )
            sizing[size] = medians["arm"]
        cursor.execute(f"alter warehouse {warehouse} set warehouse_size = xsmall")
        results.append(
            {
                "name": "Warehouse resized from XSMALL to SMALL for the same rollup",
                "before_label": "XSMALL, 1 credit/hour",
                "after_label": "SMALL, 2 credits/hour",
                "before": sizing["xsmall"],
                "after": sizing["small"],
            }
        )

    cursor.execute("drop schema if exists bench cascade")

    lines = [
        "| # | Optimisation | Before | After | Change |",
        "|---|---|---|---|---|",
    ]
    for index, result in enumerate(results, start=1):
        before, after = result["before"], result["after"]
        b_ms, a_ms = before["elapsed_ms"], after["elapsed_ms"]
        ratio = (b_ms / a_ms) if (b_ms and a_ms) else None
        if ratio is None:
            change = "n/a"
        elif ratio >= 1:
            change = f"**{ratio:.1f}x faster**"
        else:
            change = f"**{1 / ratio:.1f}x slower**"
        lines.append(
            f"| {index} | {result['name']} "
            f"| {b_ms:.0f} ms · {before['partitions_scanned']} partitions"
            f"<br><sub>{result['before_label']}</sub> "
            f"| {a_ms:.0f} ms · {after['partitions_scanned']} partitions"
            f"<br><sub>{result['after_label']}</sub> "
            f"| {change} |"
        )
    lines.append("")
    lines.append(
        f"Median of {args.repeats} runs after a discarded warm-up, result cache "
        f"disabled, fact {fact_rows:,} rows, aggregate {agg_rows:,} rows. "
        "Partition counts are medians of the same runs."
    )
    table = "\n".join(lines)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "# Measured query performance (Snowflake)\n\n"
        "Generated by `analysis/benchmark_snowflake.py`. Regenerate rather than edit.\n\n"
        + table
        + "\n",
        # Explicit: Python on Windows defaults to the locale codepage, which
        # turns the non-ASCII separators in the table into mojibake.
        encoding="utf-8",
    )
    print(table)
    print(f"\nwritten to {args.out}")

    connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
