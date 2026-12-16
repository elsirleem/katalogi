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

variable "tables" {
  description = <<-EOT
    Tables to create, keyed "<dataset key>.<table id>". `schema` is a BigQuery JSON schema.
    `partition_field` adds daily partitioning on that DATE or TIMESTAMP column, and
    `require_partition_filter` makes every query name the partitions it reads.
  EOT
  type = map(object({
    description              = string
    schema                   = string
    partition_field          = optional(string)
    clustering               = optional(list(string), [])
    require_partition_filter = optional(bool, false)
  }))
  default = {}
}

variable "table_deletion_protection" {
  description = "Stop Terraform from deleting tables. Turn off in dev so `terraform destroy` works."
  type        = bool
  default     = true
}
