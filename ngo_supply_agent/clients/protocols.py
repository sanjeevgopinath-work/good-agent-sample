"""Protocol interfaces for BigQuery and Google Maps backend integrations.

Programming to structural Protocols decouples ADK tools and deterministic
workflow agents from concrete cloud SDKs, enabling:
- Hermetic unit/integration testing without live GCP credentials.
- Seamless switching between mock seed data and live GCP services.
- Pickle/deepcopy-safe agent trees on Vertex AI Agent Runtime.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    NearbyPlaceVerification,
    PriceBenchmark,
    RouteQuote,
    SupplyCategory,
    UrgencyLevel,
    VendorAuditRecord,
    VendorCandidate,
)
from ngo_supply_agent.schemas.envelopes import ToolErrorCode


class BackendClientError(RuntimeError):
    """Typed infrastructure error raised by BigQuery or Google Maps clients."""

    def __init__(
        self,
        message: str,
        *,
        error_code: ToolErrorCode,
        recovery_hint: str,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.recovery_hint = recovery_hint


@runtime_checkable
class VendorCatalogClient(Protocol):
    """Read-only interface to the NGO trusted vendor & pricing data warehouse."""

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
        """Queries verified, non-blacklisted vendors supplying requested categories."""
        ...

    async def get_vendor_audit_record(
        self, *, vendor_id: str
    ) -> VendorAuditRecord | None:
        """Fetches compliance, inspection history, and fulfillment defect metrics."""
        ...

    async def get_price_benchmarks(
        self,
        *,
        categories: Sequence[SupplyCategory],
        region: str | None = None,
    ) -> list[PriceBenchmark]:
        """Returns regional unit-price percentiles for counterfeit/anomaly checks."""
        ...


@runtime_checkable
class MapsLogisticsClient(Protocol):
    """Interface to Google Maps Platform (Geocoding, Places, Routes Matrix)."""

    async def geocode_location(self, *, location_query: str) -> GeoPoint | None:
        """Resolves a human address, district, or landmark into a GeoPoint."""
        ...

    async def search_nearby_supply_places(
        self,
        *,
        origin: GeoPoint,
        categories: Sequence[SupplyCategory],
        radius_km: float,
    ) -> list[NearbyPlaceVerification]:
        """Finds nearby medical/ration depots via Places API (New) for live status checks."""
        ...

    async def compute_route_matrix(
        self,
        *,
        destination: GeoPoint,
        vendors: Sequence[VendorCandidate],
        urgency: UrgencyLevel,
    ) -> list[RouteQuote]:
        """Computes road distance, travel duration, and freight estimate per vendor."""
        ...
