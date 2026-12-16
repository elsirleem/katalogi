# Module: cloud_run_service

A [Cloud Run service](https://cloud.google.com/run/docs/overview/what-is-cloud-run): an HTTP
container that scales with traffic, down to zero when idle. Katalogi runs `serving-sync` (the
Pub/Sub push endpoint) on it, and the API in Phase 4.

- **Images are deployed by CI, not Terraform**: the first apply uses a placeholder, and the
  image is in `ignore_changes`, as in [cloud_run_job](../cloud_run_job/README.md).
- **Network and IAM both gate access.** `ingress` decides who can reach the service
  (`INGRESS_TRAFFIC_INTERNAL_ONLY` by default: the project's VPC and Google services such as
  Pub/Sub push); `iam` decides who may call it (`roles/run.invoker`).
- **Billed only while handling requests** (`cpu_idle`), with `max_instances` as a cost cap.

## Usage

```hcl
module "serving_sync" {
  source = "../../modules/cloud_run_service"

  project_id            = var.project_id
  region                = var.region
  name                  = "serving-sync"
  service_account_email = google_service_account.workload["serving-sync"].email
  secret_env            = { MONGO_URI = "mongo-uri" }

  iam = { "roles/run.invoker" = [google_service_account.pubsub_push.member] }
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project for the service |
| `region` | `string` | | Region the service runs in |
| `name` | `string` | | Service name |
| `image` | `string` | Google's sample image | Image for the first deploy only (later ones are ignored) |
| `command` | `list(string)` | `null` | Container entrypoint, overriding the image's |
| `args` | `list(string)` | `[]` | Container arguments |
| `port` | `number` | `8080` | Port the container listens on |
| `service_account_email` | `string` | | Identity the service runs as |
| `ingress` | `string` | `"INGRESS_TRAFFIC_INTERNAL_ONLY"` | Who can reach the service over the network |
| `env` | `map(string)` | `{}` | Plain environment variables |
| `secret_env` | `map(string)` | `{}` | Variable name => Secret Manager secret id, read at start |
| `cpu` | `string` | `"1"` | vCPUs per instance |
| `memory` | `string` | `"512Mi"` | Memory per instance |
| `concurrency` | `number` | `20` | Requests one instance handles at once |
| `request_timeout` | `string` | `"60s"` | Maximum time to answer one request |
| `min_instances` | `number` | `0` | Instances kept warm (0 = scale to zero) |
| `max_instances` | `number` | `2` | Upper bound on instances (a cost cap) |
| `iam` | `map(list(string))` | `{}` | Service-level IAM, role => members |
| `labels` | `map(string)` | `{}` | Labels on the service and its revisions |

## Outputs

| Name | Description |
|---|---|
| `name` | Service name |
| `uri` | HTTPS URL of the service |
