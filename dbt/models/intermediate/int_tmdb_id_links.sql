-- Entity resolution step 1 (ADR-0002): link each TMDB title to an IMDb title by shared ids.
-- TMDB's own IMDb cross-reference wins; Wikidata's mapping is the fallback. Same rules as
-- katalogi.matching.resolve:
--   no_id_link     neither id leads to an in-scope IMDb title (goes on to fuzzy matching)
--   type_mismatch  the linked IMDb title is a movie and the TMDB one a series, or vice versa
--   duplicate_link another TMDB title (earlier by media type, then id) already claimed it
--   linked         a match, with confidence 1.0

with

imdb as (
    select imdb_id, type from {{ ref('stg_imdb__titles') }}
),

-- Lowest QID wins when Wikidata maps one TMDB id to several IMDb ids.
wikidata_by_tmdb as (
    select media_type, tmdb_id, imdb_id
    from (
        select 'movie' as media_type, tmdb_movie_id as tmdb_id, imdb_id, qid
        from {{ ref('stg_wikidata__ids') }}
        where tmdb_movie_id is not null
        union all
        select 'tv', tmdb_tv_id, imdb_id, qid
        from {{ ref('stg_wikidata__ids') }}
        where tmdb_tv_id is not null
    )
    qualify row_number() over (partition by media_type, tmdb_id order by qid) = 1
),

links as (
    select
        t.media_type,
        t.tmdb_id,
        t.type as tmdb_type,
        coalesce(via_tmdb.imdb_id, via_wikidata.imdb_id) as imdb_id,
        case
            when via_tmdb.imdb_id is not null then 'tmdb_external_id'
            when via_wikidata.imdb_id is not null then 'wikidata_id'
        end as method
    from {{ ref('stg_tmdb__titles') }} as t
    left join imdb as via_tmdb on via_tmdb.imdb_id = t.imdb_id
    left join wikidata_by_tmdb as w on w.media_type = t.media_type and w.tmdb_id = t.tmdb_id
    left join imdb as via_wikidata on via_wikidata.imdb_id = w.imdb_id
)

select
    l.media_type,
    l.tmdb_id,
    l.imdb_id,
    l.method,
    case
        when l.imdb_id is null then 'no_id_link'
        when i.type != l.tmdb_type then 'type_mismatch'
        when row_number() over (
            partition by l.imdb_id, i.type = l.tmdb_type order by l.media_type, l.tmdb_id
        ) > 1 then 'duplicate_link'
        else 'linked'
    end as outcome
from links as l
left join imdb as i on i.imdb_id = l.imdb_id
