# Module: scheduler

A [Workflows](https://cloud.google.com/workflows/docs/overview) workflow and the
[Cloud Scheduler](https://cloud.google.com/scheduler/docs/overview) job that starts it on a
cron schedule. Katalogi's daily pipeline is one workflow: it runs the Cloud Run jobs in order
(ingest IMDb, Wikidata, TMDB, then dbt, then publish), waits for each, and stops at the first
failure. Why a workflow and not one scheduler job per step: [ADR-0007](../../../docs/adr/0007-orchestration-with-workflows.md).

- The **scheduler's identity** only starts executions (`roles/workflows.invoker`, granted
  here at project level: Workflows has no per-workflow IAM).
- The **workflow's identity** makes the calls its steps make, so it needs the roles for
  those: for Cloud Run jobs, `roles/run.jobsExecutorWithOverrides` on each job, and
  `roles/run.viewer` to wait for executions to finish.
- **The scheduler job can live in another region** (`scheduler_region`): it only sends one
  HTTPS request to start an execution. Cloud Scheduler isn't offered in every region, e.g. not
  in `europe-north1`, where the workflow and the jobs run.
- `argument` is passed to each scheduled execution. Run one by hand, e.g. to backfill a
  date: `gcloud workflows run <name> --location=<region> --data='{"run_date": "2026-12-15"}'`.

## Usage

```hcl
module "daily_pipeline" {
  source = "../../modules/scheduler"

  project_id                      = var.project_id
  region                          = var.region
  name                            = "daily-pipeline"
  workflow_source                 = file("${path.module}/workflows/daily_pipeline.yaml")
  workflow_service_account_email  = google_service_account.workflow.email
  scheduler_service_account_email = google_service_account.scheduler.email
  schedule                        = "0 3 * * *"
  time_zone                       = "Europe/Helsinki"
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project for the workflow and trigger |
| `region` | `string` | | Region for the workflow (and the scheduler job, by default) |
| `scheduler_region` | `string` | `null` | Region for the scheduler job, where Scheduler isn't offered in `region` |
| `name` | `string` | | Name of the workflow and the scheduler job |
| `description` | `string` | `""` | What the workflow does |
| `workflow_source` | `string` | | Workflow definition (YAML) |
| `workflow_service_account_email` | `string` | | Identity the workflow runs as |
| `schedule` | `string` | | Cron expression |
| `time_zone` | `string` | `"Etc/UTC"` | Time zone of the schedule |
| `argument` | `any` | `{}` | Argument for every scheduled execution |
| `scheduler_service_account_email` | `string` | | Identity that starts executions |
| `labels` | `map(string)` | `{}` | Labels on the workflow |

## Outputs

| Name | Description |
|---|---|
| `workflow_id` | Full workflow id |
| `workflow_name` | Workflow name |
| `scheduler_job_name` | Cloud Scheduler job name |
