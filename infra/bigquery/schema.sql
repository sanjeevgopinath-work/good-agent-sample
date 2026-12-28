-- ============================================================================
-- NGO Relief Supply Registry — BigQuery DDL
-- Partitioned and clustered for low-byte-scan cost efficiency under the agent's
-- maximum_bytes_billed guardrail.
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS `${PROJECT_ID}.ngo_supply_registry`
OPTIONS (
  location = 'US',
  description = 'Trusted vendor registry, bulk catalog pricing, audits, and benchmarks for the NGO Supply Finder ADK Agent.'
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.ngo_supply_registry.trusted_vendors` (
  vendor_id STRING NOT NULL,
  vendor_name STRING NOT NULL,
  latitude FLOAT64 NOT NULL,
  longitude FLOAT64 NOT NULL,
  formatted_address STRING NOT NULL,
  city STRING,
  region STRING,
  country_code STRING,
  place_id STRING,
  trust_score FLOAT64 NOT NULL,
  on_time_delivery_rate FLOAT64 NOT NULL,
  verified_ngo_deliveries INT64 NOT NULL DEFAULT 0,
  certifications ARRAY<STRING>,
  is_ngo_empanelled BOOL NOT NULL DEFAULT FALSE,
  is_blacklisted BOOL NOT NULL DEFAULT FALSE,
  is_active BOOL NOT NULL DEFAULT TRUE,
  cold_chain_capable BOOL NOT NULL DEFAULT FALSE,
  contact_phone STRING,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY region, is_blacklisted, trust_score
OPTIONS (
  description = 'Master table of vetted relief supply vendors with trust scores and certifications.'
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.ngo_supply_registry.vendor_catalog_prices` (
  vendor_id STRING NOT NULL,
  category STRING NOT NULL,
  sku_name STRING NOT NULL,
  unit_price_usd FLOAT64 NOT NULL,
  bulk_threshold_units INT64 NOT NULL DEFAULT 100,
  bulk_discount_pct FLOAT64 NOT NULL DEFAULT 0.0,
  available_stock_units INT64 NOT NULL DEFAULT 0,
  lead_time_hours INT64 NOT NULL DEFAULT 24,
  price_effective_date DATE NOT NULL DEFAULT CURRENT_DATE(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY price_effective_date
CLUSTER BY category, vendor_id
OPTIONS (
  description = 'Active supplier SKU pricing, bulk volume discount tiers, and available stock.'
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.ngo_supply_registry.vendor_audits` (
  audit_id STRING NOT NULL,
  vendor_id STRING NOT NULL,
  last_audit_date DATE NOT NULL,
  audit_status STRING NOT NULL,
  defect_rate_pct FLOAT64 NOT NULL,
  avg_ngo_rating FLOAT64 NOT NULL,
  total_audited_orders INT64 NOT NULL,
  recent_incidents ARRAY<STRING>,
  auditor_org STRING,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
PARTITION BY last_audit_date
CLUSTER BY vendor_id
OPTIONS (
  description = 'Historical vendor compliance inspections, defect rates, and NGO delivery incidents.'
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.ngo_supply_registry.regional_price_benchmarks` (
  category STRING NOT NULL,
  region STRING NOT NULL,
  median_unit_price_usd FLOAT64 NOT NULL,
  p25_unit_price_usd FLOAT64 NOT NULL,
  p75_unit_price_usd FLOAT64 NOT NULL,
  sample_size INT64 NOT NULL,
  computed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
CLUSTER BY region, category
OPTIONS (
  description = 'Regional unit-price percentiles used to detect suspiciously cheap / counterfeit anomaly pricing.'
);
