# OpsIntel — AI-Powered Operations Intelligence Platform
## Master Product Blueprint v1.0

**Status:** Locked product direction and reference-derived scope; implementation details marked as proposed defaults.  
**Date:** 19 December 2026  
**Purpose:** Single source of truth for development, verification and delivery.

### 1. Authority and scope control

This document consolidates the previously established local-first project constraints and the OpsIntel dashboard reference. The user asked to lock the blueprint after finding the uploaded implementation materially different from the intended product.

- Product name: **AI-Powered Operations Intelligence Platform (OpsIntel)**.
- Visual authority: **OpsIntel Operations Dashboard Interface.png**, [saved design reference](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal).
- Historical implementation inspected: **AI-Powered Operations Intelligence Platform.zip**. It is not the product specification.
- The exact original written requirements conversation was not fully recoverable. The recovered design depicts the investigation features below; this document adopts them as the target scope rather than claiming that every detail was historically agreed.
- Product-level features and visual direction must not be removed, replaced or silently reduced. Implementation details marked “proposed default” are design recommendations, not recovered historical requirements.
- If an earlier authoritative written product brief is supplied, reconcile discrepancies with the user before coding. Do not silently overwrite either document.
- Any scope, architecture, budget or major UI deviation requires the user's explicit approval and a documented revision. No implementation starts until the development plan is approved.

### 2. Core product idea

OpsIntel helps an operations engineer detect operational failures, correlate related evidence, investigate probable causes, prioritize corrective actions and manage incidents in one integrated workspace.

A user must be able to answer:
1. Which services are healthy, degraded or unhealthy?
2. What happened, when, and how severe is the impact?
3. Which logs, metric anomalies, and changes are associated with the issue?
4. What is the most plausible cause, and what evidence supports or contradicts it?
5. What should an engineer investigate or do next?
6. Has the incident been acknowledged, progressed or resolved?

**Not the goal:** a standalone CPU monitor, spreadsheet viewer, static dashboard, collection of unrelated anomaly alerts, or fabricated AI analysis.

### 3. Users and operating mode

Target user: operations/support engineer, application developer or incident investigator responsible for diagnosing application and service failures.

Portfolio/local demonstration mode: use reproducible synthetic service telemetry and imported data. Clearly identify synthetic data and distinguish recorded time from detection and ingestion times. The interface must be functional with actual computed data, not screenshot values.

Confirmed constraints:
- ₹0 development/product operating budget for the local demonstration.
- Local-first; no mandatory cloud, subscriptions or paid APIs.
- No mandatory LLM; intelligence originally agreed as local statistics and rules. No claim of trained ML or generative AI unless genuinely implemented and separately approved.
- SQLite default; PostgreSQL portability is a development goal, not a claim of verified deployment.
- Local-only access until a separate authentication, authorization and deployment design is approved.
- Keep the old project as a reference/backup. A new workspace is recommended for the corrected architecture; reuse validated components only deliberately, without importing the old product's incorrect scope wholesale.

### 4. Product workflow

Telemetry ingestion (metrics, logs, deployments or operational events)
→ normalized records and service identity
→ baseline/statistical and rule-based detection
→ correlate relevant signals by affected service and time
→ create/update one meaningful investigation incident
→ derive ranked cause hypotheses and supporting evidence
→ generate prioritized, evidence-linked advisory actions
→ display operational status, timeline and incident details
→ engineer acknowledges/marks in progress, investigates and resolves
→ retain history for analytics and subsequent investigations.

A metric anomaly is evidence, not automatically an independent service outage. A deployment happening before a failure is association, not proof of causation. Unknown and insufficient-data states must be explicit.

### 5. Required functional features

| ID | Feature | Observable acceptance requirement |
|---|---|---|
| F01 | Service inventory | Register and view named services; drill into their health, metrics, incidents and recent events. |
| F02 | Telemetry ingestion | Ingest validated timestamped metric readings and structured log/deployment/event records; reject or report invalid input and handle duplicates predictably. |
| F03 | Anomaly detection | Detect meaningful deviations from an appropriate baseline and show observed value, baseline, metric/unit, direction, timestamp and severity. |
| F04 | Event correlation | Associate related signals for the same service and relevant time window; show chronology and evidence links; do not claim association is causation. |
| F05 | Incident investigation | Group supporting signals into service-level incidents where justified; show ID, title, affected service, severity, status and detected/started times. Keep unrelated issues separate. |
| F06 | Cause hypotheses | Produce reasoned probable causes with evidence and limitations; show insufficient evidence when no hypothesis is defensible. |
| F07 | Recommended actions | Produce prioritized, relevant advisory steps tied to the incident hypothesis/evidence. Do not automatically restart, roll back or modify real services. |
| F08 | Incident lifecycle | Provide working browser actions for acknowledgment/in-progress and resolution, update persisted state, and retain resolution notes/history. |
| F09 | Service health | Calculate healthy/degraded/unhealthy based on explicit conditions; expose unknown/no-data instead of marking missing telemetry healthy. |
| F10 | Metrics and trends | Plot meaningful service metrics and show error rate, response time, CPU usage and comparison periods when data supports the calculations. |
| F11 | Logs | Filter logs by service, time, severity, text; expose relevant entries from an incident. |
| F12 | Deployments | List timestamped releases/version changes, associate them with services and surface relevant deployments in investigations. |
| F13 | Analytics | Summarize incident severity/status, trends, service impact and resolution statistics where observable; show honest range/scope and no-data states. |
| F14 | Local demo experience | Provide a reproducible, explicitly labelled demo with normal services, degradations, correlated critical failure and an unrelated issue; operator can complete investigation without manual curl setup. |
| F15 | Settings | Provide meaningful controls for supported local behavior; do not display inactive account/security/configuration placeholders as functional features. |

### 6. Screens and navigation

The sidebar and information hierarchy follow the saved original design. Every navigation entry must open a real view using persisted/derived data.

| Screen | Mandatory contents and actions |
|---|---|
| Dashboard | Top time filter + refresh; active incidents, error rate, average response time, CPU usage with valid comparisons; highest-priority active incident, intelligence analysis, key evidence, recommended actions; correlated timeline; metric chart; active incidents table; service health; links to detail views. |
| Incidents | Filter/search by status, severity, service and applicable time range; select incident; acknowledge/mark in progress and resolve with note. |
| Incident details | Incident summary, affected service, status, priority, hypothesis/evidence, linked logs/deployments/metrics, correlated timeline, actionable guidance and lifecycle history. |
| Events & Correlation | Chronological event feed, event metadata, related incident/service, correlation explanation and links. |
| Logs | Search/filter structured log records and open incident-linked evidence. |
| Metrics | Service/metric selection, units, historical trend, baseline context and anomaly markers. |
| Deployments | Service, version, deployment timestamp and status when available; related incidents. |
| Services | Service inventory and health overview; drill down to service metrics, incidents, logs and changes. |
| Analytics | Computed operational summaries and incident trends; time filters with stated semantics. |
| Settings | Only supported local settings and demo/data controls; destructive actions require confirmation. No fictional multi-user features. |

### 7. Visual contract

- Preserve the visual identity of the user-approved OpsIntel reference: dark navy sidebar/top navigation, light workspace, compact professional operations UI, clear card hierarchy, status colors and restrained accents.
- Desktop-first, with the reference's arrangement: navigation; top KPI row; focal critical incident and actions; metrics alongside correlated events; active incidents and service health beneath.
- Investigations and supporting evidence must dominate the dashboard, not raw database counters and SQL-style filter forms.
- UI labels use meaningful service names rather than requiring knowledge of numeric database IDs.
- Charts display correct units and time range. Use separate axes or synchronized panels for unlike units rather than implying milliseconds and percentages are equivalent.
- Severity/status is communicated with text as well as color; accessible, responsive layouts and readable content are required.
- Every button, filter, navigation item and detail link must do what it advertises. Never hardcode a critical incident, confidence percentage, metrics, charts or counts to mimic the reference.
- Empty, missing-data, loading and error states must remain informative. No fake values to fill an empty application.

### 8. Intelligence contract

The original agreed implementation constraint was local statistics and explicit rules, not an LLM. The broader intelligence layer must nevertheless analyze multiple types of evidence, rather than explaining individual CPU spikes only.

Proposed default approach:
- Calculate baselines using recent valid history and metric-specific semantics; reuse validated detector logic where it remains suitable.
- Evaluate related anomalies, meaningful log errors and deployment/change events by service and a defined, documented time window.
- Build an incident evidence set and evaluate interpretable cause rules (example: database connection exhaustion vs. latency increase without evidence of cause).
- Rank hypotheses by supporting and conflicting evidence. Present clearly named heuristic evidence strength (for example: strong/moderate/weak), or a documented heuristic score if justified. Never display an uncalibrated “82% probability” as scientifically measured confidence.
- Derive relevant recommendations from each supported hypothesis, with priorities and rationale.
- Re-evaluate idempotently when further evidence arrives. Persist evidence links and analysis provenance so results are explainable and testable.

Root cause is a **hypothesis** unless confirmed by reliable investigation evidence. The UI may describe the feature as intelligence analysis; it must not falsely claim generative AI or guaranteed causal diagnosis.

### 9. Proposed architecture and data model

Retain the agreed technology direction: Python, FastAPI, SQLAlchemy, Alembic, SQLite, Jinja2/vanilla JavaScript/locally served Chart.js. PostgreSQL-compatible patterns are desirable. Exact versions must be verified for the actual development environment; do not silently switch stacks or introduce paid services.

Logical modules: ingestion/validation, service inventory, telemetry queries, detection, correlation, hypotheses/evidence, recommendations, incident lifecycle, analytics, demo simulation, UI/API.

Proposed domain entities (physical names/schema subject to design review):
- Service: identity, description, relevant metadata.
- Metric definition: name/unit; metric observation: service, timestamp, value and source.
- Log event: service, timestamp, level, message and optional structured context.
- Deployment/event: service, timestamp, version/type and relevant attributes.
- Detected signal: detector output and supporting observation references.
- Incident: title, service, severity, status, time and resolution metadata.
- Incident evidence / correlation relation: source references and reason.
- Cause hypothesis: explanation, evidence strength, limitations, version/provenance.
- Recommendation: prioritization, advice, rationale and relevant hypothesis/evidence.
- Lifecycle event: status transition, time and note.

Proposed API capabilities: service list/detail, import or demo ingestion, metrics/logs/events/deployments list/detail, analysis execution, incident list/detail/state transition, correlation/evidence retrieval, health and analytics. Exact routes, schemas, transaction semantics and limits will be locked at the architecture gate, not invented by the frontend.

### 10. Canonical demonstration and acceptance

Use a deterministic synthetic service scenario inspired by the original visual. Prepare the data before generating the visual result.

Illustrative scenario (not measured production data): an order-service deployment v2.8.0 is recorded; database connection usage rises from around 20 to 100; error rate goes from about 0.2% to around 35%; latency rises from around 120 ms toward 4,500 ms; CPU usage rises from around 25% toward 95%. Structured log evidence may indicate connection pool errors. The investigator sees the related events, a plausible database connection exhaustion hypothesis and specific inspection steps. Temporal correlation alone must not prove the deployment caused the failure.

Independent demo services, including payment-service, user-service and web-service, exhibit healthy/degraded/incident states as supported by their telemetry. The original image's incident numbers and precise KPI values are illustrative; generated outcomes must be computed from the dataset.

Acceptance walkthrough:
1. Launch locally from documented prerequisites with an initialized database.
2. Open the dashboard and select/load the clearly marked demo scenario.
3. Confirm actual data is present and KPIs match the documented formulas and chosen range.
4. Verify the focal incident includes cross-signal evidence and understandable cause hypothesis.
5. Open the associated logs, metrics, deployment and chronology.
6. Verify relevant, distinct recommended actions and no claim of unsupported certainty.
7. Mark incident in progress and resolve it; verify state/history persists after reload/restart.
8. Confirm service health and incident analytics update according to explicit rules.
9. Try invalid/empty input, repeated analysis and unrelated events; verify predictable behavior, no duplicate incidents and no spurious correlation.
10. Compare actual desktop screenshots to the official visual reference; all required screens and actions are present.

“Time range” must be consistent or explicitly differentiated across panels. Define exact error-rate denominator, latency aggregation, CPU aggregation, baseline and comparison windows against the chosen source data before implementation.

### 11. Delivery gates

| Gate | Output and exit requirement |
|---|---|
| G0 — Product blueprint | Master document + reference locked. Any discrepancy with historical specification is discussed before coding. |
| G1 — Architecture/data contracts | Approved domain schema, input formats, metric definitions, correlation semantics, incident lifecycle, API and test strategy. |
| G2 — Data and demo | Reproducible normal/failure data, validation, migration and ingestion verified in clean local DB. |
| G3 — Intelligence | Detector, correlation, hypotheses and recommendations demonstrably work on the scenario, including negative tests. |
| G4 — Incident and service workflows | API and lifecycle persistence, health and analytics verified. |
| G5 — Frontend | Implement all required views and connect them to real backend responses; compare screenshot to reference. |
| G6 — End-to-end | Run clean setup, demo walkthrough, regression/security-boundary tests and visual checks. |
| G7 — Release | Deliver complete source, migrations, demo data generator, requirements, setup/run instructions, tests, screenshots and known limitations. |

Every gate: state its intended outcome before changing code; verify baseline; define acceptance; review changes and test evidence; record remaining gaps. Stop for approval on material scope changes. Passing unit tests is necessary but not proof of product completion.

### 12. Definition of done

The platform is complete only when all F01–F15 are demonstrated, the visual reference's functional information hierarchy is satisfied, and a user can complete the canonical workflow from the browser against genuine stored and computed data. Tests and clean-setup instructions must pass in a verified environment. Known limitations must be disclosed.

Out of scope unless separately approved: real production monitoring agents, external SaaS integrations, multi-tenant authentication, production cloud deploy, paid APIs, automated remediation against live services, LLM/model training, forecasting and arbitrary extra features.

### 13. Change-control record

- v1.0 (19 Dec 2026): Consolidated confirmed local-first constraints, the saved OpsIntel reference and the requested investigation-centered product direction following a read-only audit. The exact old written blueprint was not fully recovered. Implementation defaults and architecture must be reviewed at G1; do not present them as historical facts.
- No source code was modified during creation of this blueprint.
- For future development conversations, attach this document and the original dashboard image as reference material. Use this document as the product acceptance contract; do not substitute an implementation README for the contract.
