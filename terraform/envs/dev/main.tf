# Dev environment. Everything here can be destroyed and rebuilt from zero:
# buckets and datasets are deletable even when they hold data.

locals {
  labels = {
    app        = "katalogi"
    env        = "dev"
    managed_by = "terraform"
  }

  # Raw tables and their clustering columns. Schemas: schemas/raw/<name>.json.
  raw_tables = {
    imdb_title_basics  = ["tconst"]
    imdb_title_ratings = ["tconst"]
    imdb_title_akas    = ["title_id"]
    wikidata_ids       = ["imdb_id"]
    tmdb_titles        = ["media_type", "tmdb_id"]
  }

  apis = [
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "bigqueryconnection.googleapis.com",
    "cloudscheduler.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "pubsub.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
    "translate.googleapis.com",
    "workflowexecutions.googleapis.com",
    "workflows.googleapis.com",
  ]
}

resource "google_project_service" "apis" {
  for_each = toset(local.apis)

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# --- Raw zone: immutable source files, raw/{source}/{date}/... ---------------

module "raw_bucket" {
  source = "../../modules/storage"

  project_id                        = var.project_id
  name                              = "${var.project_id}-raw"
  location                          = var.region
  force_destroy                     = true
  versioning                        = true # an accidental overwrite of raw data is recoverable
  noncurrent_version_retention_days = 30
  labels                            = local.labels

  depends_on = [google_project_service.apis]
}

# --- Warehouse: dbt layers ---------------------------------------------------

module "bigquery" {
  source = "../../modules/bigquery"

  project_id                 = var.project_id
  location                   = var.region
  delete_contents_on_destroy = true
  labels                     = local.labels

  datasets = {
    raw          = { description = "Source data as received, loaded from the raw bucket and Pub/Sub." }
    staging      = { description = "Cleaned and typed source tables (dbt staging)." }
    intermediate = { description = "Entity resolution and joins (dbt intermediate)." }
    marts        = { description = "Golden titles and embeddings served to the API (dbt marts)." }
    ai           = { description = "AI: the embedding model and machine-translated Finnish overviews." }
  }

  # Raw tables mirror the local MariaDB raw tables, one partition per ingest date.
  # Every query must filter on ingest_date, so nothing scans all history by accident.
  table_deletion_protection = false
  tables = merge(
    {
      for name, cluster in local.raw_tables : "raw.${name}" => {
        description              = "Raw ${replace(name, "_", " ")}, as ingested. Partitioned by ingest_date."
        schema                   = file("${path.module}/schemas/raw/${name}.json")
        partition_field          = "ingest_date"
        clustering               = cluster
        require_partition_filter = true
      }
    },
    {
      # Written by the ai-overviews job, read by dbt (golden_titles) (ADR-0010).
      "ai.fi_overviews" = {
        description     = "Finnish overviews machine-translated from English, one row per translation."
        schema          = file("${path.module}/schemas/ai/fi_overviews.json")
        partition_field = "created_at"
      }
      # Every title-changed event lands here, unchanged, via a BigQuery subscription.
      "raw.title_change_events" = {
        description     = "Pub/Sub title-changed messages, one row per message."
        schema          = file("${path.module}/schemas/raw/title_change_events.json")
        partition_field = "publish_time"
      }
    },
  )

  depends_on = [google_project_service.apis]
}

moved {
  from = google_bigquery_table.title_change_events
  to   = module.bigquery.google_bigquery_table.this["raw.title_change_events"]
}

# --- Events -------------------------------------------------------------------

module "title_changed" {
  source = "../../modules/pubsub"

  project_id = var.project_id
  topic_name = "title-changed"
  labels     = local.labels

  bigquery_subscription = {
    name       = "title-changed-to-bigquery"
    dataset_id = module.bigquery.dataset_ids["raw"]
    table_id   = module.bigquery.table_ids["raw.title_change_events"]
  }

  # serving-sync applies each event to MongoDB between daily publishes.
  push_subscription = {
    name                  = "title-changed-to-serving-sync"
    endpoint              = "${module.serving_sync.uri}/events/title-changed"
    audience              = module.serving_sync.uri
    service_account_email = google_service_account.workload["pubsub-push"].email
  }

  depends_on = [google_project_service.apis]
}

# --- Secrets ----------------------------------------------------------------
# Values never pass through Terraform state: the TMDB token is added by hand, the Mongo URI
# and the API key are generated by Terraform and written write-only (atlas.tf, api.tf).

module "secrets" {
  source = "../../modules/secrets"

  project_id       = var.project_id
  replica_location = var.region
  labels           = local.labels

  secrets = {
    "tmdb-read-access-token" = {
      description = "TMDB API Read Access Token (Bearer)"
      accessors   = [local.sa["ingest-tmdb"]]
    }
    "mongo-uri" = {
      description = "MongoDB Atlas connection string"
      accessors   = [local.sa["publish"], local.sa["serving-sync"], local.sa["katalogi-api"]]
    }
    "api-key" = {
      description = "Key clients send in the X-API-Key header"
      # The deploy workflow reads it too, to test the API it has just deployed.
      accessors = [local.sa["katalogi-api"], data.google_service_account.ci_deploy.member]
    }
  }

  depends_on = [google_project_service.apis]
}
