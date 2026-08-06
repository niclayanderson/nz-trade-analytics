{{
    config(materialized='table')
}}

/*
    Partner country dimension, Type 2.

    One row per country per period during which its attributes held. Facts
    resolve to a version by the reference month falling between valid_from and
    valid_to, so a 2020 UK trade row joins the EU-member version and a 2021 row
    joins the non-EU version, and the answer to "NZ-EU trade in 2020" stays what
    it was in 2020.

    Every partner in the trade data gets at least one version, including the
    non-country reporting entities Stats NZ mixes into the same field — ships'
    stores, passengers' effects, unallocated EU destinations. Those are tagged
    via entity_type rather than filtered out, because dropping them from the
    dimension would silently drop trade value from the fact.
*/

with versions as (

    select * from {{ ref('int_country__scd_versions') }}

),

final as (

    select
        -- The version, not the country, is the grain, so the natural key must
        -- include valid_from. Hashing country_name alone would collapse the two
        -- UK versions into one key and undo the Type 2 entirely.
        {{ dbt_utils.generate_surrogate_key(['country_name', 'valid_from']) }}
                                                                as country_key,

        country_name,
        iso_alpha3,
        region,
        sub_region,
        entity_type,
        is_eu_member,
        is_eurozone_member,

        valid_from,
        valid_to,
        cast('9999-12-31' as date) = valid_to                   as is_current_version,

        -- False where the partner has no curated reference row. Kept as a
        -- column so a reviewer can see the coverage gap instead of inferring it
        -- from a 'Unclassified' region.
        is_reference_matched

    from versions

)

select * from final
