# Phase 6: the budget kill switch (ADR-0011). The billing budget (terraform/bootstrap)
# publishes the month's cost to the budget-notifications topic several times a day. Each
# message is pushed to budget-guard, which makes the public API private once the cost
# reaches var.budget_guard_at of the budget. Opening it again: make plan-dev && make apply-dev.

locals {
  # Created in terraform/bootstrap (output budget_topic), so it outlives dev.
  budget_topic = "projects/${var.project_id}/topics/budget-notifications"
}

# Exactly what the guard does: read and set a Cloud Run service's IAM policy. No predefined
# role is that narrow (run.admin could also redeploy or delete the service).
resource "google_project_iam_custom_role" "api_access_switch" {
  project     = var.project_id
  role_id     = "apiAccessSwitch"
  title       = "Switch off public access to a Cloud Run service"
  description = "Read and set a Cloud Run service's IAM policy: budget-guard (ADR-0011)."
  permissions = ["run.services.getIamPolicy", "run.services.setIamPolicy"]
}

# Granted on the API service only.
resource "google_cloud_run_v2_service_iam_member" "guard_switches_api" {
  project  = var.project_id
  location = var.region
  name     = module.api.name
  role     = google_project_iam_custom_role.api_access_switch.id
  member   = local.sa["budget-guard"]
}

module "budget_guard" {
  source = "../../modules/cloud_run_service"

  project_id            = var.project_id
  region                = var.region
  name                  = "budget-guard"
  service_account_email = google_service_account.workload["budget-guard"].email
  ingress               = "INGRESS_TRAFFIC_INTERNAL_ONLY" # Pub/Sub push counts as internal
  max_instances         = 1
  labels                = local.labels

  # The image's start command serves this app instead of the API (see Dockerfile).
  env = {
    APP_FACTORY          = "katalogi.budget_guard:create_app"
    LOG_FORMAT           = "json"
    BUDGET_GUARD_SERVICE = "projects/${var.project_id}/locations/${var.region}/services/${module.api.name}"
    BUDGET_GUARD_AT      = tostring(var.budget_guard_at)
  }

  iam = {
    "roles/run.invoker"   = [local.sa["pubsub-push"]]
    "roles/run.developer" = [local.deployer]
  }
}

resource "google_pubsub_subscription" "budget_to_guard" {
  project = var.project_id
  name    = "budget-notifications-to-guard"
  topic   = local.budget_topic
  labels  = local.labels

  ack_deadline_seconds       = 60
  message_retention_duration = "86400s"

  push_config {
    push_endpoint = "${module.budget_guard.uri}/budget"
    oidc_token {
      service_account_email = google_service_account.workload["pubsub-push"].email
      audience              = module.budget_guard.uri
    }
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }

  expiration_policy {
    ttl = "" # never expire, even when idle
  }
}
