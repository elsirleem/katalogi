# Terraform

All GCP infrastructure for Katalogi. Region `europe-north1`. The reasoning behind this layout
is in [ADR-0006](../docs/adr/0006-terraform-layout-and-ci.md).

```
terraform/
├── bootstrap/   # once per GCP project, applied by a person, never destroyed
├── envs/dev/    # the dev environment: built and torn down freely
└── modules/     # reusable building blocks, each with its own README
```

| Root | What it holds | State |
|---|---|---|
| `bootstrap/` | Terraform state bucket, Workload Identity Federation for GitHub Actions, the read-only CI service account, the €10/month billing budget | `gs://katalogi-dev-tfstate/bootstrap` |
| `envs/dev/` | Raw-zone bucket, BigQuery datasets (`raw`, `staging`, `intermediate`, `marts`), the `title-changed` Pub/Sub topic with its BigQuery subscription, Secret Manager secrets | `gs://katalogi-dev-tfstate/envs/dev` |

| Module | Creates |
|---|---|
| [`storage`](modules/storage/README.md) | A private, versioned GCS bucket |
| [`bigquery`](modules/bigquery/README.md) | A set of BigQuery datasets |
| [`pubsub`](modules/pubsub/README.md) | A topic, optionally with a subscription that writes into BigQuery |
| [`secrets`](modules/secrets/README.md) | Empty Secret Manager secrets and who may read them |
| [`budget`](modules/budget/README.md) | A monthly billing budget with email alerts |

## First-time setup (once per GCP project)

You need `gcloud`, `gh` and Terraform ≥ 1.6, and you need to be Owner of the project and a Billing
Account Administrator (or User) on the billing account.

1. **Create the project and link billing.** This is done by hand, not in Terraform: see ADR-0006.
   ```bash
   gcloud projects create katalogi-dev --name="Katalogi dev"
   gcloud billing projects link katalogi-dev --billing-account=XXXXXX-XXXXXX-XXXXXX
   ```
2. **Log in for Terraform**, and enable the two APIs Terraform needs before it can enable
   anything else:
   ```bash
   gcloud auth application-default login
   gcloud auth application-default set-quota-project katalogi-dev
   gcloud services enable cloudresourcemanager.googleapis.com serviceusage.googleapis.com --project katalogi-dev
   ```
3. **Apply bootstrap with local state.** Its state bucket doesn't exist yet, so the GCS
   backend is switched off for the first apply:
   ```bash
   cd terraform/bootstrap
   cp terraform.tfvars.example terraform.tfvars   # fill in; get the repo id with: gh api repos/OWNER/REPO --jq .id
   mv backend.tf backend.tf.off
   terraform init
   terraform plan -out=bootstrap.tfplan
   terraform apply bootstrap.tfplan
   ```
4. **Move bootstrap state into the bucket it just created**, then delete the local copy:
   ```bash
   mv backend.tf.off backend.tf
   terraform init -migrate-state
   terraform plan          # should report "No changes"
   rm terraform.tfstate terraform.tfstate.backup
   ```
5. **Point GitHub Actions at the new identity.** These are repository *variables*, not
   secrets: none of them grants access on its own.
   ```bash
   gh variable set GCP_PROJECT_ID   --body katalogi-dev
   gh variable set GCP_WIF_PROVIDER --body "$(terraform output -raw workload_identity_provider)"
   gh variable set GCP_TF_PLAN_SA   --body "$(terraform output -raw ci_terraform_plan_service_account)"
   ```

## Working on dev

```bash
cp terraform/envs/dev/terraform.tfvars.example terraform/envs/dev/terraform.tfvars
make tf-validate     # fmt check + validate everything, no cloud access
make plan-dev        # plan against the real project
terraform -chdir=terraform/envs/dev apply     # deliberately not a make target
terraform -chdir=terraform/envs/dev destroy   # when idle, to keep costs near zero
```

`destroy` removes everything in dev, including data in the raw bucket and BigQuery (dev is
rebuilt from the sources). It leaves bootstrap alone, so the state bucket, CI access and the
budget survive.

Terraform creates the secrets but never their values, so values never land in state.
Add or rotate a value with:

```bash
printf '%s' "$VALUE" | gcloud secrets versions add tmdb-read-access-token --data-file=- --project katalogi-dev
```

## CI

[`.github/workflows/terraform.yml`](../.github/workflows/terraform.yml) runs on every pull
request and push to `main` that touches `terraform/`:

- **Terraform validate** runs `make tf-validate`. It needs no cloud access, so it runs on
  pull requests from forks too.
- **Terraform plan (dev)** logs in to GCP through Workload Identity Federation as
  `ci-terraform-plan`, runs `terraform plan` and writes the plan to the job summary.
  The identity is read-only: it can't apply, and it can't take the state lock, so CI plans
  run with `-lock=false`.

Applies are run by a person, after reviewing the plan.

## Security

- **No service-account keys.** GitHub's OIDC token is exchanged for a short-lived token.
  Check that no keys exist:
  ```bash
  gcloud iam service-accounts keys list --iam-account=ci-terraform-plan@katalogi-dev.iam.gserviceaccount.com --managed-by=user
  ```
- The Workload Identity provider accepts tokens from one repository only, matched by its
  numeric id. A repository re-created under the same name gets a new id and is refused.
- The state bucket is versioned, never public (`public_access_prevention = enforced`) and
  can't be deleted while it holds state.
- `*.tfvars`, `*.tfstate` and `*.tfplan` are git-ignored; only `*.tfvars.example` is committed.

## Cost

Everything here is free tier or close to it: a few KB of state, empty datasets, an idle topic,
three secrets. The budget emails the billing account's admins at 50%, 90% and 100% of
€10/month, and again when the forecast for the month passes €10.
