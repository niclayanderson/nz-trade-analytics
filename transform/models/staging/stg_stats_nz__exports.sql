{{
    config(materialized='view')
}}

-- Staging is deliberately 1:1 with the source: rename, cast, trim. No joins, no
-- aggregation, no direction unioning. Anything that needs a decision lives in
-- the intermediate layer, which keeps this model a place to look up "what did
-- Stats NZ actually send us".

with source as (

    select * from {{ source('stats_nz', 'omt_exports_hs10_by_country') }}

),

renamed as (

    select
        -- keys
        month                                       as month_key,
        {{ parse_yyyymm('month') }}                 as month_start_date,
        trim(hs)                                    as hs_code,
        trim(country)                               as partner_country_name,

        -- descriptors
        trim(hs_desc)                               as hs_description,
        nullif(trim(uom), '')                       as unit_of_measure,
        trim(status)                                as revision_status,

        -- measures, NZD
        "Export_FOB"                                as export_value_fob_nzd,
        "Re_export_FOB"                             as re_export_value_fob_nzd,
        "total_export_FOB"                          as total_export_value_fob_nzd,
        "Export_Qty"                                as export_quantity,
        "Re_export_Qty"                             as re_export_quantity,
        "total_export_qty"                          as total_export_quantity,

        -- ingestion metadata
        _source_year                                as source_year,
        _source_file                                as source_file,
        _loaded_at                                  as loaded_at

    from source

)

select * from renamed
