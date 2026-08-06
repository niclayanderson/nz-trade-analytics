{{
    config(materialized='table')
}}

/*
    Monthly trade by partner country and HS section, both directions.

    An aggregate is only worth its maintenance cost if it collapses the fact by
    a large factor and answers a question people actually ask repeatedly. This
    one does both: it drops the HS10 leaf and the 10-digit national extension,
    which is where nearly all of the fact's cardinality lives, and it keeps
    exactly the grain that partner- and sector-level reporting works at.

    Measured effect on the standard partner-ranking query is recorded in the
    README performance section — this model is one of the three optimisations,
    not a speculative convenience.
*/

with fact as (

    select
        fct.month_start_date,
        fct.trade_direction,
        dim_country.country_key,
        dim_country.country_name,
        dim_country.region,
        dim_country.is_eu_member,
        dim_commodity.hs_section_code,
        dim_commodity.hs_section_description,
        fct.value_nzd,
        fct.trade_balance_nzd
    from {{ ref('fct_trade_transactions') }} as fct
    inner join {{ ref('dim_country') }} as dim_country
        on fct.country_key = dim_country.country_key
    inner join {{ ref('dim_commodity') }} as dim_commodity
        on fct.commodity_key = dim_commodity.commodity_key

),

aggregated as (

    select
        month_start_date,
        trade_direction,
        country_key,
        country_name,
        region,
        is_eu_member,
        hs_section_code,
        hs_section_description,

        sum(value_nzd)          as value_nzd,
        sum(trade_balance_nzd)  as trade_balance_nzd,
        count(*)                as source_line_count

    from fact
    group by
        month_start_date,
        trade_direction,
        country_key,
        country_name,
        region,
        is_eu_member,
        hs_section_code,
        hs_section_description

)

select * from aggregated
