/*
    Snowflake performance levers.

    NOT YET EXECUTED — see snowflake/README.md. This file records the intended
    Phase 2 experiments and the measurement method, so that running them is a
    matter of executing a script rather than re-deriving an approach. The
    measured DuckDB equivalents are in the root README.

    Method for each experiment: cold-start the warehouse, run the query three
    times, take the median of TOTAL_ELAPSED_TIME and PARTITIONS_SCANNED from
    ACCOUNT_USAGE.QUERY_HISTORY, change one thing, repeat. Partitions scanned
    matters more than wall clock on a shared trial account, because it is the
    number that does not move when someone else's workload does.
*/

use role transformer;
use database nz_trade;
use warehouse transforming_wh;

-- ---------------------------------------------------------------------------
-- 1. Clustering the fact
-- ---------------------------------------------------------------------------
-- Almost every query against this fact filters on month. Natural ingest order
-- is already roughly month-ordered because the source arrives as annual files,
-- so the expected gain from clustering on month alone is small — the honest
-- experiment is whether adding country_key to the key helps partner-level
-- queries enough to justify the reclustering credits.

alter table marts.fct_trade_transactions
    cluster by (month_start_date, country_key);

-- Baseline query, run before and after the above.
select
    country_key,
    sum(value_nzd) as value_nzd
from marts.fct_trade_transactions
where month_start_date between '2023-01-01' and '2023-12-01'
  and trade_direction = 'Export'
group by country_key
order by value_nzd desc
limit 20;

select
    system$clustering_information('marts.fct_trade_transactions',
                                 '(month_start_date, country_key)');

-- ---------------------------------------------------------------------------
-- 2. Warehouse sizing
-- ---------------------------------------------------------------------------
-- The question is not "is XL faster" — it is whether XL is faster by more than
-- the 8x credit multiplier, which for a 4.7M row fact it is very unlikely to
-- be. The expected result is that XSMALL is correct and that the larger sizes
-- buy nothing; that is a result worth measuring and recording rather than
-- assuming in either direction.

alter warehouse transforming_wh set warehouse_size = small;
-- ... rerun the baseline query ...
alter warehouse transforming_wh set warehouse_size = xsmall;

-- ---------------------------------------------------------------------------
-- 3. Aggregate versus fact
-- ---------------------------------------------------------------------------
-- Same comparison as the measured DuckDB experiment: the partner-ranking query
-- against the full fact, then against agg_trade_monthly_partner.

select
    country_name,
    sum(value_nzd) as value_nzd
from marts.agg_trade_monthly_partner
where month_start_date between '2023-01-01' and '2023-12-01'
  and trade_direction = 'Export'
group by country_name
order by value_nzd desc
limit 20;

-- ---------------------------------------------------------------------------
-- Measurement
-- ---------------------------------------------------------------------------
select
    query_id,
    left(query_text, 80)      as query_text,
    warehouse_size,
    total_elapsed_time / 1000 as elapsed_seconds,
    partitions_scanned,
    partitions_total,
    bytes_scanned
from snowflake.account_usage.query_history
where warehouse_name = 'TRANSFORMING_WH'
  and start_time > dateadd(hour, -2, current_timestamp())
order by start_time desc;
