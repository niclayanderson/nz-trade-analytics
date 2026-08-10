/*
    Roles and grants.

    Three functional roles rather than running everything as ACCOUNTADMIN. On a
    single-developer trial that separation buys nothing operationally — it is
    here because the alternative teaches the wrong habit, and because a reviewer
    reading this repository should see the shape a real deployment needs.

      loader       writes raw, reads nothing else
      transformer  reads raw, owns staging / marts / reference
      reporter     reads marts, and only marts
*/

use role accountadmin;
use database nz_trade;

create role if not exists loader;
create role if not exists transformer;
create role if not exists reporter;

-- ---------------------------------------------------------------------------
-- Warehouse access
-- ---------------------------------------------------------------------------
grant usage on warehouse loading_wh      to role loader;
grant usage on warehouse transforming_wh to role transformer;
grant usage on warehouse transforming_wh to role reporter;

-- ---------------------------------------------------------------------------
-- Database and schema access
-- ---------------------------------------------------------------------------
grant usage on database nz_trade to role loader;
grant usage on database nz_trade to role transformer;
grant usage on database nz_trade to role reporter;

-- loader: owns the landing zone only.
grant usage, create table, create stage, create file format on schema nz_trade.raw to role loader;

-- transformer: reads raw, owns everything dbt builds.
grant usage on schema nz_trade.raw to role transformer;
grant select on all tables in schema nz_trade.raw to role transformer;
grant select on future tables in schema nz_trade.raw to role transformer;

grant all on schema nz_trade.staging         to role transformer;
grant all on schema nz_trade.marts           to role transformer;
grant all on schema nz_trade.reference       to role transformer;
grant all on schema nz_trade.dbt_test__audit to role transformer;

-- Required even though every schema above already exists: dbt issues
-- `create schema if not exists` before building into one, and that statement
-- needs the privilege whether or not it ends up creating anything.
grant create schema on database nz_trade to role transformer;

-- reporter: marts only. Deliberately no access to raw or staging — a consumer
-- reading around the marts is how undocumented, untested logic gets rebuilt in
-- a BI tool.
grant usage on schema nz_trade.marts to role reporter;
grant select on all tables in schema nz_trade.marts    to role reporter;
grant select on future tables in schema nz_trade.marts to role reporter;
grant select on all views in schema nz_trade.marts     to role reporter;
grant select on future views in schema nz_trade.marts  to role reporter;

-- Future grants at the database level, so a schema added later does not
-- silently arrive without read access and get noticed only by a consumer.
grant usage on future schemas in database nz_trade  to role reporter;
grant select on future tables in database nz_trade  to role reporter;
grant select on future views in database nz_trade   to role reporter;

-- ---------------------------------------------------------------------------
-- Assign to the trial user
-- ---------------------------------------------------------------------------
-- Replace with the trial account's login name before running.
set trial_user = current_user();

grant role loader      to user identifier($trial_user);
grant role transformer to user identifier($trial_user);
grant role reporter    to user identifier($trial_user);
