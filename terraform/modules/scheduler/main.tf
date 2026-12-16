# A workflow (the steps and their order) and the Cloud Scheduler job that starts it.

resource "google_workflows_workflow" "this" {
  project             = var.project_id
  region              = var.region
  name                = var.name
  description         = var.description
  service_account     = var.workflow_service_account_email
  source_contents     = var.workflow_source
  call_log_level      = "LOG_ERRORS_ONLY"
  labels              = var.labels
  deletion_protection = false
}

# The scheduler may sit in another region than the workflow: it only sends one HTTPS request.
resource "google_cloud_scheduler_job" "this" {
  project          = var.project_id
  region           = coalesce(var.scheduler_region, var.region)
  name             = var.name
  description      = "Starts the ${var.name} workflow."
  schedule         = var.schedule
  time_zone        = var.time_zone
  attempt_deadline = "180s" # starting an execution is quick; the workflow runs on its own

  retry_config {
    retry_count = 2
  }

  http_target {
    http_method = "POST"
    uri         = "https://workflowexecutions.googleapis.com/v1/${google_workflows_workflow.this.id}/executions"
    headers     = { "Content-Type" = "application/json" }
    body        = base64encode(jsonencode({ argument = jsonencode(var.argument) }))

    oauth_token {
      service_account_email = var.scheduler_service_account_email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }
}

# Workflows has no per-workflow IAM, so the trigger's identity is granted at project level.
resource "google_project_iam_member" "scheduler_invokes_workflow" {
  project = var.project_id
  role    = "roles/workflows.invoker"
  member  = "serviceAccount:${var.scheduler_service_account_email}"
}
