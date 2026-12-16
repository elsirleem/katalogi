variable "project_id" {
  description = "GCP project that owns the topic."
  type        = string
}

variable "topic_name" {
  description = "Topic name."
  type        = string
}

variable "message_retention_duration" {
  description = "How long the topic keeps published messages, so a subscription can replay them."
  type        = string
  default     = "86400s"
}

variable "bigquery_subscription" {
  description = <<-EOT
    Optional subscription that writes every message straight into a BigQuery table.
    The table must have the Pub/Sub metadata columns (subscription_name, message_id,
    publish_time, data, attributes).
  EOT
  type = object({
    name       = string
    dataset_id = string
    table_id   = string
  })
  default = null
}

variable "push_subscription" {
  description = <<-EOT
    Optional push subscription: Pub/Sub POSTs each message to `endpoint`, signed with an OIDC
    token for `service_account_email` (which needs permission to call the endpoint, e.g.
    roles/run.invoker). For Cloud Run, set `audience` to the service URL.
  EOT
  type = object({
    name                  = string
    endpoint              = string
    service_account_email = string
    audience              = string
    ack_deadline_seconds  = optional(number, 30)
  })
  default = null
}

variable "labels" {
  description = "Labels applied to the topic and subscription."
  type        = map(string)
  default     = {}
}
