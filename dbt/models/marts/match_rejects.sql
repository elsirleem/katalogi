-- Titles that didn't become a golden record, and why: for review, as in the local
-- match_rejects table.

with

tmdb as (select * from {{ ref('stg_tmdb__titles') }}),

tmdb_rejects as (
    select media_type, tmdb_id, outcome as reason, imdb_id as best_candidate, null as best_score
    from {{ ref('int_tmdb_id_links') }}
    where outcome in ('type_mismatch', 'duplicate_link')
    union all
    select media_type, tmdb_id, outcome, best_candidate, round(score, 3)
    from {{ ref('int_fuzzy_matches') }}
    where outcome != 'matched'
)

select
    {{ run_date() }} as build_date,
    'tmdb' as source,
    concat(r.media_type, ':', r.tmdb_id) as source_id,
    coalesce(t.title_en, t.original_title) as title,
    t.year,
    r.reason,
    r.best_candidate,
    cast(r.best_score as float64) as best_score
from tmdb_rejects as r
inner join tmdb as t on t.media_type = r.media_type and t.tmdb_id = r.tmdb_id

union all

select
    {{ run_date() }},
    'imdb',
    i.imdb_id,
    i.primary_title,
    i.year,
    'no_tmdb_match',
    null,
    null
from {{ ref('stg_imdb__titles') }} as i
where i.imdb_id not in (select imdb_id from {{ ref('int_matches') }})
