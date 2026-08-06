/*
    No trade value may be created or lost between staging and the fact table.

    fct_trade_transactions reaches its dimensions through inner joins. Inner
    joins are the right choice — they make a missing dimension row a loud
    failure rather than a null key — but they are also exactly how a star schema
    silently loses data when a dimension is incomplete or, worse, double-counts
    it when a Type 2 dimension has overlapping versions.

    Comparing row counts would not catch the second case cleanly, so this
    reconciles the money: total value per month per direction, from the staging
    models on one side and the fact on the other. Any discrepancy at all is a
    defect, so the tolerance is zero.

    Scoped to months present in the fact, so it holds under an incremental run
    that has not loaded the full history.
*/

with source_totals as (

    select
        month_start_date,
        'Export' as trade_direction,
        sum(total_export_value_fob_nzd) as value_nzd
    from {{ ref('stg_stats_nz__exports') }}
    group by month_start_date

    union all

    select
        month_start_date,
        'Import' as trade_direction,
        sum(import_value_vfd_nzd) as value_nzd
    from {{ ref('stg_stats_nz__imports') }}
    group by month_start_date

),

fact_totals as (

    select
        month_start_date,
        trade_direction,
        sum(value_nzd) as value_nzd
    from {{ ref('fct_trade_transactions') }}
    group by month_start_date, trade_direction

),

compared as (

    select
        fact_totals.month_start_date,
        fact_totals.trade_direction,
        source_totals.value_nzd as source_value_nzd,
        fact_totals.value_nzd   as fact_value_nzd,
        fact_totals.value_nzd - source_totals.value_nzd as difference_nzd
    from fact_totals
    left join source_totals
        on fact_totals.month_start_date = source_totals.month_start_date
        and fact_totals.trade_direction = source_totals.trade_direction

)

select * from compared
where difference_nzd is null
   or difference_nzd <> 0
