/*
    Snowflake performance levers.

    The SQL form of the experiments in analysis/benchmark_snowflake.py, kept so
    the method is readable without running Python. The measured results are in
    docs/performance-snowflake.md and the root README.

    Prefer the Python harness for actual measurement: it alternates the two arms,
    discards a warm-up, takes medians, asserts both arms return the same rows,
    and — the part that is easy to forget here — disables the result cache.

    Partitions scanned matters more than wall clock on a shared trial account,
    because it is the number that does not move when someone else's workload
    does. Read it from GET_QUERY_OPERATOR_STATS, not ACCOUNT_USAGE.QUERY_HISTORY:
    the latter lags up to 45 minutes and will report the previous run.
*/

use role transformer;
use database nz_trade;
use warehouse transforming_wh;

-- Without this every repeat after the first is served from the result cache in
-- a few milliseconds, and the benchmark measures the cache.
alter session set use_cached_result = false;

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
-- Measured result: SMALL is 1.3x faster than XSMALL for 2x the credits, and
-- scans the identical 27 micro-partitions. Sublinear, so it is a straight loss;
-- a larger warehouse adds parallelism, not pruning, and this query is not
-- parallelism-bound. XSMALL stays.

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
-- Elapsed time, real-time (ACCOUNT_USAGE lags up to 45 minutes).
select query_id, left(query_text, 80) as query_text,
       total_elapsed_time / 1000 as elapsed_seconds, bytes_scanned
from table(information_schema.query_history_by_session(result_limit => 50))
order by start_time desc;

-- Micro-partition pruning for one query. Note the column is
-- OPERATOR_STATISTICS, and the counts hang off the TableScan operators.
select sum(operator_statistics:pruning:partitions_scanned::int) as partitions_scanned,
       sum(operator_statistics:pruning:partitions_total::int)   as partitions_total
from table(get_query_operator_stats('<query_id>'))
where operator_type = 'TableScan';
