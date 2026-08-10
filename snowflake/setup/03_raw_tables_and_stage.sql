/*
    Raw landing tables, file format and stage.

    The table definitions mirror ingestion/load_duckdb.py exactly, including the
    decision that matters most: `hs` and `month` are VARCHAR. HS10 codes carry
    significant leading zeros, and Snowflake's NUMBER inference destroys them
    just as silently as DuckDB's does.
*/

use role loader;
use database nz_trade;
use schema raw;
use warehouse loading_wh;

-- ---------------------------------------------------------------------------
-- File format
-- ---------------------------------------------------------------------------
create file format if not exists omt_csv
    type                         = csv
    field_delimiter              = ','
    skip_header                  = 1
    field_optionally_enclosed_by = '"'
    null_if                      = ('')
    empty_field_as_null          = true
    compression                  = auto
    comment                      = 'Stats NZ OMT extracts. Descriptions contain commas, so quoting is not optional.';

-- ---------------------------------------------------------------------------
-- Stage
-- ---------------------------------------------------------------------------
-- Internal stage for the local/CLI path. In Phase 3 Azure Data Factory writes
-- to blob storage instead and this becomes an external stage; the COPY INTO
-- statements below are unchanged either way.
--
-- Note what is staged: the *unpacked* CSV, not the downloaded .zip. Snowflake's
-- COMPRESSION options are codecs (GZIP, BZ2, BROTLI, ZSTD, DEFLATE) — a ZIP is
-- an archive container and COPY INTO will not open one. PUT gzips on upload by
-- default, so the CSV lands here as .csv.gz and `compression = auto` reads it.
create stage if not exists omt_stage
    file_format = omt_csv
    comment     = 'PUT target for unpacked Stats NZ CSVs. Not the .zip archives.';

-- ---------------------------------------------------------------------------
-- Raw tables
-- ---------------------------------------------------------------------------
create table if not exists omt_exports_hs10_by_country (
    month             varchar,
    hs                varchar,
    hs_desc           varchar,
    uom               varchar,
    country           varchar,
    export_fob        number(38, 0),
    export_qty        float,
    re_export_fob     number(38, 0),
    re_export_qty     float,
    total_export_fob  number(38, 0),
    total_export_qty  float,
    status            varchar,
    _source_year      number(4, 0)  not null,
    _source_file      varchar       not null,
    _loaded_at        timestamp_ntz not null
);

create table if not exists omt_imports_hs10_by_country (
    month             varchar,
    hs                varchar,
    hs_desc           varchar,
    uom               varchar,
    country           varchar,
    vfd               number(38, 0),
    cif               number(38, 0),
    qty               float,
    status            varchar,
    _source_year      number(4, 0)  not null,
    _source_file      varchar       not null,
    _loaded_at        timestamp_ntz not null
);
