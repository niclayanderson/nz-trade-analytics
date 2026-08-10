{#
    Use the custom schema name verbatim instead of prefixing it with the
    target schema.

    dbt's built-in behaviour concatenates the two, so a model configured with
    `+schema: staging` against a target schema of `marts` lands in
    `MARTS_STAGING`. That default exists to keep developers from colliding in a
    shared warehouse, which is a real problem — but it is not this project's
    problem, and it has a concrete cost here: `snowflake/setup/` creates RAW,
    STAGING, MARTS and REFERENCE by name, and the default naming would leave
    those four schemas empty while dbt built into four differently-named ones
    beside them.

    Overriding it means the schemas dbt writes to are exactly the schemas the
    setup scripts create and grant on, and the same layer names appear on both
    DuckDB and Snowflake.

    The trade-off accepted: two developers building simultaneously against the
    same warehouse would overwrite each other. Reinstating dbt's default for
    non-production targets is the usual answer if this ever stops being a
    single-developer project.
#}

{% macro generate_schema_name(custom_schema_name, node) -%}

    {%- set default_schema = target.schema -%}

    {%- if custom_schema_name is none -%}
        {{ default_schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}

{%- endmacro %}
