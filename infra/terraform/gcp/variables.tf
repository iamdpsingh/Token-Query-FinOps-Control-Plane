variable "project_id" {
  description = "GCP Project ID hosting Aegis Token & Query FinOps Control Plane."
  type        = string
}

variable "region" {
  description = "Primary GCP region for Cloud Run, Cloud SQL, Memorystore, and Vertex AI."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, prod)."
  type        = string
  default     = "prod"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of dev, staging, or prod."
  }
}

variable "container_image" {
  description = "Artifact Registry container image digest for the Aegis FastAPI service."
  type        = string
  default     = "us-central1-docker.pkg.dev/example/aegis/control-plane:latest"
}

variable "min_instances" {
  description = "Minimum Cloud Run instances to eliminate cold starts."
  type        = number
  default     = 1
}

variable "max_instances" {
  description = "Maximum Cloud Run horizontal autoscaling instances."
  type        = number
  default     = 20
}

variable "bq_dataset_id" {
  description = "BigQuery dataset ID for immutable FinOps ledger and dbt marts."
  type        = string
  default     = "finops_ledger"
}
