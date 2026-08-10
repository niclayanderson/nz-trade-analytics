# Snowflake target

## Status: scripted, not yet executed

These scripts are written and reviewed but have **not been run against a live
account**, because no Snowflake trial is currently provisioned. Nothing in this
directory should be read as a record of something that ran.

What *is* verified is the thing the Snowflake work depends on: every dbt model
in `transform/` parses and resolves against the Snowflake adapter from the same
source, with no adapter-specific SQL outside `macros/parse_yyyymm.sql`. CI
proves the models build and pass their tests on DuckDB, and

```bash
dbt parse --target snowflake
```

proves the whole project resolves for the Snowflake adapter without a
connection. Note the limit of that claim: `dbt parse` validates the DAG, configs
and macro dispatch, but it does not render model SQL. `dbt compile` would, and
it requires a live connection — so until a trial exists, "the SQL is valid
Snowflake SQL" is a reasoned expectation, not a tested fact.

The measured performance results in the root README are DuckDB results and are
labelled as such. When a trial is provisioned, the Snowflake numbers go in a
separate table rather than being blended into those.

## Rebuilding a trial account

Run in order, as `ACCOUNTADMIN`, in a Snowflake worksheet or `snowsql`:

| Script | What it creates |
|---|---|
| `setup/01_account_objects.sql` | Warehouses, database, schemas |
| `setup/02_roles_and_grants.sql` | `loader` / `transformer` / `reporter` roles |
| `setup/03_raw_tables_and_stage.sql` | File format, stage, raw landing tables |
| `setup/04_load_raw.sql` | Manual `COPY INTO` per year, idempotent |

Then set up key-pair authentication — Snowflake is retiring single-factor
password sign-in for programmatic access, so a password is a credential with an
expiry date on it:

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out ~/.ssh/snowflake_key.p8
openssl rsa -in ~/.ssh/snowflake_key.p8 -pubout -out ~/.ssh/snowflake_key.pub
```

Register the public key (header and footer stripped, newlines removed) as
`ACCOUNTADMIN`:

```sql
alter user <user> set rsa_public_key='MIIBIjANBgkq...';
```

Export the connection settings, then load and build:

```bash
export SNOWFLAKE_ACCOUNT=<org>-<account>
export SNOWFLAKE_USER=<user>
export SNOWFLAKE_PRIVATE_KEY_PATH=~/.ssh/snowflake_key.p8

python ingestion/load_snowflake.py          # unpack, PUT, COPY INTO
cd transform && dbt build --target snowflake
```

Credentials come from the environment only. Nothing in this repository contains
one, and the private key never enters it.

### The ZIP trap

`COPY INTO` cannot read the downloaded `.zip` files. Snowflake's `COMPRESSION`
options are codecs — GZIP, BZ2, BROTLI, ZSTD, DEFLATE — and a ZIP is an archive
container, not a codec. The extracts must be unpacked before they reach the
stage. `PUT` then gzips on upload by default, so the CSV lands as `.csv.gz` and
`compression = auto` reads it back.

`ingestion/load_snowflake.py` handles this. It is the Snowflake counterpart of
`load_duckdb.py` and keeps the same per-year delete-then-insert contract, so a
revised year can be reloaded in isolation.

## Why the setup is scripted at all

A Snowflake trial expires after 30 days or $400 of credits, whichever comes
first. Treating the account as disposable and the scripts as the real artifact
is what stops expiry from being a setback: re-registering and re-running four
scripts is a fifteen-minute task, and the DuckDB target is unaffected either
way.
