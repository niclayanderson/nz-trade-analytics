/*
    Curated country reference data must cover the trade that matters.

    dim_country deliberately does not drop partners it has no reference row for
    — it gives them an 'Unclassified' region so no fact row is lost. That is the
    right failure mode, but it is a silent one: a new partner name would simply
    appear as Unclassified and every regional total would quietly go wrong.

    This test makes the gap loud, and measures it by *value* rather than by row
    count. Row count would let a rounding-error partner fail the build while a
    misspelling of "China, People's Republic of" — one row per month, a fifth of
    all NZ trade — passed it. The threshold lives in dbt_project.yml so it can
    be tightened without editing SQL.
*/

with fact as (

    select
        dim_country.is_reference_matched,
        fct.value_nzd
    from {{ ref('fct_trade_transactions') }} as fct
    inner join {{ ref('dim_country') }} as dim_country
        on fct.country_key = dim_country.country_key

),

coverage as (

    select
        sum(case when not is_reference_matched then value_nzd else 0 end) as unmapped_value_nzd,
        sum(value_nzd)                                                    as total_value_nzd
    from fact

)

select
    unmapped_value_nzd,
    total_value_nzd,
    unmapped_value_nzd / nullif(total_value_nzd, 0) as unmapped_value_share,
    {{ var('max_unmapped_country_value_share') }}   as threshold

from coverage

where unmapped_value_nzd / nullif(total_value_nzd, 0)
      > {{ var('max_unmapped_country_value_share') }}
