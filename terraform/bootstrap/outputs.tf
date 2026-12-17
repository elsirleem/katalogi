output "state_bucket" {
  description = "Bucket holding Terraform state for every stack."
  value       = module.state_bucket.name
}

output "workload_identity_provider" {
  description = "Full provider name for google-github-actions/auth (GitHub variable GCP_WIF_PROVIDER)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "ci_terraform_plan_service_account" {
  description = "Service account CI impersonates for terraform plan (GitHub variable GCP_TF_PLAN_SA)."
  value       = google_service_account.ci_terraform_plan.email
}

output "ci_deploy_service_account" {
  description = "Service account the deploy workflow impersonates (GitHub variable GCP_DEPLOY_SA)."
  value       = google_service_account.ci_deploy.email
}

output "budget_topic" {
  description = "Topic the budget publishes its status to (dev's budget-guard subscribes)."
  value       = google_pubsub_topic.budget.id
}

output "budget_id" {
  description = "Billing budget resource name."
  value       = module.budget.budget_id
}
