output "cloud_run_service_uri" {
  description = "Internal HTTPS URI of the Aegis Cloud Run v2 control-plane service."
  value       = google_cloud_run_v2_service.aegis_control_plane.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account attached to Aegis Cloud Run."
  value       = google_service_account.aegis_runtime.email
}

output "bigquery_dataset_id" {
  description = "BigQuery dataset ID containing raw_llm_events and raw_sql_events."
  value       = google_bigquery_dataset.finops_ledger.dataset_id
}

output "pubsub_ledger_topic" {
  description = "Pub/Sub topic receiving asynchronous FinOps ledger events."
  value       = google_pubsub_topic.ledger_events.id
}

output "redis_host" {
  description = "Private IP of Cloud Memorystore Redis 7 budget state store."
  value       = google_redis_instance.finops_budgets.host
}
