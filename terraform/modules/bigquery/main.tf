resource "google_bigquery_dataset" "this" {
  for_each = var.datasets

  project                    = var.project_id
  dataset_id                 = each.key
  description                = each.value.description
  location                   = var.location
  delete_contents_on_destroy = var.delete_contents_on_destroy
  labels                     = var.labels
}

# Tables keyed "<dataset key>.<table id>". Tables built by dbt are not listed here.
resource "google_bigquery_table" "this" {
  for_each = var.tables

  project                  = var.project_id
  dataset_id               = google_bigquery_dataset.this[split(".", each.key)[0]].dataset_id
  table_id                 = split(".", each.key)[1]
  description              = each.value.description
  schema                   = each.value.schema
  clustering               = length(each.value.clustering) > 0 ? each.value.clustering : null
  require_partition_filter = each.value.require_partition_filter
  deletion_protection      = var.table_deletion_protection
  labels                   = var.labels

  dynamic "time_partitioning" {
    for_each = each.value.partition_field == null ? [] : [each.value.partition_field]
    content {
      type  = "DAY"
      field = time_partitioning.value
    }
  }
}
