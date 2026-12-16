output "dataset_ids" {
  description = "Dataset ids, keyed like the input map."
  value       = { for key, dataset in google_bigquery_dataset.this : key => dataset.dataset_id }
}

output "table_ids" {
  description = "Table ids, keyed like the input map."
  value       = { for key, table in google_bigquery_table.this : key => table.table_id }
}
