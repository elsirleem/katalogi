variable "project_id" {
  description = "GCP project for the dev environment."
  type        = string
}

variable "region" {
  description = "Region for all regional resources and the BigQuery location."
  type        = string
  default     = "europe-north1"
}

variable "atlas_org_id" {
  description = "MongoDB Atlas organization id (the Atlas project is created in it)."
  type        = string
}

variable "scheduler_region" {
  description = "Region for the Cloud Scheduler job: Scheduler isn't offered in europe-north1."
  type        = string
  default     = "europe-west1"
}

variable "atlas_region" {
  description = "Atlas name of the Google Cloud region for the cluster. Free M0 clusters aren't offered in EUROPE_NORTH_1 (Finland); WESTERN_EUROPE is Belgium."
  type        = string
  default     = "WESTERN_EUROPE"
}

variable "ingest_limit" {
  description = "Max titles per run, most-voted first (0 = full scope). Start small, then scale."
  type        = number
  default     = 3000
}

variable "min_imdb_votes" {
  description = "Titles with fewer IMDb votes are out of scope."
  type        = number
  default     = 1000
}

variable "pipeline_schedule" {
  description = "When the daily pipeline starts (cron, in pipeline_time_zone)."
  type        = string
  default     = "0 3 * * *"
}

variable "pipeline_time_zone" {
  description = "Time zone of pipeline_schedule."
  type        = string
  default     = "Europe/Helsinki"
}

variable "api_key_version" {
  description = "Raise to generate a new API key (the old one stops working on the next API revision)."
  type        = number
  default     = 1
}

variable "api_max_instances" {
  description = "Most API instances Cloud Run may run at once: caps the bill under load."
  type        = number
  default     = 3
}

variable "budget_guard_at" {
  description = "Share of the monthly budget at which budget-guard makes the API private (1 = the full budget)."
  type        = number
  default     = 1
}

variable "alert_emails" {
  description = "Addresses Cloud Monitoring emails when an alert fires. Empty: alerts still open incidents in the console, but nobody is emailed."
  type        = list(string)
  default     = []
}

variable "bigquery_daily_query_mib" {
  description = "Most query bytes (MiB) the whole project may process per day: 30 GiB x 31 days stays inside the free 1 TiB a month."
  type        = number
  default     = 30720
}

variable "bigquery_daily_query_mib_per_user" {
  description = "Most query bytes (MiB) any one identity may process per day, so the public API can't starve the nightly build."
  type        = number
  default     = 10240
}

variable "ai_overviews_per_run" {
  description = "Most Finnish overviews the ai-overviews job translates per run (the brief's per-run cap on AI calls)."
  type        = number
  default     = 50
}

variable "embedding_endpoint" {
  description = "Vertex AI embedding model behind ai.embedding_model (dbt's embedding_endpoint must match)."
  type        = string
  default     = "gemini-embedding-001"
}
