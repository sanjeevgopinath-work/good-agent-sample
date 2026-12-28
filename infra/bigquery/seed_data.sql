-- ============================================================================
-- Sample Seed Data for NGO Relief Supply Registry (BigQuery)
-- Run after schema.sql to populate sample vendors, catalog prices, audits,
-- and regional price benchmarks.
-- ============================================================================

INSERT INTO `${PROJECT_ID}.ngo_supply_registry.trusted_vendors` (
  vendor_id, vendor_name, latitude, longitude, formatted_address, city, region,
  country_code, place_id, trust_score, on_time_delivery_rate, verified_ngo_deliveries,
  certifications, is_ngo_empanelled, is_blacklisted, is_active, cold_chain_capable, contact_phone
)
VALUES
  (
    'VND-BLR-001', 'Arogya Relief Medical & Nutrition Co-op',
    12.9580, 77.6410, 'Domlur Logistics Park, Bengaluru, Karnataka 560071, India',
    'Bengaluru', 'Karnataka', 'IN', 'place_arogya_blr_001',
    94.5, 0.97, 182, ['WHO-GMP', 'ISO-13485', 'FSSAI', 'NGO-EMPANELLED'],
    TRUE, FALSE, TRUE, TRUE, '+91-80-4000-1101'
  ),
  (
    'VND-BLR-002', 'Deccan Wholesale Grains & Essentials',
    13.0215, 77.5540, 'Yeshwanthpur APMC Yard, Bengaluru, Karnataka 560022, India',
    'Bengaluru', 'Karnataka', 'IN', 'place_deccan_blr_002',
    89.0, 0.94, 135, ['FSSAI', 'ISO-22000', 'NGO-EMPANELLED'],
    TRUE, FALSE, TRUE, FALSE, '+91-80-4000-2202'
  ),
  (
    'VND-BLR-003', 'Sahyadri Generics & Humanitarian Pharma',
    12.9120, 77.6720, 'Bellandur Industrial Corridor, Bengaluru, Karnataka 560103, India',
    'Bengaluru', 'Karnataka', 'IN', 'place_sahyadri_blr_003',
    91.5, 0.95, 96, ['WHO-GMP', 'ISO-13485', 'CDSCO', 'NGO-EMPANELLED'],
    TRUE, FALSE, TRUE, TRUE, '+91-80-4000-3303'
  ),
  (
    'VND-CHN-001', 'Coromandel Coastal Relief Depot',
    13.0650, 80.2300, 'Guindy Industrial Estate, Chennai, Tamil Nadu 600032, India',
    'Chennai', 'Tamil Nadu', 'IN', 'place_coromandel_chn_001',
    92.0, 0.96, 144, ['WHO-GMP', 'FSSAI', 'ISO-13485', 'NGO-EMPANELLED'],
    TRUE, FALSE, TRUE, TRUE, '+91-44-2250-9001'
  );

INSERT INTO `${PROJECT_ID}.ngo_supply_registry.vendor_catalog_prices` (
  vendor_id, category, sku_name, unit_price_usd, bulk_threshold_units,
  bulk_discount_pct, available_stock_units, lead_time_hours
)
VALUES
  ('VND-BLR-001', 'medical_kit', 'WHO-Compliant Primary Trauma & First-Aid Kit (50-person)', 18.50, 100, 12.0, 1200, 8),
  ('VND-BLR-001', 'ration_pack', '7-Day Family Dry Ration Pack', 11.20, 200, 10.0, 3000, 12),
  ('VND-BLR-001', 'hygiene_kit', 'Dignity & Sanitation Hygiene Kit', 6.40, 150, 8.0, 2500, 12),
  ('VND-BLR-002', 'ration_pack', '7-Day Essential Dry Ration Kit (APMC Direct)', 9.40, 150, 14.0, 8000, 16),
  ('VND-BLR-002', 'shelter_blanket', 'Thermal Relief Fleece Blanket', 4.90, 250, 12.0, 5000, 24),
  ('VND-BLR-003', 'medical_kit', 'Field Emergency Medical & ORS Trauma Kit', 16.80, 100, 15.0, 1800, 10),
  ('VND-BLR-003', 'water_purification', 'NaDCC Water Treatment Tablets (1000-pack)', 8.90, 100, 10.0, 2000, 12),
  ('VND-CHN-001', 'medical_kit', 'Cyclone & Flood Emergency Medical Kit', 17.90, 100, 12.0, 2000, 10),
  ('VND-CHN-001', 'ration_pack', 'Coastal Relief 7-Day Dry Ration Kit', 10.50, 200, 11.0, 5000, 12);

INSERT INTO `${PROJECT_ID}.ngo_supply_registry.vendor_audits` (
  audit_id, vendor_id, last_audit_date, audit_status, defect_rate_pct,
  avg_ngo_rating, total_audited_orders, recent_incidents, auditor_org
)
VALUES
  ('AUD-2026-001', 'VND-BLR-001', DATE '2026-10-15', 'PASSED_WITH_DISTINCTION', 0.4, 4.85, 182, [], 'ReliefAudit India'),
  ('AUD-2026-002', 'VND-BLR-002', DATE '2026-09-20', 'PASSED', 1.1, 4.60, 135, ['Minor 4-hour dispatch delay during monsoon peak'], 'ReliefAudit India'),
  ('AUD-2026-003', 'VND-BLR-003', DATE '2026-11-02', 'PASSED', 0.6, 4.75, 96, [], 'WHO Quality Alliance'),
  ('AUD-2026-004', 'VND-CHN-001', DATE '2026-10-05', 'PASSED', 0.7, 4.78, 144, [], 'ReliefAudit India');

INSERT INTO `${PROJECT_ID}.ngo_supply_registry.regional_price_benchmarks` (
  category, region, median_unit_price_usd, p25_unit_price_usd, p75_unit_price_usd, sample_size
)
VALUES
  ('medical_kit', 'Karnataka', 18.00, 16.50, 21.00, 420),
  ('ration_pack', 'Karnataka', 10.80, 9.20, 12.50, 680),
  ('hygiene_kit', 'Karnataka', 6.20, 5.40, 7.30, 310),
  ('water_purification', 'Karnataka', 9.50, 8.50, 11.00, 195),
  ('shelter_blanket', 'Karnataka', 5.20, 4.60, 6.10, 240);
