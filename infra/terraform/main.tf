locals {
  common_labels = {
    app         = "ngo-supply-agent"
    environment = var.environment
    managed_by  = "terraform"
  }

  required_apis = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudtrace.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "secretmanager.googleapis.com",
    "sts.googleapis.com",
    "telemetry.googleapis.com",
  ])
}

resource "google_project_service" "enabled_apis" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# ==============================================================================
# 1. Least-Privilege Service Account for Vertex AI Agent Runtime
# ==============================================================================
resource "google_service_account" "agent_runtime" {
  account_id   = "ngo-supply-rt-${var.environment}"
  display_name = "NGO Supply Finder Agent Runtime (${var.environment})"
  description  = "Dedicated runtime identity for Vertex AI Agent Runtime with scoped BigQuery, Secret Manager, and Telemetry access."
  depends_on   = [google_project_service.enabled_apis]
}

locals {
  runtime_project_roles = toset([
    "roles/aiplatform.user",
    "roles/bigquery.jobUser",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/telemetry.writer",
  ])
}

resource "google_project_iam_member" "agent_runtime_roles" {
  for_each = local.runtime_project_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# ==============================================================================
# 2. BigQuery Dataset & Least-Privilege Dataset-Level Read Access
# ==============================================================================
resource "google_bigquery_dataset" "ngo_supply_registry" {
  dataset_id                 = var.bq_dataset_id
  friendly_name              = "NGO Supply Registry (${var.environment})"
  description                = "Trusted relief vendors, bulk catalog pricing, audits, and regional price benchmarks."
  location                   = var.bq_location
  delete_contents_on_destroy = var.environment != "prod"
  labels                     = local.common_labels
  depends_on                 = [google_project_service.enabled_apis]
}

resource "google_bigquery_dataset_iam_member" "runtime_bq_viewer" {
  dataset_id = google_bigquery_dataset.ngo_supply_registry.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# ==============================================================================
# 3. Secret Manager for Google Maps Platform API Key
# ==============================================================================
resource "google_secret_manager_secret" "maps_api_key" {
  secret_id = "ngo-supply-maps-api-key-${var.environment}"
  labels    = local.common_labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.enabled_apis]
}

resource "google_secret_manager_secret_iam_member" "runtime_maps_secret_accessor" {
  secret_id = google_secret_manager_secret.maps_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.agent_runtime.email}"
}

# ==============================================================================
# 4. Artifact Registry & Staging Bucket for Agent Runtime Deployments
# ==============================================================================
resource "google_artifact_registry_repository" "agent_images" {
  location      = var.region
  repository_id = "ngo-supply-agent-${var.environment}"
  description   = "Container images and source packages for NGO Supply Finder Agent Runtime."
  format        = "DOCKER"
  labels        = local.common_labels
  depends_on    = [google_project_service.enabled_apis]
}

resource "google_storage_bucket" "agent_staging" {
  name                        = "${var.project_id}-ngo-agent-staging-${var.environment}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.environment != "prod"
  labels                      = local.common_labels

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }
}

# ==============================================================================
# 5. Workload Identity Federation (Keyless GitHub Actions CI/CD)
# ==============================================================================
resource "google_iam_workload_identity_pool" "github_pool" {
  workload_identity_pool_id = "github-ngo-agent-${var.environment}"
  display_name              = "GitHub Actions Pool (${var.environment})"
  description               = "OIDC Workload Identity Pool for keyless CI/CD from GitHub Actions."
  depends_on                = [google_project_service.enabled_apis]
}

resource "google_iam_workload_identity_pool_provider" "github_provider" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_pool.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC Provider"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.actor"      = "assertion.actor"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  attribute_condition = "assertion.repository == '${var.github_repository}'"
}

resource "google_service_account" "github_deployer" {
  account_id   = "ngo-supply-ci-${var.environment}"
  display_name = "NGO Supply Agent GitHub Actions Deployer (${var.environment})"
}

resource "google_service_account_iam_member" "github_wif_binding" {
  service_account_id = google_service_account.github_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github_pool.name}/attribute.repository/${var.github_repository}"
}

locals {
  deployer_roles = toset([
    "roles/aiplatform.admin",
    "roles/artifactregistry.writer",
    "roles/cloudbuild.builds.editor",
    "roles/storage.objectAdmin",
  ])
}

resource "google_project_iam_member" "github_deployer_roles" {
  for_each = local.deployer_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.github_deployer.email}"
}

resource "google_service_account_iam_member" "deployer_act_as_runtime" {
  service_account_id = google_service_account.agent_runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.github_deployer.email}"
}
