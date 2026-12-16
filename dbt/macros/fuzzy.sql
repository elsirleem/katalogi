{#
  The best IMDb candidate for each TMDB title, scored as in katalogi.matching.fuzzy (ADR-0002).
  Both arguments name relations with: type, year, runtime_min, and normalized titles name_1
  and name_2; the TMDB one also has media_type and tmdb_id, the IMDb one imdb_id.
  Hard constraints: same type, year within 1, runtimes (when both known) within 10 minutes.
  Score = 0.8 title similarity + 0.1 year (1 exact, 0.5 off by one)
        + 0.1 runtime (1 - gap/20, or 0.5 if unknown). Ties go to the lowest IMDb id.
#}
{% macro fuzzy_best_candidates(tmdb, imdb) -%}
    select
        media_type,
        tmdb_id,
        imdb_id,
        0.8 * similarity
        + 0.1 * if(year_gap = 0, 1.0, 0.5)
        + 0.1 * if(runtime_gap is null, 0.5, 1 - runtime_gap / 20) as score
    from (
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
        from {{ tmdb }} as t
        inner join {{ imdb }} as i
            on i.type = t.type and i.year between t.year - 1 and t.year + 1
    )
    where runtime_gap is null or runtime_gap <= 10
    qualify row_number() over (
        partition by media_type, tmdb_id order by score desc, imdb_id
    ) = 1
{%- endmacro %}
