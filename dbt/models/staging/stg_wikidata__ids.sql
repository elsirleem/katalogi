-- Wikidata cross-reference ids from the latest query on or before the run date.

select
    wikidata_qid as qid,
    imdb_id,
    tmdb_movie_id,
    tmdb_tv_id,
    {{ split_list('countries') }} as countries,
    ingest_date
from {{ source('raw', 'wikidata_ids') }}
where {{ latest_partition(source('raw', 'wikidata_ids')) }}
