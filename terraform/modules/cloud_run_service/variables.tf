variable "project_id" {
  description = "GCP project for the service."
  type        = string
}

variable "region" {
  description = "Region the service runs in."
  type        = string
}

variable "name" {
  description = "Service name."
  type        = string
}

variable "image" {
  description = "Image for the first deploy. Later images come from the deploy workflow and are ignored here."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello:latest"
}

variable "command" {
  description = "Container entrypoint, overriding the image's."
  type        = list(string)
  default     = null
}

variable "args" {
  description = "Container arguments."
  type        = list(string)
  default     = []
}

variable "port" {
  description = "Port the container listens on."
  type        = number
  default     = 8080
}

variable "service_account_email" {
  description = "Identity the service runs as."
  type        = string
}

variable "ingress" {
  description = "Who can reach the service over the network. IAM still decides who may call it."
  type        = string
  default     = "INGRESS_TRAFFIC_INTERNAL_ONLY"
}

variable "env" {
  description = "Plain environment variables."
  type        = map(string)
  default     = {}
}

variable "secret_env" {
  description = "Environment variables read from Secret Manager at start: variable name => secret id (latest version)."
  type        = map(string)
  default     = {}
}

variable "cpu" {
  description = "vCPUs per instance."
  type        = string
  default     = "1"
}

variable "memory" {
  description = "Memory per instance."
  type        = string
  default     = "512Mi"
}

variable "concurrency" {
  description = "Requests one instance handles at once."
  type        = number
  default     = 20
}

variable "request_timeout" {
  description = "Maximum time to answer one request."
  type        = string
  default     = "60s"
}

variable "min_instances" {
  description = "Instances kept warm. 0 scales to zero when idle (no cost, slower first request)."
  type        = number
  default     = 0
}

variable "max_instances" {
  description = "Upper bound on instances, which also caps cost."
  type        = number
  default     = 2
}

variable "iam" {
  description = "Service-level IAM: role => members, e.g. who may invoke or deploy it."
  type        = map(list(string))
  default     = {}
}

variable "labels" {
  description = "Labels on the service and its revisions."
  type        = map(string)
  default     = {}
}
