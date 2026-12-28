"""Core domain schemas shared across agents, tools, clients, and scoring logic.

All cross-boundary payloads use strict Pydantic v2 models so LLM outputs,
BigQuery query results, Google Maps responses, and session state entries share
a single, validated contract.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SupplyCategory(StrEnum):
    """Canonical relief supply categories indexed in BigQuery."""

    MEDICAL_KIT = "medical_kit"
    RATION_PACK = "ration_pack"
    HYGIENE_KIT = "hygiene_kit"
    WATER_PURIFICATION = "water_purification"
    SHELTER_BLANKET = "shelter_blanket"
    MATERNAL_CARE = "maternal_care"


class UrgencyLevel(StrEnum):
    """Operational urgency governing delivery SLA and routing priority."""

    EMERGENCY_24H = "emergency_24h"
    URGENT_72H = "urgent_72h"
    STANDARD_7D = "standard_7d"


class PriorityPreset(StrEnum):
    """Deterministic multi-criteria weight presets for vendor ranking."""

    BALANCED = "balanced"
    LOWEST_COST = "lowest_cost"
    HIGHEST_TRUST = "highest_trust"
    FASTEST_DELIVERY = "fastest_delivery"


class GeoPoint(BaseModel):
    """Normalized geographic coordinate with display metadata."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    formatted_address: str = Field(..., min_length=1)
    city: str | None = None
    region: str | None = None
    country_code: str | None = None
    place_id: str | None = None


class SupplyItemRequest(BaseModel):
    """A single line item requested by an NGO."""

    model_config = ConfigDict(extra="forbid")

    category: SupplyCategory = Field(
        ...,
        description="Canonical supply category such as medical_kit or ration_pack.",
    )
    quantity: int = Field(
        ...,
        ge=1,
        le=1_000_000,
        description="Number of kits/packs required.",
    )
    max_unit_price_usd: float | None = Field(
        default=None,
        gt=0.0,
        description="Optional ceiling price per unit in USD.",
    )
    specifications: str | None = Field(
        default=None,
        description="Special specs (e.g., cold-chain insulin, pediatric trauma, gluten-free ration).",
    )


class SupplyRequirement(BaseModel):
    """Structured output contract produced by the Requirement Intake Agent."""

    model_config = ConfigDict(extra="forbid")

    ngo_name: str = Field(
        default="Unspecified NGO",
        description="Name of the requesting NGO if provided.",
    )
    delivery_location: str = Field(
        ...,
        min_length=2,
        description="City, district, address, or landmark where supplies must be delivered or picked up.",
    )
    items: list[SupplyItemRequest] = Field(
        ...,
        min_length=1,
        description="List of supply categories and quantities requested.",
    )
    total_budget_usd: float | None = Field(
        default=None,
        gt=0.0,
        description="Optional total landed budget cap in USD.",
    )
    max_distance_km: float = Field(
        default=50.0,
        gt=0.0,
        le=500.0,
        description="Maximum acceptable distance from delivery location in kilometers.",
    )
    min_trust_score: float = Field(
        default=75.0,
        ge=0.0,
        le=100.0,
        description="Minimum vendor verification & trust score (0-100).",
    )
    required_certifications: list[str] = Field(
        default_factory=list,
        description="Mandatory certifications (e.g., WHO-GMP, FSSAI, ISO-13485, NGO-EMPANELLED).",
    )
    urgency: UrgencyLevel = Field(
        default=UrgencyLevel.URGENT_72H,
        description="Delivery urgency window.",
    )
    priority_preset: PriorityPreset = Field(
        default=PriorityPreset.BALANCED,
        description="Weighting strategy for ranking candidate vendors.",
    )

    @field_validator("required_certifications")
    @classmethod
    def _normalize_certifications(cls, certs: list[str]) -> list[str]:
        return sorted({c.strip().upper() for c in certs if c.strip()})


class NgoProfile(BaseModel):
    """Durable user-scoped NGO procurement profile stored across sessions."""

    model_config = ConfigDict(extra="forbid")

    ngo_name: str = Field(..., min_length=1)
    default_location: str | None = None
    min_trust_score: float = Field(default=75.0, ge=0.0, le=100.0)
    required_certifications: list[str] = Field(default_factory=list)
    preferred_currency: str = Field(default="USD", min_length=3, max_length=3)
    default_priority: PriorityPreset = Field(default=PriorityPreset.BALANCED)


class VendorCatalogItem(BaseModel):
    """Per-category pricing and inventory record from BigQuery."""

    model_config = ConfigDict(extra="forbid")

    category: SupplyCategory
    sku_name: str
    unit_price_usd: float = Field(..., gt=0.0)
    bulk_threshold_units: int = Field(default=100, ge=1)
    bulk_discount_pct: float = Field(default=0.0, ge=0.0, le=60.0)
    available_stock_units: int = Field(..., ge=0)
    lead_time_hours: int = Field(default=24, ge=1)


class VendorCandidate(BaseModel):
    """Verified vendor profile + catalog slice retrieved from BigQuery."""

    model_config = ConfigDict(extra="forbid")

    vendor_id: str = Field(..., min_length=1)
    vendor_name: str = Field(..., min_length=1)
    location: GeoPoint
    trust_score: float = Field(..., ge=0.0, le=100.0)
    on_time_delivery_rate: float = Field(..., ge=0.0, le=1.0)
    verified_ngo_deliveries: int = Field(default=0, ge=0)
    certifications: list[str] = Field(default_factory=list)
    is_ngo_empanelled: bool = False
    is_blacklisted: bool = False
    cold_chain_capable: bool = False
    contact_phone: str | None = None
    catalog_items: list[VendorCatalogItem] = Field(default_factory=list)


class VendorAuditRecord(BaseModel):
    """Detailed compliance and fulfillment audit snapshot from BigQuery."""

    model_config = ConfigDict(extra="forbid")

    vendor_id: str
    last_audit_date: str
    audit_status: str
    defect_rate_pct: float = Field(..., ge=0.0, le=100.0)
    avg_ngo_rating: float = Field(..., ge=0.0, le=5.0)
    total_audited_orders: int = Field(..., ge=0)
    recent_incidents: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)


class PriceBenchmark(BaseModel):
    """Regional historical price benchmark from BigQuery for anomaly detection."""

    model_config = ConfigDict(extra="forbid")

    category: SupplyCategory
    region: str
    median_unit_price_usd: float = Field(..., gt=0.0)
    p25_unit_price_usd: float = Field(..., gt=0.0)
    p75_unit_price_usd: float = Field(..., gt=0.0)
    sample_size: int = Field(..., ge=1)


class NearbyPlaceVerification(BaseModel):
    """Physical location and operating-status signal from Google Maps Places API."""

    model_config = ConfigDict(extra="forbid")

    place_id: str
    name: str
    formatted_address: str
    latitude: float
    longitude: float
    business_status: str = "OPERATIONAL"
    google_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    user_rating_count: int = Field(default=0, ge=0)
    primary_type: str | None = None
    matched_vendor_id: str | None = None


class RouteQuote(BaseModel):
    """Travel distance, ETA, and estimated freight cost from Google Maps Routes API."""

    model_config = ConfigDict(extra="forbid")

    vendor_id: str
    distance_km: float = Field(..., ge=0.0)
    duration_minutes: float = Field(..., ge=0.0)
    estimated_transport_cost_usd: float = Field(..., ge=0.0)
    route_source: str = Field(
        default="google_maps_routes_v2",
        description="Origin of the route metrics (live Routes API or haversine fallback).",
    )


class ComplianceFlag(BaseModel):
    """Deterministic risk or compliance notice attached to a candidate vendor."""

    model_config = ConfigDict(extra="forbid")

    severity: str = Field(..., pattern="^(info|warning|blocker)$")
    code: str
    message: str


class ScoredVendor(BaseModel):
    """Deterministic multi-criteria evaluation result for a single vendor."""

    model_config = ConfigDict(extra="forbid")

    rank: int = Field(..., ge=1)
    vendor_id: str
    vendor_name: str
    address: str
    distance_km: float = Field(..., ge=0.0)
    eta_minutes: float = Field(..., ge=0.0)
    covered_categories: list[SupplyCategory]
    missing_categories: list[SupplyCategory] = Field(default_factory=list)
    items_subtotal_usd: float = Field(..., ge=0.0)
    bulk_savings_usd: float = Field(default=0.0, ge=0.0)
    transport_cost_usd: float = Field(..., ge=0.0)
    total_landed_cost_usd: float = Field(..., ge=0.0)
    trust_score: float = Field(..., ge=0.0, le=100.0)
    on_time_delivery_rate: float = Field(..., ge=0.0, le=1.0)
    certifications: list[str] = Field(default_factory=list)
    maps_verified_operational: bool = False
    cost_score: float = Field(..., ge=0.0, le=100.0)
    proximity_score: float = Field(..., ge=0.0, le=100.0)
    reliability_score: float = Field(..., ge=0.0, le=100.0)
    composite_score: float = Field(..., ge=0.0, le=100.0)
    within_budget: bool = True
    flags: list[ComplianceFlag] = Field(default_factory=list)


class SplitOrderAllocation(BaseModel):
    """Fallback allocation splitting categories across lowest-cost trusted vendors."""

    model_config = ConfigDict(extra="forbid")

    category: SupplyCategory
    quantity: int = Field(..., ge=1)
    vendor_id: str
    vendor_name: str
    unit_price_usd: float = Field(..., gt=0.0)
    line_landed_cost_usd: float = Field(..., ge=0.0)
    distance_km: float = Field(..., ge=0.0)
    trust_score: float = Field(..., ge=0.0, le=100.0)


class ProcurementEvaluation(BaseModel):
    """Complete deterministic procurement ranking output stored in session state."""

    model_config = ConfigDict(extra="forbid")

    ngo_location: GeoPoint
    priority_preset: PriorityPreset
    weights_applied: dict[str, float]
    total_candidates_evaluated: int = Field(..., ge=0)
    eligible_candidates: int = Field(..., ge=0)
    ranked_vendors: list[ScoredVendor] = Field(default_factory=list)
    split_order_plan: list[SplitOrderAllocation] = Field(default_factory=list)
    split_order_total_usd: float | None = None
    global_warnings: list[str] = Field(default_factory=list)
