# Module: cloud_run_job

A [Cloud Run job](https://cloud.google.com/run/docs/create-jobs): a container that runs to
completion and then stops, so it costs nothing between runs. Katalogi runs each pipeline step
(the three ingests, dbt, publish) as one job, started by the daily workflow.

- **Images are deployed by CI, not Terraform.** The first apply uses a placeholder image, and
  the image is in `ignore_changes`: the deploy workflow builds and rolls out new images on
  merge, and a later apply doesn't roll them back.
- **Secrets are read at start** from Secret Manager (`secret_env`), so no secret value is in
  the job definition or in Terraform state. The job's service account needs
  `roles/secretmanager.secretAccessor` on each one.
- **Job-level IAM** (`iam`) grants who may run the job (e.g. the workflow's identity) or deploy
  it (the CI identity), on this job only.

## Usage

```hcl
module "ingest_tmdb" {
  source = "../../modules/cloud_run_job"

  project_id            = var.project_id
  region                = var.region
  name                  = "ingest-tmdb"
  command               = ["katalogi"]
  args                  = ["ingest-tmdb"]
  service_account_email = google_service_account.workload["ingest-tmdb"].email
  memory                = "1Gi"

  env        = { STORAGE_BACKEND = "gcp" }
  secret_env = { TMDB_READ_ACCESS_TOKEN = "tmdb-read-access-token" }

  iam = { "roles/run.jobsExecutorWithOverrides" = [google_service_account.workflow.member] }
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project for the job |
| `region` | `string` | | Region the job runs in |
| `name` | `string` | | Job name |
| `image` | `string` | Google's sample job image | Image for the first deploy only (later ones are ignored) |
| `command` | `list(string)` | `null` | Container entrypoint, overriding the image's |
| `args` | `list(string)` | `[]` | Default arguments; a workflow can override them per execution |
| `service_account_email` | `string` | | Identity the job runs as |
| `env` | `map(string)` | `{}` | Plain environment variables |
| `secret_env` | `map(string)` | `{}` | Variable name => Secret Manager secret id, read at start |
| `cpu` | `string` | `"1"` | vCPUs per task |
| `memory` | `string` | `"512Mi"` | Memory per task (files written to disk count against it) |
| `timeout` | `string` | `"3600s"` | Maximum run time of one attempt |
| `max_retries` | `number` | `1` | Retries of a failed task |
| `iam` | `map(list(string))` | `{}` | Job-level IAM, role => members |
| `labels` | `map(string)` | `{}` | Labels on the job and its executions |

## Outputs

| Name | Description |
|---|---|
| `name` | Job name |
| `id` | Full job id |
