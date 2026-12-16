terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Billing budgets and some IAM APIs need a quota project when called with user credentials.
  user_project_override = true
  billing_project       = var.project_id
}
