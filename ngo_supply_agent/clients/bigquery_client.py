"""Production BigQuery client for the NGO Trusted Vendor Registry.

Key engineering safeguards:
- Strictly parameterized SQL (`ScalarQueryParameter`, `ArrayQueryParameter`) to
  prevent SQL injection.
- Hard `maximum_bytes_billed` cap and query timeout to prevent runaway costs.
- BigQuery job labels (`app`, `environment`, `query_purpose`) for FinOps
  cost attribution in Cloud Billing.
- Async execution via `asyncio.to_thread` so blocking BigQuery RPCs never stall
  the ADK asyncio event loop.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from typing import Any

from google.api_core import exceptions as api_exceptions
from google.cloud import bigquery

from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.config import Settings
from ngo_supply_agent.schemas.domain import (
    GeoPoint,
    PriceBenchmark,
    SupplyCategory,
    VendorAuditRecord,
    VendorCandidate,
    VendorCatalogItem,
)
from ngo_supply_agent.schemas.envelopes import ToolErrorCode

logger = logging.getLogger(__name__)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _validate_bq_identifier(value: str, field_name: str) -> str:
    """Validates BigQuery project/dataset identifiers before table interpolation."""
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Invalid BigQuery {field_name}: {value!r}")
    return value


class BigQueryVendorClient:
    """Read-only BigQuery implementation of `VendorCatalogClient`."""

    def __init__(
        self,
        settings: Settings,
        client: bigquery.Client | None = None,
    ) -> None:
        self._settings = settings
        self._project_id = _validate_bq_identifier(
            settings.effective_bq_project, "project_id"
        )
        self._dataset = _validate_bq_identifier(settings.bq_dataset, "dataset")
        self._client = client

    def _get_client(self) -> bigquery.Client:
        if self._client is None:
            self._client = bigquery.Client(project=self._project_id)
        return self._client

    def _table(self, name: str) -> str:
        return f"`{self._project_id}.{self._dataset}.{name}`"

    def _build_job_config(
        self,
        *,
        params: list[Any],
        query_purpose: str,
    ) -> bigquery.QueryJobConfig:
        return bigquery.QueryJobConfig(
            query_parameters=params,
            maximum_bytes_billed=self._settings.bq_max_bytes_billed,
            use_query_cache=True,
            labels={
                "app": "ngo-supply-agent",
                "env": self._settings.environment,
                "purpose": query_purpose,
            },
        )

    def _execute_sync(
        self,
        sql: str,
        *,
        params: list[Any],
        query_purpose: str,
    ) -> list[dict[str, Any]]:
        client = self._get_client()
        job_config = self._build_job_config(params=params, query_purpose=query_purpose)
        try:
            job = client.query(sql, job_config=job_config)
            rows = job.result(timeout=self._settings.bq_query_timeout_seconds)
            return [dict(row.items()) for row in rows]
        except TimeoutError as exc:
            logger.warning(
                "BigQuery query timed out",
                extra={"query_purpose": query_purpose},
            )
            raise BackendClientError(
                f"BigQuery {query_purpose} timed out after "
                f"{self._settings.bq_query_timeout_seconds}s.",
                error_code=ToolErrorCode.BIGQUERY_TIMEOUT,
                recovery_hint="Narrow the category filter or retry with a smaller candidate limit.",
            ) from exc
        except api_exceptions.BadRequest as exc:
            msg = str(exc)
            if "maximumBytesBilled" in msg or "bytes billed" in msg.lower():
                raise BackendClientError(
                    "BigQuery query exceeded the configured maximum_bytes_billed cost cap.",
                    error_code=ToolErrorCode.BIGQUERY_BYTES_EXCEEDED,
                    recovery_hint="Provide a narrower region or supply category filter.",
                ) from exc
            raise BackendClientError(
                f"BigQuery rejected query ({query_purpose}): {msg}",
                error_code=ToolErrorCode.BACKEND_UNAVAILABLE,
                recovery_hint="Verify BigQuery dataset schema and retry.",
            ) from exc
        except api_exceptions.GoogleAPIError as exc:
            logger.exception("BigQuery API error during %s", query_purpose)
            raise BackendClientError(
                f"BigQuery service error during {query_purpose}: {exc.message}",
                error_code=ToolErrorCode.BACKEND_UNAVAILABLE,
                recovery_hint="Retry shortly or rely on cached vendor candidates if available.",
            ) from exc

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
        """Queries verified vendors and joins active catalog pricing."""
        category_values = [c.value for c in categories]
        cert_values = [c.strip().upper() for c in required_certifications if c.strip()]
        capped_limit = min(max(limit, 1), self._settings.bq_max_results)

        # Table identifiers validated by _validate_bq_identifier; all filter values are parameterized.
        sql = f"""  # noqa: S608
            SELECT
                v.vendor_id,
                v.vendor_name,
                v.latitude,
                v.longitude,
                v.formatted_address,
                v.city,
                v.region,
                v.country_code,
                v.place_id,
                v.trust_score,
                v.on_time_delivery_rate,
                v.verified_ngo_deliveries,
                v.certifications,
                v.is_ngo_empanelled,
                v.is_blacklisted,
                v.cold_chain_capable,
                v.contact_phone,
                c.category,
                c.sku_name,
                c.unit_price_usd,
                c.bulk_threshold_units,
                c.bulk_discount_pct,
                c.available_stock_units,
                c.lead_time_hours
            FROM {self._table("trusted_vendors")} AS v
            INNER JOIN {self._table("vendor_catalog_prices")} AS c
                ON v.vendor_id = c.vendor_id
            WHERE
                v.is_blacklisted = FALSE
                AND v.is_active = TRUE
                AND v.trust_score >= @min_trust_score
                AND c.category IN UNNEST(@categories)
                AND c.available_stock_units > 0
                AND (@max_unit_price IS NULL OR c.unit_price_usd <= @max_unit_price)
                AND (
                    @region_hint IS NULL
                    OR LOWER(v.region) LIKE CONCAT('%', LOWER(@region_hint), '%')
                    OR LOWER(v.city) LIKE CONCAT('%', LOWER(@region_hint), '%')
                )
                AND (
                    ARRAY_LENGTH(@required_certs) = 0
                    OR NOT EXISTS (
                        SELECT 1
                        FROM UNNEST(@required_certs) AS req_cert
                        WHERE req_cert NOT IN UNNEST(v.certifications)
                    )
                )
            ORDER BY v.trust_score DESC, c.unit_price_usd ASC
            LIMIT @row_limit
        """

        params = [
            bigquery.ScalarQueryParameter("min_trust_score", "FLOAT64", min_trust_score),
            bigquery.ArrayQueryParameter("categories", "STRING", category_values),
            bigquery.ScalarQueryParameter("max_unit_price", "FLOAT64", max_unit_price_usd),
            bigquery.ScalarQueryParameter("region_hint", "STRING", region_hint),
            bigquery.ArrayQueryParameter("required_certs", "STRING", cert_values),
            bigquery.ScalarQueryParameter(
                "row_limit", "INT64", capped_limit * max(len(category_values), 1)
            ),
        ]

        rows = await asyncio.to_thread(
            self._execute_sync,
            sql,
            params=params,
            query_purpose="vendor_catalog_search",
        )
        return self._group_vendor_rows(rows, limit=capped_limit)

    @staticmethod
    def _group_vendor_rows(
        rows: list[dict[str, Any]], *, limit: int
    ) -> list[VendorCandidate]:
        by_vendor: dict[str, VendorCandidate] = {}
        for row in rows:
            vendor_id = str(row["vendor_id"])
            item = VendorCatalogItem(
                category=SupplyCategory(row["category"]),
                sku_name=str(row["sku_name"]),
                unit_price_usd=float(row["unit_price_usd"]),
                bulk_threshold_units=int(row.get("bulk_threshold_units") or 100),
                bulk_discount_pct=float(row.get("bulk_discount_pct") or 0.0),
                available_stock_units=int(row["available_stock_units"]),
                lead_time_hours=int(row.get("lead_time_hours") or 24),
            )
            if vendor_id not in by_vendor:
                if len(by_vendor) >= limit:
                    continue
                by_vendor[vendor_id] = VendorCandidate(
                    vendor_id=vendor_id,
                    vendor_name=str(row["vendor_name"]),
                    location=GeoPoint(
                        latitude=float(row["latitude"]),
                        longitude=float(row["longitude"]),
                        formatted_address=str(row["formatted_address"]),
                        city=row.get("city"),
                        region=row.get("region"),
                        country_code=row.get("country_code"),
                        place_id=row.get("place_id"),
                    ),
                    trust_score=float(row["trust_score"]),
                    on_time_delivery_rate=float(row["on_time_delivery_rate"]),
                    verified_ngo_deliveries=int(row.get("verified_ngo_deliveries") or 0),
                    certifications=[str(c).upper() for c in (row.get("certifications") or [])],
                    is_ngo_empanelled=bool(row.get("is_ngo_empanelled", False)),
                    is_blacklisted=bool(row.get("is_blacklisted", False)),
                    cold_chain_capable=bool(row.get("cold_chain_capable", False)),
                    contact_phone=row.get("contact_phone"),
                    catalog_items=[item],
                )
            else:
                by_vendor[vendor_id].catalog_items.append(item)
        return list(by_vendor.values())

    async def get_vendor_audit_record(
        self, *, vendor_id: str
    ) -> VendorAuditRecord | None:
        """Retrieves the latest compliance audit record for a vendor."""
        # Table identifiers validated by _validate_bq_identifier; all filter values are parameterized.
        sql = f"""  # noqa: S608
            SELECT
                a.vendor_id,
                CAST(a.last_audit_date AS STRING) AS last_audit_date,
                a.audit_status,
                a.defect_rate_pct,
                a.avg_ngo_rating,
                a.total_audited_orders,
                a.recent_incidents,
                v.certifications
            FROM {self._table("vendor_audits")} AS a
            INNER JOIN {self._table("trusted_vendors")} AS v
                ON a.vendor_id = v.vendor_id
            WHERE a.vendor_id = @vendor_id
            ORDER BY a.last_audit_date DESC
            LIMIT 1
        """
        params = [bigquery.ScalarQueryParameter("vendor_id", "STRING", vendor_id)]
        rows = await asyncio.to_thread(
            self._execute_sync,
            sql,
            params=params,
            query_purpose="vendor_audit_lookup",
        )
        if not rows:
            return None
        row = rows[0]
        return VendorAuditRecord(
            vendor_id=str(row["vendor_id"]),
            last_audit_date=str(row["last_audit_date"]),
            audit_status=str(row["audit_status"]),
            defect_rate_pct=float(row["defect_rate_pct"]),
            avg_ngo_rating=float(row["avg_ngo_rating"]),
            total_audited_orders=int(row["total_audited_orders"]),
            recent_incidents=[str(x) for x in (row.get("recent_incidents") or [])],
            certifications=[str(c).upper() for c in (row.get("certifications") or [])],
        )

    async def get_price_benchmarks(
        self,
        *,
        categories: Sequence[SupplyCategory],
        region: str | None = None,
    ) -> list[PriceBenchmark]:
        """Fetches regional pricing percentiles to detect suspiciously cheap anomalies."""
        # Table identifiers validated by _validate_bq_identifier; all filter values are parameterized.
        sql = f"""  # noqa: S608
            SELECT
                category,
                region,
                median_unit_price_usd,
                p25_unit_price_usd,
                p75_unit_price_usd,
                sample_size
            FROM {self._table("regional_price_benchmarks")}
            WHERE
                category IN UNNEST(@categories)
                AND (@region IS NULL OR LOWER(region) = LOWER(@region))
        """
        params = [
            bigquery.ArrayQueryParameter(
                "categories", "STRING", [c.value for c in categories]
            ),
            bigquery.ScalarQueryParameter("region", "STRING", region),
        ]
        rows = await asyncio.to_thread(
            self._execute_sync,
            sql,
            params=params,
            query_purpose="price_benchmark_lookup",
        )
        return [
            PriceBenchmark(
                category=SupplyCategory(row["category"]),
                region=str(row["region"]),
                median_unit_price_usd=float(row["median_unit_price_usd"]),
                p25_unit_price_usd=float(row["p25_unit_price_usd"]),
                p75_unit_price_usd=float(row["p75_unit_price_usd"]),
                sample_size=int(row["sample_size"]),
            )
            for row in rows
        ]
