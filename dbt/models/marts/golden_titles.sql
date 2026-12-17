{{ config(cluster_by=['katalogi_id']) }}

-- One golden record per matched title, shaped exactly like katalogi.models.GoldenTitle
-- (the publish job validates each row into it). Field precedence follows the brief
-- (CLAUDE.md section 6), as in katalogi.matching.golden.build_golden.

with

imdb as (select * from {{ ref('stg_imdb__titles') }}),
tmdb as (select * from {{ ref('stg_tmdb__titles') }}),

-- Lowest QID wins when Wikidata has two items for one IMDb id.
wikidata as (
    select * from {{ ref('stg_wikidata__ids') }}
    qualify row_number() over (partition by imdb_id order by qid) = 1
),

-- Machine-translated Finnish overviews (ai-overviews job, ADR-0010): the newest one per
-- title and English text. Used only where TMDB has no Finnish overview of its own.
translations as (
    select katalogi_id, source_sha256, overview_fi, concat(method, '@', method_version) as generator
    from {{ source('ai', 'fi_overviews') }}
    qualify row_number() over (
        partition by katalogi_id, source_sha256 order by created_at desc
    ) = 1
)

select
    {{ katalogi_id('i.imdb_id') }} as katalogi_id,
    i.type,
    struct(i.imdb_id as imdb, t.tmdb_id as tmdb, w.qid as wikidata) as ids,
    struct(
        coalesce(nullif(i.original_title, ''), t.original_title, i.primary_title) as original,
        coalesce(t.title_en, i.primary_title) as en,
        coalesce(t.title_fi, i.title_fi) as fi  -- TMDB fi-FI, then IMDb's Finnish aka
    ) as title,
    coalesce(i.year, t.year) as year,
    coalesce(i.runtime_min, t.runtime_min) as runtime_min,
    if(array_length(i.genres) > 0, i.genres, t.genres) as genres,
    if(array_length(w.countries) > 0, w.countries, t.origin_countries) as countries,
    struct(
        t.overview_en as en,
        coalesce(t.overview_fi, tr.overview_fi) as fi,  -- TMDB fi-FI, then a machine translation
        t.overview_fi is null and tr.overview_fi is not null as fi_ai_generated
    ) as overview,
    struct(t.directors as directors, t.top_cast as top_cast) as people,
    -- Kept per source, never merged: the scales and audiences differ.
    struct(
        if(
            i.rating is not null and coalesce(i.votes, 0) > 0,
            struct(cast(i.rating as float64) as score, i.votes as votes),
            null
        ) as imdb,
        if(
            t.rating is not null and coalesce(t.votes, 0) > 0,
            struct(t.rating as score, t.votes as votes),
            null
        ) as tmdb
    ) as ratings,
    t.availability_fi,
    struct(m.method as method, m.confidence as confidence) as match,
    struct(
        array_concat(['imdb', 'tmdb'], if(w.qid is not null, ['wikidata'], [])) as sources,
        current_timestamp() as updated_at,
        if(t.overview_fi is null, tr.generator, null) as ai_generator
    ) as lineage
from {{ ref('int_matches') }} as m
inner join imdb as i on i.imdb_id = m.imdb_id
inner join tmdb as t on t.media_type = m.media_type and t.tmdb_id = m.tmdb_id
left join wikidata as w on w.imdb_id = i.imdb_id
left join translations as tr
    on tr.katalogi_id = {{ katalogi_id('i.imdb_id') }}
    and tr.source_sha256 = to_hex(sha256(t.overview_en))
