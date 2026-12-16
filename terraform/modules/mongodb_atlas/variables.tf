variable "org_id" {
  description = "Atlas organization the project is created in."
  type        = string
}

variable "project_name" {
  description = "Atlas project name."
  type        = string
}

variable "cluster_name" {
  description = "Cluster name."
  type        = string
}

variable "instance_size" {
  description = "Cluster tier. M0 is the free tier (one per project, shared hardware)."
  type        = string
  default     = "M0"
}

variable "region_name" {
  description = "Atlas name of the Google Cloud region, e.g. EUROPE_NORTH_1 (Finland) or WESTERN_EUROPE (Belgium)."
  type        = string
}

variable "access_cidrs" {
  description = "Networks allowed to connect. Cloud Run has no fixed egress IP without a NAT, so dev allows all and relies on TLS and a strong generated password (ADR-0008)."
  type        = list(string)
}

variable "username" {
  description = "Database user the workloads connect as."
  type        = string
  default     = "katalogi"
}

variable "database_name" {
  description = "Database the user may read and write."
  type        = string
  default     = "katalogi"
}

variable "password_version" {
  description = "Raise to generate a new password and write it to Atlas and Secret Manager."
  type        = number
  default     = 1
}

variable "uri_secret_id" {
  description = "Secret Manager secret (full id) that gets the connection string as a new version."
  type        = string
}

variable "termination_protection" {
  description = "Block deleting the cluster. Off in dev, so the environment can be destroyed."
  type        = bool
  default     = false
}
