-- In-scope IMDb titles from the latest download on or before the run date, with their
-- rating and the Finnish title IMDb shows (its imdbDisplay aka, else the first listed).
-- Same rules as katalogi.matching.records.imdb_title_from_row and pick_finnish_aka.

with

latest_day as (
    select max(ingest_date) as day
    from {{ source('raw', 'imdb_title_basics') }}
    where ingest_date <= {{ run_date() }}
),

basics as (
    select *
    from {{ source('raw', 'imdb_title_basics') }}
    where ingest_date <= {{ run_date() }}
        and ingest_date = (select day from latest_day)
),

ratings as (
    select tconst, average_rating, num_votes
    from {{ source('raw', 'imdb_title_ratings') }}
    where ingest_date <= {{ run_date() }}
        and ingest_date = (select day from latest_day)
),

finnish_titles as (
    select
        title_id,
        array_agg(
            title
            order by if(strpos(coalesce(types, ''), 'imdbDisplay') > 0, 0, 1), ordering
            limit 1
        )[offset(0)] as title_fi
    from {{ source('raw', 'imdb_title_akas') }}
    where ingest_date <= {{ run_date() }}
        and ingest_date = (select day from latest_day)
    group by title_id
)

select
    b.tconst as imdb_id,
    if(b.title_type = 'movie', 'movie', 'series') as type,
    b.primary_title,
    b.original_title,
    b.start_year as year,
    b.runtime_minutes as runtime_min,
    {{ split_list('b.genres') }} as genres,
    r.average_rating as rating,
    r.num_votes as votes,
    f.title_fi,
    b.ingest_date
from basics as b
left join ratings as r on r.tconst = b.tconst
left join finnish_titles as f on f.title_id = b.tconst
where b.title_type in ('movie', 'tvSeries', 'tvMiniSeries')
