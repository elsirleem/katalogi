{{
    config(
        materialized='incremental',
        unique_key='katalogi_id',
        incremental_strategy='merge',
        cluster_by=['katalogi_id'],
        post_hook="delete from {{ this }} where katalogi_id not in (select katalogi_id from {{ ref('golden_titles') }})",
    )
}}

-- One embedding per golden title (ADR-0010): its names, genres and overview, embedded by
-- Vertex AI through the remote model (macros/ai.sql). Incremental: only titles whose text
-- changed since the last build are sent, at most embedding_max_per_run; a title whose call
-- failed is left out and tried again on the next run. Titles no longer in golden_titles are
-- deleted after each run.

with documents as (
    select katalogi_id, {{ embedding_text() }} as content
    from {{ ref('golden_titles') }}
),

changed as (
    select d.katalogi_id, d.content, to_hex(sha256(d.content)) as content_sha256
    from documents as d
    {% if is_incremental() %}
    left join {{ this }} as e using (katalogi_id)
    where e.content_sha256 is null or e.content_sha256 != to_hex(sha256(d.content))
    {% endif %}
    order by d.katalogi_id
    limit {{ var('embedding_max_per_run') }}
)

select
    katalogi_id,
    content_sha256,
    ml_generate_embedding_result as embedding,
    cast(json_value(ml_generate_embedding_statistics, '$.token_count') as int64) as tokens,
    current_timestamp() as embedded_at
from ml.generate_embedding(
    model {{ embedding_model() }},
    (select * from changed),
    struct(
        {{ var('embedding_dimensions') }} as output_dimensionality,
        'RETRIEVAL_DOCUMENT' as task_type
    )
)
where ml_generate_embedding_status = ''
