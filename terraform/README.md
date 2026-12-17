# Terraform

All infrastructure for Katalogi: GCP (region `europe-north1`) and the MongoDB Atlas serving
store. The reasoning behind this layout is in [ADR-0006](../docs/adr/0006-terraform-layout-and-ci.md).

```
terraform/
├── bootstrap/   # once per GCP project, applied by a person, never destroyed
├── envs/dev/    # the dev environment: built and torn down freely
└── modules/     # reusable building blocks, each with its own README
```

| Root | What it holds | State |
|---|---|---|
| `bootstrap/` | Terraform state bucket, Workload Identity Federation for GitHub Actions, the read-only CI service account, the deploy service account (usable only by `deploy.yml` on `main`), the €10/month billing budget and the `budget-notifications` topic it publishes to | `gs://katalogi-dev-tfstate/bootstrap` |
| `envs/dev/` | Raw-zone bucket; BigQuery datasets and raw tables; the `title-changed` topic with its BigQuery and push subscriptions; Secret Manager secrets; Artifact Registry; one service account per workload; the Cloud Run jobs (`ingest-*`, `ai-overviews`, `transform`, `publish`), the `serving-sync` service and the public `api` service with its generated API key; the `daily-pipeline` workflow and its schedule; the AI pieces in `ai.tf` (the Vertex AI connection, the embedding model, BigQuery's daily query caps); the budget kill switch in `budget_guard.tf` (the `budget-guard` service and a custom role that may only edit the API's IAM policy); the alerts in `monitoring.tf` (five alert policies and the `alerts` topic they publish to); the MongoDB Atlas project and cluster | `gs://katalogi-dev-tfstate/envs/dev` |

| Module | Creates |
|---|---|
| [`storage`](modules/storage/README.md) | A private, versioned GCS bucket |
| [`bigquery`](modules/bigquery/README.md) | A set of BigQuery datasets |
| [`pubsub`](modules/pubsub/README.md) | A topic, optionally with a subscription that writes into BigQuery |
| [`secrets`](modules/secrets/README.md) | Empty Secret Manager secrets and who may read them |
| [`budget`](modules/budget/README.md) | A monthly billing budget with email alerts, optionally publishing to a Pub/Sub topic |
| [`cloud_run_job`](modules/cloud_run_job/README.md) | A Cloud Run job whose image CI deploys |
| [`cloud_run_service`](modules/cloud_run_service/README.md) | A Cloud Run service whose image CI deploys |
| [`scheduler`](modules/scheduler/README.md) | A Workflows workflow and the Cloud Scheduler job that starts it |
| [`mongodb_atlas`](modules/mongodb_atlas/README.md) | An Atlas project, cluster and user, with the connection string in Secret Manager |

## First-time setup (once per GCP project)

You need `gcloud`, `gh` and Terraform ≥ 1.11, and you need to be Owner of the project and a Billing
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
   gh variable set GCP_DEPLOY_SA    --body "$(terraform output -raw ci_deploy_service_account)"
   ```
6. **Create two MongoDB Atlas service accounts** (Atlas > your organization > Identity & Access >
   Applications > Add new Service Account), and note the organization id (Organization
   Settings). First, in Organization Settings, turn off **Require IP Access List for the Atlas
   Administration API**: GitHub's runners have no fixed IP, so CI plans would get a 403
   ([ADR-0008](../docs/adr/0008-mongodb-atlas-access.md)). Leave each account's API access list
   empty.
   - one with **Organization Project Creator**, for applying. Put its client id and secret in
     `.env` (`MONGODB_ATLAS_ORG_ID`, `MONGODB_ATLAS_CLIENT_ID`, `MONGODB_ATLAS_CLIENT_SECRET`);
   - one with **Organization Read Only**, for CI plans. It goes into GitHub as secrets, typed
     at the prompt so the values never appear in a command or a log:
   ```bash
   gh secret set ATLAS_CI_CLIENT_ID
   gh secret set ATLAS_CI_CLIENT_SECRET
   gh variable set ATLAS_ORG_ID --body <organization id>
   ```
7. **Add the TMDB token to Secret Manager** (the only secret value added by hand: the Mongo URI
   is written by Terraform, see below):
   ```bash
   grep '^TMDB_READ_ACCESS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' \
     | gcloud secrets versions add tmdb-read-access-token --data-file=- --project katalogi-dev
   ```
8. **Apply dev, then ship the first images** (Terraform creates the jobs with a placeholder
   image; from then on, every merge to `main` deploys):
   ```bash
   make plan-dev && make apply-dev
   make deploy-dev
   make pipeline-dev     # run the daily pipeline once, now
   ```

## Working on dev

```bash
cp terraform/envs/dev/terraform.tfvars.example terraform/envs/dev/terraform.tfvars
make tf-validate     # fmt check + validate everything, no cloud access
make plan-dev        # plan against the real project, saved to dev.tfplan
make apply-dev       # apply exactly that saved plan, nothing re-planned
set -a && . ./.env && set +a && TF_VAR_atlas_org_id=$MONGODB_ATLAS_ORG_ID \
  terraform -chdir=terraform/envs/dev destroy   # when idle, to keep costs near zero
```

`plan-dev` and `apply-dev` read the Atlas service account from `.env`. `apply-dev` only
applies the plan file `plan-dev` wrote, so what changes is exactly what you reviewed. A plain
`terraform apply` would plan again and could include something you haven't seen.

`destroy` removes everything in dev, including data in the raw bucket and BigQuery (dev is
rebuilt from the sources). It leaves bootstrap alone, so the state bucket, CI access and the
budget survive.

Secret values never land in state. Terraform creates the secrets and their access grants. The
TMDB token is added by hand (step 7). The Mongo connection string is written by the
`mongodb_atlas` module as a write-only argument, with a password that is generated during the
apply and stored nowhere else. Rotate it by raising the module's `password_version`
([ADR-0008](../docs/adr/0008-mongodb-atlas-access.md)). The API key is generated the same way
(`envs/dev/api.tf`); rotate it by raising `api_key_version`, then share the new key with its
callers ([ADR-0009](../docs/adr/0009-api-on-cloud-run.md)).

## CI

[`.github/workflows/terraform.yml`](../.github/workflows/terraform.yml) runs on every pull
request and push to `main` that touches `terraform/`:

- **Terraform validate** runs `make tf-validate`. It needs no cloud access, so it runs on
  pull requests from forks too.
- **Terraform plan (dev)** logs in to GCP through Workload Identity Federation as
  `ci-terraform-plan`, runs `terraform plan` and writes the plan to the job summary.
  The identity is read-only: it can't apply, and it can't take the state lock, so CI plans
  run with `-lock=false`.

Applies are run by a person, after reviewing the plan. The plan job uses the read-only Atlas
service account too, so CI can see Atlas drift but not change Atlas.

[`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) ships code, not
infrastructure: on every merge to `main` that changes the app or dbt, it builds both images,
pushes them to Artifact Registry, rolls them out to the jobs, `serving-sync`, `budget-guard` and the API
([`scripts/deploy.sh`](../scripts/deploy.sh)), then runs the API's tests against dev
(`tests/dev`, read-only). It runs as `ci-deploy`, which GCP only lets this workflow file on
`main` use. That account can push images, update those jobs and services, read the API key
for the tests, and nothing else.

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

Everything here is free tier or close to it at the 3,000-title scope:

- **Cloud Run** jobs run for a few minutes a day; `serving-sync` and the API scale to zero.
  The API is public, so anyone's requests count: the first 2 million a month are free, and
  it runs at most 3 instances ([ADR-0009](../docs/adr/0009-api-on-cloud-run.md)).
- **Workflows and Cloud Scheduler** run one execution a day (both have free tiers).
- **BigQuery** load jobs are free, and queries read well under 1 GB a day. Two quota
  overrides in `envs/dev/ai.tf` cap queries at 30 GiB a day for the project and 10 GiB per
  identity, so even a flood of public semantic searches stays inside the free 1 TiB a month.
- **AI** ([ADR-0010](../docs/adr/0010-ai-features-on-a-free-account.md)): embedding every
  title once cost $0.035, and nightly runs only embed changed titles. Cloud Translation stays
  inside its free 500,000 characters a month: `ai-overviews` stops at 400,000.
- **Atlas M0** is free.
- **Pub/Sub and Cloud Monitoring** carry a few messages a day and five alert policies: inside
  their free tiers.
- **Artifact Registry** keeps 3 images per name, about 1.3 GB in all: cents a month over the
  free 0.5 GB.

The budget emails the billing account's admins at 50%, 90% and 100% of
€10/month, and again when the forecast for the month passes €10. It also publishes the
month's spend to `budget-notifications` several times a day: once it reaches €10,
`budget-guard` makes the API private, and `make plan-dev && make apply-dev` opens it again
([ADR-0011](../docs/adr/0011-limits-alerts-and-the-kill-switch.md)).
