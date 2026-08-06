{#
    Parse a 'YYYYMM' string into the first date of that month.

    Exists because DuckDB and Snowflake disagree on string-to-date parsing, and
    requirement R1 says the same models must build against both with nothing but
    a --target change. Dispatch keeps that difference in one place instead of
    letting it leak into every staging model.
#}

{% macro parse_yyyymm(column_name) %}
    {{ return(adapter.dispatch('parse_yyyymm', 'nz_trade')(column_name)) }}
{% endmacro %}


{% macro default__parse_yyyymm(column_name) %}
    cast({{ column_name }} || '01' as date)
{% endmacro %}


{% macro duckdb__parse_yyyymm(column_name) %}
    cast(strptime({{ column_name }} || '01', '%Y%m%d') as date)
{% endmacro %}


{% macro snowflake__parse_yyyymm(column_name) %}
    to_date({{ column_name }} || '01', 'YYYYMMDD')
{% endmacro %}
