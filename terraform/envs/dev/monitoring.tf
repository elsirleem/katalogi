# Phase 6: alerts (ADR-0011). Each opens an incident in Cloud Monitoring (Monitoring >
# Alerting), is published to the alerts topic, and emails var.alert_emails, if any.
# Conditions are PromQL over Google's own metrics, so nothing in the app has to report them.
# Every policy says what to do in its documentation, which the incident shows.

data "google_project" "this" {
  project_id = var.project_id
}

# Every alert, opened or closed, as a message kept for a week: `make alerts-dev` lists them,
# and anything (chat, a pager) can subscribe later.
resource "google_pubsub_topic" "alerts" {
  project                    = var.project_id
  name                       = "alerts"
  labels                     = local.labels
  message_retention_duration = "604800s"

  depends_on = [google_project_service.apis]
}

resource "google_pubsub_subscription" "alerts_log" {
  project                    = var.project_id
  name                       = "alerts-log"
  topic                      = google_pubsub_topic.alerts.id
  labels                     = local.labels
  message_retention_duration = "604800s"
  retain_acked_messages      = true # a log: reading it doesn't use it up

  expiration_policy {
    ttl = ""
  }
}

resource "google_monitoring_notification_channel" "pubsub" {
  project      = var.project_id
  display_name = "Katalogi alerts topic"
  type         = "pubsub"
  labels       = { topic = google_pubsub_topic.alerts.id }
}

# Monitoring creates its notification identity with the first Pub/Sub channel, so the grant
# comes after the channel.
resource "google_pubsub_topic_iam_member" "monitoring_publishes_alerts" {
  project = var.project_id
  topic   = google_pubsub_topic.alerts.name
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-monitoring-notification.iam.gserviceaccount.com"

  depends_on = [google_monitoring_notification_channel.pubsub]
}

resource "google_monitoring_notification_channel" "email" {
  for_each = toset(var.alert_emails)

  project      = var.project_id
  display_name = "Katalogi alerts: ${each.value}"
  type         = "email"
  labels       = { email_address = each.value }
}

locals {
  alert_channels = concat(
    [google_monitoring_notification_channel.pubsub.id],
    [for channel in google_monitoring_notification_channel.email : channel.id],
  )

  # Cloud Run services whose 5xx rate is watched.
  watched_services = "api|serving-sync|budget-guard"
}

resource "google_monitoring_alert_policy" "job_failed" {
  project               = var.project_id
  display_name          = "A Cloud Run job failed"
  combiner              = "OR"
  severity              = "ERROR"
  notification_channels = local.alert_channels
  user_labels           = local.labels

  conditions {
    display_name = "A job execution ended without succeeding"
    condition_prometheus_query_language {
      query               = <<-EOT
        sum by (job_name) (increase(run_googleapis_com:job_completed_execution_count{monitored_resource="cloud_run_job", result!="succeeded"}[15m])) > 0
      EOT
      evaluation_interval = "60s"
      duration            = "0s"
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      A Cloud Run job execution failed or was cancelled. If it was part of the daily pipeline, the
      run stopped there and nothing after it ran: Atlas still serves the last good build.

      1. Read the execution's logs: Cloud Run > Jobs > the job > Executions.
      2. Fix the cause, then run the day again: `make pipeline-dev DATE=YYYY-MM-DD`. Every step
         replaces its own data for the date, so there's nothing to clean up first.
    EOT
  }
}

resource "google_monitoring_alert_policy" "pipeline_failed" {
  project               = var.project_id
  display_name          = "The daily pipeline failed"
  combiner              = "OR"
  severity              = "ERROR"
  notification_channels = local.alert_channels
  user_labels           = local.labels

  conditions {
    display_name = "A daily-pipeline execution ended without succeeding"
    condition_prometheus_query_language {
      query               = <<-EOT
        sum by (workflow_id) (increase(workflows_googleapis_com:finished_execution_count{monitored_resource="workflows.googleapis.com/Workflow", workflow_id="${module.daily_pipeline.workflow_name}", status!="SUCCEEDED"}[15m])) > 0
      EOT
      evaluation_interval = "60s"
      duration            = "0s"
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      The daily workflow stopped before publishing. The failed step's job usually has its own
      alert; if not, the workflow itself failed (Workflows > daily-pipeline > Executions).
      Re-run the day once fixed: `make pipeline-dev DATE=YYYY-MM-DD`.
    EOT
  }
}

resource "google_monitoring_alert_policy" "stale_data" {
  project               = var.project_id
  display_name          = "Serving data is over 36 hours old"
  combiner              = "OR"
  severity              = "WARNING"
  notification_channels = local.alert_channels
  user_labels           = local.labels

  # Publishing is the only step that refreshes Atlas in full: no successful publish for 36 h
  # means a missed day, whatever the reason (a failed run, a paused schedule, a stopped
  # billing account).
  conditions {
    display_name = "No successful publish in 36 hours"
    condition_prometheus_query_language {
      query               = <<-EOT
        absent_over_time(run_googleapis_com:job_completed_execution_count{monitored_resource="cloud_run_job", job_name="publish", result="succeeded"}[36h])
      EOT
      evaluation_interval = "300s"
      duration            = "0s"
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      No `publish` has succeeded for 36 hours, so the API serves data more than a day old.
      Check the latest daily-pipeline executions (Workflows) and the Cloud Scheduler job
      `daily-pipeline`. Run today once fixed: `make pipeline-dev`.
    EOT
  }
}

resource "google_monitoring_alert_policy" "service_errors" {
  project               = var.project_id
  display_name          = "Error rate over 5% on a Cloud Run service"
  combiner              = "OR"
  severity              = "ERROR"
  notification_channels = local.alert_channels
  user_labels           = local.labels

  # At least 3 errors too, so one failed request on a quiet service doesn't page anyone.
  conditions {
    display_name = "5xx over 5% of requests, and at least 3, in 5 minutes"
    condition_prometheus_query_language {
      query               = <<-EOT
        (
          sum by (service_name) (rate(run_googleapis_com:request_count{monitored_resource="cloud_run_revision", service_name=~"${local.watched_services}", response_code_class="5xx"}[5m]))
          /
          sum by (service_name) (rate(run_googleapis_com:request_count{monitored_resource="cloud_run_revision", service_name=~"${local.watched_services}"}[5m]))
        ) > 0.05
        and
        sum by (service_name) (increase(run_googleapis_com:request_count{monitored_resource="cloud_run_revision", service_name=~"${local.watched_services}", response_code_class="5xx"}[5m])) >= 3
      EOT
      evaluation_interval = "60s"
      duration            = "0s"
    }
  }

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      A service is failing requests. Read its logs (Cloud Run > the service > Logs) and look
      for `unhandled_error` or `semantic_search_failed`.
      - `api` 503s from `/search/semantic` mean search hit its BigQuery cost caps (ADR-0010):
        it recovers the next day on its own.
      - `serving-sync` and `budget-guard` failures are retried by Pub/Sub.
    EOT
  }
}

resource "google_monitoring_alert_policy" "api_made_private" {
  project               = var.project_id
  display_name          = "budget-guard made the API private"
  combiner              = "OR"
  severity              = "CRITICAL"
  notification_channels = local.alert_channels
  user_labels           = local.labels

  conditions {
    display_name = "budget-guard logged api_made_private"
    condition_matched_log {
      filter = <<-EOT
        resource.type="cloud_run_revision"
        resource.labels.service_name="${module.budget_guard.name}"
        jsonPayload.event="api_made_private"
      EOT
    }
  }

  alert_strategy {
    notification_rate_limit {
      period = "3600s"
    }
    auto_close = "604800s" # a week: it stays open until someone has looked
  }

  documentation {
    mime_type = "text/markdown"
    content   = <<-EOT
      The month's spend reached the budget, so budget-guard removed public access to the API
      (ADR-0011). Callers now get 403 from Google before reaching it.

      1. Find what spent the money: Billing > Reports, grouped by service and SKU.
      2. Fix or cap it. Then open the API again: `make plan-dev` shows the `allUsers` grant
         coming back; `make apply-dev` applies it.
    EOT
  }
}
