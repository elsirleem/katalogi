output "name" {
  description = "Job name."
  value       = google_cloud_run_v2_job.this.name
}

output "id" {
  description = "Full job id (projects/<project>/locations/<region>/jobs/<name>)."
  value       = google_cloud_run_v2_job.this.id
}
