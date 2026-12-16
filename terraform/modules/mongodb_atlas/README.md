# Module: mongodb_atlas

The serving store: a [MongoDB Atlas](https://www.mongodb.com/docs/atlas/) project with one
cluster on Google Cloud (the free M0 tier by default), a database user for the workloads,
and the connection string written to Secret Manager for them to read.

- **The password never touches the plan or the state.** It's an `ephemeral`
  `random_password`, sent to Atlas (`password_wo`) and to Secret Manager (`secret_data_wo`)
  as write-only arguments, in the same apply. To rotate it, raise `password_version`.
- **Network access** is a list of CIDRs. Dev allows `0.0.0.0/0`: Cloud Run has no fixed
  egress IP without a NAT gateway and a paid cluster for peering. Connections still need TLS
  and the generated password. Trade-offs in [ADR-0008](../../../docs/adr/0008-mongodb-atlas-access.md).
- **Least privilege in the database too:** the user has `readWrite` on one database, scoped
  to this one cluster.

Needs Terraform >= 1.11 (write-only arguments) and the `mongodbatlas` provider configured
with an Atlas service account (`MONGODB_ATLAS_CLIENT_ID`, `MONGODB_ATLAS_CLIENT_SECRET`).

## Usage

```hcl
module "atlas" {
  source = "../../modules/mongodb_atlas"

  org_id        = var.atlas_org_id
  project_name  = "katalogi-dev"
  cluster_name  = "katalogi"
  region_name   = "WESTERN_EUROPE"
  access_cidrs  = ["0.0.0.0/0"]
  uri_secret_id = module.secrets.secret_ids["mongo-uri"]
}
```

## Inputs

| Name | Type | Default | Description |
|---|---|---|---|
| `org_id` | `string` | | Atlas organization for the project |
| `project_name` | `string` | | Atlas project name |
| `cluster_name` | `string` | | Cluster name |
| `instance_size` | `string` | `"M0"` | Cluster tier (M0 is free) |
| `region_name` | `string` | | Atlas name of the GCP region, e.g. `WESTERN_EUROPE` (M0 isn't offered in every region) |
| `access_cidrs` | `list(string)` | | Networks allowed to connect |
| `username` | `string` | `"katalogi"` | Database user for the workloads |
| `database_name` | `string` | `"katalogi"` | Database the user may read and write |
| `password_version` | `number` | `1` | Raise to rotate the password |
| `uri_secret_id` | `string` | | Secret that gets the connection string |
| `termination_protection` | `bool` | `false` | Block deleting the cluster |

## Outputs

| Name | Description |
|---|---|
| `project_id` | Atlas project id |
| `cluster_host` | SRV host of the cluster (no credentials) |
| `uri_secret_version` | Secret Manager version holding the connection string |
