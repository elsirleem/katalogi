# Phase 5: AI features (ADR-0010). Built from what a free-trial billing account can use:
# Vertex AI text embeddings and Cloud Translation. Gemini text models need an upgraded account.

# BigQuery calls Vertex AI through this connection: ML.GENERATE_EMBEDDING in dbt (title
# embeddings, nightly) and in the API (one search query at a time).
resource "google_bigquery_connection" "vertex_ai" {
  project       = var.project_id
  location      = var.region
  connection_id = "vertex-ai"
  friendly_name = "Vertex AI"
  description   = "BigQuery ML remote models: text embeddings."
  cloud_resource {}

  depends_on = [google_project_service.apis]
}

# The connection has its own identity, which makes the Vertex AI calls. aiplatform.user is the
# narrowest predefined role that can call Google's models: there is no per-model IAM.
resource "google_project_iam_member" "connection_calls_vertex_ai" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_bigquery_connection.vertex_ai.cloud_resource[0].service_account_id}"
}

resource "google_bigquery_connection_iam_member" "users" {
  for_each = toset(["transform", "katalogi-api"]) # dbt embeds titles; the API embeds queries

  project       = var.project_id
  location      = var.region
  connection_id = google_bigquery_connection.vertex_ai.connection_id
  role          = "roles/bigquery.connectionUser"
  member        = local.sa[each.value]
}

# Hard caps on query bytes per day (on-demand, in MiB). The public API's semantic search runs
# queries, so these keep any flood inside BigQuery's free 1 TiB a month: one identity can use
# at most bigquery_daily_query_mib_per_user, so the API can't starve the nightly build, and
# the whole project at most bigquery_daily_query_mib (30 GiB x 31 days < 1 TiB).
resource "google_service_usage_consumer_quota_override" "bigquery_query_per_day" {
  provider = google-beta

  project        = var.project_id
  service        = "bigquery.googleapis.com"
  metric         = urlencode("bigquery.googleapis.com/quota/query/usage")
  limit          = urlencode("/d/project")
  override_value = tostring(var.bigquery_daily_query_mib)
  force          = true # lowering a limit by more than 10% needs it

  depends_on = [google_project_service.apis]
}

resource "google_service_usage_consumer_quota_override" "bigquery_query_per_user_per_day" {
  provider = google-beta

  project        = var.project_id
  service        = "bigquery.googleapis.com"
  metric         = urlencode("bigquery.googleapis.com/quota/query/usage")
  limit          = urlencode("/d/project/user")
  override_value = tostring(var.bigquery_daily_query_mib_per_user)
  force          = true

  depends_on = [google_project_service.apis]
}

# The remote model dbt embeds titles with and the API embeds search queries with. Creating it
# needs admin rights on the connection (bigquery.connections.delegate), using it doesn't, so
# it's created here once and the workloads only get connectionUser. "IF NOT EXISTS": switching
# models means re-embedding every title, a deliberate step (dbt/macros/ai.sql).
resource "random_id" "embedding_model_job" {
  byte_length = 4 # BigQuery job ids are never reused, even after a rebuild from zero
  keepers     = { endpoint = var.embedding_endpoint }
}

resource "google_bigquery_job" "embedding_model" {
  project  = var.project_id
  location = var.region
  job_id   = "create_embedding_model_${random_id.embedding_model_job.hex}"
  labels   = local.labels

  query {
    query              = <<-SQL
      CREATE MODEL IF NOT EXISTS `${var.project_id}.${module.bigquery.dataset_ids["ai"]}.embedding_model`
      REMOTE WITH CONNECTION `${var.project_id}.${var.region}.${google_bigquery_connection.vertex_ai.connection_id}`
      OPTIONS (ENDPOINT = '${var.embedding_endpoint}')
    SQL
    use_legacy_sql     = false
    create_disposition = "" # DDL: no destination table
    write_disposition  = ""
  }

  # The connection's identity must be able to call Vertex AI before the model is created.
  depends_on = [google_project_iam_member.connection_calls_vertex_ai]
}
