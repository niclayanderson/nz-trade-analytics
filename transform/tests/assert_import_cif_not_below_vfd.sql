{{
    config(
        error_if = '>25',
        warn_if = '>0'
    )
}}

/*
    CIF should never be below VFD: both value the same goods, and CIF adds
    international freight and insurance on top.

    Published Stats NZ data contains a handful of rows that violate this: 7
    across 2015-2024, out of 6.7 million import lines. They are real published
    values, not an ingestion defect, so failing the build on them would make the
    pipeline red for a condition nobody in this project can fix.

    The threshold is the actual assertion: a handful of rows is a known quirk of
    the source, a hundred is a change in how the source is compiled or a bug in
    how it is loaded, and only the second should stop a merge. A plain
    `expression_is_true` cannot express that difference, which is why this is a
    singular test.

    The error threshold is 25, against an observed 7. It was 10 when only
    2020-2024 was loaded and 2 rows violated; extending to ten years moved the
    count to 7 and left almost no headroom, which would have turned a genuine
    signal into a tripwire that fires on the next year of data. The observed
    rate is roughly one row per million, so 25 is a few years of growth away
    while still being far below anything that would indicate a real change at
    the source.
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
