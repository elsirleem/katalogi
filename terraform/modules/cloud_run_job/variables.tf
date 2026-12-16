variable "project_id" {
  description = "GCP project for the job."
  type        = string
}

variable "region" {
  description = "Region the job runs in."
  type        = string
}

variable "name" {
  description = "Job name."
  type        = string
}

variable "image" {
  description = "Image for the first deploy. Later images come from the deploy workflow and are ignored here."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/job:latest"
}

variable "command" {
  description = "Container entrypoint, overriding the image's."
  type        = list(string)
  default     = null
}

variable "args" {
  description = "Default arguments. A workflow can override them per execution."
  type        = list(string)
  default     = []
}

variable "service_account_email" {
  description = "Identity the job runs as. Give each job its own, with only the roles it needs."
  type        = string
}

variable "env" {
  description = "Plain environment variables."
  type        = map(string)
  default     = {}
}

variable "secret_env" {
  description = "Environment variables read from Secret Manager at start: variable name => secret id (latest version)."
  type        = map(string)
  default     = {}
}

variable "cpu" {
  description = "vCPUs per task."
  type        = string
  default     = "1"
}

variable "memory" {
  description = "Memory per task. Files written to disk count against it."
  type        = string
  default     = "512Mi"
}

variable "timeout" {
  description = "Maximum run time of one attempt."
  type        = string
  default     = "3600s"
}

variable "max_retries" {
  description = "Retries of a failed task before the execution fails."
  type        = number
  default     = 1
}

variable "iam" {
  description = "Job-level IAM: role => members, e.g. who may run or deploy it."
  type        = map(list(string))
  default     = {}
}

variable "labels" {
  description = "Labels on the job and its executions."
  type        = map(string)
  default     = {}
}
