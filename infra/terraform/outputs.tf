output "agent_runtime_service_account" {
  description = "Least-privilege Service Account email to attach to Vertex AI Agent Runtime."
  value       = google_service_account.agent_runtime.email
}

output "bq_dataset_id" {
  description = "Full BigQuery dataset reference."
  value       = "${var.project_id}.${google_bigquery_dataset.ngo_supply_registry.dataset_id}"
}

output "maps_api_key_secret_id" {
  description = "Secret Manager secret name storing the Google Maps Platform API key."
  value       = google_secret_manager_secret.maps_api_key.id
}

output "staging_bucket_url" {
  description = "GCS staging bucket URI for Agent Runtime deployment artifacts."
  value       = "gs://${google_storage_bucket.agent_staging.name}"
}

output "github_wif_provider" {
  description = "Workload Identity Provider resource name for GitHub Actions `google-github-actions/auth`."
  value       = google_iam_workload_identity_pool_provider.github_provider.name
}

output "github_deployer_service_account" {
  description = "Service Account email impersonated by GitHub Actions workflows."
  value       = google_service_account.github_deployer.email
}
