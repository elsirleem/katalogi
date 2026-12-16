# Dev environment. Everything here can be destroyed and rebuilt from zero:
# buckets and datasets are deletable even when they hold data.

locals {
  labels = {
    app        = "katalogi"
    env        = "dev"
    managed_by = "terraform"
  }

  apis = [
    "bigquery.googleapis.com",
    "pubsub.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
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
  }

  depends_on = [google_project_service.apis]
}

# Every title-changed event lands here, unchanged, via a BigQuery subscription.
resource "google_bigquery_table" "title_change_events" {
  project             = var.project_id
  dataset_id          = module.bigquery.dataset_ids["raw"]
  table_id            = "title_change_events"
  description         = "Pub/Sub title-changed messages, one row per message."
  deletion_protection = false
  labels              = local.labels

  time_partitioning {
    type  = "DAY"
    field = "publish_time"
  }

  # Columns Pub/Sub fills when write_metadata is on.
  schema = jsonencode([
    { name = "subscription_name", type = "STRING", mode = "NULLABLE" },
    { name = "message_id", type = "STRING", mode = "NULLABLE" },
    { name = "publish_time", type = "TIMESTAMP", mode = "NULLABLE" },
    { name = "data", type = "STRING", mode = "NULLABLE", description = "Event body (JSON text)" },
    { name = "attributes", type = "STRING", mode = "NULLABLE" },
  ])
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
    table_id   = google_bigquery_table.title_change_events.table_id
  }

  depends_on = [google_project_service.apis]
}

# --- Secrets (values are added outside Terraform) ---------------------------
# Workload service accounts get access to these in Phase 3/4, when the workloads exist.

module "secrets" {
  source = "../../modules/secrets"

  project_id       = var.project_id
  replica_location = var.region
  labels           = local.labels

  secrets = {
    "tmdb-read-access-token" = { description = "TMDB API Read Access Token (Bearer)" }
    "mongo-uri"              = { description = "MongoDB Atlas connection string" }
    "api-key"                = { description = "Key clients send in the X-API-Key header" }
  }

  depends_on = [google_project_service.apis]
}
