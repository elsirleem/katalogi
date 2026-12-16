# ADR-0006: Terraform layout, state and CI permissions

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Phase 2 asks for a `bootstrap/` root (state bucket, Workload Identity Federation, a CI service
account), reusable modules, an `envs/dev` root, a billing budget, and `terraform plan` running
in CI with no JSON keys. The brief doesn't say:

- who creates the GCP project;
- where the budget lives;
- how bootstrap's own state is stored, since bootstrap creates the state bucket;
- what CI is allowed to do beyond `plan`.

The brief's rules also apply: never `apply` or `destroy` without explicit confirmation,
use one service account per workload with only the roles it needs, and `destroy` dev when
it's idle.

## Decision

1. **The project is created by hand with `gcloud`**, then Terraform takes over. Creating
   projects from Terraform needs folder- or organization-level permissions and a
   project-creator identity, which isn't worth it for one project. Two APIs
   (`cloudresourcemanager`, `serviceusage`) are also enabled by hand, because Terraform
   needs them before it can enable anything else.
2. **Two kinds of root.** `bootstrap/` holds what must outlive any environment. It's
   applied by a person and never destroyed. `envs/<env>/` holds everything that can be
   rebuilt from zero.
3. **The budget lives in bootstrap.** Destroying dev to save money must not also delete the
   alert that watches the money. It also needs permissions on the billing account, which
   no environment identity should have.
4. **Bootstrap state starts local and is then migrated** into the bucket it creates
   (`terraform init -migrate-state`). After that, all state is in the versioned GCS bucket
   and nothing important lives only on a laptop.
5. **CI only plans.** `ci-terraform-plan` has `roles/viewer` and `roles/iam.securityReviewer`
   on the project, so plans can read every resource and its IAM policy. It also has
   `roles/storage.objectViewer` on the state bucket. It can't change anything, including
   the state lock, so CI plans run with `-lock=false`. Applies are run by a person after
   reading the plan, which matches the brief's confirmation rule. A separate deploy
   identity for Cloud Run comes in Phase 4.
6. **Workload Identity Federation is limited to one repository, by numeric id.** The provider
   rejects tokens from any other repository, and the service account binding names the same
   id. A deleted repository re-created under the same name gets a new id, so it can't take
   over the binding.
7. **Secret values stay out of Terraform.** Terraform creates the empty secrets and the access
   grants. Values are added with `gcloud secrets versions add`, so they never appear in
   state, plans or CI logs.

## Consequences

- Setting up a new project takes a few manual steps first. They're written down in
  `terraform/README.md`.
- Drift isn't fixed automatically. A plan in CI shows it, and a person applies the fix.
- A plan without the lock can read state halfway through a local apply and show a confusing
  result. With one person applying, this is rare, and a plan changes nothing anyway.
- `roles/viewer` is broader than `plan` needs. It also lets the CI identity read table data
  and bucket objects. That's acceptable here, because the data is public movie metadata and
  only this repository's workflows can use the identity. A custom role listing just the
  `get`/`list` permissions is the next step if anything sensitive lands in the project.
- `terraform destroy` on dev deletes the raw bucket and BigQuery data (`force_destroy`,
  `delete_contents_on_destroy`). That's intended: dev is rebuilt from the sources.
