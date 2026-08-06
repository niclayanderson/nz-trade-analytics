{{
    config(materialized='table')
}}

/*
    Conformed date dimension, daily grain.

    The fact is monthly, so a month-grain dimension would be sufficient today.
    Daily is used anyway because a date dimension is the one table most likely
    to be reused by a second fact at a finer grain, and rebuilding it later
    would break every key already issued. 5,800 rows is not a cost worth
    optimising against that risk.

    Fact rows join on the first day of their reference month.
*/

with spine as (

    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('" ~ var('date_spine_start') ~ "' as date)",
        end_date="cast('" ~ var('date_spine_end') ~ "' as date)"
    ) }}

),

calendar as (

    select
        cast(date_day as date) as date_day
    from spine

),

final as (

    select
        -- Integer YYYYMMDD key: readable in a query result without a join,
        -- which a hashed key is not, and stable across rebuilds. `extract` is
        -- ANSI and behaves identically on DuckDB and Snowflake, so it needs no
        -- dispatch macro of its own.
        cast(
            extract(year from date_day) * 10000
            + extract(month from date_day) * 100
            + extract(day from date_day)
            as {{ dbt.type_int() }}
        )                                                       as date_key,

        date_day,

        cast(extract(year from date_day) as {{ dbt.type_int() }})    as calendar_year,
        cast(extract(quarter from date_day) as {{ dbt.type_int() }}) as calendar_quarter,
        cast(extract(month from date_day) as {{ dbt.type_int() }})   as calendar_month,
        cast(extract(day from date_day) as {{ dbt.type_int() }})     as day_of_month,

        cast({{ dbt.date_trunc('month', 'date_day') }} as date) as month_start_date,
        cast(
            {{ dbt.dateadd('day', -1, dbt.dateadd('month', 1, dbt.date_trunc('month', 'date_day'))) }}
            as date
        )                                                       as month_end_date,

        -- New Zealand's public-sector financial year runs 1 April to 31 March
        -- and is labelled by the year in which it ends.
        cast(
            case
                when extract(month from date_day) >= 4
                    then extract(year from date_day) + 1
                else extract(year from date_day)
            end as {{ dbt.type_int() }}
        )                                                       as nz_financial_year,

        date_day = cast({{ dbt.date_trunc('month', 'date_day') }} as date)
                                                                as is_month_start

    from calendar

)

select * from final
