-- Fuzzy matching over every TMDB title as if none had an id link, against every IMDb title.
-- The id links give the right answer, so this measures the fuzzy step on real titles; the
-- same run in Python (docs/MIGRATION.md) shows where the two implementations disagree.
-- Run: dbt compile --select fuzzy_stress_test, then query the compiled SQL.

with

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
),

tmdb as (
    select
        media_type,
        tmdb_id,
        type,
        year,
        runtime_min,
        {{ normalize_title('title_en') }} as name_1,
        {{ normalize_title('original_title') }} as name_2
    from {{ ref('stg_tmdb__titles') }}
),

best as (
    {{ fuzzy_best_candidates('tmdb', 'imdb') }}
)

select
    t.media_type,
    t.tmdb_id,
    l.imdb_id as linked_imdb_id,
    b.imdb_id as best_candidate,
    b.score
from tmdb as t
left join best as b on b.media_type = t.media_type and b.tmdb_id = t.tmdb_id
left join {{ ref('int_tmdb_id_links') }} as l
    on l.media_type = t.media_type and l.tmdb_id = t.tmdb_id and l.outcome = 'linked'
