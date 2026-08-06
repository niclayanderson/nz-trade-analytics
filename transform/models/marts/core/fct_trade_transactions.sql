{{
    config(
        materialized='incremental',
        unique_key='month_start_date',
        incremental_strategy='delete+insert',
        on_schema_change='fail'
    )
}}

/*
    Merchandise trade fact.

    Grain: one row per reference month x HS10 commodity x partner country x
    trade direction. Asserted, not assumed — the two staging models each carry a
    uniqueness test on their source grain, and this model carries one on the
    combined grain including direction.

    Materialisation. Incremental, with month_start_date as the unique key and a
    delete+insert strategy. The choice is driven by how this source actually
    changes: Stats NZ republishes whole months, promoting them from Provisional
    to Final and revising values in place. Rows are never keyed individually
    upstream, so a row-level merge would have nothing better to match on, while
    an append-only strategy would double-count every revised month. Deleting and
    reloading a month is exactly the unit of change the publisher works in.

    The lookback window re-processes the trailing `incremental_lookback_months`
    months on every run rather than only the newest, because a revision can
    land against a month that is no longer the maximum.
*/

with trade as (

    select * from {{ ref('int_trade__directions_unioned') }}

),

{% if is_incremental() %}

watermark as (

    select
        coalesce(
            {{ dbt.dateadd('month', -var('incremental_lookback_months'), 'max(month_start_date)') }},
            cast('1900-01-01' as date)
        ) as reload_from
    from {{ this }}

),

filtered as (

    select trade.*
    from trade
    cross join watermark
    where trade.month_start_date >= watermark.reload_from

),

{% else %}

filtered as (

    select * from trade

),

{% endif %}

final as (

    select
        -- degenerate grain, hashed
        {{ dbt_utils.generate_surrogate_key([
            'filtered.month_key',
            'filtered.hs_code',
            'filtered.partner_country_name',
            'filtered.trade_direction'
        ]) }}                                                   as trade_transaction_key,

        -- foreign keys
        cast(
            extract(year from filtered.month_start_date) * 10000
            + extract(month from filtered.month_start_date) * 100
            + 1
            as {{ dbt.type_int() }}
        )                                                       as date_key,
        dim_commodity.commodity_key,
        dim_country.country_key,

        -- degenerate dimensions
        filtered.trade_direction,
        filtered.revision_status,
        filtered.unit_of_measure,

        -- kept alongside the keys: every query of trade data filters or groups
        -- by month, and forcing a dim_date join for that is friction with no
        -- integrity benefit.
        filtered.month_start_date,

        -- measures, NZD
        filtered.value_nzd,
        filtered.re_export_value_nzd,
        filtered.import_value_cif_nzd,

        -- Signed value: exports positive, imports negative, so the balance of
        -- trade at any grain is a plain sum. This is the payoff of unioning the
        -- two directions into one fact.
        case
            when filtered.trade_direction = 'Export' then filtered.value_nzd
            else -filtered.value_nzd
        end                                                     as trade_balance_nzd,

        -- Quantity is null wherever the commodity has no unit of measure. It is
        -- left null rather than zeroed: a zero would be summed.
        filtered.quantity

    from filtered
    inner join {{ ref('dim_commodity') }} as dim_commodity
        on filtered.hs_code = dim_commodity.hs_code
    inner join {{ ref('dim_country') }} as dim_country
        on filtered.partner_country_name = dim_country.country_name
        and filtered.month_start_date between dim_country.valid_from and dim_country.valid_to

)

select * from final
