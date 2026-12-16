output "project_id" {
  description = "Atlas project id."
  value       = mongodbatlas_project.this.id
}

output "cluster_host" {
  description = "SRV host of the cluster (no credentials)."
  value       = trimprefix(mongodbatlas_advanced_cluster.this.connection_strings.standard_srv, "mongodb+srv://")
}

output "uri_secret_version" {
  description = "Secret Manager version holding the connection string."
  value       = google_secret_manager_secret_version.uri.name
}
