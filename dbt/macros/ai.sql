{# The remote model behind the embeddings: Vertex AI through the vertex-ai connection
   (terraform/envs/dev/ai.tf). The same model embeds titles here and search queries in the
   API (katalogi.api.search), so their vectors can be compared. #}
{% macro embedding_model() -%}
    `{{ target.project }}.ai.embedding_model`
{%- endmacro %}

{# Terraform creates the model (terraform/envs/dev/ai.tf). Switching models is deliberate:
   a different model makes vectors that can't be compared with the stored ones. As someone
   with admin rights on the connection:
     dbt run-operation replace_embedding_model --vars '{embedding_endpoint: <model>}'
     dbt build --full-refresh --select title_embeddings+ #}
{% macro create_embedding_model(replace=false) -%}
    create {{ 'or replace model' if replace else 'model if not exists' }} {{ embedding_model() }}
    remote with connection `{{ target.project }}.{{ target.location }}.vertex-ai`
    options (endpoint = '{{ var("embedding_endpoint") }}')
{%- endmacro %}

{% macro replace_embedding_model() %}
    {% do run_query(create_embedding_model(replace=true)) %}
    {{ log("ai.embedding_model now uses " ~ var("embedding_endpoint"), info=true) }}
{% endmacro %}

{# What a title's embedding is made of: its names, type and year, genres and overview. #}
{% macro embedding_text() -%}
    concat(
        title.original,
        if(title.en is not null and title.en != title.original, concat(' (', title.en, ')'), ''),
        if(
            title.fi is not null and title.fi not in (title.original, coalesce(title.en, '')),
            concat(' (', title.fi, ')'),
            ''
        ),
        '. ', if(type = 'series', 'Series', 'Movie'),
        if(year is not null, concat(', ', cast(year as string)), ''),
        '. ', array_to_string(genres, ', '),
        '. ', coalesce(overview.en, overview.fi, '')
    )
{%- endmacro %}

{# After every run (on-run-end): log what this run sent to Vertex AI and what it cost, as
   one line the cloud logs can be searched for ("ai_cost"). The brief asks for the AI cost
   of every run. #}
{% macro log_ai_costs(results) %}
    {% if execute %}
        {% for result in results if result.node.name == 'title_embeddings' and result.status == 'success' %}
            {% set usage %}
                select count(*), coalesce(sum(tokens), 0)
                from {{ result.node.relation_name }}
                where embedded_at >= timestamp('{{ run_started_at }}')
            {% endset %}
            {% set row = run_query(usage).rows[0] %}
            {% set usd = row[1] * var('embedding_usd_per_million_tokens') / 1000000 %}
            {{ log('ai_cost step=embeddings model=' ~ var('embedding_endpoint') ~ ' titles=' ~ row[0]
                   ~ ' tokens=' ~ row[1] ~ ' usd=' ~ (usd | round(6)), info=true) }}
        {% endfor %}
    {% endif %}
{% endmacro %}
