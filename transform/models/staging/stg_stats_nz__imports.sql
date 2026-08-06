{{
    config(materialized='view')
}}

-- 1:1 with the source, as with exports. Note the import file carries two value
-- bases (VFD and CIF) where the export file carries one; reconciling them to a
-- single comparable measure is an intermediate-layer decision, not a staging one.

with source as (

    select * from {{ source('stats_nz', 'omt_imports_hs10_by_country') }}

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
        vfd                                         as import_value_vfd_nzd,
        cif                                         as import_value_cif_nzd,
        qty                                         as import_quantity,

        -- ingestion metadata
        _source_year                                as source_year,
        _source_file                                as source_file,
        _loaded_at                                  as loaded_at

    from source

)

select * from renamed
