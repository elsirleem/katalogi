#!/usr/bin/env bash
# Build the app and dbt images, push them to Artifact Registry, and roll them out to the
# pipeline jobs, serving-sync, budget-guard and the API. CI runs this on every merge to main;
# `make deploy-dev` runs it from a laptop. Infrastructure is not touched: that's `terraform apply`.
#
# Usage: PROJECT_ID=<project> [REGION=<region>] scripts/deploy.sh [tag]
# Default tag: the current commit (with -dirty if the working tree has changes).
set -euo pipefail

project="${PROJECT_ID:?set PROJECT_ID}"
region="${REGION:-europe-north1}"
tag="${1:-$(git describe --always --dirty --abbrev=12)}"
registry="${region}-docker.pkg.dev/${project}/katalogi"
app_image="${registry}/app:${tag}"
dbt_image="${registry}/dbt:${tag}"

gcloud auth configure-docker "${region}-docker.pkg.dev" --quiet

# Cloud Run runs linux/amd64, whatever machine builds the image.
docker buildx build --platform linux/amd64 --push --tag "$app_image" .
docker buildx build --platform linux/amd64 --push --tag "$dbt_image" dbt

for job in ingest-imdb ingest-wikidata ingest-tmdb ai-overviews publish; do
  gcloud run jobs update "$job" --image "$app_image" --region "$region" --project "$project" --quiet
done
gcloud run jobs update transform --image "$dbt_image" --region "$region" --project "$project" --quiet
for service in serving-sync budget-guard api; do
  gcloud run services update "$service" --image "$app_image" --region "$region" \
    --project "$project" --quiet
done

echo "Deployed ${tag}: ${app_image}, ${dbt_image}"
