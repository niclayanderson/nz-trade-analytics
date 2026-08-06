{{
    config(materialized='table')
}}

/*
    Commodity dimension, Type 1.

    Type 1 is the correct choice here and the reasoning is the mirror image of
    dim_country's. An HS code's description is a *label* for a fixed
    classification, not an attribute of a changing entity: when Stats NZ revises
    the wording of "Horses; live, other than pure-bred breeding animals", the
    goods it covers do not change, so no historical fact should keep the old
    wording. When the goods covered *do* change, the World Customs Organization
    issues a new code instead of redefining the old one — the classification
    versions itself, so the dimension does not have to.

    Grain: one row per HS10 code observed in the trade data.
*/

with hierarchy as (

    select * from {{ ref('int_commodity__hs_hierarchy') }}

),

final as (

    select
        {{ dbt_utils.generate_surrogate_key(['hs_code']) }}     as commodity_key,

        hs_code,
        hs_description                                          as commodity_description,

        hs_chapter_code,
        hs_chapter_description,
        hs_heading_code,
        hs_heading_description,
        hs_subheading_code,

        hs_section_code,
        hs_section_description,

        -- True where the heading label was agreed by every leaf beneath it; see
        -- int_commodity__hs_hierarchy for why the alternative is a fabrication.
        hs_heading_description is not null                      as has_derived_heading_label

    from hierarchy

)

select * from final
