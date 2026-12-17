# The cloud pipeline (ADR-0003, ADR-0007): Cloud Run jobs for each step, the serving-sync
# service, and the daily workflow that runs the jobs in order. One service account per
# workload (CLAUDE.md rule 7), each granted roles on the resources it touches and no others.

locals {
  images = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"

  workloads = {
    "ingest-imdb"      = "Ingest: IMDb datasets"
    "ingest-wikidata"  = "Ingest: Wikidata ids"
    "ingest-tmdb"      = "Ingest: TMDB details and title-changed events"
    "transform"        = "dbt: raw tables to golden titles"
    "publish"          = "Publish golden titles to MongoDB"
    "serving-sync"     = "Apply title-changed events to MongoDB"
    "pipeline"         = "Daily workflow: runs the jobs in order"
    "pipeline-trigger" = "Cloud Scheduler: starts the daily workflow"
    "pubsub-push"      = "Pub/Sub: pushes events to serving-sync"
    "budget-guard"     = "Budget kill switch: makes the API private at the budget"
    "katalogi-api"     = "API: serves golden records over HTTPS" # ids need 6+ characters
    "ai-overviews"     = "AI: machine-translates missing Finnish overviews"
  }
  sa = { for name, sa in google_service_account.workload : name => sa.member }

  ingest_jobs = ["ingest-imdb", "ingest-wikidata", "ingest-tmdb"]

  # Dataset-level BigQuery access: dataset => role => workloads.
  dataset_access = {
    raw          = { "roles/bigquery.dataEditor" = local.ingest_jobs, "roles/bigquery.dataViewer" = ["transform"] }
    staging      = { "roles/bigquery.dataEditor" = ["transform"] }
    intermediate = { "roles/bigquery.dataEditor" = ["transform"] }
    marts        = { "roles/bigquery.dataEditor" = ["transform"], "roles/bigquery.dataViewer" = ["publish", "ai-overviews", "katalogi-api"] }
    ai           = { "roles/bigquery.dataEditor" = ["transform"], "roles/bigquery.dataViewer" = ["katalogi-api"] } # dbt creates the remote model; the API calls it
  }
  dataset_grants = merge(flatten([
    for dataset, roles in local.dataset_access : [
      for role, names in roles : { for n in names : "${dataset}|${role}|${n}" => { dataset = dataset, role = role, name = n } }
    ]
  ])...)

  # Project-level roles, only where no narrower resource exists.
  project_roles = {
    "ingest-imdb|roles/bigquery.jobUser"     = { name = "ingest-imdb", role = "roles/bigquery.jobUser" } # load jobs
    "ingest-wikidata|roles/bigquery.jobUser" = { name = "ingest-wikidata", role = "roles/bigquery.jobUser" }
    "ingest-tmdb|roles/bigquery.jobUser"     = { name = "ingest-tmdb", role = "roles/bigquery.jobUser" }
    "transform|roles/bigquery.jobUser"       = { name = "transform", role = "roles/bigquery.jobUser" } # queries
    "pipeline|roles/run.viewer"              = { name = "pipeline", role = "roles/run.viewer" }        # wait for executions
    "pipeline|roles/logging.logWriter"       = { name = "pipeline", role = "roles/logging.logWriter" } # workflow step logs
    "ai-overviews|roles/bigquery.jobUser"    = { name = "ai-overviews", role = "roles/bigquery.jobUser" }
    "ai-overviews|roles/cloudtranslate.user" = { name = "ai-overviews", role = "roles/cloudtranslate.user" } # no per-call IAM
    "katalogi-api|roles/bigquery.jobUser"    = { name = "katalogi-api", role = "roles/bigquery.jobUser" }    # semantic search
  }

  # Settings every pipeline job shares.
  pipeline_env = {
    STORAGE_BACKEND = "gcp"
    GCP_PROJECT_ID  = var.project_id
    GCP_LOCATION    = var.region
    RAW_BUCKET      = module.raw_bucket.name
    INGEST_LIMIT    = tostring(var.ingest_limit)
    MIN_IMDB_VOTES  = tostring(var.min_imdb_votes)
    LOG_FORMAT      = "json"
  }

  # CI deploys new images to these (roles/run.developer) and must be able to act as their identities.
  deployer = data.google_service_account.ci_deploy.member
}

resource "google_service_account" "workload" {
  for_each = local.workloads

  project      = var.project_id
  account_id   = each.key
  display_name = each.value

  depends_on = [google_project_service.apis]
}

# Created in terraform/bootstrap; it deploys images to the jobs and services below.
data "google_service_account" "ci_deploy" {
  project    = var.project_id
  account_id = "ci-deploy"
}

resource "google_service_account_iam_member" "deployer_acts_as" {
  for_each = toset(["ingest-imdb", "ingest-wikidata", "ingest-tmdb", "transform", "publish", "serving-sync", "katalogi-api", "ai-overviews", "budget-guard"])

  service_account_id = google_service_account.workload[each.value].name
  role               = "roles/iam.serviceAccountUser"
  member             = local.deployer
}

# --- Images -----------------------------------------------------------------

resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = "katalogi"
  format        = "DOCKER"
  description   = "Container images, pushed by the deploy workflow."
  labels        = local.labels

  # Keep the last few images per package and delete the rest (storage over 0.5 GB is billed).
  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "604800s" # 7 days
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_artifact_registry_repository_iam_member" "deployer_pushes" {
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = local.deployer
}

# --- Access to data -------------------------------------------------------------

resource "google_storage_bucket_iam_member" "raw_writers" {
  for_each = toset(local.ingest_jobs)

  bucket = module.raw_bucket.name
  role   = "roles/storage.objectUser" # write files; re-running a date replaces them
  member = local.sa[each.value]
}

resource "google_bigquery_dataset_iam_member" "workloads" {
  for_each = local.dataset_grants

  project    = var.project_id
  dataset_id = module.bigquery.dataset_ids[each.value.dataset]
  role       = each.value.role
  member     = local.sa[each.value.name]
}

resource "google_project_iam_member" "workloads" {
  for_each = local.project_roles

  project = var.project_id
  role    = each.value.role
  member  = local.sa[each.value.name]
}

# Only this table: the job appends translations and can't touch the embedding model.
resource "google_bigquery_table_iam_member" "ai_overviews_writes" {
  project    = var.project_id
  dataset_id = module.bigquery.dataset_ids["ai"]
  table_id   = module.bigquery.table_ids["ai.fi_overviews"]
  role       = "roles/bigquery.dataEditor"
  member     = local.sa["ai-overviews"]
}

resource "google_pubsub_topic_iam_member" "tmdb_publishes" {
  project = var.project_id
  topic   = module.title_changed.topic_name
  role    = "roles/pubsub.publisher"
  member  = local.sa["ingest-tmdb"]
}

# --- Pipeline jobs ------------------------------------------------------------

module "job" {
  source   = "../../modules/cloud_run_job"
  for_each = local.jobs

  project_id            = var.project_id
  region                = var.region
  name                  = each.key
  command               = each.value.command
  args                  = each.value.args
  service_account_email = google_service_account.workload[each.key].email
  memory                = each.value.memory
  timeout               = each.value.timeout
  env                   = each.value.env
  secret_env            = each.value.secret_env
  labels                = local.labels

  iam = {
    "roles/run.jobsExecutorWithOverrides" = [local.sa["pipeline"]]
    "roles/run.developer"                 = [local.deployer]
  }

  # Secrets must exist and be readable before a job can start.
  depends_on = [module.secrets, module.atlas]
}

locals {
  jobs = {
    "ingest-imdb" = {
      command    = ["katalogi"]
      args       = ["ingest-imdb"]
      memory     = "4Gi" # the dumps (~0.8 GB) sit on the in-memory disk while they're read
      timeout    = "3600s"
      env        = local.pipeline_env
      secret_env = {}
    }
    "ingest-wikidata" = {
      command    = ["katalogi"]
      args       = ["ingest-wikidata"]
      memory     = "512Mi"
      timeout    = "3600s"
      env        = local.pipeline_env
      secret_env = {}
    }
    "ingest-tmdb" = {
      command = ["katalogi"]
      args    = ["ingest-tmdb"]
      memory  = "1Gi"
      timeout = "14400s" # a full refresh (first run, or after 14 days without one) is slow
      env = merge(local.pipeline_env, {
        TMDB_INCREMENTAL    = "true"
        TITLE_CHANGED_TOPIC = module.title_changed.topic_name
      })
      secret_env = { TMDB_READ_ACCESS_TOKEN = "tmdb-read-access-token" }
    }
    "transform" = {
      command    = ["dbt"]
      args       = ["build"]
      memory     = "1Gi"
      timeout    = "3600s"
      env        = { GCP_PROJECT_ID = var.project_id, GCP_LOCATION = var.region }
      secret_env = {}
    }
    "ai-overviews" = {
      command = ["katalogi"]
      args    = ["ai-overviews"]
      memory  = "512Mi"
      timeout = "1800s"
      env = {
        GCP_PROJECT_ID       = var.project_id
        GCP_LOCATION         = var.region
        LOG_FORMAT           = "json"
        AI_OVERVIEWS_PER_RUN = tostring(var.ai_overviews_per_run)
      }
      secret_env = {}
    }
    "publish" = {
      command    = ["katalogi"]
      args       = ["publish"]
      memory     = "1Gi"
      timeout    = "3600s"
      env        = { GCP_PROJECT_ID = var.project_id, GCP_LOCATION = var.region, LOG_FORMAT = "json" }
      secret_env = { MONGO_URI = "mongo-uri" }
    }
  }
}

# --- Incremental updates: title-changed events -> serving-sync -> MongoDB ------

module "serving_sync" {
  source = "../../modules/cloud_run_service"

  project_id            = var.project_id
  region                = var.region
  name                  = "serving-sync"
  service_account_email = google_service_account.workload["serving-sync"].email
  ingress               = "INGRESS_TRAFFIC_INTERNAL_ONLY" # Pub/Sub push counts as internal
  max_instances         = 2
  labels                = local.labels

  # The image's start command serves this app instead of the API (see Dockerfile).
  env        = { APP_FACTORY = "katalogi.serving.sync_app:create_app", LOG_FORMAT = "json" }
  secret_env = { MONGO_URI = "mongo-uri" }

  iam = {
    "roles/run.invoker"   = [local.sa["pubsub-push"]]
    "roles/run.developer" = [local.deployer]
  }

  # The connection string must exist before a revision can start.
  depends_on = [module.atlas]
}

# --- Daily schedule ------------------------------------------------------------

module "daily_pipeline" {
  source = "../../modules/scheduler"

  project_id                      = var.project_id
  region                          = var.region
  scheduler_region                = var.scheduler_region
  name                            = "daily-pipeline"
  description                     = "Ingest, dbt build and publish for one day (ADR-0007)."
  workflow_source                 = file("${path.module}/workflows/daily_pipeline.yaml")
  workflow_service_account_email  = google_service_account.workload["pipeline"].email
  scheduler_service_account_email = google_service_account.workload["pipeline-trigger"].email
  schedule                        = var.pipeline_schedule
  time_zone                       = var.pipeline_time_zone
  labels                          = local.labels

  depends_on = [google_project_service.apis]
}
