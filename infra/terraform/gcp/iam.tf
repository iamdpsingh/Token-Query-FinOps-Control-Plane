resource "google_service_account" "aegis_runtime" {
  account_id   = "aegis-finops-runtime-${var.environment}"
  display_name = "Aegis FinOps Control Plane Runtime (${var.environment})"
}

resource "google_project_iam_member" "vertex_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_project_iam_member" "bq_job_user" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_bigquery_dataset_iam_member" "bq_ledger_editor" {
  dataset_id = google_bigquery_dataset.finops_ledger.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_pubsub_topic_iam_member" "ledger_publisher" {
  topic  = google_pubsub_topic.ledger_events.name
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_pubsub_subscription_iam_member" "ledger_subscriber" {
  subscription = google_pubsub_subscription.ledger_worker.name
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "admin_key_accessor" {
  secret_id = google_secret_manager_secret.admin_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.aegis_runtime.email}"
}

resource "google_project_iam_member" "cloudsql_client" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.aegis_runtime.email}"
}
