# NZ Trade Analytics

[![dbt CI](https://github.com/niclayanderson/nz-trade-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/niclayanderson/nz-trade-analytics/actions/workflows/ci.yml)

An analytics engineering pipeline over New Zealand's overseas merchandise trade
data: **4.66 million fact rows**, sixty months of exports and imports, modelled
into a tested star schema with dbt and built by CI on every pull request.

```
Stats NZ annual CSV extracts  ->  DuckDB / Snowflake raw
   ->  dbt staging (1:1)  ->  intermediate (business logic)  ->  star schema marts
```

| | |
|---|---|
| **Grain** | one row per month × HS10 commodity × partner country × trade direction |
| **Volume** | 4,663,553 fact rows · 14,716 commodities · 243 country versions · 2020–2024 |
| **Tests** | 85 dbt tests, 4 of them custom singular tests, all green in CI |
| **Warehouses** | DuckDB and Snowflake from identical models, one `--target` apart |
| **Build** | `dbt build` from a clean clone, no cloud account, no credentials |

**Lineage:** [`docs/dag.md`](docs/dag.md) · **Generated docs:**
[`docs/dbt-docs.html`](docs/dbt-docs.html) · **Measured performance:**
[`docs/performance.md`](docs/performance.md)

---

## Run it

No cloud account and no credentials. The committed fixtures are a sampled slice
of the real extracts, so this builds green offline in about ten seconds:

```bash
pip install -r requirements.txt
cp transform/profiles.example.yml transform/profiles.yml
python ingestion/load_duckdb.py --raw-dir tests/fixtures --db data/nz_trade.duckdb
cd transform && dbt deps && dbt build
```

For the full 4.66M-row dataset, download the real extracts first (78 MB from
Stats NZ) and load those instead:

```bash
python ingestion/extract_stats_nz.py --start-year 2020 --end-year 2024
python ingestion/load_duckdb.py
```

---

## Architecture

```mermaid
graph LR
    subgraph src["Source"]
        statsnz[("Stats NZ<br/>annual zipped CSV")]
    end
    subgraph ing["Ingestion"]
        py["extract_stats_nz.py<br/><i>runs today</i>"]
        adf["ADF Copy pipeline<br/><i>authored, not deployed</i>"]
    end
    subgraph wh["Warehouse"]
        duck[("DuckDB<br/><i>local + CI</i>")]
        snow[("Snowflake<br/><i>scripted, not provisioned</i>")]
    end
    subgraph dbtl["dbt"]
        stg(["staging<br/>views, 1:1 with source"])
        int{{"intermediate<br/>ephemeral, business logic"}}
        marts["marts<br/>star schema, tables"]
    end
    statsnz --> py
    statsnz -.-> adf
    py --> duck
    adf -.-> snow
    duck --> stg
    snow -.-> stg
    stg --> int --> marts
```

Solid lines are paths that have actually run. Dotted lines are authored but not
yet executed — see [Project status](#project-status) for exactly which is which.

---

## Data model

### Star schema

```mermaid
erDiagram
    dim_date ||--o{ fct_trade_transactions : date_key
    dim_commodity ||--o{ fct_trade_transactions : commodity_key
    dim_country ||--o{ fct_trade_transactions : country_key

    fct_trade_transactions {
        varchar trade_transaction_key PK
        int date_key FK
        varchar commodity_key FK
        varchar country_key FK
        varchar trade_direction "degenerate"
        varchar revision_status "degenerate"
        bigint value_nzd
        bigint trade_balance_nzd "signed"
        bigint import_value_cif_nzd "imports only"
        bigint re_export_value_nzd "exports only"
        double quantity "null where no UOM"
    }
    dim_date {
        int date_key PK
        date date_day
        int nz_financial_year "1 Apr - 31 Mar"
    }
    dim_commodity {
        varchar commodity_key PK
        varchar hs_code "HS10, leading zeros"
        varchar hs_chapter_code
        varchar hs_heading_code
        varchar hs_subheading_code
        varchar hs_section_description
    }
    dim_country {
        varchar country_key PK
        varchar country_name
        varchar iso_alpha3
        varchar region
        varchar entity_type
        boolean is_eu_member "SCD2"
        boolean is_eurozone_member "SCD2"
        date valid_from
        date valid_to
        boolean is_current_version
    }
```

Model lineage, generated from the dbt manifest: [`docs/dag.md`](docs/dag.md).

### One fact, not two

Exports and imports are unioned into `fct_trade_transactions` with
`trade_direction` as a degenerate dimension, rather than kept as two fact tables.

The two source files share an identical grain and an identical measure
vocabulary, so nothing about them wants to be two tables. Keeping them separate
would force a four-column full outer join for the single most common question
asked of trade data — the balance of trade. Unioned, that question is a sum:

```sql
select extract(year from month_start_date) as year,
       sum(trade_balance_nzd) / 1e9 as balance_bn_nzd
from fct_trade_transactions group by 1 order by 1;
```

```
2020   +5.16      2021   -2.65      2022   -8.14      2023   -9.24      2024   -4.17
```

The cost is two nullable measures — re-export value applies only to exports, CIF
only to imports. Two nullable columns is a much smaller price than a four-column
outer join in every downstream query.

**Value comparability.** Export FOB and import VFD are used as the shared
`value_nzd`. Both are goods-only valuations excluding international freight and
insurance, which is what makes adding and differencing them legitimate. Import
CIF is carried separately and never mixed into the comparable measure.

### `dim_country` is Type 2, and it is load-bearing

Stats NZ ships a country *name* and nothing else — no ISO code, no grouping, no
history. Attributes come from [`seed_country_attributes.csv`](transform/seeds/seed_country_attributes.csv),
which is versioned reference data: one row per country per period during which
its attributes held.

Two real changes fall inside the loaded date range, which is what makes the Type
2 treatment do work rather than decorate:

- **The United Kingdom leaves the EU.** The transition period ended 2020-12-31,
  so UK trade in 2020 is EU trade and UK trade from 2021 is not.
- **Croatia adopts the euro** on 2023-01-01 while remaining an EU member
  throughout — one attribute changes and the other does not, which is what
  distinguishes a real slowly changing dimension from a relabelling.

The consequence is visible in the data. NZ–EU trade by year, joining through
`dim_country`:

```
2020  15.13bn   2021  14.54bn   2022  16.10bn   2023  16.35bn   2024  15.66bn
```

A Type 1 dimension would retroactively strip the UK's NZ$2.86bn out of 2020 and
quietly change the answer to "how much did NZ trade with the EU in 2020" — a
wrong number with no error attached to it.

### `dim_commodity` is Type 1, for the mirror-image reason

An HS code's description labels a *fixed classification*, not a changing entity.
When Stats NZ revises the wording of a code, the goods it covers do not change,
so no historical fact should keep the old wording. When the goods covered *do*
change, the World Customs Organization issues a new code rather than redefining
the old one — the classification versions itself, so the dimension does not have
to.

### The ragged hierarchy

HS10 is positional: 2 digits of chapter, 4 of heading, 6 of international
subheading, and digits 7–10 are New Zealand's national extension. All ten digits
are always present here (asserted in staging), so the *code* hierarchy is
balanced.

The raggedness is in the **labels**, and that was the real modelling problem:
Stats NZ ships a description only for the 10-digit leaf. There is no source text
for the heading a leaf rolls up to. Three options:

1. Leave intermediate levels unlabelled — honest, but drill-downs show bare
   numeric codes.
2. Borrow the first leaf's description for its parent — **rejected**, it
   presents one product's name as if it named the whole group.
3. Derive a parent label from structure shared across the leaves.

Option 3 is used. Stats NZ writes leaf descriptions head-first, with the
heading-level concept before the first semicolon (`Horses; live, other than
pure-bred breeding animals...`). Taking that prefix and keeping it **only where
every leaf under the heading agrees** produces a label that is either correct or
absent, never invented. It resolves for 6,913 of 14,716 codes; the remaining
7,803 carry `has_derived_heading_label = false` rather than a guess. Chapter and
section names come from [`seed_hs_chapters.csv`](transform/seeds/seed_hs_chapters.csv),
maintained reference data rather than anything inferred.

---

## Data quality

85 tests, all running in CI on every pull request. The generic ones — uniqueness,
not-null, referential integrity, accepted values, ranges — are table stakes. The
four singular tests are where the actual thinking is:

| Test | What it protects against |
|---|---|
| [`assert_fact_preserves_source_value`](transform/tests/assert_fact_preserves_source_value.sql) | The star schema silently losing or duplicating money. Reconciles total NZD per month per direction between staging and the fact, tolerance zero. Row counts would not catch double-counting from an overlapping SCD version; money does. |
| [`assert_scd2_versions_are_contiguous`](transform/tests/assert_scd2_versions_are_contiguous.sql) | Type 2 gaps and overlaps. An overlap double-counts a fact row; a gap drops it through the inner join. Walks each country's versions and asserts each starts exactly one day after the last ended. |
| [`assert_country_reference_coverage`](transform/tests/assert_country_reference_coverage.sql) | A reference gap going unnoticed. `dim_country` deliberately keeps unmatched partners as `Unclassified` so no fact row is lost — a silent failure mode, made loud here. Measured **by value, not row count**, so a misspelling of a major partner fails the build and a rounding-error territory does not. Currently 0.0% unmapped. |
| [`assert_import_cif_not_below_vfd`](transform/tests/assert_import_cif_not_below_vfd.sql) | A change in how the source is compiled. CIF should never be below VFD. Two published rows out of 3.36M violate it — real values nobody here can fix — so the test is configured `warn_if >0, error_if >10`. The threshold is the assertion: two rows is a known quirk, a hundred is a bug. |

That last one is the pattern worth pointing at. `expression_is_true` cannot
express "this is fine at two and alarming at a hundred", so the build would
either be permanently red or the check would be deleted. A singular test with a
threshold keeps the signal and keeps the build honest.

**Source freshness** is configured on `_loaded_at` with 45-day warn / 90-day
error thresholds — measured against load time, because "did the pipeline run" is
the failure a warehouse can actually detect. Thresholds are in weeks because
these extracts are published annually.

---

## Performance

Every number below comes from [`analysis/benchmark_duckdb.py`](analysis/benchmark_duckdb.py).
Median of 7 runs after a discarded warm-up, both arms alternating in one process,
row counts asserted equal between arms. Nothing here is estimated.

| # | Optimisation | Before | After | Change |
|---|---|---|---|---|
| 1 | Partner × section rollup from `agg_trade_monthly_partner` rather than the fact | 109 ms<br><sub>fact + 2 dimension joins</sub> | 59 ms<br><sub>aggregate, no joins</sub> | **1.8× faster** |
| 2 | Single-month scan, fact ordered by month versus shuffled | 20 ms<br><sub>shuffled, nothing skippable</sub> | 9 ms<br><sub>ordered by month, country</sub> | **2.3× faster** |
| 3 | Same scan, natural dbt build order versus explicitly sorted | 9 ms<br><sub>natural build order</sub> | 8 ms<br><sub>explicitly sorted</sub> | **1.1× faster** |
| 4 | Surrogate key join rather than string key + date-range predicate | 35 ms<br><sub>name + `valid_from`/`valid_to`</sub> | 26 ms<br><sub>`country_key`</sub> | **1.3× faster** |
| 5 | Incremental `delete+insert` of the 3-month lookback rather than rebuilding | 1390 ms<br><sub>full rebuild, 60 months</sub> | 297 ms<br><sub>3 months</sub> | **4.7× faster** |

**Rows 2 and 3 are one experiment, and the interesting result is row 3.**
Ordering the fact by month is worth 2.3× against shuffled data, so the mechanism
is real. But the order dbt already writes — annual source files, appended in
sequence — is *already* nearly month-sorted, leaving only 1.1× on the table. So
no `order by` was added to the model. Measuring against a shuffled control is the
only reason that is knowable; measuring only rows 1 and 5 would have made
"sort the fact" look like a free win worth shipping.

Row 5 is corroborated end-to-end at the dbt level: `dbt run --full-refresh
--select fct_trade_transactions+` takes 10.2s against 4.6s for the incremental
run.

**These are DuckDB numbers and are labelled as such.** Snowflake experiments —
clustering keys, warehouse sizing — are scripted in
[`snowflake/setup/05_performance.sql`](snowflake/setup/05_performance.sql) with
the measurement method, and will go in a separate table when a trial is
provisioned. They are not blended into the above.

---

## Dual warehouse target

`dbt build` targets DuckDB; `dbt build --target snowflake` targets Snowflake.
Same models, no SQL changes. Two reasons this constraint is worth the effort:
CI has to run at zero cost, and development has to survive a trial account
expiring.

The only adapter-specific SQL in the project is one dispatched macro —
[`parse_yyyymm.sql`](transform/macros/parse_yyyymm.sql) — because DuckDB and
Snowflake disagree on string-to-date parsing. Everything else is either ANSI or
goes through dbt's cross-database macros:

```sql
{% macro duckdb__parse_yyyymm(column_name) %}
    cast(strptime({{ column_name }} || '01', '%Y%m%d') as date)
{% endmacro %}

{% macro snowflake__parse_yyyymm(column_name) %}
    to_date({{ column_name }} || '01', 'YYYYMMDD')
{% endmacro %}
```

---

## Incremental loading

`fct_trade_transactions` is incremental, keyed on `month_start_date` with a
`delete+insert` strategy and a three-month lookback.

The strategy follows how the source actually changes. Stats NZ republishes
**whole months**, promoting them from Provisional to Final and revising values in
place. Rows carry no stable identifier upstream, so a row-level merge would have
nothing better to match on, and an append would double-count every revised month.
Deleting and reloading a month is exactly the unit of change the publisher works
in. The lookback re-processes trailing months rather than only the newest,
because a revision can land against a month that is no longer the maximum.

CI runs `dbt build` **twice** — the first run creates the table, and only the
second compiles and executes the `is_incremental()` branch. Without that second
run the incremental logic would be entirely untested, which is exactly where
incremental models break.

---

## Project status

Stated plainly, because a repository that implies more than it has done is worse
than one that has done less.

| Component | Status |
|---|---|
| Python ingestion, 2020–2024, 78 MB | **Run.** Produced all data behind every number here. |
| DuckDB warehouse, 4.66M fact rows | **Run.** |
| dbt models, 85 tests | **Run and green.** `PASS=93 WARN=1 ERROR=0`. |
| Performance benchmarks | **Run.** Reproducible via `analysis/benchmark_duckdb.py`. |
| GitHub Actions CI | **Running and enforced.** Green on every run. `main` is protected: `build and test (DuckDB)` is a required check, branches must be up to date before merging, and the rule applies to administrators — so a red build blocks the merge rather than merely reporting it. |
| Snowflake DDL + dual target | **Scripted, not executed.** No trial provisioned. `dbt parse --target snowflake` resolves the project; `dbt compile` needs a live connection, so "valid Snowflake SQL" is reasoned, not tested. See [`snowflake/README.md`](snowflake/README.md). |
| Azure Data Factory pipeline | **Authored, not deployed.** No factory provisioned. See [`ingestion/adf/README.md`](ingestion/adf/README.md). |

One deliberate deviation from the spec: it asked for a **screenshot** of the dbt
DAG in `docs/`. Committed instead are the generated docs
([`docs/dbt-docs.html`](docs/dbt-docs.html), self-contained, works offline
forever) and a Mermaid lineage graph ([`docs/dag.md`](docs/dag.md)) rendered from
the manifest by [`analysis/render_dag.py`](analysis/render_dag.py). The Mermaid
version renders inline on GitHub with no download, and is regenerated from the
manifest so it cannot drift from the models — which a PNG would.

---

## Repository layout

```
ingestion/
  extract_stats_nz.py      download annual extracts, write manifest
  load_duckdb.py           zipped CSV -> DuckDB raw, idempotent per year
  adf/                     Azure Data Factory resources (Git-integration layout)
transform/
  models/staging/          1:1 with source: rename, cast, trim
  models/intermediate/     ephemeral: union, hierarchy, SCD versions
  models/marts/core/       dim_date, dim_commodity, dim_country, fct_*
  models/marts/aggregates/ agg_trade_monthly_partner
  tests/                   4 singular tests
  seeds/                   HS chapters, country attributes with effective dates
  macros/parse_yyyymm.sql  the only adapter-specific SQL in the project
snowflake/setup/           account rebuild, 4 scripts, under 15 minutes
tests/
  make_fixtures.py         regenerate CI fixtures from a full local load
  fixtures/                sampled extracts, 59 KB, committed
analysis/
  benchmark_duckdb.py      every performance number in this README
  render_dag.py            docs/dag.md from the dbt manifest
```

---

## Notes from the data

Things found by looking rather than assuming, each of which changed a decision:

- **`hs` and `month` must be VARCHAR.** HS10 codes carry significant leading
  zeros (`0101290010`). Any type-inferring CSV reader parses them as integers and
  silently destroys the chapter. Both loaders declare types explicitly.
- **The country field is not all countries.** Alongside 241 partners it carries
  `Ships' Bunkering`, `Passengers' Effects`, `Destination Unknown - EU` and
  `New Zealand` itself (returned goods). These are tagged via `entity_type`
  rather than filtered, because dropping them would drop trade value.
- **`stats.govt.nz` sits behind a WAF** that returns 403 to non-browser user
  agents — including a polite custom one naming the project. Found by the
  extractor failing on a URL that worked in a browser. The ADF Copy activity sets
  the same header for the same reason.
- **Data Factory forbids nested `ForEach`.** A year loop wrapping a direction
  loop is not expressible, and writing it anyway also breaks the parameters —
  the inner `@item()` shadows the outer. The pipeline iterates one explicit list
  of `{year, direction}` pairs.
- **Quantity is null for 37% of rows**, wherever the commodity has no unit of
  measure. Left null rather than zero-filled: a zero would be summed.
- **A separate `_by_Port` dataset exists**, which would support a fourth
  dimension (port and mode of transport). Left out of scope; noted so the
  omission is a decision rather than an oversight.

---

## Source

[Stats NZ, Overseas merchandise trade datasets](https://www.stats.govt.nz/large-datasets/csv-files-for-download/overseas-merchandise-trade-datasets/)
— HS10 by country, annual zipped CSV. Licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The Stats NZ open data
API closed in August 2024, so ingestion is by bulk download.
