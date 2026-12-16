variable "project_id" {
  description = "GCP project that owns the datasets."
  type        = string
}

variable "location" {
  description = "Dataset location, e.g. europe-north1. Cannot change after creation."
  type        = string
}

variable "datasets" {
  description = "Datasets to create, keyed by dataset id."
  type = map(object({
    description = string
  }))
}

variable "delete_contents_on_destroy" {
  description = "Let `terraform destroy` delete datasets that still contain tables. Dev only."
  type        = bool
  default     = false
}

variable "labels" {
  description = "Labels applied to every dataset."
  type        = map(string)
  default     = {}
}
