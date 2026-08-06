/*
    Type 2 integrity: a country's versions must tile its timeline exactly.

    Two failure modes, both fatal and both silent without this test:

      * Overlap — a fact row matches more than one version, so it is counted
        twice. This is the one that corrupts totals.
      * Gap — a fact row matches no version, so it is dropped by the inner join
        in fct_trade_transactions and the value disappears.

    Checked by walking each country's versions in date order and comparing every
    version's start against its predecessor's end. Contiguity means the next
    version starts exactly one day after the previous one ends; anything else is
    a gap or an overlap.
*/

with versions as (

    select
        country_name,
        valid_from,
        valid_to,
        lag(valid_to) over (
            partition by country_name
            order by valid_from
        ) as previous_valid_to
    from {{ ref('dim_country') }}

),

breaks as (

    select
        country_name,
        previous_valid_to,
        valid_from,
        case
            when valid_from <= previous_valid_to then 'overlap'
            else 'gap'
        end as defect
    from versions
    where previous_valid_to is not null
      and valid_from <> cast({{ dbt.dateadd('day', 1, 'previous_valid_to') }} as date)

)

select * from breaks
