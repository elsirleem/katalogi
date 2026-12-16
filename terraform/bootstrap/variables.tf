variable "project_id" {
  description = "Existing GCP project to bootstrap (created once with gcloud)."
  type        = string
}

variable "region" {
  description = "Default region for regional resources."
  type        = string
  default     = "europe-north1"
}

variable "billing_account_id" {
  description = "Billing account linked to the project, for the budget (XXXXXX-XXXXXX-XXXXXX)."
  type        = string
}

variable "github_repository" {
  description = "GitHub repository allowed to authenticate, as owner/name (for display)."
  type        = string
}

variable "github_repository_id" {
  description = <<-EOT
    Numeric id of that repository (gh api repos/OWNER/NAME --jq .id). Access is tied to
    the id, not the name, so a repository created later under the same name gets nothing.
  EOT
  type        = string
}

variable "monthly_budget" {
  description = "Monthly budget for the whole project, in the billing account's currency."
  type        = number
  default     = 10
}

variable "budget_currency" {
  description = "Billing account currency."
  type        = string
  default     = "EUR"
}
