output "secret_ids" {
  description = "Full secret resource ids, keyed by secret id."
  value       = { for key, secret in google_secret_manager_secret.this : key => secret.id }
}
