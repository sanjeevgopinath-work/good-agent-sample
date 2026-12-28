variable "project_id" {
  description = "GCP Project ID hosting the NGO Supply Finder Agent Runtime and BigQuery dataset."
  type        = string
}

variable "region" {
  description = "Primary GCP region for Agent Runtime and Artifact Registry."
  type        = string
  default     = "us-central1"
}

variable "bq_location" {
  description = "BigQuery dataset location (e.g., US, EU, asia-south1)."
  type        = string
  default     = "US"
}

variable "environment" {
  description = "Deployment environment label (staging or prod)."
  type        = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "environment must be either 'staging' or 'prod'."
  }
}

variable "bq_dataset_id" {
  description = "BigQuery dataset ID storing trusted vendors and catalog pricing."
  type        = string
  default     = "ngo_supply_registry"
}

variable "github_repository" {
  description = "GitHub repository in 'owner/repo' format allowed to authenticate via WIF."
  type        = string
  default     = "sanjeevgopinath-work/good-agent-sample"
}

variable "alert_notification_channels" {
  description = "Optional list of Cloud Monitoring notification channel IDs for alert policies."
  type        = list(string)
  default     = []
}
