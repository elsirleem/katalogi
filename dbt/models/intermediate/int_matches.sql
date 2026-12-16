-- One row per matched title: each IMDb title links to at most one TMDB title.

select imdb_id, media_type, tmdb_id, method, 1.0 as confidence
from {{ ref('int_tmdb_id_links') }}
where outcome = 'linked'

union all

select best_candidate, media_type, tmdb_id, 'fuzzy', round(score, 3)
from {{ ref('int_fuzzy_matches') }}
where outcome = 'matched'
