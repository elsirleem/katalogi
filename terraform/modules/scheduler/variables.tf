variable "project_id" {
  description = "GCP project for the workflow and its trigger."
  type        = string
}

variable "region" {
  description = "Region for the workflow, and for the Cloud Scheduler job unless scheduler_region is set."
  type        = string
}

variable "scheduler_region" {
  description = "Region for the Cloud Scheduler job, when Scheduler isn't offered in `region` (e.g. europe-north1)."
  type        = string
  default     = null
}

variable "name" {
  description = "Name of the workflow and of the scheduler job."
  type        = string
}

variable "description" {
  description = "What the workflow does."
  type        = string
  default     = ""
}

variable "workflow_source" {
  description = "Workflow definition (YAML)."
  type        = string
}

variable "workflow_service_account_email" {
  description = "Identity the workflow runs as: it needs permission for every call its steps make."
  type        = string
}

variable "schedule" {
  description = "When to start the workflow, as a cron expression."
  type        = string
}

variable "time_zone" {
  description = "Time zone the schedule is in."
  type        = string
  default     = "Etc/UTC"
}

variable "argument" {
  description = "Argument passed to every scheduled execution (the workflow's `args`)."
  type        = any
  default     = {}
}

variable "scheduler_service_account_email" {
  description = "Identity Cloud Scheduler uses to start executions. Gets roles/workflows.invoker."
  type        = string
}

variable "labels" {
  description = "Labels on the workflow."
  type        = map(string)
  default     = {}
}
