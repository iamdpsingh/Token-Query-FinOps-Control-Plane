resource "google_cloud_run_v2_service" "aegis_control_plane" {
  name     = "aegis-finops-control-plane-${var.environment}"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  labels   = local.common_labels

  template {
    service_account = google_service_account.aegis_runtime.email

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8000
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "CLOUD_PROVIDER"
        value = "gcp"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "BQ_DATASET"
        value = google_bigquery_dataset.finops_ledger.dataset_id
      }
      env {
        name  = "PUBSUB_LEDGER_TOPIC"
        value = google_pubsub_topic.ledger_events.name
      }
      env {
        name  = "REDIS_HOST"
        value = google_redis_instance.finops_budgets.host
      }
      env {
        name = "ADMIN_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.admin_api_key.secret_id
            version = "latest"
          }
        }
      }

      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }

      startup_probe {
        http_get {
          path = "/readyz"
        }
      }
    }
  }
}
