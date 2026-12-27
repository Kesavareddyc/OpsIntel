# OpsIntel — G1.1 System Architecture Design

**Revision:** 0.1 — proposed architecture, pending user review and approval  
**Date:** 19 December 2026  
**Parent gate:** G1 — Architecture/data contracts  
**Product:** AI-Powered Operations Intelligence Platform (OpsIntel)  
**Implementation status:** Not started. Design document only.

## 1. Authority and scope

Read and checked both locked authorities:

- [OpsIntel - Master Product Blueprint v1.0.md](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal), entire document, sections 1–13.
- [OpsIntel Operations Dashboard Interface.png](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal), visually inspected at 1672 × 941 pixels.

The blueprint is the functional acceptance contract and the image the visual reference. The image has nine navigation destinations; incident details is the tenth screen. Its illustrative incident IDs, metrics, timeline, confidence percentage and statuses are NOT runtime requirements. All 15 features and all 10 screens must remain functional. The old implementation is not a source of requirements.

This document designs the architecture, not a new product. All decisions labeled proposed below require review. No application code, migrations, dependency installation, new Git repository, or old-project modification was undertaken.

## 2. Architectural decision record

| Decision | Proposed design | Reason and trade-off |
|---|---|---|
| ADR-01 | Layered modular monolith | Single deployable local application, predictable transactions, low operations burden; module boundaries are enforced by tests/review rather than distributed infrastructure. |
| ADR-02 | Preserve Python/FastAPI/Uvicorn, SQLAlchemy/Alembic, SQLite, Jinja2/CSS/vanilla JS, locally served Chart.js, Pytest, Git | No stack replacement and no new paid service. Verify compatible versions and licenses at setup; PostgreSQL portability is a goal, not a verified deployment. |
| ADR-03 | Explicit application services orchestrate domain logic and repositories | HTTP and templates stay thin; one canonical calculation path supports all views. Pure analysis functions are separately testable. |
| ADR-04 | Persist input telemetry and derived investigation evidence separately | Reproducible analysis, explainability, replay, provenance and lifecycle persistence. More storage than anonymous counters, accepted for the intended local demonstration. |
| ADR-05 | Explicit bounded local analysis with persisted run status | Trigger analysis from import/demo and an explicit UI action; no mandatory background queue or live monitoring agent. Results become visible only when successfully committed. Large inputs and failure recovery require documented bounds. |
| ADR-06 | Isolate demo data from user-imported data | Same processing engine; explicit active dataset selection and demo labels prevent synthetic data masquerading as production telemetry or cross-dataset correlation. |
| ADR-07 | Evidence-linked service-level incidents rather than one incident per anomalous metric | Keep related observations together while independent failures stay separate; exact compatibility/grouping and recurrence rules belong to remaining G1 contracts. |
| ADR-08 | Local-only boundary, no automatic remediation | User performs real operational changes outside OpsIntel; application actions update investigation state only. No remote deployment or fictitious multi-user account functions. |

No microservices, Redis, message broker, containers, external AI API, cloud database, or CDN runtime dependency is required. Such elements are not introduced by G1.1. The architecture does not exclude later extensions after explicit approval.

## 3. Runtime context

The engineer runs Uvicorn on loopback (proposed default 127.0.0.1). A local browser uses same-origin pages and APIs. Templates, CSS, JS, icons and chart assets are served locally. The application reads/writes its own SQLite file via SQLAlchemy; Alembic controls schema evolution. A demo generator and user import feed the same validation boundary. The product itself makes no operational changes to external systems and needs no network connection for local use once prerequisites are installed.

```mermaid
flowchart TD
    U[Engineer in local browser] <--> UI[FastAPI pages and local assets]
    UI <--> API[API and presentation adapters]
    S[Imported structured telemetry] --> ING[Ingestion and validation]
    D[Deterministic demo generator] --> ING
    API --> APP[Application services]
    APP --> ING
    APP --> ENG[Operations intelligence]
    APP --> LIFE[Incident lifecycle]
    APP --> Q[Health, telemetry and analytics queries]
    ING --> P[Repository and transaction layer]
    ENG --> P
    LIFE --> P
    Q --> P
    P <--> DB[(Local SQLite)]
    MIG[Alembic migrations] --> DB
```

### Dependency rules

- API/page handlers validate transport input and invoke application services. They do not implement detection, grouping, root-cause rules or database writes in templates.
- Application orchestration controls transactions and passes domain records or typed contracts between modules. It can depend on domain logic and persistence abstractions.
- Domain analysis consumes normalized data and returns deterministic results, without assuming HTTP, HTML, or reading directly from browser state.
- Persistence maps domain contracts to relational records and parameterized queries. The UI never connects to the database directly.
- Read-model queries assemble summaries and linked details from authoritative records; Chart.js renders returned data rather than generating telemetry.
- Demo simulation calls normal ingestion and analysis; it does not insert precomputed incidents, hypotheses, or dashboard values.
- Shared contracts define service identity, timestamps, status vocabulary, metric definitions, source identity, dataset identity and failure shapes.

## 4. Module boundaries

| Module | Responsibilities | Output or integration |
|---|---|---|
| Service inventory | Named service registration, stable identity, metadata and discovery | Service catalog and drill-downs |
| Ingestion/validation | Parse bounded imports, validate units/types/timestamps, normalize, deduplicate, record source and batch provenance | Committed observations, logs, deployments/events; validation report |
| Telemetry queries | Retrieve scoped metrics, logs and operational events; deterministic ordering, pagination and filtering | Chart series and searchable evidence |
| Detector | Metric-specific baselines and explicit rules for meaningful deviations; insufficient-data handling | Detected signals with observation links, observed/baseline values, severity and provenance |
| Correlator | Evaluate relevance by dataset, service, symptom compatibility and event time; distinguish unrelated issues | Chronology and explained evidence relationships |
| Incident investigation | Create/update meaningful incidents, choose severity and preserve history; coordinate evidence/hypothesis access | Incident identity, summary and associated evidence |
| Hypothesis evaluator | Rank supported explanations, account for contradictory evidence, abstain when insufficient | Cause hypotheses, qualitative evidence strength and limitations |
| Recommendations | Generate ordered advice tied to hypothesis/evidence; no external execution | Prioritized distinct actions and rationale |
| Lifecycle | Apply validated acknowledgement/in-progress/resolution commands, retain notes/history | Persisted state transitions and audit records |
| Service health | Compute healthy/degraded/unhealthy/unknown from defined telemetry freshness/conditions, not from closing an incident alone | Scoped health read model |
| Analytics | Compute KPI comparisons, incident trends, service impact and observable resolution statistics | Range-aware aggregates and no-data states |
| Demo simulation | Reproducible synthetic input for normal, correlated failure and separate issue cases | Labeled datasets and deterministic walkthrough |
| Settings | Supported local behavior, selected dataset and guarded demo/data operations | Persisted meaningful controls |
| UI/API | View routes, typed request/response adapters, browser interactions, errors | All ten functional screens |
| Persistence | SQLAlchemy mapping, transaction boundaries, constraints, indexes, migrations | Authoritative persisted data |

No module is removed or merged into a non-functional placeholder. These are logical boundaries within a single application; exact file names are not locked yet.

## 5. Critical data flow and persistence

### A. Import and ingestion

1. Engineer selects a dataset, an import or a synthetic scenario. Dataset/source identity is carried through the operation.
2. Ingestion validates all records before committing the accepted batch under a documented contract. Record original event time, ingestion time and source identity separately.
3. Domain normalization resolves service and metric definitions; timestamps are comparable in UTC; units and finite values are validated.
4. Proposed atomic batch behavior: a structurally invalid batch is rejected without partial domain writes; duplicate records are reported predictably. The precise partial acceptance policy, natural keys and upload limits are pending G1 data contracts.
5. Persist accepted data. Trigger bounded analysis with an observable run identifier/result. Import acceptance and analysis success are distinct; a failed analysis leaves valid raw data available for retry.

### B. Intelligence execution

1. Analyze eligible observations and meaningful structured log patterns within a defined scope and baseline.
2. Produce signals linked to recorded evidence. With insufficient samples, return an explicit insufficient-data result rather than inventing a baseline.
3. Evaluate candidate related evidence with compatible incident type, same service/dataset, and documented temporal window. A deployment before the fault is an association, not causal proof.
4. Group compatible evidence into incidents, assigning severity from documented rules; independent failures stay separate, including unrelated signals in the same service.
5. Derive ranked hypotheses from supporting and conflicting evidence. No defensible hypothesis yields an unknown/insufficient result. Use qualitative evidence strength rather than uncalibrated probability.
6. Generate prioritized relevant advisory actions and rationale.
7. Commit signals, links, incidents, hypotheses, recommendations and successful run status consistently, preserving prior history. Failed derived writes roll back; run failure is recorded separately. Repeated analysis with unchanged inputs does not duplicate incidents or evidence.
8. Store detector/rule version, relevant input scope, run time and evidence references. Define late arrival, re-evaluation, conflicting evidence, recurrence after resolution and stale-input behavior during G1 contracts.

```mermaid
flowchart LR
    A[Metrics] --> B[Validate and normalize]
    L[Logs] --> B
    E[Deployment and operational events] --> B
    B --> T[(Raw telemetry)]
    T --> DET[Signal detection]
    DET --> COR[Correlation and grouping]
    T --> COR
    COR --> I[Incident evidence set]
    I --> H[Cause hypotheses]
    H --> R[Recommended actions]
    I --> V[(Persist investigation)]
    H --> V
    R --> V
    V --> UI[Dashboard and detail views]
```

Analysis is not LLM-based; no promise of verified causation. The engine must compute data-backed results rather than copy the reference screenshot.

### C. Incident lifecycle and health

The proposed visible states are Open, In Progress and Resolved, with an acknowledgement action captured as a transition or lifecycle event per later contract. The dashboard “Mark as In Progress” and detail/list actions call the same lifecycle command. Resolve requires a note; exact transition/idempotency/invalid-state contract is locked later. A status update and corresponding lifecycle entry form one transaction.

Telemetry health is independently derived from explicit thresholds, baseline/freshness and active impacting conditions. Closing an incident alone does not fabricate recovery. Persist lifecycle history; do not overwrite prior evidence or prior notes. On recurring evidence after resolution, use documented recurrence semantics; do not silently reopen a resolved incident. No real service restart/rollback is executed.

### D. Read paths

Dashboard, analytics, services and investigations share the same canonical service identities, metric definitions, active dataset and time filter. Dashboard focal incident is selected with deterministic severity/status/time ordering defined later; no hardcoded incident ID. Evidence links carry actual IDs, dataset context and applicable time filters.

Use a coherent dashboard response or consistently snapshot-scoped queries to avoid contradictory totals and tables during refresh. Display timestamps, units, no-data and stale/insufficient states truthfully. If active-incident/health snapshots and historical KPI aggregations use different scope, label the difference. Active service health may use freshness as of range end; this is proposed, not final.

## 6. Logical data model — conceptual, not physical schema

| Entity family | Purpose and important relationships |
|---|---|
| Dataset/source/import batch | Demo/import provenance, active context, accepted records and batch outcome |
| Service | Named identity within dataset context |
| Metric definition and observation | Metric semantics/unit, service, observed time/value and source identity; one service has many observations |
| Log and deployment/operational event | Service, event time, type/level, context, metadata and source |
| Analysis run | Scoped input, algorithm/rules version, state/outcome, detection time and provenance |
| Detected signal | Service, source evidence references, detector, baseline/value, direction, severity and detection result |
| Incident | Service, severity, state, start/detection/update times, summary and resolution metadata |
| Incident evidence/correlation | Incident-to-source/signal relation, rationale, chronology and provenance; enforce referential integrity |
| Cause hypothesis and hypothesis evidence | Ranked explanation, support/conflict links, limitations and version/provenance |
| Recommendation | Incident/hypothesis/evidence relationship, priority, advice and rationale |
| Lifecycle event | Incident, transition, timestamp and note |
| Local settings | Supported controls and active workspace/dataset, with validation |

The design must distinguish event time, ingestion time, detection time and lifecycle action time. Use foreign keys/unique constraints and indexes to support filtering and evidence traversal. Avoid orphaned links and accidental cross-service/dataset relationships. G1 schema review will define physical table names, key strategy, polymorphic-reference integrity, cardinalities and migration details. No new tables are created during G1.1.

## 7. Functional screen map (10/10)

| Screen | Application modules and data | Working UI contract |
|---|---|---|
| Dashboard | Health, analytics, prioritized incidents, telemetry queries, correlation, hypotheses/recommendations, lifecycle | Range + refresh, four KPIs/comparisons, focal incident, evidence, recommended actions, in-progress/detail, chart, correlated timeline, active table, health, drill-down |
| Incidents | Investigation, lifecycle, service inventory | Filter/search by service/severity/status/range, inspect, acknowledge/mark in progress, resolve with note |
| Incident details | Investigation, telemetry, correlation, hypotheses, recommendations, lifecycle | Summary, severity/status, supporting/conflicting evidence, linked logs/deployments/metrics, timeline, guidance and status history |
| Events & Correlation | Events queries, detector, correlator, investigation | Chronological filterable feed, metadata, related service/incident, relation explanation and links |
| Logs | Telemetry queries | Service/time/level/text search and incident-linked evidence |
| Metrics | Telemetry queries, detector | Service/metric selection, defined units, historical trend, baseline and anomaly markers |
| Deployments | Telemetry queries, correlation | Release service/version/event timestamp/status when available and related incidents |
| Services | Inventory, health, investigation, telemetry | Register/list services, health overview and drills to metrics/incidents/logs/changes |
| Analytics | Analytics, lifecycle, health | Actual incident trends, severity/status, service impact, observable resolution statistics and range semantics |
| Settings | Settings, demo, ingestion | Supported local controls, labeled demo/import controls, confirm destructive operations |

The details screen is accessed via incident links, not an extra mandatory sidebar item. Service detail is a drill-down within Services. No new navigation scope is proposed.

### Visual fidelity commitments

Observed reference: dark navy left navigation and top header, compact white/light workspace, time-range and refresh at top right, four KPI cards, wide pink/red critical incident panel containing intelligence analysis and evidence, green recommendation panel alongside, time-series chart and correlated timeline side by side, active incident table and health list at bottom. Preserve this hierarchy and desktop-first layout. Support readable narrower widths, keyboard navigation, textual status labels in addition to color, and real empty/loading/error states.

Two reference artifacts require faithful semantics rather than literal copying: replace “AI Generated / Confidence: 82%” with truthful rule-based intelligence and qualitative evidence strength; render unlike chart units using separate labeled axes or synchronized panels. These are expressly required by blueprint sections 7–8, not scope reductions. Exact values and timestamps must be generated from data. The header's auxiliary bell/help/avatar cannot imply nonexistent account or notification functionality; make any shown control genuinely supported or omit purely fictional controls within the locked visual direction. Final visual comparison occurs at G5/G6, and major deviation requires approval.

## 8. Mandatory feature traceability (15/15)

| ID and locked feature | Architectural owner | Acceptance evidence in later gates |
|---|---|---|
| F01 Service inventory | Inventory + persistence + Services | Register named service and drill into all linked records |
| F02 Telemetry ingestion | Ingestion + validation + demo | Valid metrics/logs/deployments/events accepted; invalid/duplicate input handled predictably |
| F03 Anomaly detection | Detector + signal records | Show baseline/observed value, unit, direction, time, severity; insufficient history honest |
| F04 Event correlation | Correlator + evidence relationships | Related events linked with chronological rationale; unrelated signals rejected |
| F05 Incident investigation | Investigation + evidence | Meaningful grouped service-level incident; separate unrelated issues |
| F06 Cause hypotheses | Hypothesis evaluator | Rank supported evidence; contradictory/insufficient cases honest |
| F07 Recommended actions | Recommendations | Distinct prioritized advice tied to evidence; no execution |
| F08 Incident lifecycle | Lifecycle + history | Browser acknowledge/in progress and resolve with note; state survives restart |
| F09 Service health | Health + telemetry and incident impact | Compute healthy/degraded/unhealthy/unknown with stated rules |
| F10 Metrics and trends | Telemetry queries + analytics + charts | Correct units, baselines, anomalies, error/latency/CPU and comparisons |
| F11 Logs | Log queries + evidence links | Filter by service/range/level/text and navigate incident evidence |
| F12 Deployments | Deployment queries + correlation | Show service/version/time/status where available and associations |
| F13 Analytics | Analytics + lifecycle | Range-aware incident trends, service impact and resolution stats |
| F14 Local demo experience | Demo + normal ingestion/analysis | Reproducible normal/degraded/correlated/unrelated dataset loading from browser |
| F15 Settings | Local settings + guarded controls | Meaningful supported settings, demo/data operations and confirmation |

Traceability check is a design review, not a claim that these features have been implemented.

## 9. Local workspace and engineering boundary

Proposed separate user-side folder: **OpsIntel/**, new and outside the old project tree. Preserve existing folder and ZIP; do not overwrite, rename, delete, migrate or copy old database by default. At implementation start, verify target path is fresh, does not resolve into the legacy path, contains no unexpected files and initialize Git only after approved gates. No existing computer path has been validated during this design-only turn.

Illustrative project layout (not yet created):

```text
OpsIntel/
  docs/
  app/
    api/
    web/
    application/
    domain/
      ingestion/
      services/
      telemetry/
      detection/
      correlation/
      incidents/
      hypotheses/
      recommendations/
      health/
      analytics/
      demo/
      settings/
    persistence/
    templates/
    static/
  alembic/
  tests/
  data/                 # local data, not committed
  README.md
  requirements.txt
  .gitignore
```

Physical package naming remains proposed. Fresh-build only; any proposed reuse of verified old components requires an explicit compatibility review against the locked architecture and product scope.

### Local integrity and safety

- Bind to loopback, reject path traversal, limit request/upload size and row counts before expensive work, validate record shape/units/time, and treat imported log text as untrusted content. Parameterized database access and escaped rendering are required; no arbitrary command execution from log messages or recommendation texts.
- Require same-origin browser mutations and appropriate local request protections; review host/origin and cross-site request risks alongside API contracts. Loopback alone is not a production authentication boundary.
- Serialize or transactionally guard conflicting local writes and analysis runs; SQLite contention and interrupted runs must fail predictably. Use migration-driven schema, verified constraints, isolated temporary test DBs and deterministic dataset boundaries.
- Destructive demo reset/import deletion, if supported, requires confirmation, explicit dataset scope, and user data protection. Default no deletion of legacy files or imported data.
- Never expose an unauthenticated demo to a LAN or public Internet in this architecture.
- Use local assets; cost is ₹0 for existing laptop/software local usage, excluding ordinary electricity/hardware or optional external hosting. No paid development dependency is proposed.

## 10. G1.1 design verification and unresolved contracts

| Design review item | Result |
|---|---|
| Blueprint read in full; original image inspected | Pass |
| F01–F15 accounted for by modules | Pass (design mapping only) |
| Ten required screens accounted for | Pass (design mapping only) |
| Local-first and ₹0 stack direction retained | Pass (runtime verification pending) |
| Investigation-centered analysis, evidence and human lifecycle | Pass at design level |
| No source coding or legacy project changes | Pass |
| Exact metric, schema, API, lifecycle and testing contracts | Not finalized; remaining G1 work |
| User architecture approval | Pending |

Open decisions for remaining G1 (must be settled before coding):

1. Domain schema, metric/source definitions, normalized ingest format, timestamps, duplicate/conflict keys, bounds, and dataset isolation enforcement.
2. Error-rate denominator (prefer summed failed responses/total responses over averaging percentages when counts are available); response-time aggregation with sample counts; CPU aggregation; metric freshness; comparable periods; range boundaries; empty and zero-denominator states.
3. Detector baseline/sample thresholds, metric units and rules; correlation windows, symptom compatibility and contradictory evidence; heuristic hypothesis ranking/abstention; evidence-strength interpretation; recurrence and late-arriving data policy.
4. Lifecycle state machine, acknowledgement semantics, notes, audit history, severity ordering; health rules independent of status. Idempotency and transactional guarantees for ingest/analysis/state changes.
5. Exact API paths, request/response schemas/pagination/errors, view mapping, filters, settings, refresh and local security boundaries; bounded analysis orchestration and retry.
6. Test strategy: isolated migrated DBs; pure detector/correlator/hypothesis tests; unrelated issue, late arrival, retry, duplicates, invalid inputs, empty data, lifecycle/history, health and analytics; browser walkthrough and reference screenshot check; clean setup.
7. Verify dependency versions against the actual development environment, including local chart assets and PostgreSQL portability test intent.

Key risk mitigations: false cause claims -> evidence attribution and abstention; duplicate incidents -> stable keys, constrained transactions and rerun tests; misleading charts -> explicit metric denominators/ranges/units; old scope creep -> fresh workspace and F01–F15/10-screen traceability; fabricated values -> real data pipeline plus deterministic synthetic provenance.

## 11. Gate progression

G0 locked. G1.1 proposes the system architecture for approval. The remaining G1 work finalizes the full architecture/data contracts and review; G1 is not complete yet. Subsequent gates remain exactly as in the blueprint:

- G2: data/demo, migrations and validated ingestion in a clean local DB.
- G3: statistics/rules, correlation, hypotheses and recommendations, including negative tests.
- G4: incidents/service workflows, health, analytics and persistence.
- G5: all views connected to actual backend data; visual comparison.
- G6: clean end-to-end demonstration, regression and security-boundary tests, visual verification.
- G7: release package/source, migrations, deterministic generator, requirements, setup docs, tests, screenshots and known limitations.

Do not skip G1 review or accelerate straight to code. Stop here for architecture approval. Approval acknowledges the proposed G1.1 architecture; it does not authorize source implementation before the remaining G1 contracts and development plan are reviewed and approved.

