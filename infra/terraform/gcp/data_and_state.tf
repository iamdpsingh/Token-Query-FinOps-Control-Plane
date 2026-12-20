resource "google_secret_manager_secret" "admin_api_key" {
  secret_id = "aegis-admin-api-key-${var.environment}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_sql_database_instance" "finops_postgres" {
  name                = "aegis-finops-pg-${var.environment}"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = var.environment == "prod"

  settings {
    tier              = var.environment == "prod" ? "db-custom-2-7680" : "db-f1-micro"
    availability_type = var.environment == "prod" ? "REGIONAL" : "ZONAL"
    disk_autoresize   = true
    user_labels       = local.common_labels

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = var.environment == "prod"
    }

    ip_configuration {
      ipv4_enabled = false
      ssl_mode     = "ENCRYPTED_ONLY"
    }
  }
}

resource "google_sql_database" "finops_db" {
  name     = "finops"
  instance = google_sql_database_instance.finops_postgres.name
}

resource "google_redis_instance" "finops_budgets" {
  name                    = "aegis-finops-redis-${var.environment}"
  tier                    = var.environment == "prod" ? "STANDARD_HA" : "BASIC"
  memory_size_gb          = var.environment == "prod" ? 2 : 1
  region                  = var.region
  redis_version           = "REDIS_7_2"
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  auth_enabled            = true
  labels                  = local.common_labels
}

resource "google_pubsub_topic" "ledger_dlq" {
  name   = "finops-ledger-dlq-${var.environment}"
  labels = local.common_labels
}

resource "google_pubsub_topic" "ledger_events" {
  name                       = "finops-ledger-events-${var.environment}"
  message_retention_duration = "604800s"
  labels                     = local.common_labels
}

resource "google_pubsub_subscription" "ledger_worker" {
  name  = "finops-ledger-worker-sub-${var.environment}"
  topic = google_pubsub_topic.ledger_events.id

  ack_deadline_seconds       = 30
  message_retention_duration = "604800s"
  retain_acked_messages      = false
  labels                     = local.common_labels

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.ledger_dlq.id
    max_delivery_attempts = 5
  }

  retry_policy {
    minimum_backoff = "5s"
    maximum_backoff = "300s"
  }
}

resource "google_bigquery_dataset" "finops_ledger" {
  dataset_id    = var.bq_dataset_id
  friendly_name = "Aegis FinOps Control Plane Ledger"
  location      = var.region
  labels        = local.common_labels
}

resource "google_bigquery_table" "raw_llm_events" {
  dataset_id          = google_bigquery_dataset.finops_ledger.dataset_id
  table_id            = "raw_llm_events"
  deletion_protection = var.environment == "prod"
  labels              = local.common_labels

  time_partitioning {
    type  = "DAY"
    field = "event_ts"
  }

  clustering = ["tenant_id", "feature_tag", "routed_model"]

  schema = jsonencode([
    { name = "event_id", type = "STRING", mode = "REQUIRED" },
    { name = "request_id", type = "STRING", mode = "REQUIRED" },
    { name = "tenant_id", type = "STRING", mode = "REQUIRED" },
    { name = "feature_tag", type = "STRING", mode = "REQUIRED" },
    { name = "event_ts", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "provider", type = "STRING", mode = "REQUIRED" },
    { name = "requested_model", type = "STRING", mode = "REQUIRED" },
    { name = "routed_model", type = "STRING", mode = "REQUIRED" },
    { name = "route_tier", type = "STRING", mode = "REQUIRED" },
    { name = "cache_status", type = "STRING", mode = "REQUIRED" },
    { name = "input_tokens", type = "INT64", mode = "REQUIRED" },
    { name = "output_tokens", type = "INT64", mode = "REQUIRED" },
    { name = "cached_input_tokens", type = "INT64", mode = "REQUIRED" },
    { name = "reasoning_tokens", type = "INT64", mode = "REQUIRED" },
    { name = "cost_micro_usd", type = "INT64", mode = "REQUIRED" },
    { name = "baseline_micro_usd", type = "INT64", mode = "REQUIRED" },
    { name = "gateway_overhead_ms", type = "FLOAT64", mode = "REQUIRED" },
    { name = "upstream_latency_ms", type = "FLOAT64", mode = "REQUIRED" }
  ])
}

resource "google_bigquery_table" "raw_sql_events" {
  dataset_id          = google_bigquery_dataset.finops_ledger.dataset_id
  table_id            = "raw_sql_events"
  deletion_protection = var.environment == "prod"
  labels              = local.common_labels

  time_partitioning {
    type  = "DAY"
    field = "event_ts"
  }

  clustering = ["tenant_id", "dialect", "verdict"]

  schema = jsonencode([
    { name = "event_id", type = "STRING", mode = "REQUIRED" },
    { name = "request_id", type = "STRING", mode = "REQUIRED" },
    { name = "tenant_id", type = "STRING", mode = "REQUIRED" },
    { name = "feature_tag", type = "STRING", mode = "REQUIRED" },
    { name = "event_ts", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "dialect", type = "STRING", mode = "REQUIRED" },
    { name = "verdict", type = "STRING", mode = "REQUIRED" },
    { name = "primary_rule", type = "STRING", mode = "REQUIRED" },
    { name = "estimated_bytes", type = "INT64", mode = "REQUIRED" },
    { name = "billable_bytes", type = "INT64", mode = "REQUIRED" },
    { name = "estimated_micro_usd", type = "INT64", mode = "REQUIRED" },
    { name = "actual_micro_usd", type = "INT64", mode = "REQUIRED" }
  ])
}
