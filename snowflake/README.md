# Snowflake target

## Status: executed

These scripts have been run against a live Snowflake trial. The account was
built from them, 9,372,181 raw rows were loaded, and `dbt build --target
snowflake` returned `PASS=93 WARN=1 ERROR=0` — the same result as DuckDB, with
the six headline aggregates verified identical to the dollar (see the root
README).

### What running it actually caught

Three defects that no amount of offline checking had found. Worth recording,
because they are the argument for executing rather than asserting:

1. **`COPY INTO` cannot read a ZIP.** `COMPRESSION` accepts codecs — GZIP, BZ2,
   BROTLI, ZSTD, DEFLATE — and a ZIP is an archive container. The original
   scripts staged the downloaded `.zip` and would have failed on the first run.
2. **A quoted identifier broke the dual-target claim.** Staging referenced
   `"Export_FOB"`. DuckDB keeps the mixed case; Snowflake folds unquoted DDL
   names to `EXPORT_FOB`, so the quoted reference resolved on one and failed on
   the other.
3. **`TRANSFORMER` lacked `CREATE SCHEMA`.** dbt issues `create schema if not
   exists` before building even when the schema is already there, and that needs
   the privilege regardless of whether it creates anything.

`dbt parse --target snowflake` passed throughout all three. Parsing validates
the DAG, configs and macro dispatch — it does not render model SQL and it does
not connect. "It parses for both adapters" was never the same claim as "it runs
on both", and the gap between those two was exactly three bugs wide.

### Not used: dbt Projects on Snowflake

Evaluated and ruled out. It would have been the more current approach — Snowflake
hosting the dbt project directly from the Git repo, with scheduling included —
and the project is compatible: Snowflake's runtime tops out at dbt Core 1.11.11,
and this project builds green on 1.11.11 as well as 1.12.

The blocker is that the trial cannot create the API integration that a Git
repository object requires. Local `dbt build --target snowflake` reaches the same
warehouse and is what the numbers come from.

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
