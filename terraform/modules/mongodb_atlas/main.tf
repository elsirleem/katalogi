# An Atlas project with one cluster on Google Cloud, an app database user, and the connection
# string in Secret Manager. The password is generated, sent to Atlas and to Secret Manager,
# and never stored: it's ephemeral, and both take it as a write-only argument, so it's not in
# the plan or the state. To rotate it, raise password_version.

resource "mongodbatlas_project" "this" {
  org_id = var.org_id
  name   = var.project_name
}

resource "mongodbatlas_advanced_cluster" "this" {
  project_id                     = mongodbatlas_project.this.id
  name                           = var.cluster_name
  cluster_type                   = "REPLICASET"
  termination_protection_enabled = var.termination_protection

  replication_specs = [{
    region_configs = [{
      provider_name         = var.instance_size == "M0" ? "TENANT" : "GCP"
      backing_provider_name = var.instance_size == "M0" ? "GCP" : null
      region_name           = var.region_name
      priority              = 7
      electable_specs       = { instance_size = var.instance_size }
    }]
  }]
}

resource "mongodbatlas_project_ip_access_list" "this" {
  for_each = toset(var.access_cidrs)

  project_id = mongodbatlas_project.this.id
  cidr_block = each.value
  comment    = "Managed by Terraform"
}

ephemeral "random_password" "app" {
  length  = 40
  special = false # safe in a URI without encoding
}

resource "mongodbatlas_database_user" "app" {
  project_id          = mongodbatlas_project.this.id
  username            = var.username
  auth_database_name  = "admin"
  password_wo         = ephemeral.random_password.app.result
  password_wo_version = var.password_version

  roles {
    role_name     = "readWrite"
    database_name = var.database_name
  }

  scopes {
    name = mongodbatlas_advanced_cluster.this.name
    type = "CLUSTER"
  }
}

resource "google_secret_manager_secret_version" "uri" {
  secret = var.uri_secret_id
  secret_data_wo = format(
    "mongodb+srv://%s:%s@%s/?retryWrites=true&w=majority&appName=katalogi",
    var.username,
    ephemeral.random_password.app.result,
    trimprefix(mongodbatlas_advanced_cluster.this.connection_strings.standard_srv, "mongodb+srv://"),
  )
  secret_data_wo_version = tostring(var.password_version)

  # Written together with the user, so the secret never holds a password Atlas doesn't know.
  depends_on = [mongodbatlas_database_user.app]
}
