{{ config(cluster_by=['media_type', 'tmdb_id']) }}

-- The current TMDB version of each in-scope title: its latest fetch on or before the run
-- date, parsed into typed columns. Same rules as katalogi.matching.records.parse_tmdb.

with

scope as (
    select imdb_id from {{ ref('stg_imdb__titles') }}
),

latest as (
    select *
    from {{ source('raw', 'tmdb_titles') }}
    where ingest_date <= {{ run_date() }}
        and lookup_imdb_id in (select imdb_id from scope)
    qualify row_number() over (
        partition by media_type, tmdb_id order by ingest_date desc, fetched_at desc
    ) = 1
),

prepared as (
    select
        *,
        media_type = 'movie' as is_movie,
        -- Finnish translation, preferring Finland's (fi-FI) over other fi-XX variants.
        (
            select json_query(t, '$.data')
            from unnest(json_query_array(payload, '$.translations.translations')) as t
                with offset as pos
            where json_value(t, '$.iso_639_1') = 'fi'
            order by if(json_value(t, '$.iso_3166_1') = 'FI', 0, 1), pos
            limit 1
        ) as fi,
        json_query(payload, '$."watch/providers".results.FI') as offers_fi,
        coalesce(safe_cast(json_value(payload, '$.vote_count') as int64), 0) as vote_count
    from latest
)

select
    media_type,
    tmdb_id,
    lookup_imdb_id,
    if(is_movie, 'movie', 'series') as type,
    nullif(json_value(payload, '$.external_ids.imdb_id'), '') as imdb_id,
    {{ clean_text("if(is_movie, json_value(payload, '$.original_title'), json_value(payload, '$.original_name'))") }} as original_title,
    {{ clean_text("if(is_movie, json_value(payload, '$.title'), json_value(payload, '$.name'))") }} as title_en,
    {{ clean_text("if(is_movie, json_value(fi, '$.title'), json_value(fi, '$.name'))") }} as title_fi,
    {{ clean_text("json_value(payload, '$.overview')") }} as overview_en,
    {{ clean_text("json_value(fi, '$.overview')") }} as overview_fi,
    {{ year_of("if(is_movie, json_value(payload, '$.release_date'), json_value(payload, '$.first_air_date'))") }} as year,
    if(
        is_movie,
        nullif(safe_cast(json_value(payload, '$.runtime') as int64), 0),
        safe_cast(json_value(payload, '$.episode_run_time[0]') as int64)
    ) as runtime_min,
    array(
        select json_value(g, '$.name')
        from unnest(json_query_array(payload, '$.genres')) as g with offset as pos
        order by pos
    ) as genres,
    array(
        select json_value(c)
        from unnest(json_query_array(payload, '$.origin_country')) as c with offset as pos
        order by pos
    ) as origin_countries,
    -- Series have creators instead of directors.
    if(
        is_movie,
        array(
            select as struct
                json_value(c, '$.name') as name,
                safe_cast(json_value(c, '$.id') as int64) as tmdb_id
            from unnest(json_query_array(payload, '$.credits.crew')) as c with offset as pos
            where json_value(c, '$.job') = 'Director'
            order by pos
        ),
        array(
            select as struct
                json_value(c, '$.name') as name,
                safe_cast(json_value(c, '$.id') as int64) as tmdb_id
            from unnest(json_query_array(payload, '$.created_by')) as c with offset as pos
            order by pos
        )
    ) as directors,
    array(
        select as struct
            json_value(c, '$.name') as name,
            safe_cast(json_value(c, '$.id') as int64) as tmdb_id,
            {{ clean_text("json_value(c, '$.character')") }} as character
        from unnest(json_query_array(payload, '$.credits.cast')) as c with offset as pos
        order by coalesce(safe_cast(json_value(c, '$.order') as int64), 1000000), pos
        limit 10
    ) as top_cast,
    if(vote_count > 0, safe_cast(json_value(payload, '$.vote_average') as float64), null) as rating,
    nullif(vote_count, 0) as votes,
    -- Finnish streaming offers: subscription first, then rent, then buy.
    array(
        select as struct provider, type
        from (
            select json_value(p, '$.provider_name') as provider, 'flatrate' as type, 0 as kind, pos
            from unnest(json_query_array(offers_fi, '$.flatrate')) as p with offset as pos
            union all
            select json_value(p, '$.provider_name'), 'rent', 1, pos
            from unnest(json_query_array(offers_fi, '$.rent')) as p with offset as pos
            union all
            select json_value(p, '$.provider_name'), 'buy', 2, pos
            from unnest(json_query_array(offers_fi, '$.buy')) as p with offset as pos
        )
        order by kind, pos
    ) as availability_fi,
    ingest_date,
    fetched_at
from prepared
