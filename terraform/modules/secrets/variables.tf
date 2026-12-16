variable "project_id" {
  description = "GCP project that owns the secrets."
  type        = string
}

variable "secrets" {
  description = <<-EOT
    Secrets to create, keyed by secret id. Terraform creates only the empty secret and its
    access grants; values are added outside Terraform so they never land in state:
      gcloud secrets versions add <id> --data-file=-
  EOT
  type = map(object({
    description = optional(string, "")
    accessors   = optional(list(string), []) # IAM members, e.g. "serviceAccount:x@y.iam.gserviceaccount.com"
  }))
}

variable "replica_location" {
  description = "Region the secret payloads are stored in."
  type        = string
}

variable "labels" {
  description = "Labels applied to every secret."
  type        = map(string)
  default     = {}
}
