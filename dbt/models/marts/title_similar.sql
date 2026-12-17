{{ config(cluster_by=['katalogi_id']) }}

-- Each title's nearest neighbours by embedding (cosine similarity, 1 is identical),
-- computed nightly with VECTOR_SEARCH so GET /titles/{id}/similar is a plain lookup in
-- MongoDB (ADR-0010). Brute force over every title: an index only pays off far beyond our
-- few thousand.

select
    query.katalogi_id,
    array_agg(
        struct(base.katalogi_id as katalogi_id, round(1 - distance, 4) as score)
        order by distance, base.katalogi_id
        limit {{ var('similar_titles') }}
    ) as similar
from vector_search(
    table {{ ref('title_embeddings') }}, 'embedding',
    table {{ ref('title_embeddings') }}, 'embedding',
    top_k => {{ var('similar_titles') + 1 }},
    distance_type => 'COSINE'
)
where base.katalogi_id != query.katalogi_id
group by query.katalogi_id
