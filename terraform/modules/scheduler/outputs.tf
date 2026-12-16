output "workflow_id" {
  description = "Full workflow id."
  value       = google_workflows_workflow.this.id
}

output "workflow_name" {
  description = "Workflow name."
  value       = google_workflows_workflow.this.name
}

output "scheduler_job_name" {
  description = "Cloud Scheduler job name."
  value       = google_cloud_scheduler_job.this.name
}
