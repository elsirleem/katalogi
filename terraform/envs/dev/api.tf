# The public API (Phase 4, ADR-0009). The same image as the jobs: its default start command
# serves katalogi.api.app (see Dockerfile). The deploy workflow rolls out new images.

# The key clients send in X-API-Key. Generated here and written straight to Secret Manager,
# so it is in neither the plan nor the state (like the Mongo password, ADR-0008). Raise
# api_key_version to rotate it. Read it with:
#   gcloud secrets versions access latest --secret=api-key --project=<project>
ephemeral "random_password" "api_key" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret_version" "api_key" {
  secret                 = module.secrets.secret_ids["api-key"]
  secret_data_wo         = ephemeral.random_password.api_key.result
  secret_data_wo_version = tostring(var.api_key_version)
}

module "api" {
  source = "../../modules/cloud_run_service"

  project_id            = var.project_id
  region                = var.region
  name                  = "api"
  service_account_email = google_service_account.workload["katalogi-api"].email
  ingress               = "INGRESS_TRAFFIC_ALL"
  max_instances         = var.api_max_instances # caps the bill if someone floods the URL
  labels                = local.labels

  # GCP_* for semantic search (BigQuery); the daily query quota caps it (ai.tf).
  env        = { LOG_FORMAT = "json", GCP_PROJECT_ID = var.project_id, GCP_LOCATION = var.region }
  secret_env = { MONGO_URI = "mongo-uri", API_KEY = "api-key" }

  iam = {
    # Anyone may reach the service; the app itself requires the API key on every data
    # endpoint. Callers are apps, not Google identities (ADR-0009).
    "roles/run.invoker"   = ["allUsers"]
    "roles/run.developer" = [local.deployer]
  }

  # A revision can't start without its secrets.
  depends_on = [module.atlas, google_secret_manager_secret_version.api_key]
}
