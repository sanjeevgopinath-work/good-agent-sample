"""Deterministic mock clients for offline development, demos, and CI tests.

Seed data models realistic NGO relief supply hubs (Bengaluru, Chennai, Mumbai,
Delhi) and purposefully includes edge cases that exercise every guardrail:
- High-trust multi-category hubs with bulk discounts.
- Low-cost regional wholesalers with single-category specialization (for split orders).
- A blacklisted vendor (must never appear in search results).
- A suspiciously cheap uncertified medical vendor (triggers counterfeit/price-anomaly flag).
"""

from __future__ import annotations

from collections.abc import Sequence

from ngo_supply_agent.clients.maps_client import (
    estimate_transport_cost_usd,
    haversine_km,
)
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    NearbyPlaceVerification,
    PriceBenchmark,
    RouteQuote,
    SupplyCategory,
    UrgencyLevel,
    VendorAuditRecord,
    VendorCandidate,
    VendorCatalogItem,
)

_SEED_LOCATIONS: dict[str, GeoPoint] = {
    "bengaluru": GeoPoint(
        latitude=12.9716,
        longitude=77.5946,
        formatted_address="Bengaluru, Karnataka 560001, India",
        city="Bengaluru",
        region="Karnataka",
        country_code="IN",
        place_id="ChIJbU60yXAWrjsR4E9-UejD3_g",
    ),
    "bangalore": GeoPoint(
        latitude=12.9716,
        longitude=77.5946,
        formatted_address="Bengaluru, Karnataka 560001, India",
        city="Bengaluru",
        region="Karnataka",
        country_code="IN",
        place_id="ChIJbU60yXAWrjsR4E9-UejD3_g",
    ),
    "whitefield": GeoPoint(
        latitude=12.9698,
        longitude=77.7500,
        formatted_address="Whitefield, Bengaluru, Karnataka 560066, India",
        city="Bengaluru",
        region="Karnataka",
        country_code="IN",
        place_id="ChIJ_whitefield_blr",
    ),
    "koramangala": GeoPoint(
        latitude=12.9352,
        longitude=77.6245,
        formatted_address="Koramangala, Bengaluru, Karnataka 560034, India",
        city="Bengaluru",
        region="Karnataka",
        country_code="IN",
        place_id="ChIJ_koramangala_blr",
    ),
    "mysuru": GeoPoint(
        latitude=12.2958,
        longitude=76.6394,
        formatted_address="Mysuru, Karnataka 570001, India",
        city="Mysuru",
        region="Karnataka",
        country_code="IN",
        place_id="ChIJ_mysuru_ka",
    ),
    "chennai": GeoPoint(
        latitude=13.0827,
        longitude=80.2707,
        formatted_address="Chennai, Tamil Nadu 600001, India",
        city="Chennai",
        region="Tamil Nadu",
        country_code="IN",
        place_id="ChIJYTN9T-plUjoRM9RjaAunYW4",
    ),
    "mumbai": GeoPoint(
        latitude=19.0760,
        longitude=72.8777,
        formatted_address="Mumbai, Maharashtra 400001, India",
        city="Mumbai",
        region="Maharashtra",
        country_code="IN",
        place_id="ChIJwe1EZjDG5zsRaYxkjY_tpF0",
    ),
    "delhi": GeoPoint(
        latitude=28.6139,
        longitude=77.2090,
        formatted_address="New Delhi, Delhi 110001, India",
        city="New Delhi",
        region="Delhi",
        country_code="IN",
        place_id="ChIJLbZ-NFv9DDkRzk0gTkm3wlI",
    ),
}


def _build_seed_vendors() -> list[VendorCandidate]:
    return [
        VendorCandidate(
            vendor_id="VND-BLR-001",
            vendor_name="Arogya Relief Medical & Nutrition Co-op",
            location=GeoPoint(
                latitude=12.9580,
                longitude=77.6410,
                formatted_address="Domlur Logistics Park, Bengaluru, Karnataka 560071, India",
                city="Bengaluru",
                region="Karnataka",
                country_code="IN",
                place_id="place_arogya_blr_001",
            ),
            trust_score=94.5,
            on_time_delivery_rate=0.97,
            verified_ngo_deliveries=182,
            certifications=["WHO-GMP", "ISO-13485", "FSSAI", "NGO-EMPANELLED"],
            is_ngo_empanelled=True,
            cold_chain_capable=True,
            contact_phone="+91-80-4000-1101",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="WHO-Compliant Primary Trauma & First-Aid Kit (50-person)",
                    unit_price_usd=18.50,
                    bulk_threshold_units=100,
                    bulk_discount_pct=12.0,
                    available_stock_units=1200,
                    lead_time_hours=8,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.RATION_PACK,
                    sku_name="7-Day Family Dry Ration Pack (Rice, Dal, Oil, Fortified Salt)",
                    unit_price_usd=11.20,
                    bulk_threshold_units=200,
                    bulk_discount_pct=10.0,
                    available_stock_units=3000,
                    lead_time_hours=12,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.HYGIENE_KIT,
                    sku_name="Dignity & Sanitation Hygiene Kit",
                    unit_price_usd=6.40,
                    bulk_threshold_units=150,
                    bulk_discount_pct=8.0,
                    available_stock_units=2500,
                    lead_time_hours=12,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.WATER_PURIFICATION,
                    sku_name="Aquatabs Chlorination Box (1000 tablets)",
                    unit_price_usd=9.80,
                    bulk_threshold_units=100,
                    bulk_discount_pct=10.0,
                    available_stock_units=1500,
                    lead_time_hours=8,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-BLR-002",
            vendor_name="Deccan Wholesale Grains & Essentials",
            location=GeoPoint(
                latitude=13.0215,
                longitude=77.5540,
                formatted_address="Yeshwanthpur APMC Yard, Bengaluru, Karnataka 560022, India",
                city="Bengaluru",
                region="Karnataka",
                country_code="IN",
                place_id="place_deccan_blr_002",
            ),
            trust_score=89.0,
            on_time_delivery_rate=0.94,
            verified_ngo_deliveries=135,
            certifications=["FSSAI", "ISO-22000", "NGO-EMPANELLED"],
            is_ngo_empanelled=True,
            cold_chain_capable=False,
            contact_phone="+91-80-4000-2202",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.RATION_PACK,
                    sku_name="7-Day Essential Dry Ration Kit (APMC Direct)",
                    unit_price_usd=9.40,
                    bulk_threshold_units=150,
                    bulk_discount_pct=14.0,
                    available_stock_units=8000,
                    lead_time_hours=16,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.HYGIENE_KIT,
                    sku_name="Basic Soap & Sanitation Family Pack",
                    unit_price_usd=5.50,
                    bulk_threshold_units=200,
                    bulk_discount_pct=10.0,
                    available_stock_units=4000,
                    lead_time_hours=18,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.SHELTER_BLANKET,
                    sku_name="Thermal Relief Fleece Blanket (200x150cm)",
                    unit_price_usd=4.90,
                    bulk_threshold_units=250,
                    bulk_discount_pct=12.0,
                    available_stock_units=5000,
                    lead_time_hours=24,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-BLR-003",
            vendor_name="Sahyadri Generics & Humanitarian Pharma",
            location=GeoPoint(
                latitude=12.9120,
                longitude=77.6720,
                formatted_address="Bellandur Industrial Corridor, Bengaluru, Karnataka 560103, India",
                city="Bengaluru",
                region="Karnataka",
                country_code="IN",
                place_id="place_sahyadri_blr_003",
            ),
            trust_score=91.5,
            on_time_delivery_rate=0.95,
            verified_ngo_deliveries=96,
            certifications=["WHO-GMP", "ISO-13485", "CDSCO", "NGO-EMPANELLED"],
            is_ngo_empanelled=True,
            cold_chain_capable=True,
            contact_phone="+91-80-4000-3303",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="Field Emergency Medical & ORS Trauma Kit",
                    unit_price_usd=16.80,
                    bulk_threshold_units=100,
                    bulk_discount_pct=15.0,
                    available_stock_units=1800,
                    lead_time_hours=10,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.MATERNAL_CARE,
                    sku_name="Clean Birth & Neonatal Care Kit",
                    unit_price_usd=14.20,
                    bulk_threshold_units=50,
                    bulk_discount_pct=10.0,
                    available_stock_units=700,
                    lead_time_hours=12,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.WATER_PURIFICATION,
                    sku_name="NaDCC Water Treatment Tablets (1000-pack)",
                    unit_price_usd=8.90,
                    bulk_threshold_units=100,
                    bulk_discount_pct=10.0,
                    available_stock_units=2000,
                    lead_time_hours=12,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-BLR-004",
            vendor_name="QuickDiscount MedTrade (Unverified Deep Discounter)",
            location=GeoPoint(
                latitude=12.9660,
                longitude=77.5800,
                formatted_address="Chickpet Commercial Lane, Bengaluru, Karnataka 560053, India",
                city="Bengaluru",
                region="Karnataka",
                country_code="IN",
                place_id="place_quickdiscount_blr_004",
            ),
            trust_score=76.0,
            on_time_delivery_rate=0.81,
            verified_ngo_deliveries=9,
            certifications=["FSSAI"],
            is_ngo_empanelled=False,
            cold_chain_capable=False,
            contact_phone="+91-80-4000-4404",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="Generic Unbranded First-Aid Bundle",
                    unit_price_usd=9.50,  # >45% below $18.00 regional median -> anomaly!
                    bulk_threshold_units=50,
                    bulk_discount_pct=5.0,
                    available_stock_units=900,
                    lead_time_hours=24,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.RATION_PACK,
                    sku_name="Economy Dry Ration Pack",
                    unit_price_usd=9.90,
                    bulk_threshold_units=100,
                    bulk_discount_pct=5.0,
                    available_stock_units=1000,
                    lead_time_hours=24,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-BLR-999",
            vendor_name="ShadySupply Brokers (Blacklisted)",
            location=GeoPoint(
                latitude=12.9700,
                longitude=77.6000,
                formatted_address="Majestic, Bengaluru, Karnataka 560009, India",
                city="Bengaluru",
                region="Karnataka",
                country_code="IN",
            ),
            trust_score=95.0,
            on_time_delivery_rate=0.60,
            verified_ngo_deliveries=2,
            certifications=["WHO-GMP"],
            is_ngo_empanelled=False,
            is_blacklisted=True,
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="Suspended Stock Kit",
                    unit_price_usd=8.00,
                    available_stock_units=500,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-CHN-001",
            vendor_name="Coromandel Coastal Relief Depot",
            location=GeoPoint(
                latitude=13.0650,
                longitude=80.2300,
                formatted_address="Guindy Industrial Estate, Chennai, Tamil Nadu 600032, India",
                city="Chennai",
                region="Tamil Nadu",
                country_code="IN",
                place_id="place_coromandel_chn_001",
            ),
            trust_score=92.0,
            on_time_delivery_rate=0.96,
            verified_ngo_deliveries=144,
            certifications=["WHO-GMP", "FSSAI", "ISO-13485", "NGO-EMPANELLED"],
            is_ngo_empanelled=True,
            cold_chain_capable=True,
            contact_phone="+91-44-2250-9001",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="Cyclone & Flood Emergency Medical Kit",
                    unit_price_usd=17.90,
                    bulk_threshold_units=100,
                    bulk_discount_pct=12.0,
                    available_stock_units=2000,
                    lead_time_hours=10,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.RATION_PACK,
                    sku_name="Coastal Relief 7-Day Dry Ration Kit",
                    unit_price_usd=10.50,
                    bulk_threshold_units=200,
                    bulk_discount_pct=11.0,
                    available_stock_units=5000,
                    lead_time_hours=12,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.WATER_PURIFICATION,
                    sku_name="Emergency Water Purification Kit",
                    unit_price_usd=9.10,
                    bulk_threshold_units=100,
                    bulk_discount_pct=10.0,
                    available_stock_units=3000,
                    lead_time_hours=8,
                ),
            ],
        ),
        VendorCandidate(
            vendor_id="VND-MUM-001",
            vendor_name="Konkan Humanitarian Supply Network",
            location=GeoPoint(
                latitude=19.1136,
                longitude=72.8697,
                formatted_address="Andheri East MIDC, Mumbai, Maharashtra 400093, India",
                city="Mumbai",
                region="Maharashtra",
                country_code="IN",
                place_id="place_konkan_mum_001",
            ),
            trust_score=93.0,
            on_time_delivery_rate=0.95,
            verified_ngo_deliveries=210,
            certifications=["WHO-GMP", "FSSAI", "ISO-13485", "NGO-EMPANELLED"],
            is_ngo_empanelled=True,
            cold_chain_capable=True,
            contact_phone="+91-22-2820-7700",
            catalog_items=[
                VendorCatalogItem(
                    category=SupplyCategory.MEDICAL_KIT,
                    sku_name="Urban Relief Comprehensive Medical Kit",
                    unit_price_usd=18.20,
                    bulk_threshold_units=100,
                    bulk_discount_pct=12.0,
                    available_stock_units=2500,
                    lead_time_hours=12,
                ),
                VendorCatalogItem(
                    category=SupplyCategory.RATION_PACK,
                    sku_name="Fortified 7-Day Family Ration Box",
                    unit_price_usd=10.80,
                    bulk_threshold_units=150,
                    bulk_discount_pct=10.0,
                    available_stock_units=6000,
                    lead_time_hours=14,
                ),
            ],
        ),
    ]


_SEED_AUDITS: dict[str, VendorAuditRecord] = {
    "VND-BLR-001": VendorAuditRecord(
        vendor_id="VND-BLR-001",
        last_audit_date="2026-10-15",
        audit_status="PASSED_WITH_DISTINCTION",
        defect_rate_pct=0.4,
        avg_ngo_rating=4.85,
        total_audited_orders=182,
        recent_incidents=[],
        certifications=["WHO-GMP", "ISO-13485", "FSSAI", "NGO-EMPANELLED"],
    ),
    "VND-BLR-002": VendorAuditRecord(
        vendor_id="VND-BLR-002",
        last_audit_date="2026-09-20",
        audit_status="PASSED",
        defect_rate_pct=1.1,
        avg_ngo_rating=4.60,
        total_audited_orders=135,
        recent_incidents=["Minor 4-hour dispatch delay during monsoon peak (2026-07)"],
        certifications=["FSSAI", "ISO-22000", "NGO-EMPANELLED"],
    ),
    "VND-BLR-003": VendorAuditRecord(
        vendor_id="VND-BLR-003",
        last_audit_date="2026-11-02",
        audit_status="PASSED",
        defect_rate_pct=0.6,
        avg_ngo_rating=4.75,
        total_audited_orders=96,
        recent_incidents=[],
        certifications=["WHO-GMP", "ISO-13485", "CDSCO", "NGO-EMPANELLED"],
    ),
    "VND-BLR-004": VendorAuditRecord(
        vendor_id="VND-BLR-004",
        last_audit_date="2025-11-12",
        audit_status="CONDITIONAL_REVIEW",
        defect_rate_pct=6.8,
        avg_ngo_rating=3.40,
        total_audited_orders=9,
        recent_incidents=[
            "2 batches flagged for near-expiry bandages (<90 days shelf life)",
            "Missing WHO-GMP batch traceability sheets",
        ],
        certifications=["FSSAI"],
    ),
    "VND-CHN-001": VendorAuditRecord(
        vendor_id="VND-CHN-001",
        last_audit_date="2026-10-05",
        audit_status="PASSED",
        defect_rate_pct=0.7,
        avg_ngo_rating=4.78,
        total_audited_orders=144,
        recent_incidents=[],
        certifications=["WHO-GMP", "FSSAI", "ISO-13485", "NGO-EMPANELLED"],
    ),
    "VND-MUM-001": VendorAuditRecord(
        vendor_id="VND-MUM-001",
        last_audit_date="2026-10-28",
        audit_status="PASSED",
        defect_rate_pct=0.5,
        avg_ngo_rating=4.80,
        total_audited_orders=210,
        recent_incidents=[],
        certifications=["WHO-GMP", "FSSAI", "ISO-13485", "NGO-EMPANELLED"],
    ),
}

_SEED_BENCHMARKS: list[PriceBenchmark] = [
    PriceBenchmark(
        category=SupplyCategory.MEDICAL_KIT,
        region="Karnataka",
        median_unit_price_usd=18.00,
        p25_unit_price_usd=16.50,
        p75_unit_price_usd=21.00,
        sample_size=420,
    ),
    PriceBenchmark(
        category=SupplyCategory.RATION_PACK,
        region="Karnataka",
        median_unit_price_usd=10.80,
        p25_unit_price_usd=9.20,
        p75_unit_price_usd=12.50,
        sample_size=680,
    ),
    PriceBenchmark(
        category=SupplyCategory.HYGIENE_KIT,
        region="Karnataka",
        median_unit_price_usd=6.20,
        p25_unit_price_usd=5.40,
        p75_unit_price_usd=7.30,
        sample_size=310,
    ),
    PriceBenchmark(
        category=SupplyCategory.WATER_PURIFICATION,
        region="Karnataka",
        median_unit_price_usd=9.50,
        p25_unit_price_usd=8.50,
        p75_unit_price_usd=11.00,
        sample_size=195,
    ),
    PriceBenchmark(
        category=SupplyCategory.SHELTER_BLANKET,
        region="Karnataka",
        median_unit_price_usd=5.20,
        p25_unit_price_usd=4.60,
        p75_unit_price_usd=6.10,
        sample_size=240,
    ),
    PriceBenchmark(
        category=SupplyCategory.MATERNAL_CARE,
        region="Karnataka",
        median_unit_price_usd=14.50,
        p25_unit_price_usd=13.00,
        p75_unit_price_usd=16.80,
        sample_size=140,
    ),
]


class MockBigQueryVendorClient:
    """Deterministic in-memory implementation of `VendorCatalogClient`."""

    def __init__(self, vendors: list[VendorCandidate] | None = None) -> None:
        self._vendors = vendors if vendors is not None else _build_seed_vendors()

    async def search_trusted_vendors(
        self,
        *,
        categories: Sequence[SupplyCategory],
        min_trust_score: float,
        required_certifications: Sequence[str] = (),
        max_unit_price_usd: float | None = None,
        region_hint: str | None = None,
        limit: int = 25,
    ) -> list[VendorCandidate]:
        wanted_cats = set(categories)
        req_certs = {c.strip().upper() for c in required_certifications if c.strip()}
        hint = region_hint.strip().lower() if region_hint else None

        matched: list[VendorCandidate] = []
        for vendor in self._vendors:
            if vendor.is_blacklisted or vendor.trust_score < min_trust_score:
                continue
            if req_certs and not req_certs.issubset(set(vendor.certifications)):
                continue
            if hint:
                haystack = " ".join(
                    filter(
                        None,
                        [
                            vendor.location.city,
                            vendor.location.region,
                            vendor.location.formatted_address,
                        ],
                    )
                ).lower()
                if hint not in haystack:
                    continue

            matching_items = [
                item
                for item in vendor.catalog_items
                if item.category in wanted_cats
                and item.available_stock_units > 0
                and (
                    max_unit_price_usd is None
                    or item.unit_price_usd <= max_unit_price_usd
                )
            ]
            if matching_items:
                matched.append(vendor.model_copy(update={"catalog_items": matching_items}))

        matched.sort(key=lambda v: (-v.trust_score, min(i.unit_price_usd for i in v.catalog_items)))
        return matched[:limit]

    async def get_vendor_audit_record(
        self, *, vendor_id: str
    ) -> VendorAuditRecord | None:
        return _SEED_AUDITS.get(vendor_id)

    async def get_price_benchmarks(
        self,
        *,
        categories: Sequence[SupplyCategory],
        region: str | None = None,
    ) -> list[PriceBenchmark]:
        wanted = set(categories)
        results = [b for b in _SEED_BENCHMARKS if b.category in wanted]
        if region:
            regional = [b for b in results if b.region.lower() == region.lower()]
            if regional:
                return regional
        return results


class MockGoogleMapsClient:
    """Deterministic offline implementation of `MapsLogisticsClient`."""

    def __init__(self, vendors: list[VendorCandidate] | None = None) -> None:
        self._vendors = vendors if vendors is not None else _build_seed_vendors()

    async def geocode_location(self, *, location_query: str) -> GeoPoint | None:
        normalized = location_query.strip().lower()
        if not normalized or "unknown_nowhere" in normalized:
            return None
        # Match most-specific location names (e.g., "whitefield") before broader city names
        for key in sorted(_SEED_LOCATIONS, key=len, reverse=True):
            if key in normalized:
                return _SEED_LOCATIONS[key]
        # Default fallback to Bengaluru hub when a generic street/area is given in local demos
        if "karnataka" in normalized or "india" in normalized:
            return _SEED_LOCATIONS["bengaluru"]
        return None

    async def search_nearby_supply_places(
        self,
        *,
        origin: GeoPoint,
        categories: Sequence[SupplyCategory],
        radius_km: float,
    ) -> list[NearbyPlaceVerification]:
        del categories
        verified: list[NearbyPlaceVerification] = []
        for vendor in self._vendors:
            if vendor.is_blacklisted or not vendor.location.place_id:
                continue
            dist = haversine_km(
                origin.latitude,
                origin.longitude,
                vendor.location.latitude,
                vendor.location.longitude,
            )
            if dist <= radius_km:
                verified.append(
                    NearbyPlaceVerification(
                        place_id=vendor.location.place_id,
                        name=vendor.vendor_name,
                        formatted_address=vendor.location.formatted_address,
                        latitude=vendor.location.latitude,
                        longitude=vendor.location.longitude,
                        business_status="OPERATIONAL",
                        google_rating=4.7 if vendor.trust_score >= 88 else 3.6,
                        user_rating_count=120 if vendor.trust_score >= 88 else 18,
                        primary_type="wholesaler",
                        matched_vendor_id=vendor.vendor_id,
                    )
                )
        return verified

    async def compute_route_matrix(
        self,
        *,
        destination: GeoPoint,
        vendors: Sequence[VendorCandidate],
        urgency: UrgencyLevel,
    ) -> list[RouteQuote]:
        quotes: list[RouteQuote] = []
        for vendor in vendors:
            straight_km = haversine_km(
                vendor.location.latitude,
                vendor.location.longitude,
                destination.latitude,
                destination.longitude,
            )
            # Road factor (~1.28x urban road curvature)
            road_km = round(max(straight_km * 1.28, 1.2), 2)
            avg_speed_kmh = 26.0 if urgency == UrgencyLevel.EMERGENCY_24H else 32.0
            eta_min = round((road_km / avg_speed_kmh) * 60.0 + 10.0, 1)
            quotes.append(
                RouteQuote(
                    vendor_id=vendor.vendor_id,
                    distance_km=road_km,
                    duration_minutes=eta_min,
                    estimated_transport_cost_usd=estimate_transport_cost_usd(
                        road_km, urgency
                    ),
                    route_source="mock_routes_matrix",
                )
            )
        return quotes
