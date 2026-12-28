"""BigQuery ADK tools for trusted vendor discovery, audits, and price benchmarks.

Provides:
1. Domain-specific, parameterized ADK function tools (`query_trusted_vendors`,
   `get_vendor_trust_and_price_audit`) that prevent SQL injection, bound bytes
   billed, and keep raw warehouse rows in `temp:*` state.
2. `build_readonly_bigquery_toolset` factory showing how to configure ADK's
   native `BigQueryToolset` with `WriteMode.BLOCKED` and `maximum_bytes_billed`
   for optional ad-hoc analyst workflows.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext

from ngo_supply_agent.clients.protocols import BackendClientError
from ngo_supply_agent.clients.registry import ClientRegistry
from ngo_supply_agent.config import Settings, get_settings
from ngo_supply_agent.context.state import (
    StateKeys,
    serialize_model_list,
)
from ngo_supply_agent.observability.telemetry import traced_operation
from ngo_supply_agent.schemas.domain import SupplyCategory
from ngo_supply_agent.schemas.envelopes import ToolErrorCode, ToolResponse


async def query_trusted_vendors(
    item_categories: list[str],
    min_trust_score: float,
    tool_context: ToolContext,
    required_certifications: list[str] | None = None,
    max_unit_price_usd: float | None = None,
    region_hint: str | None = None,
) -> dict[str, Any]:
    """Queries BigQuery for verified, non-blacklisted relief supply vendors.

    Stores the complete typed candidate objects in `temp:bq_vendor_candidates`
    and regional price benchmarks in `temp:bq_price_benchmarks`, while returning
    a concise summary to protect the LLM context window.

    Args:
        item_categories: Supply categories required (e.g., `["medical_kit", "ration_pack"]`).
        min_trust_score: Minimum verification & trust score from 0 to 100 (e.g., 75.0).
        required_certifications: Optional mandatory certifications (e.g., `["WHO-GMP", "FSSAI"]`).
        max_unit_price_usd: Optional maximum unit price filter in USD.
        region_hint: Optional city or state hint to scope regional supply hubs.

    Returns:
        Standardized tool envelope with candidate count and compact vendor previews.
    """
    categories: list[SupplyCategory] = []
    invalid: list[str] = []
    for raw in item_categories:
        try:
            categories.append(SupplyCategory(raw.strip().lower()))
        except ValueError:
            invalid.append(raw)

    if not categories:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"No valid supply categories supplied. Unrecognized: {invalid}.",
            recovery_hint=(
                "Use canonical categories: "
                + ", ".join(c.value for c in SupplyCategory)
            ),
        )

    if not (0.0 <= min_trust_score <= 100.0):
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"min_trust_score must be in [0, 100], got {min_trust_score}.",
            recovery_hint="Pass a trust score between 0 and 100 (recommended >= 75).",
        )

    if max_unit_price_usd is not None and max_unit_price_usd <= 0.0:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message=f"max_unit_price_usd must be positive, got {max_unit_price_usd}.",
            recovery_hint="Omit max_unit_price_usd or pass a positive USD amount.",
        )

    catalog_client = ClientRegistry.get_catalog_client()
    certs = [c.strip().upper() for c in (required_certifications or []) if c.strip()]

    with traced_operation(
        "bigquery.query_trusted_vendors",
        attributes={
            "bq.category_count": len(categories),
            "bq.min_trust_score": min_trust_score,
            "bq.region_hint": region_hint or "",
        },
    ) as span:
        try:
            vendors = await catalog_client.search_trusted_vendors(
                categories=categories,
                min_trust_score=min_trust_score,
                required_certifications=certs,
                max_unit_price_usd=max_unit_price_usd,
                region_hint=region_hint,
            )
            benchmarks = await catalog_client.get_price_benchmarks(
                categories=categories,
                region=region_hint,
            )
        except BackendClientError as exc:
            return ToolResponse.error(
                code=exc.error_code,
                message=str(exc),
                recovery_hint=exc.recovery_hint,
            )

        span.set_attribute("bq.vendors_found", len(vendors))
        span.set_attribute("bq.benchmarks_found", len(benchmarks))

        tool_context.state[StateKeys.TEMP_BQ_VENDOR_CANDIDATES] = serialize_model_list(
            vendors
        )
        tool_context.state[StateKeys.TEMP_BQ_PRICE_BENCHMARKS] = serialize_model_list(
            benchmarks
        )

        if not vendors:
            return ToolResponse.not_found(
                message=(
                    f"No active trusted vendors matched categories {[c.value for c in categories]} "
                    f"with min_trust_score={min_trust_score} and region_hint={region_hint!r}."
                ),
                recovery_hint=(
                    "Retry once with region_hint=None to include regional depots, or ask "
                    "the NGO whether certifications or trust threshold can be adjusted."
                ),
                data={"candidate_count": 0},
            )

        warnings = [f"Ignored unrecognized categories: {invalid}"] if invalid else []
        return ToolResponse.ok(
            data={
                "candidate_count": len(vendors),
                "vendors_preview": [
                    {
                        "vendor_id": v.vendor_id,
                        "vendor_name": v.vendor_name,
                        "city": v.location.city,
                        "trust_score": v.trust_score,
                        "on_time_delivery_rate": v.on_time_delivery_rate,
                        "is_ngo_empanelled": v.is_ngo_empanelled,
                        "certifications": v.certifications,
                        "categories_supplied": [
                            {
                                "category": item.category.value,
                                "unit_price_usd": item.unit_price_usd,
                                "bulk_discount_pct": item.bulk_discount_pct,
                                "available_stock": item.available_stock_units,
                            }
                            for item in v.catalog_items
                        ],
                    }
                    for v in vendors[:10]
                ],
                "regional_benchmarks": [
                    {
                        "category": b.category.value,
                        "median_unit_price_usd": b.median_unit_price_usd,
                        "p25_unit_price_usd": b.p25_unit_price_usd,
                    }
                    for b in benchmarks
                ],
            },
            warnings=warnings,
        )


async def get_vendor_trust_and_price_audit(
    vendor_id: str,
    tool_context: ToolContext,
    item_category: str | None = None,
) -> dict[str, Any]:
    """Fetches BigQuery compliance audit history and quality incidents for a vendor.

    Args:
        vendor_id: BigQuery vendor identifier (e.g., `"VND-BLR-001"`).
        item_category: Optional supply category to include regional price benchmark context.

    Returns:
        Standardized envelope with audit status, defect rate, NGO rating, and recent incidents.
    """
    del tool_context
    cleaned_id = vendor_id.strip()
    if not cleaned_id:
        return ToolResponse.error(
            code=ToolErrorCode.INVALID_INPUT,
            message="vendor_id must be a non-empty string.",
            recovery_hint="Pass a vendor_id returned by `query_trusted_vendors`.",
        )

    catalog_client = ClientRegistry.get_catalog_client()
    with traced_operation(
        "bigquery.vendor_audit",
        attributes={"bq.vendor_id": cleaned_id},
    ):
        try:
            audit = await catalog_client.get_vendor_audit_record(vendor_id=cleaned_id)
            benchmark_payload: list[dict[str, Any]] = []
            if item_category:
                try:
                    cat_enum = SupplyCategory(item_category.strip().lower())
                    benchmarks = await catalog_client.get_price_benchmarks(
                        categories=[cat_enum]
                    )
                    benchmark_payload = [b.model_dump(mode="json") for b in benchmarks]
                except ValueError:
                    pass
        except BackendClientError as exc:
            return ToolResponse.error(
                code=exc.error_code,
                message=str(exc),
                recovery_hint=exc.recovery_hint,
            )

        if audit is None:
            return ToolResponse.not_found(
                message=f"No audit record found for vendor_id='{cleaned_id}'.",
                recovery_hint="Treat the vendor as un-audited and warn the NGO coordinator.",
            )

        return ToolResponse.ok(
            data={
                "audit": audit.model_dump(mode="json"),
                "price_benchmarks": benchmark_payload,
            }
        )


def build_readonly_bigquery_toolset(settings: Settings | None = None) -> Any:
    """Builds a locked-down ADK `BigQueryToolset` for optional ad-hoc SQL exploration.

    Configured strictly read-only (`WriteMode.BLOCKED`), scoped to the configured
    project/dataset, and capped by `maximum_bytes_billed` and `max_query_result_rows`.
    """
    from google.adk.integrations.bigquery import BigQueryToolset
    from google.adk.integrations.bigquery.config import BigQueryToolConfig, WriteMode

    cfg = settings or get_settings()
    tool_config = BigQueryToolConfig(
        write_mode=WriteMode.BLOCKED,
        maximum_bytes_billed=cfg.bq_max_bytes_billed,
        max_query_result_rows=cfg.bq_max_results,
        application_name="ngo-supply-agent",
        compute_project_id=cfg.effective_bq_project,
        default_project_id=cfg.effective_bq_project,
        default_dataset_id=cfg.bq_dataset,
    )
    return BigQueryToolset(
        tool_filter=["list_table_ids", "get_table_info", "execute_sql"],
        bigquery_tool_config=tool_config,
    )
