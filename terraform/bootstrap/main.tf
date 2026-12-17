# Things every environment depends on and that should outlive `terraform destroy` of an env:
# the state bucket, keyless GitHub -> GCP auth, the CI identity and the cost guardrail.

locals {
  labels = {
    app        = "katalogi"
    managed_by = "terraform"
    stack      = "bootstrap"
  }

  apis = [
    "billingbudgets.googleapis.com",
    "cloudbilling.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "pubsub.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
  ]

  # Read-only: CI can plan but never change anything. Applies are run by a person.
  ci_plan_project_roles = [
    "roles/viewer",
    "roles/iam.securityReviewer", # read IAM policies on resources, so plans see grants
  ]
}

data "google_project" "this" {
  project_id = var.project_id
}

resource "google_project_service" "apis" {
  for_each = toset(local.apis)

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# --- Terraform state ---------------------------------------------------------

module "state_bucket" {
  source = "../modules/storage"

  project_id                        = var.project_id
  name                              = "${var.project_id}-tfstate"
  location                          = var.region
  force_destroy                     = false # never lose state by accident
  versioning                        = true
  noncurrent_version_retention_days = 90
  labels                            = local.labels

  depends_on = [google_project_service.apis]
}

# --- Keyless auth from GitHub Actions (Workload Identity Federation) ---------

resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  description               = "OIDC tokens from GitHub Actions workflows"

  depends_on = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "katalogi-repo"
  display_name                       = "katalogi repository"

  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository"    = "assertion.repository"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
    "attribute.event_name"    = "assertion.event_name"
    "attribute.workflow_ref"  = "assertion.workflow_ref" # <owner>/<repo>/<workflow file>@<ref>
  }

  # Only tokens from this one repository are accepted at all.
  attribute_condition = "assertion.repository_id == \"${var.github_repository_id}\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

# --- CI identity: terraform plan only ----------------------------------------

resource "google_service_account" "ci_terraform_plan" {
  project      = var.project_id
  account_id   = "ci-terraform-plan"
  display_name = "CI: terraform plan (read-only)"
  description  = "Used by GitHub Actions in ${var.github_repository} to run terraform plan."

  depends_on = [google_project_service.apis] # the IAM API must be on first
}

resource "google_project_iam_member" "ci_terraform_plan" {
  for_each = toset(local.ci_plan_project_roles)

  project = var.project_id
  role    = each.value
  member  = google_service_account.ci_terraform_plan.member
}

# Read state only. CI plans run with -lock=false, so CI never writes to the bucket.
resource "google_storage_bucket_iam_member" "ci_terraform_plan_state" {
  bucket = module.state_bucket.name
  role   = "roles/storage.objectViewer"
  member = google_service_account.ci_terraform_plan.member
}

resource "google_service_account_iam_member" "ci_terraform_plan_wif" {
  service_account_id = google_service_account.ci_terraform_plan.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository_id/${var.github_repository_id}"
}

# --- CI identity: deploy images, from main only -------------------------------

resource "google_service_account" "ci_deploy" {
  project      = var.project_id
  account_id   = "ci-deploy"
  display_name = "CI: deploy images (main only)"
  description  = "Used by the deploy workflow in ${var.github_repository} on pushes to main."

  depends_on = [google_project_service.apis]
}

# Only the deploy workflow, running on main, may act as this account: not a pull request, not
# another workflow, not another branch. Its roles (push images, roll out new revisions of the
# pipeline jobs and services) are granted on those resources, in envs/<env>.
resource "google_service_account_iam_member" "ci_deploy_wif" {
  service_account_id = google_service_account.ci_deploy.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.workflow_ref/${var.github_repository}/.github/workflows/deploy.yml@refs/heads/main"
}

# --- Cost guardrail ---------------------------------------------------------

# The budget's status, several times a day, for automated responses: dev's budget-guard makes
# the public API private once the budget is reached (ADR-0011). Here, not in dev, so the
# budget's wiring survives dev being destroyed. Cloud Billing grants itself publish rights on
# it when the budget is connected.
resource "google_pubsub_topic" "budget" {
  project = var.project_id
  name    = "budget-notifications"

  message_retention_duration = "86400s" # a day: a guard down briefly still gets the last ones

  depends_on = [google_project_service.apis]
}

module "budget" {
  source = "../modules/budget"

  billing_account_id = var.billing_account_id
  project_number     = data.google_project.this.number
  display_name       = "${var.project_id} monthly budget"
  amount             = var.monthly_budget
  currency_code      = var.budget_currency
  thresholds         = [0.5, 0.9, 1.0]
  pubsub_topic       = google_pubsub_topic.budget.id

  depends_on = [google_project_service.apis]
}
