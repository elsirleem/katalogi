-- Fails when fewer than min_match_rate of in-scope IMDb titles got a golden record:
-- a sign that a source is broken or matching regressed.

with counts as (
    select
        (select count(*) from {{ ref('golden_titles') }}) as golden,
        (select count(*) from {{ ref('stg_imdb__titles') }}) as in_scope
)

select golden, in_scope, safe_divide(golden, in_scope) as match_rate
from counts
where in_scope = 0 or safe_divide(golden, in_scope) < {{ var('min_match_rate') }}
