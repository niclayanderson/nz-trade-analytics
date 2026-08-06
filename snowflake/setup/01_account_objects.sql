/*
    Snowflake account objects: warehouses, database, schemas.

    Run as ACCOUNTADMIN on a fresh trial account. Requirement R2 is that a trial
    can be rebuilt from nothing in under fifteen minutes, which is what makes
    trial expiry a scheduling annoyance rather than the loss of the environment.

    Run order: 01 -> 02 -> 03 -> 04.
*/

use role accountadmin;

-- ---------------------------------------------------------------------------
-- Warehouses
-- ---------------------------------------------------------------------------
-- Two warehouses, not one, because loading and transforming have different
-- shapes and sharing a warehouse makes it impossible to attribute cost or to
-- resize one workload without disturbing the other.

create warehouse if not exists loading_wh
    warehouse_size       = xsmall
    auto_suspend         = 60
    auto_resume          = true
    initially_suspended  = true
    comment              = 'Bulk COPY INTO from stage. IO bound, stays small.';

create warehouse if not exists transforming_wh
    warehouse_size       = xsmall
    auto_suspend         = 60
    auto_resume          = true
    initially_suspended  = true
    comment              = 'dbt runs. Resized during performance testing; see README.';

-- 60 seconds is the shortest auto-suspend Snowflake accepts and the right
-- default for intermittent work: an idle warehouse on a trial burns credits
-- that cannot be replaced.

-- ---------------------------------------------------------------------------
-- Database and schemas
-- ---------------------------------------------------------------------------

create database if not exists nz_trade
    comment = 'NZ overseas merchandise trade analytics.';

use database nz_trade;

create schema if not exists raw
    comment = 'Landing zone. Loaded by COPY INTO, never written by dbt.';

create schema if not exists staging
    comment = 'dbt staging models. Views.';

create schema if not exists marts
    comment = 'dbt marts. Star schema, tables.';

create schema if not exists reference
    comment = 'dbt seeds. Version-controlled reference data.';

-- dbt writes its own test-failure tables here when run with --store-failures.
create schema if not exists dbt_test__audit
    comment = 'Stored test failures.';
