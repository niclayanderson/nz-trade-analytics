# NZ Trade Analytics

[![dbt CI](https://github.com/niclayanderson/nz-trade-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/niclayanderson/nz-trade-analytics/actions/workflows/ci.yml)

An analytics engineering pipeline over New Zealand's overseas merchandise trade
data: **9.37 million fact rows**, ten years of exports and imports, modelled into a
tested star schema with dbt, built by CI on every pull request, and materialised
identically on DuckDB and Snowflake.

```
Stats NZ annual CSV extracts  ->  DuckDB / Snowflake raw
   ->  dbt staging (1:1)  ->  intermediate (business logic)  ->  star schema marts
```

| | |
|---|---|
| **Grain** | one row per month × HS10 commodity × partner country × trade direction |
| **Volume** | 9,372,181 fact rows · 16,733 commodities · 244 country versions · 2015–2024 |
| **Tests** | 85 dbt tests, 4 of them custom singular tests, all green in CI |
| **Warehouses** | DuckDB and Snowflake, identical models, one `--target` apart — both built, results verified equal |
| **Build** | `dbt build` from a clean clone, no cloud account, no credentials |

**Lineage:** [`docs/dag.md`](docs/dag.md) · **Generated docs:**
[`docs/dbt-docs.html`](docs/dbt-docs.html) · **Measured performance:**
[DuckDB](docs/performance.md) · [Snowflake](docs/performance-snowflake.md)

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

For the full 9.37M-row dataset, download the real extracts first (157 MB from
Stats NZ) and load those instead:

```bash
python ingestion/extract_stats_nz.py --start-year 2015 --end-year 2024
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
        snow[("Snowflake<br/><i>built + verified</i>")]
    end
    subgraph dbtl["dbt"]
        stg(["staging<br/>views, 1:1 with source"])
        int{{"intermediate<br/>ephemeral, business logic"}}
        marts["marts<br/>star schema, tables"]
    end
    statsnz --> py
    statsnz -.-> adf
    py --> duck
    py --> snow
    adf -.-> snow
    duck --> stg
    snow --> stg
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
2015  -0.91   2016  -0.74   2017  -0.34   2018  -3.39   2019  -1.61
2020  +5.16   2021  -2.65   2022  -8.14   2023  -9.24   2024  -4.17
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
2015  14.12bn   2016  13.89bn   2017  15.01bn   2018  16.45bn   2019  16.90bn
2020  15.13bn   2021  14.54bn   2022  16.10bn   2023  16.35bn   2024  15.66bn
```

A Type 1 dimension would retroactively strip the UK's NZ$2.86bn out of 2020 —
and its NZ$3.19bn out of 2019, and so on back through the series — and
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
absent, never invented. It resolves for 7,651 of 16,733 codes; the remaining
9,082 carry `has_derived_heading_label = false` rather than a guess. Chapter and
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
| [`assert_import_cif_not_below_vfd`](transform/tests/assert_import_cif_not_below_vfd.sql) | A change in how the source is compiled. CIF should never be below VFD. 7 published rows out of 6.7M violate it — real values nobody here can fix — so the test is configured `warn_if >0, error_if >25`. The threshold is the assertion: a handful is a known quirk, a hundred is a bug. |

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

Every number below was measured, on both warehouses. Median of 5–7 runs after a
discarded warm-up, arms alternating within one process so a background load
degrades both rather than one, and row counts asserted equal between arms — an
"optimisation" that returns different rows is not one. On Snowflake the result
cache is disabled for the session; leaving it on measures the cache and reports
it as query performance. Nothing here is estimated.

### DuckDB

| # | Optimisation | Before | After | Change |
|---|---|---|---|---|
| 1 | Partner × section rollup from `agg_trade_monthly_partner` rather than the fact | 196 ms<br><sub>fact + 2 dimension joins</sub> | 74 ms<br><sub>aggregate, no joins</sub> | **2.6× faster** |
| 2 | Single-month scan, fact ordered by month versus shuffled | 36 ms<br><sub>shuffled, nothing skippable</sub> | 14 ms<br><sub>ordered by month, country</sub> | **2.6× faster** |
| 3 | Same scan, natural dbt build order versus explicitly sorted | 15 ms<br><sub>natural build order</sub> | 14 ms<br><sub>explicitly sorted</sub> | **1.1× faster** |
| 4 | Surrogate key join rather than string key + date-range predicate | 69 ms<br><sub>name + `valid_from`/`valid_to`</sub> | 49 ms<br><sub>`country_key`</sub> | **1.4× faster** |
| 5 | Incremental `delete+insert` of the 3-month lookback rather than rebuilding | 4183 ms<br><sub>full rebuild, 120 months</sub> | 355 ms<br><sub>3 months</sub> | **11.8× faster** |

### Snowflake

Same models, same data, XSMALL warehouse. Partition counts come from
`GET_QUERY_OPERATOR_STATS` — real-time, unlike `ACCOUNT_USAGE.QUERY_HISTORY`,
which lags up to 45 minutes and would report the *previous* run.

| # | Optimisation | Before | After | Change |
|---|---|---|---|---|
| 1 | Partner × section rollup from the aggregate rather than the fact | 475 ms · 27 partitions | 142 ms · 8 partitions | **3.3× faster** |
| 2 | Single-month scan, micro-partitions ordered by month versus shuffled | 81 ms · 24 partitions | 60 ms · **1 partition** | **1.4× faster** |
| 3 | Same scan, natural dbt build order versus explicitly ordered | 67 ms · 8 partitions | 59 ms · 1 partition | **1.1× faster** |
| 4 | Warehouse resized XSMALL → SMALL for the same rollup | 504 ms · 27 partitions<br><sub>1 credit/hour</sub> | 395 ms · 27 partitions<br><sub>2 credits/hour</sub> | **1.3× faster** |

### The two results worth reading

**Rows 2 and 3 are one experiment, and row 3 is the point.** Ordering the fact by
month is worth 2.6× on DuckDB and cuts Snowflake from 24 micro-partitions to 1,
so the mechanism is unambiguous. But the order dbt *already* writes — annual
source files appended in sequence — is nearly month-sorted, leaving only 1.1× on
the table on either warehouse. **So no `order by` was added.** Measuring against
a shuffled control is the only reason that is knowable; without it, "sort the
fact" looks like a free win worth shipping.

**Snowflake row 4 says don't scale up.** SMALL is 1.3× faster for 2× the credits
— sublinear, so it is a straight loss. The partition count is identical at both
sizes, which is the explanation: a bigger warehouse adds parallelism, not
pruning, and this query is not parallelism-bound. XSMALL stays.

Both are the same shape of finding: an optimisation measured, understood, and
declined. That is the reason the benchmark harnesses are in the repository rather
than just their outputs.

Row 5 is corroborated end to end at the dbt level: a full refresh of
`fct_trade_transactions+` takes 10.2s against 4.6s for the incremental run.

Reproduce with [`analysis/benchmark_duckdb.py`](analysis/benchmark_duckdb.py) and
[`analysis/benchmark_snowflake.py`](analysis/benchmark_snowflake.py).

---

## Dual warehouse target

`dbt build` targets DuckDB; `dbt build --target snowflake` targets Snowflake.
Same models, no SQL changes. Two reasons this constraint is worth the effort:
CI has to run at zero cost, and development has to survive a trial account
expiring.

**Both have been built, and the results were checked rather than assumed.** The
same six aggregates, computed independently on each warehouse:

| Check | DuckDB | Snowflake |
|---|---|---|
| Fact rows | 9,372,181 | 9,372,181 |
| `dim_commodity` rows | 16,733 | 16,733 |
| `dim_country` versions | 244 | 244 |
| Aggregate rows | 364,052 | 364,052 |
| Total value, NZD | 1,230,971,572,107 | 1,230,971,572,107 |
| Trade balance, NZD | −26,028,948,839 | −26,028,948,839 |

Identical to the dollar. `dbt build --target snowflake` returns
`PASS=93 WARN=1 ERROR=0` — the same 93 as DuckDB, since the tests are the models'
tests and travel with them.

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
| Python ingestion, 2015–2024, 157 MB | **Run.** Produced all data behind every number here. |
| DuckDB warehouse, 9.37M fact rows | **Run.** |
| Snowflake warehouse, 9.37M fact rows | **Run.** Account rebuilt from `snowflake/setup/`, raw loaded by `ingestion/load_snowflake.py`, key-pair auth. |
| dbt models, 85 tests | **Run and green on both warehouses.** `PASS=93 WARN=1 ERROR=0` on each. |
| Performance benchmarks | **Run on both.** Reproducible via `analysis/benchmark_duckdb.py` and `analysis/benchmark_snowflake.py`. |
| GitHub Actions CI | **Running and enforced.** Green on every run. `main` is protected: `build and test (DuckDB)` is a required check, branches must be up to date before merging, and the rule applies to administrators — so a red build blocks the merge rather than merely reporting it. |
| Azure Data Factory pipeline | **Authored, not deployed.** No factory provisioned; the trial cannot create the Git API integration a deployment would need. See [`ingestion/adf/README.md`](ingestion/adf/README.md). |

CI still builds on DuckDB only, deliberately: a pull request should not depend on
a cloud trial that expires, and DuckDB proves the models and every test without
costing anything.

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
  load_snowflake.py        same contract for Snowflake: unpack, PUT, COPY INTO
  adf/                     Azure Data Factory resources (Git-integration layout)
transform/
  models/staging/          1:1 with source: rename, cast, trim
  models/intermediate/     ephemeral: union, hierarchy, SCD versions
  models/marts/core/       dim_date, dim_commodity, dim_country, fct_*
  models/marts/aggregates/ agg_trade_monthly_partner
  tests/                   4 singular tests
  seeds/                   HS chapters, country attributes with effective dates
  macros/parse_yyyymm.sql  the only adapter-specific SQL in the project
snowflake/setup/           account rebuild, 5 scripts, under 15 minutes
tests/
  make_fixtures.py         regenerate CI fixtures from a full local load
  fixtures/                sampled extracts, 59 KB, committed
analysis/
  benchmark_duckdb.py      the DuckDB performance numbers in this README
  benchmark_snowflake.py   the Snowflake ones, with micro-partition counts
  render_dag.py            docs/dag.md from the dbt manifest
```

---

## Notes from the data

Things found by looking rather than assuming, each of which changed a decision:

- **`hs` and `month` must be VARCHAR.** HS10 codes carry significant leading
  zeros (`0101290010`). Any type-inferring CSV reader parses them as integers and
  silently destroys the chapter. Both loaders declare types explicitly.
- **The country field is not all countries.** Alongside 242 partners it carries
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
- **Quantity is null for 36.8% of rows**, wherever the commodity has no unit of
  measure. Left null rather than zero-filled: a zero would be summed.
- **A separate `_by_Port` dataset exists**, which would support a fourth
  dimension (port and mode of transport). Left out of scope; noted so the
  omission is a decision rather than an oversight.
- **`COPY INTO` cannot read a ZIP.** Snowflake's `COMPRESSION` values are codecs
  — GZIP, BZ2, BROTLI, ZSTD, DEFLATE — and a ZIP is an archive container. The
  extracts are unpacked before staging; `PUT` then gzips on upload.
- **A quoted identifier broke the dual-target claim, and only running it found
  it.** Staging referenced `"Export_FOB"` with quotes. DuckDB preserves the
  mixed case as written; Snowflake folds unquoted DDL names to `EXPORT_FOB`, so
  the quoted reference resolved on one warehouse and failed on the other.
  Unquoted, both match case-insensitively. `dbt parse --target snowflake` passed
  throughout — parsing validates the DAG, not the SQL, which is exactly why
  "it parses for both adapters" was never the same claim as "it runs on both".
- **`dbt` needs `CREATE SCHEMA` even when every schema already exists**, because
  it issues `create schema if not exists` before building. The role grants had
  to be widened; the fix is in `snowflake/setup/02_roles_and_grants.sql`.
- **An empty-string passphrase is not "no passphrase".** dbt handed `''` to the
  Snowflake connector for an unencrypted key and the failure surfaced as
  `Incorrect username or password` — an error that sends you to check the
  username. Encrypted keys now use a separate target.

---

## Source

[Stats NZ, Overseas merchandise trade datasets](https://www.stats.govt.nz/large-datasets/csv-files-for-download/overseas-merchandise-trade-datasets/)
— HS10 by country, annual zipped CSV. Licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The Stats NZ open data
API closed in August 2024, so ingestion is by bulk download.
