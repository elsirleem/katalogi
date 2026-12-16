output "raw_bucket" {
  description = "Bucket for raw source files."
  value       = module.raw_bucket.name
}

output "bigquery_datasets" {
  description = "Dataset ids by layer."
  value       = module.bigquery.dataset_ids
}

output "title_changed_topic" {
  description = "Topic ingest jobs publish title-changed events to."
  value       = module.title_changed.topic_id
}

output "secret_ids" {
  description = "Secret Manager secrets, by id."
  value       = module.secrets.secret_ids
}
