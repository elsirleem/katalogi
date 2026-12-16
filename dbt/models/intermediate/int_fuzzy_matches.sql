-- Entity resolution step 2 (ADR-0002): fuzzy fallback for TMDB titles with no id link,
-- against IMDb titles no id link claimed. Scoring: the fuzzy_best_candidates macro.
--   no_candidate   nothing passes the hard constraints
--   low_confidence the best score is below match_min_confidence
--   duplicate_link an earlier TMDB title's best match is the same IMDb title
--   matched        a match, with the score as confidence

with

claimed as (
    select imdb_id from {{ ref('int_tmdb_id_links') }} where outcome = 'linked'
),

imdb as (
    select
        imdb_id,
        type,
        year,
        runtime_min,
        {{ normalize_title('primary_title') }} as name_1,
        {{ normalize_title('original_title') }} as name_2
    from {{ ref('stg_imdb__titles') }}
    where year is not null
        and imdb_id not in (select imdb_id from claimed)
),

tmdb as (
    select
        t.media_type,
        t.tmdb_id,
        t.type,
        t.year,
        t.runtime_min,
        {{ normalize_title('t.title_en') }} as name_1,
        {{ normalize_title('t.original_title') }} as name_2
    from {{ ref('stg_tmdb__titles') }} as t
    inner join {{ ref('int_tmdb_id_links') }} as l
        on l.media_type = t.media_type and l.tmdb_id = t.tmdb_id
    where l.outcome = 'no_id_link'
),

best as (
    {{ fuzzy_best_candidates('tmdb', 'imdb') }}
)

select
    t.media_type,
    t.tmdb_id,
    b.imdb_id as best_candidate,
    b.score,
    case
        when b.imdb_id is null then 'no_candidate'
        when b.score < {{ var('match_min_confidence') }} then 'low_confidence'
        when row_number() over (
            partition by b.imdb_id, b.score >= {{ var('match_min_confidence') }}
            order by t.media_type, t.tmdb_id
        ) > 1 then 'duplicate_link'
        else 'matched'
    end as outcome
from tmdb as t
left join best as b on b.media_type = t.media_type and b.tmdb_id = t.tmdb_id
