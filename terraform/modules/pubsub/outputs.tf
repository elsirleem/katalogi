output "topic_id" {
  description = "Full topic id (projects/<project>/topics/<name>)."
  value       = google_pubsub_topic.this.id
}

output "topic_name" {
  description = "Topic name."
  value       = google_pubsub_topic.this.name
}

output "bigquery_subscription_name" {
  description = "Name of the BigQuery subscription, or null when none was requested."
  value       = one(google_pubsub_subscription.bigquery[*].name)
}

output "push_subscription_name" {
  description = "Name of the push subscription, or null when none was requested."
  value       = one(google_pubsub_subscription.push[*].name)
}
