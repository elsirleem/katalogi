# Bootstrap creates the state bucket, so its first apply runs with local state.
# After that first apply this backend is added and `terraform init -migrate-state`
# moves the state into the bucket. See terraform/README.md.
terraform {
  backend "gcs" {
    bucket = "katalogi-dev-tfstate"
    prefix = "bootstrap"
  }
}
