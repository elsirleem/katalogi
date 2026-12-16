-- Entity resolution step 2 (ADR-0002): fuzzy fallback for TMDB titles with no id link,
-- against IMDb titles no id link claimed. Hard constraints: same type, year within 1,
-- runtimes (when both known) within 10 minutes. Score = 0.8 title similarity
-- + 0.1 year (1 exact, 0.5 off by one) + 0.1 runtime (1 - gap/20, or 0.5 if unknown).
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

pairs as (
    select
        t.media_type,
        t.tmdb_id,
        i.imdb_id,
        abs(t.year - i.year) as year_gap,
        if(
            coalesce(t.runtime_min, 0) > 0 and coalesce(i.runtime_min, 0) > 0,
            abs(t.runtime_min - i.runtime_min),
            null
        ) as runtime_gap,
        greatest(
            {{ title_similarity('t.name_1', 'i.name_1') }},
            {{ title_similarity('t.name_1', 'i.name_2') }},
            {{ title_similarity('t.name_2', 'i.name_1') }},
            {{ title_similarity('t.name_2', 'i.name_2') }}
        ) as similarity
    from tmdb as t
    inner join imdb as i
        on i.type = t.type and i.year between t.year - 1 and t.year + 1
),

best as (
    select
        media_type,
        tmdb_id,
        imdb_id,
        0.8 * similarity
        + 0.1 * if(year_gap = 0, 1.0, 0.5)
        + 0.1 * if(runtime_gap is null, 0.5, 1 - runtime_gap / 20) as score
    from pairs
    where runtime_gap is null or runtime_gap <= 10
    qualify row_number() over (
        partition by media_type, tmdb_id order by score desc, imdb_id
    ) = 1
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
