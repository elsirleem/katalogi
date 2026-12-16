variable "project_id" {
  description = "GCP project that owns the bucket."
  type        = string
}

variable "name" {
  description = "Globally unique bucket name."
  type        = string
}

variable "location" {
  description = "Bucket location, e.g. europe-north1."
  type        = string
}

variable "force_destroy" {
  description = "Let `terraform destroy` delete the bucket even when it holds objects. Dev only."
  type        = bool
  default     = false
}

variable "versioning" {
  description = "Keep previous versions of overwritten or deleted objects."
  type        = bool
  default     = true
}

variable "noncurrent_version_retention_days" {
  description = "Delete previous object versions after this many days (only when versioning is on)."
  type        = number
  default     = 30
}

variable "labels" {
  description = "Labels applied to the bucket."
  type        = map(string)
  default     = {}
}
