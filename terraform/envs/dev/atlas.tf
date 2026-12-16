# --- Serving store: MongoDB Atlas (ADR-0008) --------------------------------------

module "atlas" {
  source = "../../modules/mongodb_atlas"

  org_id        = var.atlas_org_id
  project_name  = var.project_id
  cluster_name  = "katalogi"
  region_name   = var.atlas_region
  access_cidrs  = ["0.0.0.0/0"] # Cloud Run egress has no fixed IP; see ADR-0008
  uri_secret_id = module.secrets.secret_ids["mongo-uri"]
}
