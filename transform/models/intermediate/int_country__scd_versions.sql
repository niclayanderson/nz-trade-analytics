{{
    config(materialized='ephemeral')
}}

/*
    Build the versioned country reference used by dim_country.

    Stats NZ ships a partner-country *name* and nothing else — no ISO code, no
    grouping, and no history. Attributes and their effective dates therefore
    come from `seed_country_attributes`, which is version-controlled reference
    data: one row per country per period during which its attributes held.

    Two genuine changes fall inside the loaded date range, which is what makes
    the Type 2 treatment load-bearing rather than decorative:

      * United Kingdom leaves the EU. The transition period ended 2020-12-31, so
        UK trade in 2020 is EU trade and UK trade from 2021 is not. A Type 1
        dimension would retroactively rewrite 2020 and quietly change the answer
        to "how much did NZ trade with the EU in 2020".
      * Croatia adopts the euro on 2023-01-01 while remaining an EU member
        throughout — a change to one attribute and not the other, which is what
        distinguishes a real SCD from a relabelling.

    Countries appearing in trade data but absent from the seed get a single
    open-ended version with region 'Unclassified' rather than being dropped. A
    fact row is never lost to a reference gap; the gap is surfaced instead by
    tests/assert_country_reference_coverage.sql, which fails the build if
    unclassified partners exceed a share of total trade value.
*/

with observed_countries as (

    select distinct partner_country_name
    from {{ ref('int_trade__directions_unioned') }}

),

curated as (

    select
        country_name,
        nullif(iso_alpha3, '')  as iso_alpha3,
        region,
        sub_region,
        entity_type,
        is_eu_member,
        is_eurozone_member,
        valid_from,
        valid_to
    from {{ ref('seed_country_attributes') }}

),

versioned as (

    select
        observed_countries.partner_country_name     as country_name,
        curated.iso_alpha3,
        coalesce(curated.region, 'Unclassified')    as region,
        coalesce(curated.sub_region, 'Unclassified') as sub_region,
        coalesce(curated.entity_type, 'Unclassified') as entity_type,
        coalesce(curated.is_eu_member, false)       as is_eu_member,
        coalesce(curated.is_eurozone_member, false) as is_eurozone_member,
        coalesce(curated.valid_from, cast('1900-01-01' as date)) as valid_from,
        coalesce(curated.valid_to, cast('9999-12-31' as date))   as valid_to,
        curated.country_name is not null            as is_reference_matched
    from observed_countries
    left join curated
        on observed_countries.partner_country_name = curated.country_name

)

select * from versioned
