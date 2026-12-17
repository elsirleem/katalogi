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

output "image_repository" {
  description = "Artifact Registry path images are pushed to (<path>/<image>:<tag>)."
  value       = local.images
}

output "jobs" {
  description = "Cloud Run jobs of the daily pipeline."
  value       = sort([for job in module.job : job.name])
}

output "serving_sync_url" {
  description = "serving-sync URL (internal ingress: reachable by Pub/Sub, not the internet)."
  value       = module.serving_sync.uri
}

output "daily_pipeline_workflow" {
  description = "Workflow that runs the daily pipeline."
  value       = module.daily_pipeline.workflow_name
}

output "atlas_cluster_host" {
  description = "Atlas cluster SRV host (credentials are in the mongo-uri secret)."
  value       = module.atlas.cluster_host
}

output "api_url" {
  description = "Public URL of the API (send the key from the api-key secret in X-API-Key)."
  value       = module.api.uri
}
