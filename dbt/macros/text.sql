{# TMDB uses "" for missing text: trim, and treat empty as missing. #}
{% macro clean_text(expr) -%}
    nullif(trim({{ expr }}), '')
{%- endmacro %}

{# First four digits of a date string as the year, e.g. "1994-09-23" -> 1994. #}
{% macro year_of(expr) -%}
    safe_cast(regexp_extract({{ expr }}, r'^(\d{4})') as int64)
{%- endmacro %}

{# Comma-separated text to an array, keeping order and dropping empty items. #}
{% macro split_list(expr) -%}
    array(
        select item from unnest(split(coalesce({{ expr }}, ''), ',')) as item with offset as pos
        where item != '' order by pos
    )
{%- endmacro %}

{#
  Title normalization for fuzzy matching (ADR-0002), as in katalogi.matching.fuzzy:
  decompose accents and drop them, lowercase, turn runs of non-letters/digits into one
  space, drop a leading "the", "a" or "an" when more words follow.
#}
{% macro normalize_title(expr) -%}
    regexp_replace(
        trim(regexp_replace(
            lower(regexp_replace(normalize({{ expr }}, NFKD), r'\p{M}', '')),
            r'[^\p{L}\p{N}]+', ' '
        )),
        r'^(?:the|a|an) (\S)', r'\1'
    )
{%- endmacro %}

{#
  Similarity of two normalized titles in [0, 1]: 1 - edit distance / longer length.
  Below 0.6 counts as 0. Python uses difflib's ratio instead; ADR-0002 explains the gap.
#}
{% macro title_similarity(a, b) -%}
    coalesce((
        select if(s < 0.6, 0, s)
        from (
            select 1 - safe_divide(
                edit_distance({{ a }}, {{ b }}), greatest(length({{ a }}), length({{ b }}))
            ) as s
        )
    ), 0)
{%- endmacro %}

{# Stable id from the IMDb id, identical to katalogi.matching.golden.katalogi_id. #}
{% macro katalogi_id(imdb_id) -%}
    concat('kt_', substr(to_hex(sha256(concat('imdb:', {{ imdb_id }}))), 1, 16))
{%- endmacro %}
