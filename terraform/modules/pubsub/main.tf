resource "google_pubsub_topic" "this" {
  project                    = var.project_id
  name                       = var.topic_name
  message_retention_duration = var.message_retention_duration
  labels                     = var.labels
}

# The Pub/Sub service agent writes to BigQuery; make sure it exists before granting it access.
resource "google_project_service_identity" "pubsub" {
  count    = var.bigquery_subscription == null ? 0 : 1
  provider = google-beta
  project  = var.project_id
  service  = "pubsub.googleapis.com"
}

resource "google_bigquery_table_iam_member" "pubsub_writer" {
  count      = var.bigquery_subscription == null ? 0 : 1
  project    = var.project_id
  dataset_id = var.bigquery_subscription.dataset_id
  table_id   = var.bigquery_subscription.table_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_project_service_identity.pubsub[0].email}"
}

resource "google_pubsub_subscription" "bigquery" {
  count   = var.bigquery_subscription == null ? 0 : 1
  project = var.project_id
  name    = var.bigquery_subscription.name
  topic   = google_pubsub_topic.this.id
  labels  = var.labels

  bigquery_config {
    table          = "${var.project_id}.${var.bigquery_subscription.dataset_id}.${var.bigquery_subscription.table_id}"
    write_metadata = true
  }

  expiration_policy {
    ttl = "" # never expire, even when idle
  }

  depends_on = [google_bigquery_table_iam_member.pubsub_writer]
}
