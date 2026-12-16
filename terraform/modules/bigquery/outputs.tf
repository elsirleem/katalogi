output "dataset_ids" {
  description = "Dataset ids, keyed like the input map."
  value       = { for key, dataset in google_bigquery_dataset.this : key => dataset.dataset_id }
}
