variable "project_id" {
  description = "GCP project for the dev environment."
  type        = string
}

variable "region" {
  description = "Region for all regional resources and the BigQuery location."
  type        = string
  default     = "europe-north1"
}
