"""Backend client interfaces, production GCP implementations, and DI registry."""

from ngo_supply_agent.clients.bigquery_client import BigQueryVendorClient
from ngo_supply_agent.clients.maps_client import GoogleMapsClient, haversine_km
from ngo_supply_agent.clients.mock_clients import (
    MockBigQueryVendorClient,
    MockGoogleMapsClient,
)
from ngo_supply_agent.clients.protocols import (
    BackendClientError,
    MapsLogisticsClient,
    VendorCatalogClient,
)
from ngo_supply_agent.clients.registry import ClientRegistry

__all__ = [
    "BackendClientError",
    "BigQueryVendorClient",
    "ClientRegistry",
    "GoogleMapsClient",
    "MapsLogisticsClient",
    "MockBigQueryVendorClient",
    "MockGoogleMapsClient",
    "VendorCatalogClient",
    "haversine_km",
]
