# Module: bigquery

A set of BigQuery datasets in one location, created from a map. Katalogi uses one dataset per
dbt layer: `raw`, `staging`, `intermediate` and `marts`. Tables are created by dbt and by
the jobs that load data (Phase 3), except where an environment declares one directly, such as
`raw.title_change_events` in `envs/dev`.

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
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project that owns the datasets |
| `location` | `string` | | Dataset location, e.g. `europe-north1`. Can't change after creation. |
| `datasets` | `map(object({ description = string }))` | | Datasets to create, keyed by dataset id |
| `delete_contents_on_destroy` | `bool` | `false` | Let `terraform destroy` delete datasets that still contain tables. Dev only. |
| `labels` | `map(string)` | `{}` | Labels applied to every dataset |

## Outputs

| Name | Description |
|---|---|
| `dataset_ids` | Dataset ids, keyed like the input map |
