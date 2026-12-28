"""Lazy, pickle/deepcopy-safe dependency injection registry for backend clients.

Why a registry instead of storing clients directly on Agent/Tool objects?
Vertex AI Agent Runtime (`AdkApp.clone()` and deployment packaging) deep-copies
and serializes the ADK `App` graph. Live SDK clients (`bigquery.Client`,
`httpx.AsyncClient`) hold sockets/locks that cannot be deep-copied. Keeping the
agent graph stateless and resolving clients lazily here keeps deployments clean
and enables zero-boilerplate test overrides via `ClientRegistry.override(...)`.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import ClassVar

from ngo_supply_agent.clients.bigquery_client import BigQueryVendorClient
from ngo_supply_agent.clients.maps_client import GoogleMapsClient
from ngo_supply_agent.clients.mock_clients import (
    MockBigQueryVendorClient,
    MockGoogleMapsClient,
)
from ngo_supply_agent.clients.protocols import (
    MapsLogisticsClient,
    VendorCatalogClient,
)
from ngo_supply_agent.config import Settings, get_settings


class ClientRegistry:
    """Thread-safe lazy provider for BigQuery and Google Maps clients."""

    _lock: ClassVar[threading.Lock] = threading.Lock()
    _catalog_client: ClassVar[VendorCatalogClient | None] = None
    _maps_client: ClassVar[MapsLogisticsClient | None] = None

    @classmethod
    def get_catalog_client(
        cls, settings: Settings | None = None
    ) -> VendorCatalogClient:
        with cls._lock:
            if cls._catalog_client is None:
                cfg = settings or get_settings()
                if cfg.data_backend == "gcp":
                    cls._catalog_client = BigQueryVendorClient(cfg)
                else:
                    cls._catalog_client = MockBigQueryVendorClient()
            return cls._catalog_client

    @classmethod
    def get_maps_client(
        cls, settings: Settings | None = None
    ) -> MapsLogisticsClient:
        with cls._lock:
            if cls._maps_client is None:
                cfg = settings or get_settings()
                if cfg.data_backend == "gcp":
                    cls._maps_client = GoogleMapsClient(cfg)
                else:
                    cls._maps_client = MockGoogleMapsClient()
            return cls._maps_client

    @classmethod
    def reset(cls) -> None:
        """Clears cached client instances."""
        with cls._lock:
            cls._catalog_client = None
            cls._maps_client = None

    @classmethod
    @contextmanager
    def override(
        cls,
        *,
        catalog_client: VendorCatalogClient | None = None,
        maps_client: MapsLogisticsClient | None = None,
    ) -> Iterator[None]:
        """Temporarily overrides backend clients (primarily for tests)."""
        with cls._lock:
            prev_catalog = cls._catalog_client
            prev_maps = cls._maps_client
            if catalog_client is not None:
                cls._catalog_client = catalog_client
            if maps_client is not None:
                cls._maps_client = maps_client
        try:
            yield
        finally:
            with cls._lock:
                cls._catalog_client = prev_catalog
                cls._maps_client = prev_maps
