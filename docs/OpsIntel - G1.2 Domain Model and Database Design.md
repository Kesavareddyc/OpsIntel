# OpsIntel — G1.2 Domain Model and Database Design

**Revision:** 0.1 — proposed data contracts, pending user approval  
**Date:** 19 December 2026  
**Parent gate:** G1 — Architecture/data contracts  
**Predecessor:** G1.1 — System Architecture Design, explicitly approved by the user.  
**Implementation status:** Design only; no application code, database creation, migrations or dependency installation.

## 1. Authorities and outcome

- [Locked Master Product Blueprint v1.0](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal), read in full.
- [Approved G1.1 System Architecture Design](https://chatgpt.com/library?file_id=libfile_f30ef15c40ec8191ac489c51fffbe8e4&account_id=personal), read in full. Its original saved revision says "pending approval"; the user's explicit approval in the conversation supersedes that status, not its design content.
- [Locked dashboard visual reference](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal), inspected in G1.1; visual contract remains unchanged.

G1.2 specifies a proposed relational data model, physical table contracts, identities, constraints, ingestion normalization and persistence boundaries. The goal is an explainable operational investigation, not one incident per anomalous metric. These table names, representation choices, limits and semantics are engineering proposals for review, not previously locked product requirements. All F01–F15 and ten screens remain mandatory. SQLite is the default local database; SQLAlchemy and Alembic are unchanged. PostgreSQL compatibility is a development goal and must be verified later. No external service or paid dependency is introduced.

## 2. Main decisions

| Decision | Proposal |
|---|---|
| DM-01 | One local relational database; a dataset is a logical scope, not a user account or tenant. Demo and imported datasets are separate. |
| DM-02 | Immutable normalized telemetry with a common event identity and typed metric/log/deployment/operational payloads. No unconstrained "source type + ID" reference. |
| DM-03 | Globally unique surrogate integer IDs, dataset-scoped stable business keys, composite scoped foreign keys for evidence. IDs have no semantic meaning. |
| DM-04 | One canonical source stream per service/metric so overlapping series do not silently double-count KPIs. Detailed unweighted/weighted metric semantics are proposed below; full formula review remains G1.3. |
| DM-05 | Analysis runs are separate from ingestion; detected signals and investigation revisions preserve input provenance and evidence links. |
| DM-06 | Incident is a persistent service-level investigation; evidence and hypotheses are linked to immutable investigation revisions. Later review defines explicit compatible episode grouping and recurrence. |
| DM-07 | Human lifecycle transitions are append-only and separate from automatic analysis revisions. A resolution is an operator decision, not proof of service recovery. |
| DM-08 | Normalized tables plus bounded JSON only for optional attributes, versioned configuration and summaries; do not store core relationships as JSON lists. Health and analytics are computed read models, not hardcoded counters. |

Trade-off: additional evidence/revision relationships cost storage and complexity, but preserve provenance and investigation history. Keep the local model cohesive; no distributed data stores, queues, search clusters or fictitious account tables.

## 3. Conceptual relationships

```mermaid
erDiagram
    datasets ||--o{ services : contains
    datasets ||--o{ telemetry_sources : identifies
    datasets ||--o{ metric_definitions : defines
    telemetry_sources ||--o{ import_batches : imported
    import_batches ||--o{ telemetry_events : first_ingests
    services ||--o{ telemetry_events : produces
    telemetry_events ||--o| metric_observations : payload
    telemetry_events ||--o| log_events : payload
    telemetry_events ||--o| deployments : payload
    telemetry_events ||--o| operational_events : payload
    services ||--o{ metric_streams : has
    metric_definitions ||--o{ metric_streams : defines
    telemetry_sources ||--o{ metric_streams : supplies
    metric_streams ||--o{ metric_observations : contains
    datasets ||--o{ analysis_runs : analyzed
    analysis_runs ||--o{ detected_signals : first_produced
    detected_signals ||--o{ signal_evidence : grounded_by
    telemetry_events ||--o{ signal_evidence : references
    services ||--o{ incidents : affected_by
    incidents ||--o{ incident_revisions : investigated
    analysis_runs ||--o{ incident_revisions : produced
    incident_revisions ||--o{ incident_evidence : includes
    telemetry_events o|--o{ incident_evidence : raw_evidence
    detected_signals o|--o{ incident_evidence : signal_evidence
    incident_revisions ||--o{ cause_hypotheses : proposes
    cause_hypotheses ||--o{ hypothesis_evidence : evaluates
    incident_evidence ||--o{ hypothesis_evidence : supports_or_conflicts
    incident_revisions ||--o{ recommendations : advises
    cause_hypotheses o|--o{ recommendations : optional_basis
    recommendations ||--o{ recommendation_evidence : explains
    incident_evidence ||--o{ recommendation_evidence : basis
    incidents ||--|{ lifecycle_events : history
```

The diagram omits many scoped keys and local_settings for legibility. For a telemetry event, exactly one matching payload is mandatory collectively (not four optional payloads in an accepted write). For an incident_evidence row, exactly one raw-event or detected-signal relationship is mandatory. A signal must link actual input records; a hypothesis must cite evidence; a recommendation must cite evidence and may link a supported hypothesis. The parent incident is retained even if analysis later abstains or revises a hypothesis.

## 4. Shared physical conventions

- ID: integer surrogate primary key, positive, with portable SQLAlchemy mapping that supports SQLite integer PK and PostgreSQL equivalents. Never derive business identity from sequential values or hardcode screenshot IDs.
- Scope: every dataset-owned row carries dataset_id, and every service-specific evidence/investigation row carries service_id directly or via an enforced parent key. Composite parent UNIQUE constraints expose (dataset_id, id), (dataset_id, service_id, id) and, for revision-owned children, (dataset_id, service_id, incident_revision_id, id) as required by referencing FKs, even though id is globally unique.
- Timestamps: canonical UTC, microsecond precision, stored using one SQLAlchemy UTC-normalization policy appropriate to both engines (UTC-naive storage with aware UTC serialization, proposed). Input requires explicit Z/offset; normalize once. Reject invalid/ambiguous timestamps and more than six fractional digits rather than silently round. Distinguish event time, ingest time, detection time, revision generation time and human action time. Event-time queries use [from,to); outputs use ISO-8601 UTC and UI can label a display timezone. No default inference from the current clock for historical telemetry.
- Types: bounded text strings; integer counts nonnegative; finite numeric values only; key/fingerprint strings; explicit portable string enums with named check constraints. Boolean values not accepted as numeric telemetry. Optional JSON is serialized with strict finite values and bounded depth/size; core IDs, timestamps, statuses, links and aggregation values remain relational.
- Required fields are NOT NULL unless marked optional below. Validate semantics in application when DB checks cannot express them portably. Enable SQLite foreign-key enforcement for every connection. No unscoped references or spoofed dataset selection.
- IDs and ties deterministic: queries sort by event_at then stable id or documented business key; metric streams are unique per service/definition.

## 5. Physical schema proposal — 23 tables

Notation: PK = primary key; FK = foreign key; UQ = unique constraint; ? = nullable. Fields are conceptual physical contracts, not executable DDL. Dataset/service scope columns may be inherited via a parent key only when all protected relationships are enforceable. Timestamps use section 4.

### A. Dataset, source and catalog (six tables)

| Table | Fields | Relationships and integrity |
|---|---|---|
| datasets | id PK, dataset_key, name, kind (demo/imported), created_at, input_revision, demo_scenario? , demo_seed?, demo_version? | UQ dataset_key; revision starts 0 and increments on committed input or semantic catalog changes; demo provenance required for demo, null for imported. |
| telemetry_sources | id PK, dataset_id FK, source_key, name, kind (demo/import), created_at | UQ(dataset_id, source_key), UQ(dataset_id,id); source kind demo maps to dataset kind demo; source kind import maps to dataset kind imported. |
| services | id PK, dataset_id FK, service_key, display_name, description?, metadata?, created_at | UQ(dataset_id, service_key); UQ(dataset_id,id); no deletion while referenced; stable normalized key, human-readable name. |
| metric_definitions | id PK, dataset_id FK, metric_key, display_name, unit, semantic_kind, definition_version, description? | UQ(dataset_id,metric_key); UQ(dataset_id,id); unit/semantic immutable once observed; new incompatible definition requires a new version/key and review. |
| metric_streams | id PK, dataset_id, service_id, metric_definition_id, source_id, representation | Same-dataset FKs to service, definition, source; UQ(dataset_id,service_id,metric_definition_id) enforces one canonical source per service/metric; fixed representation after observations exist. Expose scoped key incl. source and representation for observation FK. |
| import_batches | id PK, dataset_id, source_id, batch_key, payload_digest, status, received_at, completed_at?, accepted_count, duplicate_count, rejected_count, error_summary? | Scoped FK to source; UQ(dataset_id,source_id,batch_key); counts nonnegative; one logical result per batch key and hash. status = received/accepted/rejected; failed analysis is not rejected ingestion. |

Dataset/metric definitions are scope-specific so demo and imported names can coincide without joining. Catalog defaults for demo are generated reproducibly. Users register named services explicitly in supported local controls; imports of unknown service keys reject without silently creating services (registration/import workflow will be mapped to UI/API in later G1). A trusted demo loader registers its own catalog through the same validated application path.

### B. Normalized telemetry (five tables)

| Table | Fields | Relationships and integrity |
|---|---|---|
| telemetry_events | id PK, dataset_id, service_id, source_id, first_batch_id, external_event_key, kind (metric/log/deployment/operational), event_at, ingested_at, input_revision, content_digest | UQ(dataset_id,source_id,external_event_key); scoped service/source/batch FKs; expose UQ(dataset_id,service_id,id,kind) and scoped tuple including source and event_at for typed payloads; immutable after commit. |
| metric_observations | event_id PK/FK, dataset_id, service_id, source_id, event_kind fixed metric, observed_at, metric_stream_id, representation, window_start?, scalar_value?, numerator_count?, denominator_count?, total_value?, sample_count? | Scoped event FK including source, kind and event_at; scoped stream FK incl. representation; UQ(metric_stream_id,observed_at); input shape follows section 6. No overlapping interval observations in the same stream. |
| log_events | event_id PK/FK, dataset_id, service_id, event_kind fixed log, level, message, error_code?, trace_id?, context? | Scope+kind FK to telemetry_events. level = debug/info/warning/error/critical; message nonblank; context optional bounded structured metadata. |
| deployments | event_id PK/FK, dataset_id, service_id, event_kind fixed deployment, version, deployment_status?, previous_version?, change_ref?, summary?, metadata? | Scope+kind FK; version required; status = succeeded/failed/in_progress/unknown when supplied; deployment identity comes from event key, not version alone. |
| operational_events | event_id PK/FK, dataset_id, service_id, event_kind fixed operational, event_type, summary, severity?, context? | Scope+kind FK; event type defined in import contract (for example restart/config_change/dependency_warning); no arbitrary executable payload. |

For metric_observations, observed_at is a duplicate of telemetry_events.event_at solely to enforce stream-level uniqueness and range lookup; composite FK ensures equality. Each typed payload has a fixed checked event_kind and a composite FK to the matching parent. Accepted writes insert exactly one parent and matching child in a single transaction; service/event kind and identity are not mutable. The cross-table "at least one child" invariant is enforced by the sole ingestion application service and tested with invariant audits; ordinary FKs enforce child-to-parent but not mandatory child existence. Avoid raw polymorphic references.

### C. Analysis and incident investigation (nine tables)

| Table | Fields | Relationships and integrity |
|---|---|---|
| analysis_runs | id PK, dataset_id FK, service_id? , range_from, range_to, input_revision, strategy_version, configuration_snapshot, request_fingerprint, attempt_no, status, requested_at, started_at?, finished_at?, result_summary?, error_summary? | Scoped optional service FK; UQ(dataset_id,request_fingerprint,attempt_no); range_from < range_to; status queued/running/succeeded/failed; result summary includes coverage/insufficient data, not made-up alerts. "queued" means recorded local request, not an external queue. |
| detected_signals | id PK, dataset_id, service_id, first_run_id, anchor_event_id, detector_key, detector_version, signal_fingerprint, signal_type, event_at, detected_at, severity, observed_value?, baseline_value?, deviation?, direction?, metric_definition_id?, explanation | Same-scope run/dataset and raw-event anchor; scoped optional metric_definition FK; UQ(dataset_id,service_id,signal_fingerprint); metric signal requires correct definition/unit, anchor, observed/baseline when available and direction; structured log signals need not have numeric fields. Immutable versions capture actual detector evidence. |
| signal_evidence | id PK, dataset_id, service_id, signal_id, event_id, role, reason | Scoped FKs to detected_signals and telemetry_events; UQ(signal_id,event_id,role); role anchor/baseline/support/context. At least one anchor link matching signal anchor required; baseline links captured when used. |
| incidents | id PK, dataset_id, service_id, episode_key, status, opened_at, acknowledged_at?, resolved_at?, lifecycle_version | Scoped service FK; UQ(dataset_id,service_id,episode_key); status open/in_progress/resolved; stable incident identity independent of severity, metric or current revision. Multiple unrelated episodes in a service allowed. |
| incident_revisions | id PK, dataset_id, service_id, incident_id, analysis_run_id, revision_no, content_fingerprint, title, summary, severity, started_at, last_evidence_at, first_detected_at, generated_at, investigation_state, limitations? | Scoped incident and run FKs; UQ(incident_id,revision_no); revision_no increases; state supported/insufficient_evidence; immutable revision snapshot. First detection time records the original creation analysis and stays fixed across revisions; started_at may be refined when earlier evidence is justified. Severity and title read from latest revision; lifecycle status read from incident/history. A new revision may be appended only on material content change relative to current revision. |
| incident_evidence | id PK, dataset_id, service_id, incident_revision_id, event_id?, signal_id?, relationship, explanation | Scoped FKs to a single revision and raw event OR signal; check exactly one non-null; UQ(incident_revision_id,event_id), UQ(incident_revision_id,signal_id) (NULL permitted in counterpart). Relationship = symptom/context/candidate_change/conflicting; retain actual timestamps through linked source. Correlation is a relationship, not proof. |
| cause_hypotheses | id PK, dataset_id, service_id, incident_revision_id, rule_key, rank, summary, explanation, evidence_strength, limitations, rule_version | Scoped revision FK; UQ(incident_revision_id,rank), UQ(incident_revision_id,rule_key); rank positive, strength weak/moderate/strong; no scientifically uncalibrated probability. No rows if no defensible hypothesis. |
| hypothesis_evidence | id PK, dataset_id, service_id, incident_revision_id, hypothesis_id, incident_evidence_id, role, rationale | Composite FKs require both hypothesis and evidence belong to same revision; UQ(hypothesis_id,incident_evidence_id); role supports/conflicts/context. At least one supporting evidence link required for a displayed hypothesis. |
| recommendations | id PK, dataset_id, service_id, incident_revision_id, hypothesis_id?, recommendation_key, priority, title, advice, rationale | Scoped revision and optional same-revision hypothesis FK; UQ(incident_revision_id,recommendation_key), UQ(incident_revision_id,priority) with positive priority order. Advisory only; no executed command, remote remediation or automatic rollback fields. |

Notes:
- detected signal means a positive meaningful detector result; insufficient data is a coverage/result state, not a synthetic signal. A later change to a signal produces a new fingerprint and evidence; old records remain historical.
- Run scope: service_id NULL means all services in the selected dataset. All derived rows reference a run in the same dataset; non-null run service must match derived service (application guard and integration test). A composite service FK cannot match nullable all-service scope directly.
- signal_fingerprint canonicalizes detector/version, anchor, stable evidence identities/values, detector configuration and output semantics; not rerun timestamp/run ID. Unchanged evidence reuses the signal. Changed baseline/evidence produces a new version even for same anchor.
- incident_revisions.content_fingerprint includes all material summary, severity, start/last evidence, evidence relations, hypotheses, recommendations and versions, excluding run ID/generation timestamp; compare to current revision, not a global uniqueness constraint, because legitimate state may return A→B→A. Last revision is max revision_no; no stale cache pointer. First revision must exist before incident is published; append new derived records atomically.
- incident evidence may cite a raw log/deployment event or a signal whose own raw/baseline inputs are navigable. The UI timeline resolves event timestamps from those references and deduplicates display of the same underlying record where appropriate.
- Exact detector thresholds, compatible symptom families, temporal windows, episode key assignment, severity, late-event handling, stale/insufficient analysis behavior and recurrence after resolution are remaining G1 algorithm decisions. This schema deliberately does NOT enforce one active incident per service or metric.

### D. Evidence, lifecycle and settings (three tables)

| Table | Fields | Relationships and integrity |
|---|---|---|
| recommendation_evidence | id PK, dataset_id, service_id, incident_revision_id, recommendation_id, incident_evidence_id, rationale | Composite same-revision FKs; UQ(recommendation_id,incident_evidence_id). Each recommendation needs at least one real evidence link. Diagnostic advice may have no hypothesis if evidence is insufficient to justify a cause. |
| lifecycle_events | id PK, dataset_id, service_id, incident_id, sequence_no, action, from_status?, to_status, occurred_at, note?, command_key? | Scoped incident FK; UQ(incident_id,sequence_no); UQ(incident_id,command_key) for non-null commands; action opened/acknowledged/started/resolved; opening history required; resolved note nonblank; immutable history. |
| local_settings | id PK fixed singleton, active_dataset_id? FK, updated_at, revision | Only supported settings/dataset context; active_dataset_id nullable for initial empty app. Additional allowed typed settings require review. No user passwords, remote keys or fictional account preferences. |

23 tables = 6 catalog/provenance + 5 telemetry + 9 investigation + 3 evidence/lifecycle/settings. No standalone health or analytics counter table. Query-based read models derive from canonical input and investigation state. If later profiling justifies caches, they must be invalidatable, derived and approved, not primary truth.

## 6. Metric input representation

Proposed seeded definitions, matching the canonical demo and all required KPIs:

| Metric key | Unit | Semantics | Canonical observation |
|---|---|---|---|
| cpu_usage | percent | Gauge, 0–100 | timestamped finite scalar in range |
| response_time | ms | Mean duration | interval sum of measured durations and count of measured responses |
| error_rate | percent | Count ratio | interval failed requests / total eligible requests |
| db_connections | count | Gauge, nonnegative integer | timestamped number of used database connections |

Additional named metric definitions may use supported gauge/mean/ratio semantics, explicit units and bounds; never aggregate incompatible units. User-facing name and unit are resolved from catalog, not inferred from string suffix.

Representations:
- gauge: scalar_value required, no interval/count fields.
- count_ratio: window_start < observed_at; integer numerator_count and denominator_count required; 0 <= numerator <= denominator; other value fields null. Denominator zero is a recorded interval with no computable rate (null), not 0%.
- sample_mean: window_start < observed_at; finite nonnegative total_value and sample_count required for response_time. sample_count zero requires total_value zero and yields null mean. Other value fields null.
- reported_point: an explicitly reported point for a metric whose true aggregate requires counts (e.g. 35% error rate without request counts or an already-averaged duration). A finite scalar in valid unit/domain is required; no interval/count fields. May be drawn as a trend but must not be treated as request-weighted or duration-weighted aggregate without necessary weights. Do not fabricate counts, and show unavailable aggregate if no valid supported formula.
- Representation fixed for a stream; check required/null field combinations. Metric observation event_at is observed_at, and interval meaning is [window_start, observed_at), i.e. event_at marks the interval end. Nonoverlap within each canonical stream enforced by serialized validation. Any bucket that straddles a selected range must follow a documented inclusion/coverage policy; never pretend to know partial-bucket counts. Point observations have their own instant semantics.

Metric catalog is seeded with these canonical semantics in demo; source inputs requiring alternative units are explicitly normalized under a reviewed adapter, or rejected. No automatic reinterpretation of CPU fractions as percent or seconds as milliseconds.

G1.3 will lock formulas, selection windows, temporal coverage, permitted comparisons, count-based error eligibility, latency sampling, CPU aggregation and detector baselines. Data schema stores required numerator/denominator and sum/count instead of averaging percentages or already-averaged latencies incorrectly. Zero samples and missing data remain distinct from measured zero.

## 7. Ingestion normalization and identity contract

### Proposed local import formats

- Primary canonical format: UTF-8 JSON batch envelope for mixed typed telemetry; schema_version, dataset context, source_key, batch_key, records.
- A metric CSV adapter maps a fixed, documented header and rows into the same normalized record shape. Exact filename/multipart and response/API mapping in remaining G1. CSV is not the only ingestion path. Structured logs, deployment and operational events use JSON typed records.
- Dataset ID is selected in the application; reject conflicting caller scope. Source_key resolves a registered dataset source. Each record identifies a registered service_key, external_event_key, kind, event_at, and typed data. Preserve original occurrence time after UTC normalization.
- Fields for metric payload follow section 6 and include metric_key; source/metric maps to the canonical stream. Logs contain level/message and optional context/error code/trace ID. Deployments contain version/time/status and optional previous_version/change_ref/summary. Operational events contain event_type/summary and optional severity/context.
- Normalize service/source/metric keys by strip + case-insensitive ASCII slug rules (lowercase, digits, hyphens/underscores; no control characters; maximum 64 chars). Display names remain separate (nonblank up to 128 chars). External event keys are source-assigned opaque case-sensitive strings, nonblank up to 128 chars; preserve exact meaningful case and reject leading/trailing whitespace rather than silently change identity.
- If CSV has no event key, deterministic adapter key derived from canonical metric stream identity + timestamp; record content digest still detects contradictory measurements. JSON records require explicit stable keys. Demo derives deterministic keys from seed, scenario version, logical service/type/time. Separate dataset IDs prevent cross-demo and imported-data collisions.
- Canonical content_digest covers normalized service, kind, event time, validated typed payload/metric key and semantic definitions; stable serialization (sorted object keys, canonical timestamp/numbers), SHA-256 proposed. Exclude import batch and ingress timestamp. Duplicate handling compares normalized canonical content alongside digest where needed, not raw whitespace or object order.

### Proposed bounded validation defaults (review before G2)

| Boundary | Default |
|---|---|
| Entire request body | 2 MiB maximum; actual bytes enforced, not Content-Length alone |
| File upload body / UTF-8 payload | 1 MiB maximum |
| Batch | 5,000 records maximum across types |
| Individual log message | 4,096 Unicode characters maximum |
| Optional context/metadata object | 8 KiB encoded, maximum nesting depth 8; finite JSON values |
| Version/change refs | 128 chars maximum |
| User note | 2,000 chars maximum; trim and require meaningful text for resolution |

These are proposed local-development safeguards, not inherited or implemented limits. Reject oversized/invalid encoding, unknown record types and malformed fields with bounded, indexed error information. No file extraction, network retrieval, arbitrary code or command execution. Treat all free text as untrusted and escape in UI.

### Idempotency, duplicates and conflicts

| Case | Proposed outcome |
|---|---|
| Same source/event_key and same normalized content | Duplicate; retain original event, ingest timestamp and first batch; no new input revision for duplicate-only batch. |
| Same source/event_key with different canonical content | Conflict; report clearly; no overwrite or silent replacement. |
| Different event key but same metric stream + observed_at | Reject as a slot/key conflict even if measurement matches; report existing observation reference, never double-count or create an alias. |
| Multiple records in a batch with same key | Collapse exact duplicates and count them; any conflicting payload rejects the batch. |
| Same batch_key and same canonical batch hash | If final, return existing result; if still received, report in-flight or follow guarded recovery policy. Do not rerun ingestion implicitly. Explicit analysis retry is separate. |
| Same batch_key and changed payload | Conflict; caller must correct and submit a new batch key. |
| New record for unknown service/metric or wrong canonical source | Reject, no silent new service, unit conversion or mixed source aggregation. |
| Historical/late timestamp within accepted format | Insert as immutable fact; later G1.3 defines affected re-analysis and historical context. |

Final v0.1 choice for same-slot metric input: reject even if identical with a different key; the importer can reuse the original stable key. This keeps source identity unambiguous without an alias registry. Source event identity is scoped by dataset and source; identical external keys in separate datasets/sources are permitted.

Atomic batch rule: stage validated parse and normalization first, validate DB-dependent identity/stream/interval constraints in guarded transaction, then commit all unique accepted facts together or none. Duplicate-only success allowed. When the envelope/source identity and canonical batch hash are available, a rejected batch may persist bounded administrative error/counters in a separate minimal batch record; unparseable/invalid envelopes without stable identity are reported without creating a batch row. No domain writes or revision increment. If acceptance is interrupted, transaction rollback leaves no partially accepted raw telemetry. If analysis fails afterward, accepted raw data stays stored.

## 8. Transactions, run provenance, historical correctness

### Ingestion

Single transaction for accepted batch status, typed event rows, first-batch provenance, and dataset input_revision increment exactly once for changed input. Each accepted event records that revision. Catalog additions/semantic configuration affecting computation also increment the input revision; immutable existing definitions and events stay stable. Do not change original facts after acceptance. Rejected batch status may be persisted outside rolled-back domain transaction. If process left a received batch record, recovery identifies incomplete record and a documented retry resumes safely or marks rejected (G1 orchestration review).

### Analysis

- Persist run request and attempt state. Snapshot dataset revision, eligible service/scope/range, algorithm version/config, input ordering and baseline coverage; ensure input for a run is consistent. Baseline query can look back before range_from, explicitly documented in strategy and persisted evidence links.
- Proposed use single local writer serialization plus transaction/version checks, not an external queue. Before publishing a run, verify dataset input revision and relevant lifecycle/revision preconditions; if changed, mark stale attempt failed with retryable reason without publishing partial derived state. Exact concurrency/retry mechanics remain G1 API/testing contracts. Snapshot metadata, immutable input rows and persisted links permit auditing; catalog definitions used by analysis must not be modified in place.
- All newly derived signals, evidence, incident/revision/hypotheses/recommendations, initial lifecycle opened events, and successful run publication commit consistently. Failed writes roll back; record failed attempt separately and preserve prior good results. Unchanged results do not append revisions or duplicate incidents. Repeated identical successful request may return existing run if current semantics/input revision/lifecycle reconciliation permit, otherwise execute idempotent re-evaluation.
- Stable incident identity episode_key is assigned by the approved grouping/recurrence policy (not service+metric alone). Historical incidents remain. Terminal resolved state not silently reopened; genuinely new episode creates distinct identity per later rule.
- Only material changes append incident_revisions; history remains accessible. Latest successful revision is the current investigation record. No analysis status update overrides human lifecycle history or resolution note. Stale derived results must be indicated when newer input lacks successful analysis; exact presentation/coverage policy G1.3/G1 API.

### Human workflow

Incident creation writes open state and first opened lifecycle event in one transaction. Proposed states open, in_progress, resolved; acknowledgement is an audited action, potentially same-state, and Mark as In Progress is a real transition. Resolution requires a nonblank note; exact allowed transitions/duplicate-command semantics are locked separately. lifecycle_version and next sequence prevent conflicting updates; state and next event update atomically. Operator resolution timestamp separate from event time. Never modify real applications, deployments, DB servers or connections from OpsIntel recommendations.

### Read models

- Dashboard: consistently scoped dataset, service, period, and snapshot; latest incident revisions, status/history, linked evidence, metric observations. Active counts/table and focal incident must agree under explicit selection semantics.
- Service health: computed independently from current valid telemetry/freshness/impact, with unknown/no-data. Closing an incident alone cannot assert recovery. No fake persisted health labels.
- Analytics: incident revisions + lifecycle events + services + metrics; historical as-of status/severity use revision/action timestamps, not present state presented as historical. No imputed resolution for open incidents. Full range and formula policy pending G1.3.
- Use a consistent dataset context and request-scoped read snapshot; never expose other dataset's evidence by guessing an ID.

## 9. Indexes, constraints and retention

Proposed lookup indexes (review against actual queries and EXPLAIN at G2/G4; not DDL):
- telemetry_events(dataset_id,service_id,event_at,id), (dataset_id,kind,event_at,id), (dataset_id,source_id,external_event_key) UQ.
- metric_observations(metric_stream_id,observed_at) UQ; typed payload event PK; log level/time filtering joins envelope using bounded queries, no new full-text search engine.
- analysis_runs(dataset_id,status,requested_at,id); detected_signals(dataset_id,service_id,event_at,id); fingerprint unique scoped.
- incidents(dataset_id,status,service_id,id); incident_revisions(incident_id,revision_no) UQ; evidence FK indexes (raw event/signal, incident revision); hypothesis/recommendation priority constraints; lifecycle_events(incident_id,sequence_no) UQ.
- Index every FK child key used by evidence traversal, deletion checks or joins as justified; avoid redundant indexes.
- FK policy RESTRICT for raw telemetry, service, catalog, incident and analysis history by default; no routine cascading deletion of evidence/human history. UI settings may offer confirmed dataset-scoped demo reset as a dedicated dependency-ordered transactional operation. It cannot delete imported dataset by default or touch old project files. No automatic pruning/retention or arbitrary whole-database reset. Explicit storage management/retention is later approved functionality.
- No schema-level partial index is necessary for active incident uniqueness; episode policy + scoped unique key and serialized analysis guard prevent duplicate episodes. Portable null semantics and composite FK behavior must be tested on SQLite; PostgreSQL portability is not claimed until checked.
- Alembic migration plan: establish catalog/settings and telemetry parents first; typed children/analysis parents next; investigation/revisions and children/history last. Initial migration on empty fresh DB only; verify upgrade from zero, FK/checks, unique constraints, rollback behavior and migrated temporary test DBs. Existing old database is never migrated in place.

## 10. Worked example (illustrative synthetic data, not implemented output)

| Recorded observation | Relation |
|---|---|
| order-service deployment v2.8.0 | raw deployment event; recent change context |
| database connections ~20 → 100 | metric gauge observations; detector can link baseline and candidate |
| error rate ~0.2% → 35% | ratio observations using actual failed/total counts |
| response time ~120 ms → 4,500 ms | sample-mean observations using stored sums and counts |
| CPU ~25% → 95% | gauge observations |
| structured pool exhaustion error | raw log event and relevant signal |

All records are in the same demo dataset and order-service identity. The eventual correlation strategy decides which are compatible related signals, generates one service failure episode where justified, and creates a revision with evidence rows. A potential database connection exhaustion hypothesis links direct log and connection evidence; deployment is context/possible contributor, not proof. Recommendation rows explicitly link relevant evidence; unrelated web-service degradation and payment/user-service normal or independent issue telemetry remain isolated by service and correlation rules.

This illustrates what the schema enables, not a claim that an algorithm has been run. Exact demo numbers, IDs and timestamps must be computed from generated raw records during G2/G3. An incident's current view and history must remain inspectable after in-progress/resolve actions, including prior revisions when new analysis appears.

## 11. Feature traceability (15/15)

| ID | Feature | Schema ownership / read model |
|---|---|---|
| F01 | Service inventory | datasets, services, telemetry relationships |
| F02 | Telemetry ingestion | telemetry_sources, import_batches, telemetry_events, typed payloads, stream definitions |
| F03 | Anomaly detection | metric observations, analysis_runs, detected_signals, signal_evidence |
| F04 | Event correlation | scoped telemetry/events/signals, incident_evidence relationship and explanation |
| F05 | Incident investigation | incidents, incident_revisions, incident_evidence, lifecycle |
| F06 | Cause hypotheses | cause_hypotheses, hypothesis_evidence, limitations and strength |
| F07 | Recommended actions | recommendations, recommendation_evidence and optional hypothesis |
| F08 | Incident lifecycle | incidents, lifecycle_events, notes and sequence/version |
| F09 | Service health | services, metric/log telemetry, incident impact; derived, not hardcoded |
| F10 | Metrics and trends | metric_definitions, metric_streams, metric_observations, linked detector signals |
| F11 | Logs | log_events, telemetry_events, scoped evidence |
| F12 | Deployments | deployments, telemetry_events, incident_evidence |
| F13 | Analytics | read model from metrics, incident revisions and lifecycle timestamps |
| F14 | Local demo experience | dataset kind, seed/version/source, normal ingestion and analysis |
| F15 | Settings | local_settings, active dataset and confirmed demo operations |

## 12. Screen traceability (10/10)

| Screen | Canonical read/write path |
|---|---|
| Dashboard | scoped health/analytics reads, active incidents/latest revisions, evidence/recommendations, metric streams, timeline, lifecycle |
| Incidents | filtered incidents + latest revisions with valid lifecycle commands |
| Incident Details | versioned investigation, raw evidence/signal input joins, hypothesis/recommendation citations, lifecycle history |
| Events & Correlation | telemetry_events + incident_evidence, typed metadata and explanation |
| Logs | log_events + telemetry_events, service/time/level/text filters and links |
| Metrics | definitions/streams/observations with linked signal and baseline evidence |
| Deployments | deployments + telemetry_events and actual correlation links |
| Services | service catalog registration/read, derived health and related telemetry/incidents |
| Analytics | scoped calculated metrics and incident state/severity/impact/resolution history |
| Settings | active context, legitimate local and demo data controls |

No screen or mandatory feature is dropped. The original visual hierarchy remains approved. Do not make the UI directly edit database tables or fabricate derived content.

## 13. Design validation cases and next review

These are acceptance scenarios, not executed tests.

| Case | Expected invariant |
|---|---|
| Same name and event key in demo/imported datasets | Two isolated records; no cross-dataset link, count or health leak |
| Raw event kind and child payload mismatch | Reject; no orphan or incorrect event |
| Evidence attached to different service/dataset or hypothesis/recommendation across revision | DB FK rejects, application rejects early |
| Same service has two incompatible failures | Grouping may create two incidents, not forced one-per-service |
| Reimport same canonical event/batch | Stable IDs, original ingest time, no duplicate count/revision |
| Conflicting event key, interval overlap, or different key same metric slot | Reject atomic batch, preserve prior committed data |
| Count ratio with zero requests / no duration samples | Null/unavailable aggregate, not fabricated zero |
| Unknown service, invalid timestamp, nonfinite value, invalid metric unit | Reject before domain commit, bounded report |
| Failure after import succeeds during analysis | Raw data stays, no partial derived output; observable failed run, retry |
| Identical successful analysis | No duplicate signals/incidents/evidence or repeated revision |
| New relevant evidence | New immutable revision where materially changed, old evidence/history preserved |
| Unrelated signals or conflicting cause evidence | Separate episodes or abstention according to G1 strategy; no false causal claim |
| Resolve then service still unhealthy | Lifecycle stays resolved; telemetry-based health remains unhealthy if indicated |
| Two concurrent state commands | Atomic guarded sequence; no lost update or duplicated action |
| Restart application | Latest derived revision, timestamps, lifecycle, provenance and active settings persist |
| Confirmed demo reset | Only intended demo dataset; imported data and legacy folder remain intact |
| Fresh migrations | Schema constraints verified on empty isolated SQLite, then portability review |

## 14. Review checkpoint

| Check | Status |
|---|---|
| G0 locked and G1.1 approved | Confirmed |
| Database support for F01–F15 and all ten screens | Pass — design traceability |
| Dataset isolation and evidence linkage design | Pass — contracts specified, runtime checks pending |
| Metric data supports honest weighted calculation | Pass — representation specified, formula review pending |
| No implementation, no legacy DB modification | Confirmed |
| Physical schema and ingestion contracts | Proposed; pending user approval and cross-contract review |
| G1.2 approval | Pending |
| G1 overall approval | Not complete |

**Remaining G1:** G1.3 proposed next step — exact metrics, detector/correlation/hypothesis/recommendation rules, including grouping/recurrence, temporal windows and baseline/coverage. Later G1 review completes lifecycle/health, API and UI contracts, security/limits, orchestration, test strategy and pre-implementation gate. Numbering of G1 substeps is a proposed engineering organization; G0–G7 remain unchanged. Reconcile these decisions with G1.2 before migrations.

Approval of G1.2 authorizes continued design only. Do not implement tables, write ORM code, initialize the new project or alter any existing project until the entire G1 plan has been approved.
