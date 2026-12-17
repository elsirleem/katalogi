#!/usr/bin/env bash
# A two-minute tour of the live dev API, for a screen recording. Press Enter between steps.
# Reads the URL from Terraform and the key from Secret Manager; never prints the key.
#
# Usage: scripts/demo.sh            (needs gcloud logged in, Terraform initialised, jq)
set -euo pipefail

PROJECT=${PROJECT_ID:-katalogi-dev}
URL=$(terraform -chdir="$(dirname "$0")/../terraform/envs/dev" output -raw api_url)
KEY=$(gcloud secrets versions access latest --secret=api-key --project="$PROJECT")

step() {
  printf '\n\033[1;36m▶ %s\033[0m\n' "$1"
  printf '\033[2m  GET %s\033[0m\n' "$2"
  read -r -p "" _ || true
}

get() { curl -sS -H "X-API-Key: $KEY" --get "$URL$1" "${@:2}"; }

curl -sS -o /dev/null "$URL/health" # wake an instance, so the first step isn't a cold start

step "Is it up? (no key needed)" "/health"
curl -sS "$URL/health" | jq .

step "One golden record, looked up by its IMDb id: three sources merged" "/titles/by-external/imdb/tt0111161"
get /titles/by-external/imdb/tt0111161 | jq '{katalogi_id, type, ids, title, year, runtime_min, genres,
  overview_fi: .overview.fi[0:120], ratings, availability_fi: .availability_fi[0:3], match, lineage}'

step "Filtered list: crime since 2015, most-voted first, cursor paging" "/titles?genre=Crime&year_from=2015&limit=5"
get /titles -d genre=Crime -d year_from=2015 -d limit=5 | jq '{titles: [.items[] | "\(.title.original) (\(.year))"], next_cursor}'

step "Title search ignores case and accents, in English or Finnish" "/titles?q=amelie"
get /titles -d q=amelie -d limit=3 | jq '[.items[] | {original: .title.original, fi: .title.fi, year}]'

step "What's on Netflix in Finland" "/availability?provider=Netflix&type=flatrate"
get /availability -d provider=Netflix -d type=flatrate -d limit=5 | jq '[.items[] | "\(.title.original) (\(.year))"]'

step "Similar titles, precomputed nightly from embeddings" "/titles/kt_958c9df0c86c28c5/similar?limit=5"
get /titles/kt_958c9df0c86c28c5/similar -d limit=5 | jq '[.items[] | "\(.title.original) (\(.score * 100 | round / 100))"]'

step "Semantic search: describe the plot, not the title" "/search/semantic?q=a banker wrongly jailed for murder plans his escape"
get /search/semantic --data-urlencode "q=a banker wrongly jailed for murder plans his escape" -d limit=5 \
  | jq '[.items[] | "\(.title.original) (\(.score * 100 | round / 100))"]'

step "…and in Finnish: \"a film about war and friendship\"" "/search/semantic?q=elokuva sodasta ja ystävyydestä"
get /search/semantic --data-urlencode "q=elokuva sodasta ja ystävyydestä" -d limit=5 \
  | jq '[.items[] | "\(.title.original) (\(.score * 100 | round / 100))"]'

step "Errors have one shape, with a request id that's in the logs" "/titles/kt_0000000000000000"
response=$(get /titles/kt_0000000000000000 -i)
grep -iE '^(HTTP|x-request-id)' <<<"$response"
sed '1,/^\r$/d' <<<"$response" | jq .

printf '\n\033[1;36mDone.\033[0m Code, ADRs and the architecture: https://github.com/elsirleem/katalogi\n'
