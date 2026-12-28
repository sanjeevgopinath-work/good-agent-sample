# Architecture & Engineering Decisions

This document explains the architectural trade-offs behind `ngo_supply_agent` across the five core dimensions of production ADK systems.

---

## 1. Tool & Interface Design

### Standardized Tool Envelopes (`ngo_supply_agent/schemas/envelopes.py`)
Every custom tool returns a `ToolResponse` serialized to a compact dictionary:
- `status`: `ok | not_found | partial | error`
- `data`: concise, context-bounded payload
- `warnings`: non-fatal notices (e.g., unrecognized optional categories)
- `error_code` + `recovery_hint`: machine-readable taxonomy for observability and deterministic LLM self-recovery

Raw stack traces never reach the LLM context window.

### Backend Protocols & Lazy DI (`ngo_supply_agent/clients/`)
- `VendorCatalogClient` and `MapsLogisticsClient` are defined as `typing.Protocol` interfaces.
- **Why `ClientRegistry` instead of storing SDK clients on agents/tools?**
  Vertex AI Agent Runtime clones (`AdkApp.clone()`) and packages the `App` graph. Holding live `bigquery.Client` or `httpx.AsyncClient` objects on agent attributes breaks `copy.deepcopy` and serialization. Resolving clients lazily inside `ClientRegistry` keeps the entire `App` graph deepcopy-safe (verified in `tests/integration/test_app_wiring.py`) and provides a clean `ClientRegistry.override(...)` context manager for tests.

### Cost & Security Guardrails on BigQuery and Google Maps
- **BigQuery (`clients/bigquery_client.py`)**:
  - 100% parameterized queries (`ScalarQueryParameter`, `ArrayQueryParameter`) plus regex validation on project/dataset identifiers.
  - Hard `maximum_bytes_billed` cap (default 100 MiB) and query timeout to stop runaway scans.
  - BigQuery job labels (`app`, `env`, `purpose`) for FinOps attribution.
  - Blocking `bigquery.Client` RPCs are offloaded via `asyncio.to_thread` to keep the ADK event loop responsive.
  - Optional `build_readonly_bigquery_toolset` demonstrates locking ADK's native `BigQueryToolset` to `WriteMode.BLOCKED`.
- **Google Maps (`clients/maps_client.py`)**:
  - Places API (New) and Routes API v2 send explicit minimal `X-Goog-FieldMask` headers to stay on lower billing tiers.
  - Exponential backoff retries on `429` and `5xx` responses.
  - Deterministic Haversine fallback when an individual origin lacks a computable road route.

---

## 2. Context & Memory

### 4-Tier ADK State Scoping (`ngo_supply_agent/context/state.py`)
| Prefix | Scope | Examples in This Agent |
|---|---|---|
| `app:` | App-wide policy | `app:min_trust_floor`, `app:default_radius_km` |
| `user:` | Cross-session per NGO | `user:ngo_profile` (organization name, base warehouse, mandatory certs) |
| *(bare)* | Current session | `parsed_requirements`, `ngo_location`, `ranked_vendors`, `last_procurement_summary` |
| `temp:` | Single invocation (auto-cleared) | `temp:bq_vendor_candidates`, `temp:maps_route_quotes`, `temp:tool_call_count`, `temp:memory_dirty` |

Storing full `VendorCandidate` and `RouteQuote` arrays in `temp:*` state—while returning only concise previews in tool outputs—keeps token usage low and prevents LLMs from corrupting vendor IDs or prices between stages.

### Context Compaction & Selective Long-Term Memory
- `App` configures `EventsCompactionConfig(compaction_interval=6, overlap_size=2)` so extended procurement negotiations stay well within context limits.
- `PreloadMemoryTool` automatically injects relevant historical context from **Vertex AI Memory Bank** (e.g., past vendor issues or recurring relief constraints) before each turn; `LoadMemoryTool` allows explicit on-demand lookups.
- `SelectiveMemoryPersistencePlugin` calls `callback_context.add_session_to_memory()` **only** after substantive milestones (`procurement_brief_agent` completion or saved NGO preferences via `temp:memory_dirty`), avoiding redundant Memory Bank ingestion calls on clarification turns.

---

## 3. Orchestration & Logic

### Hybrid LLM + Deterministic Pipeline (`ngo_supply_agent/agents/`)
Rather than forcing a single monolithic prompt to perform intake, API calls, route joins, cost math, and report writing, responsibility is split cleanly:

1. **Conversational Coordinator (`ngo_procurement_coordinator`)**: Handles greetings, preference updates, clarifying questions when required inputs are missing, and follow-up Q&A over completed shortlists.
2. **Structured Intake (`requirement_intake_agent`)**: Uses `output_schema=SupplyRequirement` with `temperature=0.0` to produce a strictly validated Pydantic contract.
3. **Concurrent Discovery (`parallel_discovery_stage`)**: Uses `ParallelAgent` to execute BigQuery vendor lookup (`catalog_and_trust_agent`) and Google Maps geocoding + Places status verification (`geospatial_logistics_agent`) simultaneously on disjoint state keys.
4. **Deterministic Route Join (`LogisticsEnrichmentAgent`)**: Subclasses `BaseAgent` to run a single batched Google Maps `computeRouteMatrix` call across all shortlisted candidates, emitting `EventActions(state_delta=...)` so state updates persist cleanly in `VertexAiSessionService`. Includes self-healing fallback geocoding if the parallel branch missed `ngo_location`.
5. **Deterministic Scoring & Guardrails (`VendorScoringAgent` + `domain/scoring.py`)**: Computes exact bulk discounts, freight-inclusive landed cost, weighted multi-criteria scores (`balanced`, `lowest_cost`, `highest_trust`, `fastest_delivery`), counterfeit price-anomaly warnings (>35% below regional BigQuery median), and a split-order fallback plan across trusted single-category wholesalers.
6. **Grounded Synthesis (`procurement_brief_agent`)**: Injects the exact `ProcurementEvaluation` JSON via an `InstructionProvider` so every reported price, distance, ETA, and compliance flag matches deterministic ground truth.

---

## 4. Observability & Tracing

- **Agent Runtime Native OTel**: Configured via `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true` (omitting deprecated `AdkApp(enable_tracing=...)` flags) and `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false` by default to protect sensitive NGO beneficiary/site data in traces.
- **Custom OpenTelemetry Instrumentation (`observability/telemetry.py`, `plugins.py`)**:
  - Child spans around every BigQuery query, Google Maps call, and deterministic workflow stage (`bigquery.query_trusted_vendors`, `maps.compute_route_matrix`, `agent.vendor_scoring`, etc.).
  - OTel metrics for tool call counts, tool latency distributions, and LLM input/output token consumption.
- **Structured Cloud Logging (`observability/logging.py`)**:
  - Emits JSON records with `logging.googleapis.com/trace` and `logging.googleapis.com/spanId` correlation.
  - Recursively scrubs GCP API keys (`AIza...`), bearer tokens, emails, and phone numbers.
- **Safety & Resilience Plugin Stack**:
  1. `ObservabilityAndGuardrailPlugin`: Enforces a per-invocation tool-call circuit breaker (`NGO_MAX_TOOL_CALLS_PER_INVOCATION`) and records error metrics while returning `None` on `on_tool_error_callback`.
  2. `ReflectAndRetryToolPlugin`: Runs second to perform structured reflection & retry (up to 2 retries) on transient tool exceptions.
  3. `SelectiveMemoryPersistencePlugin`: Persists milestone sessions to Memory Bank.

---

## 5. Infrastructure & CI/CD

- **Least-Privilege IAM (`infra/terraform/main.tf`)**:
  - Dedicated Agent Runtime Service Account (`ngo-supply-rt-<env>`) has dataset-scoped `roles/bigquery.dataViewer` (never project-wide BQ data access) and secret-scoped `roles/secretmanager.secretAccessor` for the Maps API key only.
- **Keyless CI/CD via Workload Identity Federation**:
  - GitHub Actions authenticates to GCP via OIDC WIF restricted strictly to `assertion.repository == 'sanjeevgopinath-work/good-agent-sample'`—zero long-lived service account JSON keys.
- **Multi-Stage Pipelines (`.github/workflows/`)**:
  - `ci.yml`: Ruff lint + Bandit security checks, Ruff format, Mypy strict, Pytest with 80% coverage gate, and Terraform format/validate.
  - `eval.yml`: Executes `adk eval` against `evals/ngo_sourcing.evalset.json` on PRs and nightly schedules.
  - `deploy.yml`: Auto-deploys `main` to Staging Agent Runtime via `adk deploy agent_engine --otel_to_cloud --update_if_exists`, and promotes tagged releases (`v*`) to Production behind a GitHub Environment approval gate.
