{{
    config(
        error_if = '>10',
        warn_if = '>0'
    )
}}

/*
    CIF should never be below VFD: both value the same goods, and CIF adds
    international freight and insurance on top.

    Published Stats NZ data contains a handful of rows that violate this — two
    in the 2020-2024 range at the time of writing. They are real published
    values, not an ingestion defect, so failing the build on them would make the
    pipeline red for a condition nobody in this project can fix.

    The threshold is the actual assertion: a couple of rows is a known quirk of
    the source, a hundred is a change in how the source is compiled or a bug in
    how it is loaded, and only the second should stop a merge. A plain
    `expression_is_true` cannot express that difference, which is why this is a
    singular test.
*/

select
    month_key,
    hs_code,
    partner_country_name,
    import_value_vfd_nzd,
    import_value_cif_nzd,
    import_value_cif_nzd - import_value_vfd_nzd as shortfall_nzd

from {{ ref('stg_stats_nz__imports') }}

where import_value_cif_nzd < import_value_vfd_nzd
