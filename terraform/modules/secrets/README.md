# Module: secrets

Secret Manager secrets and who may read them. Terraform creates only the **empty** secret and
the `roles/secretmanager.secretAccessor` grants. Values are added outside Terraform, so they
never end up in Terraform state or in a plan:

```bash
printf '%s' "$VALUE" | gcloud secrets versions add <secret-id> --data-file=- --project <project>
```

Each secret is stored in a single region (`replica_location`), not replicated automatically.

## Usage

```hcl
module "secrets" {
  source = "../../modules/secrets"

  project_id       = var.project_id
  replica_location = var.region

  secrets = {
    "tmdb-read-access-token" = {
      description = "TMDB API Read Access Token (Bearer)"
      accessors   = ["serviceAccount:ingest-tmdb@my-project.iam.gserviceaccount.com"]
    }
  }
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `project_id` | `string` | | GCP project that owns the secrets |
| `secrets` | `map(object({ description = optional(string, ""), accessors = optional(list(string), []) }))` | | Secrets keyed by secret id. `accessors` are IAM members allowed to read the value. |
| `replica_location` | `string` | | Region the secret payloads are stored in |
| `labels` | `map(string)` | `{}` | Labels applied to every secret |

## Outputs

| Name | Description |
|---|---|
| `secret_ids` | Full secret resource ids, keyed by secret id |
