# NGO Relief Supply Finder — Reference Google ADK Agent

A production-grade reference implementation of a **Google Agent Development Kit (ADK)** multi-agent system designed for **Vertex AI Agent Runtime** (formerly Vertex AI Agent Engine).

Given an NGO's field relief requirements (e.g., medical kits, dry ration packs, hygiene kits, water purification tablets, shelter blankets, delivery urgency, budget, and required certifications), the agent discovers **trusted, compliant local vendors** offering the **lowest total landed cost** near the NGO's delivery location using **BigQuery** and **Google Maps Platform**.

---

## Architecture Overview

```mermaid
flowchart TD
    User([NGO Field Coordinator]) --> Coord["ngo_procurement_coordinator<br/>(LlmAgent · PreloadMemoryTool + Profile Tools)"]

    Coord -->|Clarify / Follow-up Q&A| User
    Coord -->|Delegate full sourcing| Pipe["ngo_sourcing_pipeline (SequentialAgent)"]

    subgraph PipeStages["Hybrid Deterministic + LLM Pipeline"]
        S1["1. requirement_intake_agent<br/>(LlmAgent · output_schema=SupplyRequirement)"]
        S2["2. parallel_discovery_stage (ParallelAgent)"]
        S2A["catalog_and_trust_agent<br/>(BigQuery: vendors, pricing, audits)"]
        S2B["geospatial_logistics_agent<br/>(Maps: Geocode + Places operational status)"]
        S3["3. logistics_enrichment_agent<br/>(Deterministic BaseAgent · Batched Maps Routes v2)"]
        S4["4. vendor_scoring_agent<br/>(Deterministic BaseAgent · Landed Cost, Trust, Anomaly, Split-Order)"]
        S5["5. procurement_brief_agent<br/>(LlmAgent · Grounded Procurement Brief)"]

        S1 --> S2
        S2 --> S2A
        S2 --> S2B
        S2A --> S3
        S2B --> S3
        S3 --> S4
        S4 --> S5
    end

    S2A -.->|Parameterized SQL + Bytes Cap| BQ[(BigQuery<br/>ngo_supply_registry)]
    S2B -.->|FieldMask + Retries| Maps[(Google Maps Platform<br/>Geocoding · Places · Routes)]
    S3 -.->|computeRouteMatrix| Maps

    subgraph CrossCutting["Cross-Cutting ADK App Layer"]
        P1["ObservabilityAndGuardrailPlugin<br/>(OTel Spans/Metrics · Cloud JSON Logs · Tool Circuit Breaker)"]
        P2["ReflectAndRetryToolPlugin<br/>(Self-healing tool retry)"]
        P3["SelectiveMemoryPersistencePlugin<br/>(Milestone-only Memory Bank writes)"]
        C1["EventsCompactionConfig<br/>(Sliding-window history compaction)"]
    end

    S5 --> User
```

---

## Five Pillars of Clean Agent Engineering

| Pillar | Where It Lives | Key Patterns Implemented |
|---|---|---|
| **1. Tool & Interface Design** | `ngo_supply_agent/schemas/`, `clients/`, `tools/` | Strict Pydantic v2 contracts; standardized `ToolResponse` envelopes (`status`, `data`, `warnings`, `error_code`, `recovery_hint`); structural `Protocol` clients (`VendorCatalogClient`, `MapsLogisticsClient`); parameterized BigQuery SQL with `maximum_bytes_billed` & FinOps job labels; Google Maps `X-Goog-FieldMask` billing optimization & exponential backoff; lazy `deepcopy`/pickle-safe `ClientRegistry` DI container; optional read-only `BigQueryToolset` (`WriteMode.BLOCKED`). |
| **2. Context & Memory** | `ngo_supply_agent/context/`, `memory/` | 4-scope ADK state discipline (`app:` policy defaults, `user:` durable NGO profiles, session state, `temp:` invocation scratchpad); raw warehouse/route payloads stored in `temp:*` instead of inflating prompts; dynamic `InstructionProvider` callables; `EventsCompactionConfig` sliding-window compaction; `PreloadMemoryTool` + `LoadMemoryTool` + selective milestone-only `VertexAiMemoryBankService` writes. |
| **3. Orchestration & Logic** | `ngo_supply_agent/agents/`, `domain/scoring.py` | Hybrid LLM + deterministic workflow: `LlmAgent` for conversational intake & strict `output_schema` parsing → `ParallelAgent` running BigQuery & Google Maps concurrently → deterministic `BaseAgent` stages for batched Route Matrix joins (zero ID hallucination) and exact Python landed-cost / bulk-discount / counterfeit price-anomaly (>35% below regional median) / split-order math → grounded brief synthesis. |
| **4. Observability & Tracing** | `ngo_supply_agent/observability/` | Native Agent Runtime OTel telemetry (`GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`); custom OpenTelemetry spans & metrics (`ngo_agent.tool.calls`, `ngo_agent.tool.latency_ms`, `ngo_agent.llm.tokens`); Cloud Logging JSON formatter with `logging.googleapis.com/trace` correlation & automatic PII/secret redaction; per-invocation tool-call circuit breaker; Cloud Monitoring log-based alerts. |
| **5. Infrastructure & CI/CD** | `infra/`, `deploy/`, `.github/workflows/`, `evals/` | Ready for `adk deploy agent_engine --otel_to_cloud` and programmatic `AdkApp` SDK deployment; Terraform IaC with least-privilege Runtime SA (dataset-scoped BigQuery viewer, single-secret Maps accessor), Secret Manager, Artifact Registry, Cloud Monitoring alerts, and Workload Identity Federation (keyless GitHub Actions); GitHub Actions CI (ruff + Bandit, mypy strict, pytest coverage gate, Terraform validate), ADK `eval` workflow, and gated staging → prod deploy. |

---

## Quickstart (Local — Zero GCP Credentials Needed)

The repository ships with deterministic mock BigQuery & Google Maps clients (`NGO_DATA_BACKEND=mock`) containing curated multi-city relief vendor data and realistic guardrail scenarios (blacklisted supplier exclusion, bulk pricing tiers, split-order optimization, and counterfeit price-anomaly detection).

### 1. Install Dependencies

```bash
# Using uv (recommended)
uv sync --extra dev --extra otel
cp .env.example .env
```

### 2. Run Locally via ADK Dev UI or CLI

Set either Vertex AI credentials (`gcloud auth application-default login` + `GOOGLE_CLOUD_PROJECT`) or `GOOGLE_API_KEY` in `.env`, then launch:

```bash
# Interactive ADK Web UI (visualizes parallel branches, state deltas, and spans)
make web
# or: NGO_DATA_BACKEND=mock uv run adk web .

# Interactive terminal chat
make run
# or: NGO_DATA_BACKEND=mock uv run adk run ngo_supply_agent
```

Try a sample prompt:
> *"Our NGO Asha Relief needs 150 WHO-GMP medical kits and 250 dry ration packs near Whitefield, Bengaluru within 72 hours. Balance cost and trust, and flag any risky suppliers."*

### 3. Run Quality Checks & Tests

```bash
make lint        # ruff check (incl. Bandit security rules) + ruff format --check
make typecheck   # mypy --strict
make test        # unit + integration tests with >=80% coverage gate
make tf-validate # terraform fmt -check + validate
```

---

## Deploying to Vertex AI Agent Runtime (Code Ready)

### Step 1: Provision Infrastructure with Terraform

```bash
cd infra/terraform
terraform init
terraform plan -var-file=environments/staging.tfvars
terraform apply -var-file=environments/staging.tfvars
```

Populate the BigQuery tables using [`infra/bigquery/schema.sql`](infra/bigquery/schema.sql) and [`infra/bigquery/seed_data.sql`](infra/bigquery/seed_data.sql), and store your Google Maps Platform API key as a Secret Manager version in the provisioned `ngo-supply-maps-api-key-<env>` secret.

### Step 2: Deploy via ADK CLI (Recommended) or Python SDK

**Option A — ADK CLI (matches `.github/workflows/deploy.yml`):**
```bash
export GOOGLE_CLOUD_PROJECT="your-gcp-project-id"
export GOOGLE_CLOUD_LOCATION="us-central1"
make deploy-cli
```

**Option B — Programmatic `AdkApp` SDK:**
```bash
uv run python -m deploy.agent_runtime deploy \
  --project your-gcp-project-id \
  --location us-central1 \
  --environment staging \
  --service-account ngo-supply-rt-staging@your-gcp-project-id.iam.gserviceaccount.com
```

---

## Repository Layout

```text
├── ngo_supply_agent/
│   ├── agent.py                 # ADK entrypoint exporting `app` and `root_agent`
│   ├── config.py                # Typed Pydantic Settings with fail-fast validation
│   ├── schemas/                 # Domain models + standardized ToolResponse envelopes
│   ├── clients/                 # Protocols, BigQuery & Maps GCP clients, mocks, DI registry
│   ├── domain/                  # Pure deterministic landed-cost, anomaly & split-order engine
│   ├── context/                 # Scoped StateKeys + dynamic InstructionProviders
│   ├── memory/                  # VertexAiSessionService / Memory Bank environment factories
│   ├── observability/           # Structured Cloud Logging, OTel telemetry, ADK BasePlugins
│   ├── tools/                   # Maps, BigQuery (+ optional BigQueryToolset), NGO profile tools
│   └── agents/                  # Deterministic BaseAgents + 5-stage multi-agent pipeline
├── deploy/agent_runtime.py      # Programmatic Agent Runtime (`AdkApp`) deploy & smoke CLI
├── evals/                       # ADK trajectory & response evaluation dataset & config
├── infra/
│   ├── bigquery/                # Partitioned/clustered BigQuery DDL + seed SQL
│   └── terraform/               # IAM, BigQuery, Secret Manager, WIF, Cloud Monitoring alerts
├── tests/                       # Unit + ADK Runner integration tests
├── docs/ARCHITECTURE.md         # Deep-dive engineering decisions & ADRs
└── .github/workflows/           # CI, ADK Eval, and keyless WIF staged deployment
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for detailed design rationales and trade-offs.
