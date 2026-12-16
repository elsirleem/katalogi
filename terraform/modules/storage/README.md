# Module: storage

A private GCS bucket. Access is controlled only through IAM (uniform bucket-level access), it
can never be made public (`public_access_prevention = "enforced"`), and versioning is on by
default so an overwritten or deleted object can be recovered.

Used for the Terraform state bucket (bootstrap) and the raw zone (`envs/dev`).

## Usage

```hcl
module "raw_bucket" {
  source = "../../modules/storage"

  project_id                        = var.project_id
  name                              = "${var.project_id}-raw"
  location                          = var.region
  force_destroy                     = true # dev only
  noncurrent_version_retention_days = 30
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project that owns the bucket |
| `name` | `string` | | Globally unique bucket name |
| `location` | `string` | | Bucket location, e.g. `europe-north1` |
| `force_destroy` | `bool` | `false` | Let `terraform destroy` delete the bucket even when it holds objects. Dev only. |
| `versioning` | `bool` | `true` | Keep previous versions of overwritten or deleted objects |
| `noncurrent_version_retention_days` | `number` | `30` | Delete previous versions after this many days (only when versioning is on) |
| `labels` | `map(string)` | `{}` | Labels applied to the bucket |

## Outputs

| Name | Description |
|---|---|
| `name` | Bucket name |
| `url` | `gs://` URL of the bucket |
