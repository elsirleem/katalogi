{# The date the build is "as of": var run_date, or today (UTC). #}
{% macro run_date() -%}
    {%- set value = var('run_date', none) -%}
    {%- if value -%}
        {%- if not modules.re.match('^\d{4}-\d{2}-\d{2}$', value | string) -%}
            {{ exceptions.raise_compiler_error("run_date must be YYYY-MM-DD, got " ~ value) }}
        {%- endif -%}
        date '{{ value }}'
    {%- else -%}
        current_date()
    {%- endif -%}
{%- endmacro %}

{#
  Rows from a raw table's latest partition on or before the run date. The first condition
  is a constant, so it satisfies require_partition_filter; the second picks the one day.
#}
{% macro latest_partition(relation, alias=none) -%}
    {%- set col = (alias ~ '.' if alias else '') ~ 'ingest_date' -%}
    {{ col }} <= {{ run_date() }}
    and {{ col }} = (
        select max(ingest_date) from {{ relation }} where ingest_date <= {{ run_date() }}
    )
{%- endmacro %}
