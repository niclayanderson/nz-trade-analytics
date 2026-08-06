/*
    Load the landing tables from stage.

    Idempotent by year in the same way ingestion/load_duckdb.py is: delete the
    year, then copy it. Snowflake's own load-history deduplication is not relied
    on, because it expires after 64 days and would silently stop protecting a
    reload after that.

    Before running, upload the extracts produced by
    ingestion/extract_stats_nz.py:

        snowsql -q "PUT file://data/raw/*.zip @nz_trade.raw.omt_stage AUTO_COMPRESS=FALSE"

    Set the year being loaded, then run the two COPY blocks.
*/

use role loader;
use database nz_trade;
use schema raw;
use warehouse loading_wh;

set load_year = '2024';

-- ---------------------------------------------------------------------------
-- Exports
-- ---------------------------------------------------------------------------
delete from omt_exports_hs10_by_country
where _source_year = to_number($load_year);

copy into omt_exports_hs10_by_country (
    month, hs, hs_desc, uom, country,
    export_fob, export_qty, re_export_fob, re_export_qty,
    total_export_fob, total_export_qty, status,
    _source_year, _source_file, _loaded_at
)
from (
    select
        $1, $2, $3, $4, $5,
        $6, $7, $8, $9,
        $10, $11, $12,
        to_number($load_year),
        metadata$filename,
        current_timestamp()
    from @omt_stage
)
pattern = '.*' || $load_year || '_Exports_HS10_by_Country[.]zip'
file_format = (format_name = omt_csv)
on_error = abort_statement;

-- on_error = abort_statement, not skip_file: a malformed row here is a schema
-- change at the source, and loading the other 99% of the file while quietly
-- dropping it would produce numbers that look fine and are wrong.

-- ---------------------------------------------------------------------------
-- Imports
-- ---------------------------------------------------------------------------
delete from omt_imports_hs10_by_country
where _source_year = to_number($load_year);

copy into omt_imports_hs10_by_country (
    month, hs, hs_desc, uom, country,
    vfd, cif, qty, status,
    _source_year, _source_file, _loaded_at
)
from (
    select
        $1, $2, $3, $4, $5,
        $6, $7, $8, $9,
        to_number($load_year),
        metadata$filename,
        current_timestamp()
    from @omt_stage
)
pattern = '.*' || $load_year || '_Imports_HS10_by_Country[.]zip'
file_format = (format_name = omt_csv)
on_error = abort_statement;

-- ---------------------------------------------------------------------------
-- Verify
-- ---------------------------------------------------------------------------
select 'exports' as source_table, _source_year, count(*) as rows_loaded
from omt_exports_hs10_by_country group by all
union all
select 'imports', _source_year, count(*)
from omt_imports_hs10_by_country group by all
order by source_table, _source_year;
