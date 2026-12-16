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

variable "atlas_region" {
  description = "Atlas name of the Google Cloud region for the cluster."
  type        = string
  default     = "EUROPE_NORTH_1"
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
