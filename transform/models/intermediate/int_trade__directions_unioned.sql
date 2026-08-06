{{
    config(materialized='ephemeral')
}}

/*
    Union exports and imports onto one grain and one measure set.

    This is the single most consequential modelling decision in the project, so
    the reasoning is recorded here as well as in the README:

    * The two source files share an identical grain (month x HS10 x partner
      country) and an identical measure vocabulary (a value in NZD and a
      quantity in the commodity's own unit). Nothing about them wants to be two
      fact tables.
    * Keeping them separate would force a full outer join on four columns for
      the single most common question asked of trade data — the balance of
      trade. Unioning turns that into a sum.
    * The cost is two nullable measures: re-export value applies only to
      exports, CIF value only to imports. Two nullable columns is a far smaller
      price than a four-column full outer join in every downstream query.

    Value comparability: export FOB and import VFD are used as the shared
    `value_nzd`. Both are goods-only valuations that exclude international
    freight and insurance, which is what makes adding and differencing them
    legitimate. Import CIF is carried separately and never mixed into the
    comparable measure.
*/

with exports as (

    select
        month_key,
        month_start_date,
        hs_code,
        hs_description,
        partner_country_name,
        unit_of_measure,
        revision_status,

        'Export'                                        as trade_direction,
        total_export_value_fob_nzd                      as value_nzd,
        total_export_quantity                           as quantity,
        re_export_value_fob_nzd                         as re_export_value_nzd,
        cast(null as {{ dbt.type_bigint() }})           as import_value_cif_nzd

    from {{ ref('stg_stats_nz__exports') }}

),

imports as (

    select
        month_key,
        month_start_date,
        hs_code,
        hs_description,
        partner_country_name,
        unit_of_measure,
        revision_status,

        'Import'                                        as trade_direction,
        import_value_vfd_nzd                            as value_nzd,
        import_quantity                                 as quantity,
        cast(null as {{ dbt.type_bigint() }})           as re_export_value_nzd,
        import_value_cif_nzd                            as import_value_cif_nzd

    from {{ ref('stg_stats_nz__imports') }}

),

unioned as (

    select * from exports
    union all
    select * from imports

)

select * from unioned
