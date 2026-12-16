# Module: bigquery

A set of BigQuery datasets in one location, created from a map, plus any tables whose schema
belongs in infrastructure. Katalogi uses one dataset per dbt layer: `raw`, `staging`,
`intermediate` and `marts`. The raw tables are declared here, so their schema and
partitioning are reviewed like any other infrastructure. Everything after `raw` is built by dbt.

## Usage

```hcl
module "bigquery" {
  source = "../../modules/bigquery"

  project_id                 = var.project_id
  location                   = var.region
  delete_contents_on_destroy = true # dev only

  datasets = {
    raw     = { description = "Source data as received." }
    staging = { description = "Cleaned and typed source tables (dbt staging)." }
  }

  tables = {
    "raw.imdb_title_basics" = {
      description              = "Raw IMDb title basics, one partition per ingest date."
      schema                   = file("${path.module}/schemas/raw/imdb_title_basics.json")
      partition_field          = "ingest_date"
      clustering               = ["tconst"]
      require_partition_filter = true
    }
  }
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project that owns the datasets |
| `location` | `string` | | Dataset location, e.g. `europe-north1`. Can't change after creation. |
| `datasets` | `map(object({ description = string }))` | | Datasets to create, keyed by dataset id |
| `delete_contents_on_destroy` | `bool` | `false` | Let `terraform destroy` delete datasets that still contain tables. Dev only. |
| `tables` | `map(object({ description, schema, partition_field, clustering, require_partition_filter }))` | `{}` | Tables keyed `"<dataset key>.<table id>"`. `schema` is a BigQuery JSON schema. `partition_field` adds daily partitioning; `require_partition_filter` makes every query name its partitions. |
| `table_deletion_protection` | `bool` | `true` | Stop Terraform from deleting tables. Turn off in dev so `terraform destroy` works. |
| `labels` | `map(string)` | `{}` | Labels applied to every dataset |

## Outputs

| Name | Description |
|---|---|
| `dataset_ids` | Dataset ids, keyed like the input map |
| `table_ids` | Table ids, keyed like the `tables` input |
