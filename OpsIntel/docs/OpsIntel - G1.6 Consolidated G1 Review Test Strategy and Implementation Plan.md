# OpsIntel — G1.6 Consolidated G1 Review, Test Strategy & Implementation Plan

**Date:** 19 December 2026  
**Status:** Final G1 design review — complete for user approval, not implementation  
**Product:** AI-Powered Operations Intelligence Platform (OpsIntel)  
**Budget:** ₹0 local demonstration; original stack preserved

## 1. Authority and exit decision

The Master Product Blueprint v1.0 and original Operations Dashboard Interface remain the authorities for scope and visual identity. G1.1–G1.5 were individually approved by the user; the user explicitly approved the two additive schema refinements in G1.3 and G1.4. The original saved documents' pending approval labels remain unedited. This consolidation is an engineering and delivery plan, not a replacement blueprint or a new proposal for the product.

| Authority | Status and controlling aspect |
|---|---|
| [OpsIntel - Master Product Blueprint v1.0.md](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal) | Locked F01–F15, ten functional screens, workflow, visual fidelity, G0–G7 and definition of done |
| [OpsIntel Operations Dashboard Interface.png](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal) | Locked visual reference; visually reviewed again at 1672×941 |
| [OpsIntel - G1.1 System Architecture Design.md](https://chatgpt.com/library?file_id=libfile_f30ef15c40ec8191ac489c51fffbe8e4&account_id=personal) | Approved modular monolith, module boundaries, fresh workspace, local-first |
| [OpsIntel - G1.2 Domain Model and Database Design.md](https://chatgpt.com/library?file_id=libfile_d7481497dab08191bfab559c2ca21568&account_id=personal) | Approved 23 tables, identities, source semantics, atomic normalization, FK/integrity and provenance |
| [OpsIntel - G1.3 Operations Intelligence Engine Design.md](https://chatgpt.com/library?file_id=libfile_a08cbf30002c8191a90178e49940d61a&account_id=personal) | Approved metric math, detector, correlation, hypotheses, recommendations, replay/recurrence; observed_revision_id explicitly approved |
| [OpsIntel - G1.4 Incident Lifecycle Service Health and Analytics Design.md](https://chatgpt.com/library?file_id=libfile_cb49c57a1da081918741a4a6a1b87599&account_id=personal) | Approved lifecycle, recorded health, analytics and qualification_state explicitly approved |
| [OpsIntel - G1.5 API UI Integration and Local Security Design.md](https://chatgpt.com/library?file_id=libfile_7161e3febe808191a2c2cdb30ea5d3a7&account_id=personal) | Approved exact API/view contracts, imports, orchestration, limits, local security and screen behaviors |

**G1 exit recommendation:** ready for user review and approval, subject to the explicit integration clarifications in section 4. No unresolved product-scope or technology substitution is being proposed. G2 environment readiness is unverified and is a separate preflight, not a design pass. No application source, migrations, dependency installation, test execution, Git initialization or product UI creation in G1.6. Existing project/folder/ZIP left untouched. Approving this document, including section 4 and the plan, authorizes only starting G2 under its preflight and gates; not G3–G7 without their own verification and progression reviews.

This design review checked the authoritative blueprint, the visual reference and the saved G1 documents. Source documents are retained unmodified with these local working-copy SHA-256 provenance values (not runtime verification or independent saved-file binary readback):

| Source | SHA-256 of reviewed local copy |
|---|---|
| Dashboard reference PNG | 32ccd19feb73b15276f0a956a0d9a11bde4b2ded2ba85b92059ac69824cd601a |
| G1.1 | dba02b895a3f3bb619a72667cf28cbc77d7761af6e27ccda6cb258b2096b0d31 |
| G1.2 | 20fa7c92c0c618ff0a63b5920be3b7e7b8163becd29da06831c0b8617f7cef21 |
| G1.3 | fc2a821ba533d98fe1f9eed77eafff3971f9ae1c55df9c8dc20dc52b438a4460 |
| G1.4 | 59ce419f5862fb2113c46277ef66c420c9757322f44471bfbc25695ca7660fdc |
| G1.5 | 1710b441809269ae0c9d1bb3f753410cd49adacc38124e69e4795efd68d8c260 |

For any discrepancy: preserve locked feature/visual/budget/technology requirements; later individually approved G1 decisions refine earlier proposals (not the blueprint); use G1.6 clarification only if approved. If an actual incompatibility remains or implementation threatens scope, stop and present a specific decision with alternative and affected tests before proceeding. No silent fallback to legacy product or unsupported UI.

## 2. Final consolidated architecture

The platform is an investigation-centered local operations intelligence system, not a CPU monitor, static dashboard, LLM, production monitoring agent or unrelated alert list. A local operator supplies recorded telemetry or selects a reproducible synthetic dataset. OpsIntel computes signals, correlates by service and compatible evidence, qualifies investigations, ranks possible causes by evidence strength and offers advisory actions. Operator state and history persist independent of measured service health.

```mermaid
flowchart TD
    UI[10 functional views: Jinja2 / JS / local Chart.js] <-->|same-origin| API[FastAPI /api/v1 + page routes]
    API --> APP[Application services: validation, scope, transactions]
    APP --> ING[Catalog, ingestion and demo]
    ING --> RAW[Immutable normalized telemetry]
    APP --> RUN[Explicit local analysis run]
    RAW --> RUN
    RUN --> DET[Detector]
    DET --> COR[Correlation, qualification, reconciliation]
    COR --> HYP[Hypotheses and evidence]
    HYP --> REC[Prioritized advisory recommendations]
    REC --> REV[Immutable investigation revisions]
    APP --> LIFE[Human lifecycle commands]
    LIFE --> HIS[Persisted lifecycle history]
    APP --> READ[Read models: metrics, health, dashboard, analytics]
    RAW --> READ
    REV --> READ
    HIS --> READ
    READ --> API
    RAW --- DB[(One local SQLite database / SQLAlchemy)]
    REV --- DB
    HIS --- DB
    MIG[Alembic migrations] --> DB
```

| Concern | Final design contract |
|---|---|
| Runtime | Python, FastAPI/Uvicorn, SQLAlchemy, Alembic, SQLite, Jinja2/CSS/vanilla JavaScript, locally served Chart.js, Pytest, Git. No paid APIs, CDN runtime, cloud, queue service, LLM or framework replacement. |
| Local operation | Canonical HTTP loopback 127.0.0.1:8000, one process/worker; datasets explicit; current selected dataset guard on operational writes; same-origin + token; no authentication claim. |
| Layers | Transport → application/use case → pure domain + repository contracts → persistence. Query read models deliver real server results; no template/JS duplicate business rules. |
| Persistence | 23 approved application tables with scoped composite FKs; canonical facts immutable; incident revisions and human events immutable; stable identity; Alembic controls schema; no migration of legacy DB. |
| Data flow | Typed JSON 4 telemetry kinds + metric CSV; strict canonical input and source/stream catalog; accepted atomic batch separate from analysis execution. Demo generator calls normal validation/ingest. |
| Intelligence | OIE-1, robust metric-specific baselines plus explicit eligibility, threshold persistence, compatible same-service evidence, qualification and deterministic reconciliation. Hypotheses are not causality; no numerical probability; recommendations advisory. |
| Lifecycle | Open → In Progress → Resolved; ack is action; direct resolve allowed with note; resolved terminal. Commands idempotent and exact observed revision scoped. |
| Service health | Read-only recorded dataset E snapshot from fresh eligible raw telemetry and explicit adverse/clearing conditions, independent of lifecycle and whether intelligence ran. Unknown where evidence insufficient; imported snapshot is not live. |
| Time and analytics | Event time for telemetry; record time for audit/backlog/resolution; exact [F,T) and interval full containment separately; comparison/coverage guards and no fictitious SLA. |
| UI | Nine nav destinations plus Incident Details; all ten views functional; coherent dashboard data; local assets; original hierarchy; no fake badges/actions/numbers. |
| Test approach | Pure unit tests, migrated database/transaction tests, API contract/security, fixture and restart integration, actual browser end-to-end and visual checks; planned below. |

### 2.1 Approved schema register (unchanged)

| Family (count) | Application tables |
|---|---|
| Dataset, source, catalog (6) | datasets; telemetry_sources; services; metric_definitions; metric_streams; import_batches |
| Normalized telemetry (5) | telemetry_events; metric_observations; log_events; deployments; operational_events |
| Analysis and investigation (9) | analysis_runs; detected_signals; signal_evidence; incidents; incident_revisions; incident_evidence; cause_hypotheses; hypothesis_evidence; recommendations |
| Evidence, lifecycle and settings (3) | recommendation_evidence; lifecycle_events; local_settings |

Total **23 domain tables** (exclude Alembic/SQLite engine metadata and indexes). First migration includes both already-approved refinements: lifecycle_events.observed_revision_id required same-dataset/service/incident FK, parent compound unique; incident_revisions.qualification_state enum qualified/no_longer_qualifies, not interchangeable with investigation_state supported/insufficient_evidence. No additional domain table, column, persistent account/health/analytics counter or shadow ID mapping. Use G1.2 section 5 field list and constraints, G1.3 section 10 and G1.4 sections 2,4; G1.5 exact transport contract. Enforce typed child existence at ingestion boundary plus invariant audit; scoped FKs and CHECK/UNIQUE as specified; no unconstrained polymorphic ID, no one-active-per-metric or one-active-per-service constraint. Never attach evidence solely via an unscoped ID.

### 2.2 Critical constants and non-negotiable calculations

| Specification | Approved value |
|---|---|
| Body / UTF-8 payload / record cap | 2 MiB actual request bytes, 1 MiB actual JSON/file, 5,000 records per batch |
| Log/context/note | log message ≤4,096 chars; optional context/metadata ≤8 KiB UTF-8, nesting ≤8; note ≤2,000 chars, nonblank resolve |
| Canonical catalog | cpu_usage percent gauge; error_rate percent count_ratio; response_time ms sample_mean; db_connections count gauge; reported_point is unweighted trend only |
| Time input | Explicit timezone/offset, canonical UTC, up to 6 fractional digits, reject invalid/unrepresentable arithmetic; event/ingested/detected/generated/action times separate |
| Range | [F,T) point events; count/mean include full interval with end ≤ T, no partial count proration; default latest dataset event+1µs minus 24h |
| Aggregation | 100×sum(failures)/sum(eligible attempts); sum(measured ms)/sum(measured attempts); CPU mean of per-service gauge means; DB latest/true series; zero denominator/null ≠ measured 0 |
| Comparison | Equal-duration previous event range, same semantics/representation and contributing streams, ≥80% coverage of each configured stream in both; deltas pp or ms; active backlog uses record-time snapshot separately |
| Baseline | 30 nearest preceding eligible observations within 6h; min 10; median/MAD robust scale floor, ≥3.5 robust deviation + material effect; ≥6 high-magnitude |
| Eligibility | ≥20 eligible request attempts and ≥10 actual duration samples for detector; interval duration ≤10m for absolute threshold; immediate adjacent pair contiguous for interval confirmation |
| Canonical floors/effect | CPU 2 pp/10 pp; error 0.2 pp/2 pp; latency 20ms/100ms; DB 2 count/10 count; DB pressure ≥max(10, 50% median) with significant deviation, never infer capacity |
| CPU warning/critical | ≥80% / ≥90%; critical resource signal alone not critical incident or unhealthy request failure |
| Error warning/critical | ≥5% / ≥20%, threshold-eligible observation, confirmed pair |
| Latency warning/critical | ≥500ms / ≥2,000ms, threshold-eligible observation, confirmed pair |
| Correlation | same dataset & service, core gap ≤15m, shared/context radius ≤10m, preceding deployment/config ≤30m; ≥3 identical signature/target logs within ≤10m for repeated unclassified gate |
| Fitness | six independent Q1–Q6 eligibility gates G1.3; severity critical/high/medium/low by actual strongest condition; unrelated/ambiguous cores not merged/double credited |
| Analysis bounds | ≤20,000 raw events/service and ≤50,000 per all-dataset replay, full scoped history; one admitted run; oversize explicit failure; no silent truncation |
| Health | Dataset E latest committed event; inclusive [E−10m,E]; normal pair every required core stream for Healthy; adverse conditions, clearing and precedence per G1.4; historical lookback up to 6h under same per-scope cap |
| Lifecycle | sequence/version 1 on opened; manual actions must match latest revision and lifecycle version; exact replay key before new-command stale check |
| Query transport | /api/v1, /d/{dataset_id}/...; decimal string identities/large exact counts; default list 50 max100, offset cap 50,000; 5,000 chart points/stream and max 366 analytics buckets |
| Focal and history | Current active open/in_progress from same coherent read snapshot; severity then freshness/qualification/cause tie order per G1.4; count/table/focal consistent; exact historical revision/event links |
| Demo | scenario operations_incident_v1, seed 42 default, deterministic versioned event clock; explicit synthetic label; no hardcoded incident or KPI |
 
The exact G1.3 equations, gates, compatibility table, hypothesis atoms/ranking and G1.4 health/analytics rules remain controlling; this register is a summary, not a reduced replacement. Do not substitute old CPU-only z-score algorithm, older one-active-per-metric constraint, old API paths or old UI.

## 3. Scope preservation and test ownership

### 3.1 Feature-to-gate acceptance traceability (15/15)

A gate listed as building a backend capability does not establish the feature complete until its browser interactions and evidence pass G5/G6.

| ID / Locked requirement | Build and integrate | Required final feature proof |
|---|---|---|
| F01 Service inventory | G2 catalog; G4 read APIs; G5 Services | Register names through UI; service scoped to dataset; health/metrics/incidents/logs/deployments drill-downs work |
| F02 Telemetry ingestion | G2 normalize/atomic commit; G4 transport and security; G5 Settings | Browser imports mixed JSON and metric CSV, actual records, error/duplicates, atomic conflict; separate analysis status |
| F03 Anomaly detection | G3 core engine; G4 query; G5 Metrics | actual value/baseline/units/direction/severity, signal evidence, sample bounds and negative tests |
| F04 Event correlation | G3 grouping/context; G4 evidence APIs; G5 Events | chronological actual linked facts, explanation, exact scope, unrelated and ambiguous signals not falsely assigned |
| F05 Incident investigation | G3 qualification/revisions; G4 query; G5 detail/focal | stable meaningful ID, service/title/severity/time/current status, multiple same-service issues when justified, no duplicate |
| F06 Cause hypotheses | G3 evaluator; G4 links; G5 detail/focal | source-backed ranked strength, limitations and conflicts; measured critical case may have insufficient cause |
| F07 Recommended actions | G3 templates/priorities; G4 evidence APIs; G5 panels | distinct ordered advice linked to actual evidence, full available recommendations in details, no auto execution |
| F08 Incident lifecycle | G3 initial opened; G4 commands/history; G5 buttons | acknowledgement/start/resolve/note, stale guard, replay, restart persistence, terminal resolution and recurrence |
| F09 Service health | G4 pure read models; G5 health cards | healthy/degraded/unhealthy/unknown based on raw fresh evidence, closing incident not false recovery |
| F10 Metrics and trends | G2 weights; G3 formulas; G4 summaries/series; G5 charts | correct aggregation/coverage and comparisons, time/unit axis labels, null gaps and baselines/markers |
| F11 Logs | G2 records; G4 queries; G5 Logs | filter service,time,level,text and inspect exact incident-associated log; escaped text |
| F12 Deployments | G2 records; G3 association; G4 query; G5 Deployments | real version/time/status/change and candidate evidence; temporal association not causal claim |
| F13 Analytics | G4 record-time analytics and event metrics; G5 charts | status/severity/service/cohort/trends/duration counts computed with scopes and actual time; no SLA inference |
| F14 Local demo | G2 deterministic generator; G3 intelligence; G4 run; G5 load/settings | browser loads new isolated demo, normal/degraded/correlated critical/unrelated issue, no manual curl setup |
| F15 Settings | G2 scope/catalog; G4 guarded APIs; G5 UI | real dataset selection, import/catalog/run/history, guarded demo reset; no fake account settings |

### 3.2 Screen integration and acceptance (10/10)

G5 implements one shared reference-faithful shell and **all ten** screens; G6 exercises each against genuine data. Exact G1.5 routes/DTOs are source of truth. The ninth navigation item is Settings; Incident Details is the tenth screen linked from IDs/titles/actions, not an extra nav entry. B=/api/v1; D=B/datasets/{dataset_id}. No standalone login, alert-placeholder, unrequested eleventh screen or static fake demonstration.

| Screen/route | Required acceptance at G5 and G6 |
|---|---|
| Dashboard /d/{id}/dashboard (root no selection) | exact four KPIs and valid comparisons; time range/refresh, focal investigation plus qualitative analysis/key evidence, ranked actions and working start/details, real metric chart/correlated timeline, active list and health. Row/count/focal same scope and snapshot. |
| Incidents /d/{id}/incidents | current status/severity/service/text/opened range filters, paging, detail navigation, current command dialog, actual note and lifecycle result. |
| Incident Details /d/{id}/incidents/{incident_id} | precise selected revision, qualification vs cause vs status, support/conflict links, linked events/metrics/logs/changes, recommendation evidence and append-only history, accessible historical revision mode read-only. |
| Events & Correlation /d/{id}/events | raw and correlated modes, event time/service/kind/text filters; exact event+evidence metadata, explanations, unassigned signal visibility and actual detail links. |
| Logs /d/{id}/logs | service/level/time/text filters, record/source, incident/revision evidence mode, plain escaped message, trace/error code when available. |
| Metrics /d/{id}/metrics | actual registered service/metric selection, range/coverage, raw interval or point value and unit, baseline/marker evidence, gaps, tooltip plus accessible table, separate compatible axes. |
| Deployments /d/{id}/deployments | release version/previous version/time/status, service/filter/change evidence links, no implied remediation. |
| Services /d/{id}/services | register/inspect services by name, recorded E health reasons and freshness, independent workflow state, service detail expands and links, historical health drill-down when selected explicitly. |
| Analytics /d/{id}/analytics | distinct record vs event ranges, opened/resolved trend, counts/backlog/cohort mean/median/n, severity/service distribution, actual cohort drill-down, no-data reasons. |
| Settings /settings | active dataset select/clear/create, source/metric/stream registry, actual upload/paste/template help and batch ledger, demo load/reset confirmation, explicit analysis/status/retry, supported local settings only. |

## 4. Final cross-contract review — explicit clarifications for G1.6 approval

These findings are a design review, not bugs observed in running code. They neither remove a mandatory feature nor switch technologies. No new domain table/column. Approve these narrow transport/implementation interpretations together with G1.6; if any rejected or unsafe during implementation, stop and revisit before coding affected area.

| ID | Review finding / risk | Required resolution in this plan | Owning gate / proof |
|---|---|---|---|
| CR-01 | Earlier G1.2 has no exact operator-reviewed revision and conflates cause vs qualification in original text; G1.3/G1.4 provided explicit refinements | Initial migration must include both approved fields as required and exact compound parent keys. G1.4 ordering and qualification supersede earlier preliminary descriptions; no other schema change. | G2 migration invariant, G3 revision/recurrence, G4 command cases LC-01,07,09,11 |
| CR-02 | G1.3 requires source declaration of terminal-attempt/duration semantics; G1.5 canonical registration uses fixed canonical keys rather than a new attestation field | The four seeded canonical keys have immutable documented definitions. Import UI displays meaning/units/eligible attempts and requires intentional canonical selection/confirmation; submitting a canonical key/representation declares compatibility. Direct API docs make this explicit. Server validates shape/count/unit and compatible stream; cannot verify source measurement method; use distinct supported custom metric key for incompatible semantics or reported_point for unknown weights, never guess/convert. No new persistent attestation flag. | G2 definition registry, fixture contract; G4 API rejection; G5 import guidance; IE-01–04 |
| CR-03 | G1.5 custom-metric text could be read as disabling G1.3 generic statistical evidence | OIE-1 section 4.1 generic supported representation with >=10 eligible samples and nonzero MAD remains enabled as statistical-only low/medium evidence; no invented canonical profile, health threshold, diagnosis or standalone incident. Constant/no reviewed profile explicitly insufficient. | G3 unit tests; G4 series API; G5 markers/reason; IE-05–07 |
| CR-04 | G1.4 defines reconstructed health at optional E' but G1.5 health route lists no explicit argument | Add optional UTC query event_as_of to existing GET D/health, requiring E'<=latest dataset E, compute with evidence visible at current record snapshot R and event-time <= E' (no parameter on dashboard current health). Existing Services expanded detail may request scoped health with service_id and event_as_of. Label reconstructed, do not claim old record-time knowledge, distinct current imported age. No extra screen or mutation. Empty dataset/incomplete lookback unknown. | G4 query schema and historical health; G5 service detail; SH-09–11, AN-11 |
| CR-05 | Historical analysis freshness cannot always be reconstructed exactly from current datasets.input_revision alone; metric stream/definition catalog rows lack individual record-time revision history | Current freshness uses current revision and applicable successful run as approved. Historical snapshot uses only actual run/telemetry/lifecycle/revision facts recorded before requested boundary; known analysis coverage and known stale are distinguished from uncertain historical freshness when catalog-only mutations cannot be reconstructed. Do not backfill today's revision or claim coverage/freshness from later run. Use unavailable/unknown comparison when exact scope/history cannot be established per G1.4. No extra history table; if exact new temporal catalog audit is later requested, require approval. | G4 record snapshot fixtures; AN-02,07,08,11 |
| CR-06 | Raw event or ambiguous/unassigned detector signals may not belong to any incident revision. G1.5 signal detail route exists, but event association must not hide evidence lacking an incident | Existing GET D/events/{event_id}/associations exposes paginated discriminated items for direct signal-anchor/support/context/baseline associations and linked investigation revisions; eligible signal remains navigable even when incident_id absent. Event detail preview/count + links; timeline only actual linked revision evidence (baseline history accessed via signal detail, not false core step). No extra view. Preserve same scope and explain unassigned reason if run indicates ambiguity. | G3 ambiguity; G4 association DTO; G5 Events/Metrics; IE-10,11,16; READ-01 |
| CR-07 | SQLite integer identities could be recycled after confirmed demo deletion unless deliberately protected; stale local browser links could address newly created data | Require never-reused surrogate IDs within an existing app DB lifetime, including after reset. Use appropriate SQLite no-reuse PK allocation and noncycling sequence strategy in PostgreSQL patterns; verify actual migration dialect behavior, not assume. Engine metadata is not a domain table. Do not reset identity sequences. Parent-scope and stale selection guards remain necessary; tests after delete/recreate. | G2 PK strategy and identity tests; G4/G6 stale demo link/command after reset SEC-05 |
| CR-08 | Transport accepts signed-64-bit persisted counts but weighted sums can exceed one stored count; JS JSON parsing of numbers could lose IDs/counts | Server parse valid exact integer JSON token or canonical string, persisted values limited per contract; aggregate sums exact application integers, transport decimal strings for exact large aggregate counts even beyond one stored count, finite ratio/mean or explicit numeric_limit. Browser send pasted/uploaded JSON raw bytes (do not reserialize numeric tokens); IDs and versions as strings; no silent rounding before calculation. | G2 strict load, G3 math IE-04, G4 DTO, G5 rendering |
| CR-09 | G1.5 JSON illustrative example uses POOL_TIMEOUT, which is not a G1.3 recognized classified code | Treat example as legitimate unclassified error input, not DB evidence; use exact approved DB_POOL_EXHAUSTED in demo fixtures and canonical rule-positive tests. Unknown code remains unclassified. Do not add synonym/fuzzy text rule. | G2 fixture; G3 classification and abstention |
| CR-10 | G1.5 approval requires actual local run recovery and coherent SQLite snapshots, not reliance on framework defaults | Enforce one live operator process for target DB and one admitted execution, local process coordination with explicit short transactions, separate sessions, startup recovery, no external worker/backlog. Explicit read transaction and captured R for projection. Host/origin/token/body protections on earliest exposed endpoints. Test selected dependency behavior, DB busy/failure and crash/restart; no claim that a default setup is sufficient. | G2 data boundary/preflight; G3 publisher; G4 admission/snapshot; G6 recovery/security |
| CR-11 | Dataset-wide analysis limits must include all history but demo also needs valid comparison periods and baseline, while each import ≤5,000 records/1MiB | Section 5 fixes a bounded raw-fixture recipe under caps, one-minute normal and adverse data with actual counts, both periods, deterministic chunks satisfying both caps, exact version/seed/anchor planned. Return actual computed KPI, not reference headline numbers. If fixture fails expected evidence, fix fixture semantics/implementation, never hardcode computed outputs or weaken engine rules. | G2 manifest validation; G3 actual engine outcomes; G5/G6 demo |
| CR-12 | G1.5 pagination caps and query size may hide historical context if silently truncated | No silent latest-N data substitution. Cursor-by-range/filter refinement when offset bound hit; chart too large returns range_too_large or unavailable panel with reason and refine link; evidence full pageable. Text search exact literal casefold as contract; validate performance before claiming scale. | G4 bounded query tests; G5 states; G6 responsiveness |

All original G1.5 approved route shapes remain, with CR-04 optional query and CR-06 typed association extension explicitly requested for approval here. CR-07 identity allocation is a storage integrity default, not schema expansion. Other clarifications resolve ambiguities without new externally required screens/features. **No hidden new requirements.**

### 4.1 Review of important failure boundaries

- Import body cap actual streamed bytes, not header alone; duplicate canonical key + same content replay never increments input_revision; conflicting event/metric slot/interval atomic rejection; malformed no-stable-identity rejection not inventing ledger. On stable rejected result store bounded original error category in existing error_summary; replay returns correct original result. No silently fabricated partial row acceptance.
- Runs bind dataset/scope/input_revision, strategy and relevant incident-version snapshot. Same in-flight returns actual run; stale publication fails with no partial derived writes. Failed or interrupted no raw loss; previous successful findings displayed honestly stale. Reuse only when ledger proves relevance; otherwise rerun deterministic full scope and material dedup. Empty scope success explicitly no data. Settings mutation can switch selection but accepted run never writes into a different dataset. 
- Current status vs qualification vs cause vs raw health distinct. Opening, revision and initial history atomic. User action version/key/revision checked in correct order, replay remains idempotent within scope. Resolved history retains immutable notes and exact cutoff; late facts before cutoff can revise historical evidence but cannot resurrect old incident. Fresh independently qualifying post-cutoff facts create new episode under G1.3.
- No database cache/counter authoritative. Arithmetic, audit/history and point/interval semantic calculations share code. Active comparison on record clock, raw metrics on event clock; source events record actual event/ingestion, not active wall time. No arbitrary success inference from missing facts or stale imported data.
- Technical defaults in G1.5 include exact canonical origin, per-process CSRF token, no CORS, safe local-only assets and rendering; verify implementation with tests and real browser, not claim production authentication, remote protection or complete security audit. 

## 5. Canonical deterministic raw demo plan (G2 design recipe)

The blueprint illustrative order-service failure is retained exactly as an operational narrative, not screenshot data. G1.5 left event-anchor selection to G2 fixture. The following **planned fixture default** fixes it here for reproducible testing, subject to G1.6 approval; is not produced data. The generator emits only canonical catalog and raw telemetry through normal ingestion. Counts, timestamps and version determine test expectations rather than preloaded incidents/recommendations or target UI numbers.

### 5.1 Fixed dataset manifest

| Parameter | Planned fixture |
|---|---|
| Scenario | operations_incident_v1; demo version 1; seed 42; other permitted seeds deterministic, canonical acceptance fixed seed/version |
| Fixed last event anchor E | 2026-01-15T12:00:00Z (synthetic, not current date; actual ingest/detect/action times remain actual UTC) |
| Duration / cadence | 48 event-hours, 2,880 complete contiguous one-minute interval buckets ending at E−47h59m through E; gauge points at same interval end |
| Services | order-service, payment-service, user-service, web-service; meaningful display names; one registered demo source, same canonical definitions |
| Core streams | 3 per service (CPU, count-ratio error, sample-mean response); order-service additionally DB connections gauge, 13 streams |
| Estimated metric events | 2,880×13 = 37,440; order-service 11,520 metric events, other services each 8,640; plus few factual logs/deployment/events. Under 20k/service and 50k total, and 5,000 chart points per 24h stream. |
| Normal period | Constant or bounded, deterministic subthreshold eligible normal source observations; for order illustrative CPU 25%, error 2/1,000=0.2%, duration sum 120,000ms/1,000=120ms, DB in-use 20. Other services normal eligible values under warning. |
| Adverse order episode | deployment v2.8.0 at E−18m; rise in final ~12m from normal to DB in-use 100, CPU 95%, eligible error 350/1,000=35%, duration 4,500,000ms/1,000=4,500ms; ≥2 contiguous confirming intervals and pressure-qualified consecutive points. Actual values stored as counts/sums/scalars with correct units and no invented pool capacity. |
| Specific diagnostic reports | error/critical DB_POOL_EXHAUSTED logs with same controlled database target around onset and later within final window (e.g. E−12m, E−6m, E−1m); ensure cores and shared metric evidence remain within ±10m; deployment target compatible/unspecified and preceding onset. Actual raw evidence, not deployment causation proof. |
| Independent web issue | final few consecutive CPU ~85% at least two fresh points, other core metrics normal; medium warning CPU resource incident/degraded if rules support, no critical request-outage claim. |
| Independent payment issue | ≥3 distinct accepted unclassified error logs identical normalized signature/target within 10m, around E−60m (then normal observed core metrics through E); qualifies distinct repeated-error investigation with unknown impact, does not force currently unhealthy. |
| Healthy user-service | normal fresh eligible pairs and no fresh adverse evidence. |
| Operational event | at least one factual supported type (e.g. config_change or dependency_warning) with valid source, context and actual time; ensure not an unrelated artificial cause or extra incident. Include explicit JSON mixed/type test fixtures separately. |

Normal comparison period uses same streams and definitions; default 24h range ends E+1µs, full containment excludes straddling bucket(s), coverage still ≥80%; verify exact boundaries not approximate 100%. All-source fleet KPIs include normal services/earlier data and **will not necessarily equal screenshot 35.2%, 4,500 ms, 95%**. Focal chart and evidence reveal the actual order symptoms and baseline. No fake active previous record-time comparison: fresh demo may have none because actual record history begins on load, not 48 hours ago. For analytics testing use injected deterministic record clock fixtures, not forged demo action times in product.

### 5.2 Generator and acceptance oracle

1. Explicit catalog setup/dataset provenance. User-selectable demo dataset key uses fresh isolated ID; same scenario/version/seed/key replay returns existing result; distinct key creates distinct isolated dataset. Logical raw snapshot reproducible across distinct DBs/datasets (compare stable service/metric/event keys, time and typed values, not surrogate IDs/ingestion times or scope-bound digest).
2. Generate deterministic ordered typed records with valid external keys; partition into deterministic chunks using actual serialized UTF-8 bytes and <=5,000 records (initial target <=1,000 raw records/chunk, refine by byte cap). No per-record format bypass for internal demo. Entire demo creation+catalog+chunks one guarded rollback-able operation per G1.5; input_revision evolves by committed logical catalog/batch rules, no partial selectable demo. Independently verify count/span/coverage and numeric constraints from committed raw data. If duration/size resource issue, stop with profiling evidence and review; do not drop periods or services without approval.
3. G2 assertions: exactly intended services and streams, raw event count matches manifest, correct types/identities, 48h intervals, fixed seed reproducibility, zero orphan, no derived incidents/signals from generator alone, demo/import isolation, bounded batch sizes and no visible partial failure.
4. G3 expected outcomes (not yet measured): qualifying order-service critical measured request-impact investigation with actual DB/log/metric/change context, strongly supported H_DB_POOL if compatible and no conflicts; web resource-warning separate; payment repeated-error case separate, no false user incident. Order as-of E unhealthy; web degraded; fresh healthy core pairs user/payment, subject to actual G1.4 conditions. Focal incident actual top severity. Check that no change event alone adds case. Expected outcomes are assertions, not insert fixtures. Canonical exact count derived from full rules; if extra signal is legitimate analyze separately, not edit stored values/hardcode count to match reference. 
5. G6 verify human demo lifecycle: start/resolve order with note; active recorded backlog reduces, actual severe observed health may remain unhealthy, not fake recovery; repeat same input analysis without duplicate; later valid test data/replay supports recurrence semantics; separate temporary fixtures for late and recovery, do not silently mutate canonical demo. 
6. Negative variants built solely in tests: no pool code → valid general measured-impact investigation with no DB exhaustion hypothesis; unknown pool code → unclassified; competing database/upstream targets → ambiguity; isolated spike, release alone, duplicate raw key, distinct services/datasets, missing/low sample, late evidence, old cutoff and new qualifying continuation. Tests specify expected output from G1.3/G1.4. 
7. A recovery variant with fresh eligible normal pairs after adverse conditions validates health can turn Healthy while workflow remains open; do not confuse retrospective source observations with verified repair.

## 6. Test strategy, ownership and pass criteria

### 6.1 Test organization (future code structure)

Design only — **no tests have been implemented or executed**. All 99 source acceptance scenarios (17 G1.2 unnumbered cases, 23 IE cases, 34 G1.4 LC/SH/AN cases, 25 G1.5 API/RUN/LC-API/READ/UI/SEC/E2E cases) are requirements, not a target of 98 test functions or passes. One scenario can require multiple positive, negative, boundary and failure-injection tests at different layers. Keep source IDs in test docstrings/names and a gate matrix. No fixed inflated count target; passing all behavior matters.

| Layer | Design / fixtures | Primary gate |
|---|---|---|
| Domain unit | deterministic in-memory normalized records, injected explicit event/record clock; exact comparison/eligibility, no HTTP/DB I/O; independent small hand calculations | G2–G4 |
| Schema/DB | SQLAlchemy on temporary on-disk SQLite DB migrated solely with Alembic; engine connection FK checks, constraints, rollback, two independent sessions, invariant queries; no replacing migration with create_all | G2–G4 |
| API contract | FastAPI test client with real migrated DB and real use case, canonical origin/token, bad inputs/no writes, typed JSON; no mock responses treated as data proof | G2 exposed import/catalog, G4 full API |
| Orchestration/concurrency | controlled synchronization/barriers and injected failures; independent DB sessions and process restart; assertions on run ledger and committed data not timing races/sleeps | G3/G4/G6 |
| UI/browser | actual locally running app with fresh disposable database, real interactions, inspect console/network/response and persisted records; compare reference screenshot, keyboard and responsive; no fake fixture screenshots substituting app | G5/G6 |
| Release smoke | recreate from only release source/docs and installed verified prerequisites, run migrations/test/browser flow and restart | G6/G7 |

Proposed folders: tests/unit, tests/db, tests/api, tests/integration, tests/fixtures, tests/browser (manual checklist/artifacts within docs if no existing browser automation). Pytest is approved. Use FastAPI testing utilities with compatible verified free dependencies; if browser automation library is not already approved/available, use manual real-browser verification and screenshots (actual behavior required). Do not add a paid tool or extra runtime technology. Any proposed test-only dependency gets compatibility/license review at G2; if new material technology ask approval. Inject clock/IDs as needed via application interfaces, not environment monkeypatch that changes production source at test time. Avoid test-only backdoors in UI/API.

### 6.2 Complete source acceptance crosswalk (99 scenarios)

G1.2 originally unnumbered; IDs DM-01..17 assigned here only for traceability, not new product scope. Preserve each expectation. Ranges are inclusive IDs in prior documents; each listed ID covered; applicable end-to-end regressions always G6.

| Source cases | Required behavior group | First gate(s) and exit proof |
|---|---|---|
| DM-01–03 | same names/keys in isolated datasets; event typed child mismatch; cross-dataset/service/revision FK rejection | G2 migrated DB negative tests + invariant queries |
| DM-04 | same service incompatible failures may form separate cases | G3 actual core grouping |
| DM-05–08 | exact reimports, conflicting key/slot/overlap, zero denominator unavailable, invalid fields/units/timestamps | G2 adapter, transaction/constraint, G3 aggregation |
| DM-09–12 | accepted raw retained after fail, identical analysis dedup, new immutable revisions, unrelated/conflicting evidence | G3 publish/failure/identity integration |
| DM-13–17 | resolve independent of health, concurrent commands, restarted state/selection/revision, guarded demo reset, clean migrations | G4/G6 workflow/restart/security, G2 migration |
| IE-01–04 | unequal weighted metrics, null/zero/incompatible, interval boundary and coverage/comparison, integer/finite accumulation | G3 pure math & G4 read API |
| IE-05–07 | 9 vs 10 history, flat floor, material guard, exact z/threshold, adjacency/low count, CPU spike vs sustained | G3 unit table |
| IE-08–12 | canonical DB case; no pool code; release/unrelated, competing cores/ambiguity, contradictory evidence/demotion | G3 pure & persisted scenario |
| IE-13–16 | idempotent rerun, late history/revision, post-resolution recurrence, ambiguous match | G3 replay identity with lifecycle fixture; G4 command integration |
| IE-17–19 | concurrent input changes abort, limits and empty scope | G3 publication and G4 admission |
| IE-20–23 | stale command/revision, same-revision evidence, true timestamps, recorded backlog vs event-time range | G3 evidence invariants; G4 lifecycle/read API |
| LC-01–04 | opened/ack/start/resolve state machine, direct resolve and invalid transitions | G3 publication LC-01; G4 command unit/API |
| LC-05–08 | exact command replay, modified key payload, stale scope/versions, atomic concurrency rollback | G4 guarded commands |
| LC-09–11 | observed cutoff recurrence, clock regression/ties, qualification vs cause separation | G3 eligibility/identity; G4 lifecycle |
| SH-01–04 | Healthy normal pair, missing/unknown, single adverse/degraded, confirmed impact/unhealthy | G4 pure health and API |
| SH-05–08 | clearing with correct pairs, classified outage recovery, DB original threshold, status ≠ health | G4 health/command integration |
| SH-09–11 | shared E and imported/stale coverage, new raw vs stale intelligence, bounds/clock uncertainty, historical reconstruction | G4 read model and G5 labels |
| AN-01–04 | two clocks, exact boundaries/history, sequence/revision, cohort/backlog invariant | G4 pure & migrated integration |
| AN-05–08 | qualified/withdrawn/stale severity, duration sample/n, prior coverage, time buckets and lifecycle coverage | G4 query and read contracts |
| AN-09–12 | dataset isolation, coherent refresh, late onset, first-run/restart | G4 snapshot; G6 actual restart |
| API-01–02 | page links/scope, typed list/detail/errors/pagination and no GET writes | G4 transport; G5 pages |
| API-03–06 | mixed input/CSV, replay/conflicts, request/size/parser/number bounds, catalog/stream scope | G2 normalization; G4 transport/security |
| API-07 | isolated imported/demo scope, settings CAS/stale tab/lost response | G4 & G5 |
| RUN-01–04 | explicit paths, persisted immediate admission/dedup, publish CAS, no-data/limit/recovery/retry | G3 execution; G4 API; G5 controls; G6 restart |
| LC-API-01–02 | valid commands/history/idempotency, current vs historical and exact reviewed cutoff | G4 API; G5 browser |
| READ-01–03 | coherent dashboard, metrics edge/units, history/cohort links and correct clocks | G4 projections; G5 rendering; G6 |
| UI-01–03 | all ten screens, real links and error/empty/loading/stale, desktop reference and keyboard/responsive | G5 & G6 browser |
| SEC-01–03 | loopback/Host/origin/token, XSS/CSP/no external asset, path/file/body/log bounds | G2 early guards if routes exposed; G4 complete; G5 rendering; G6 browser/network |
| SEC-04–05 | concurrency/rollback/restart/FK/isolated DB, confirmed demo reset and imported/legacy safety | G2 DB; G4 reset; G6 release safety |
| E2E-01 | clean launch and full canonical browser investigation; all mandatory features/screens | G6, recheck G7 |

**DM ID assignment (exact original 17 cases):** DM-01 same name/event key isolation; DM-02 child kind mismatch; DM-03 cross-scope FK; DM-04 two incompatible failures; DM-05 duplicate event/batch; DM-06 conflict/overlap/same slot; DM-07 zero request/sample; DM-08 invalid service/time/value/unit; DM-09 analysis fail after import; DM-10 identical analysis; DM-11 material new revision; DM-12 unrelated/conflicting evidence; DM-13 resolved while unhealthy; DM-14 concurrent state commands; DM-15 restart; DM-16 confirmed demo reset; DM-17 fresh migrations. All 17 are distinct source cases.

### 6.3 Cross-contract additional planned cases

| ID | Required test |
|---|---|
| CR-T01 | Both approved columns exist with exact FK/enum; no cross-incident lifecycle observed_revision or invalid qualification; initial opened references initial revision |
| CR-T02 | Canonical source semantics documented and visible, noncanonical custom metric not pooled; reported-only no weighted aggregate; custom generic supported anomaly not silently discarded |
| CR-T03 | Historical E' reconstruction before and after late accepted raw; current E steady; historical record-time freshness unknown for unprovable catalog history |
| CR-T04 | Unassigned ambiguous signal accessible via Events and Metrics without fabricated incident; baseline evidence excluded as core chronology but accessible |
| CR-T05 | Reset highest ID demo, recreate same key fresh; old path/incident/command cannot mutate newly allocated entity; verify FK and identity semantics |
| CR-T06 | Large 64-bit exact input count, aggregate exceeding single count, string DTO; raw JSON upload bytes survive without JS precision loss; invalid bool/float/exponent rejected for counts |
| CR-T07 | Recognized DB_POOL_EXHAUSTED vs unknown POOL_TIMEOUT and no free-text promotion; deterministic demo expected supported cause |
| CR-T08 | Two live process attempts against same local DB: sole process rule; abrupt termination before dispatch/during compute/at publish; no partial derived publication |
| CR-T09 | Shared canonical 13-stream, 48h demo exact manifest, each chunk serialized under caps, no self-generated incidents before actual analysis |
| CR-T10 | Query refining beyond chart/offset bounds returns honest error/reason; exact association count/pagination and link resolution |
| CR-T11 | Inspect app from actual browser with headers/CSP local scripts; pasted log/note XSS never executes or breaks chart; local request guard works and no cross-origin requests allowed |
| CR-T12 | All-missing vs measured zero; historical first demo load vs real record time; active count mismatch would fail test even if screenshot looks right |

### 6.4 Independent arithmetic oracles (design calculations only)

- Error ratios 2/1,000 plus 7/20 → 100×9/1,020=0.882352941...%, not average of 0.2% and 35%; duration sums 120,000 + 90,000 over 1,000 + 20 → 205.882352941...ms. 0/100 legitimately 0%; 0/0 null; reported 35% without weights not weighted KPI.
- Equal service CPU: service A [10,30] mean 20; service B [80] mean 80; fleet 50%, not (10+30+80)/3. Coverage and contributor guard needed for comparison.
- For canonical flat CPU median 25 and floor 2: x=35 produces effect 10, z=5 → meaningful; x=32 effect 7 despite z=3.5 → not material; x=37 z=6 and effect 12 qualifies high-magnitude. One absolute critical point is not confirmed; require two eligible adjacent latest observations. Separate mathematical equality tests for z=3.5 when effect guard passes (e.g. error profile with nonzero MAD scaled appropriately).
- Fully contained [F,T] interval endpoint at T counted once, gauge at T excluded; straddling interval excluded; coverage first/last bins explicit. Use exact UTC microsecond comparisons.
- Backlog before F=2, three opened and two resolved in [F,T), backlog before T=3; if one newly opened case resolved, cohort completion 1/3, not 2/3. Durations 12 and 28 min mean=median 20min, n=2; active unresolved excluded.
- Lifecycle at same record time use sequence, revision selector observed_revision_id exact; resolution review of latest revision cannot be assumed from timestamp equality. All examples expected values are test oracle, not runtime data.

### 6.5 Validation discipline

At each gate: preflight expected files/branch/HEAD/DB/migration state and targeted scope; write/inspect implementation only for approved gate; run focused tests first then cumulative regression (including earlier gates impacted); independently inspect diff and verify no unapproved files/dependency changes or DB writes; produce gate report with actual commands/exit codes and tests collected/passed/failed/skipped, test IDs, sample outputs from real records, remaining risks and review verdict. Never claim tests run on user's Windows unless actually executed there; if local execution environment differs, label it and require Windows clean setup confirmation at G6/G7. Test only isolated temporary migrated DB and dedicated disposable demo; never test production/legacy DB or hardcoded absolute user path. Tests do not bypass request security or use prefilled synthetic incidents to prove demo. No coverage percentage promise or arbitrary test count; require specific behavioral proof. Unresolved critical/high/material findings, unknown state, scope mismatch, failed required test or nonverified visual/behavior block gate closure. Lower issues record impact; no waiver that removes mandatory behavior. Explicit approval before moving to next major gate; if change requires new scope, stack, formula/schema deviation, or budget, stop before change regardless of gate.

## 7. Fresh workspace and engineering workflow (G2.1 entry)

The user uses Windows/VS Code/PowerShell. No actual local folder path or interpreter version is confirmed by this design session. Do not treat ChatGPT's scratch folder as the user's laptop project or claim old folder located/verified.

- Choose a new absolute path for `OpsIntel` outside the existing project tree, confirm it is genuinely fresh and not a symlink/junction/reparse alias into legacy root. Confirm legacy project folder and ZIP reference remain unmodified; inspect metadata read-only if authorized. If path exists with contents, resolves unexpectedly or is inaccessible, stop, ask for a different fresh path. Do not overwrite/reset/delete/rename/migrate old folder or old data. No copying old source as base; any deliberate reuse requires compatibility review and user approval. 
- G2.1 verify Git, installed Python interpreter, compatible FastAPI/Uvicorn/SQLAlchemy/Alembic/Jinja2/Pytest and transport testing/multipart dependencies, Chart.js local distribution and license; use actual versions and platform availability/compatible pins, not blind historical version claims. Check free local software only, no paid API/subscription/hosting, download prerequisites only if needed and permitted; product runs offline after setup. If a version/environment blocker requires tech change, stop and request approval. PostgreSQL-friendly schema/query review, optional test only if user already has accessible local PostgreSQL; SQLite remains default. Do not claim portability tested without actual tests.
- Preserve locked blueprint and approved design docs by reference/copy in new project docs when implementation starts. Git initialize only after fresh-root verification and approved G2.2, no force push, no external remote or account assumption. Local .gitignore excludes virtualenv/data/DB/backups/secrets/caches/temp/local artifacts. Pin verified free dependencies with documented provenance. No secrets needed. Use standardized isolated environment and root-relative config independent of CWD surprises; verify DB path before running migrations/test.
- Small gate-scoped task units suitable for VS Code/assistant or authorized local code tool. Before each unit define allowed source files, tests, acceptance assertions, rollback/backup strategy. Review diff; do not let a model refactor unrelated scope or add services/dependencies automatically. If using free-model coding assistance, confirm actual tool availability, no cost incurrence and protect local data; no external LLM required by product. User decides coding interface if not available here.
- No new folder/repo/source in G1.6. Proposed layout from G1.1 retained, not created:

```text
OpsIntel/
  docs/                       # locked blueprint/reference, approved contracts, gate reports
  app/
    api/                     # /api/v1 typed transport
    web/                     # page routes and presentation adapters
    application/             # orchestration and transaction use cases
    domain/
      ingestion/ services/ telemetry/
      detection/ correlation/ incidents/
      hypotheses/ recommendations/ health/ analytics/
      demo/ settings/
    persistence/             # SQLAlchemy, unit of work, repositories
    templates/               # ten views, shell and reusable components
    static/                  # local CSS, JS, Chart.js, assets only
  alembic/                   # migrations and verified metadata
  tests/                     # isolated test layers and fixtures
  data/                      # ignored local DB, not static-served
  README.md
  requirements.txt
  .gitignore
```

Exact module filenames finalized from G1.1 boundaries in G2.2 task brief; don't overengineer one class/file per tiny function. Development code stays inside fresh project; no in-app arbitrary file path, no old DB migration, no externally bound listener. 

## 8. Implementation plan by locked delivery gate

The following sequencing is proposed for approval. Gate subdivisions are milestones, not new product scope. No time estimate or guarantee without actual environment/effort evidence. Every gate has entry, ordered tasks, exit and a stop condition. All earlier contract cases must still pass; user explicitly reviews gate report. G2–G7 preserve exact locked delivery requirements.

### G2 — Data and demo

**Entry:** approved G1.6 and complete G1; explicit G2 start; new target path verified before write.  
**Goal:** genuine canonical recorded data, constraints and deterministic demo before intelligence.

| Substep | Allowed work | Acceptance evidence |
|---|---|---|
| G2.1 Workspace & environment preflight (read-only) | confirm new/legacy paths, Windows/local target, Git, interpreter and compatible dependencies, approved licenses, local DB target, test isolation and baseline; prepare exact setup plan | target is safely fresh; old untouched; actual executable versions/compatibility evidence, no code yet; stop on missing environment/path/tech decision |
| G2.2 Foundation, migration & persistence | after preflight approval create fresh layout/repo/environment/config; initial Alembic schema all 23 tables + two approved fields, scoped FKs/checks/uniques/indexes/no-reuse identities, sessions/guards; explicit local test DB | clean migration to head, actual schema introspection incl engine metadata, constraints and FK per connection, rollback and scoped ID tests, migration version recorded |
| G2.3 Catalog & canonical normalization | dataset/source/service/definitions/streams, validated schema/units/counts/time and batch/event canonical identity, strict JSON+CSV typed adapters and caps, no arbitrary source | DM cases and API parser/validation boundary through isolated use cases or guarded early transport; no orphan facts, exact counts, rejects malformed and incompatible |
| G2.4 Atomic ingest & deterministic demo | transactional batch/replay/conflicts/revisions; load raw seed/version/scenario as section 5, separate demo/import. Implement only data foundation and necessary APIs if guarded; if no UI yet test via application/transport, clearly mark UI pending | two fresh DBs same logical inputs, demo manifest within caps, raw counts and times; duplicate/recovery cases; no signal/incident generator bypass, negative fixtures |
| G2.5 Data gate verification | cumulative tests/migration/invariant and clean data-load proof, source and unit semantics, preservation of old data | G2 gate report actual versions, migration head, actual fixture sizes, all G2 tests/negative cases, no unresolved blocker |

**Stop:** no G3 if migration/constraints/isolation/actual fixture fails or old path uncertain. G2 may include catalog/ingestion application services and partial guarded transport as appropriate; full command/read contracts remain G4. No production data, legacy DB, UI fake outputs or intelligence implementation claimed. G2 does not require final all-screen UI yet.

### G3 — Operations intelligence

**Entry:** G2 approved with clean reproducible DB and verified normalized fixtures.  
**Goal:** real signals → compatible evidence → qualified stable investigations → reasoned hypotheses and advisory recommendations.

| Substep | Allowed work | Acceptance |
|---|---|---|
| G3.1 Canonical metric math & detector | shared value/coverage/weighted aggregation, OIE-1 pure eligibility/median/MAD/floor/effect, absolute pair confirmation, classified structured logs, custom supported statistical evidence | IE-01–07 plus exact boundary/negative tests; observed values/baselines/signal provenance |
| G3.2 Correlator/qualification | specific and shared core rules, Q1–Q6, same-scope and time compatibility, severity and context/change links, ambiguity/negative | IE-08–11, exact DB scenario and independent web/payment; unrelated/duplicate context, no cross-scope |
| G3.3 Hypotheses/actions | approved direct evidence atoms, support/conflict/limitations, rank/abstention and deterministic prioritization/links | IE-08,09,12,21; real pool cause strength when supported, no unsupported root cause; bounded meaningful actions |
| G3.4 Reconciliation & publication | full replay and stable identity, immutable signal/revision/history links, run ledger/admission foundation and atomic publish, opened event, qualification state, observed revision cutoff, late data/conflict/recurrence, bounded scope/stale preconditions | IE-13–23 plus failure injection; prior successful state retained, duplicate runs no extra material revisions or opened events, exact initial lifecycle FK, same-incident recurrence fixtures |
| G3.5 Intelligence gate verification | run canonical raw demo through actual engine with evidence audit; remove code/alter fixture variants and compare | actual run summary, actual rows/IDs and evidence/limits, full G2+G3 regression; no copied screenshot numbers or fake confidence |

G3 engine publication requires opening and revision history persistence (G1.3/G1.4) to be coherent; human command API and full view read API still G4. Test recurrence with separate authorized fixtures/direct domain/integration actions according to same approved lifecycle invariant, then end-to-end command path G4. Stop on algorithm discrepancies, nondeterminism, unresolved ambiguous identity bug, fake result or unsupported diagnosis.

### G4 — Lifecycle, Service Health, Analytics & APIs

**Entry:** G3 approved with actual deterministic evidence, deduplicated scoped investigations.  
**Goal:** complete all approved backend APIs, recorded health/lifecycle and operational analytics with security.

| Substep | Allowed work | Acceptance |
|---|---|---|
| G4.1 Lifecycle and concurrency | exact command/version/revision/key/note/record-time checks, ack/start/direct resolve, CAS and original replay; history and current state | LC-01–11, LC-API cases; persistence/replay/concurrent conflicts, no auto-remediation; stale/withdrawn warning semantics |
| G4.2 Service health | shared raw metric eligibility, E freshness, adverse/clearing and unknown; historical reconstruction optional E'; no mutation on GET, imports age | SH-01–11, explicit measured/recorded distinction; resolve not recovery |
| G4.3 Read & analytics models | weighted summary/series, exact revision/evidence/associations, current snapshot/focal, record-time analytics/cohorts and event-range separate, pagination/search/no data | AN-01–12, READ-01–03, CR-03/04/05; backlog and durations independently checked |
| G4.4 Full versioned transport & local settings | G1.5 route DTOs, settings/catalog/import/demo/mutations, run orchestration one admitted slot/202/retry/interruption, guard selected dataset, confirmed demo reset, strict status codes/bounds, process health; canonical host/origin/token and safe no CORS; guarded startup/migration | API-01–07 RUN-01–04 SEC-01–05 at backend, clean request/response and scopes, stale tab and command key replays, reset isolation, no GET writes |
| G4.5 Backend gate verification | actual end-to-end API/domain workflow on migrated DB, run failure/rollback/restart, coherent snapshot, cumulative G2–G4 regression, endpoint inventory vs G1.5 | exact measured API responses and schema/transaction/security test evidence, all approved endpoints implemented or explicit blockers. UI not claimed done. |

Security applies from first exposed endpoint; no unsafe temporary LAN access or unguarded unsafe mutation "for later". Templates/browser security completed G5 and tested against live browser G6. Do not alter existing accepted algorithm just to make UI result. Stop if scope/authorization guard, run atomicity, lifecycle, health/analytics or API route differs.

### G5 — Frontend and original reference fidelity

**Entry:** G4 backend reviewed and actual computed APIs available.  
**Goal:** deliver every screen connected to real data, preserve reference visual identity and investigation workflow.

| Substep | Allowed work | Acceptance |
|---|---|---|
| G5.1 Shared shell & visual system | local Jinja2/CSS/vanilla JS/Chart.js; dark navy nav and light workspace, responsive layout, actual dataset selector, time/refresh and analysis context, accessible states | compare initial shells with reference, no external assets, all page routes connect; no fake button/claim |
| G5.2 Dashboard | exact four KPI and valid deltas, factual focal incident, qualitative analysis/evidence, recommendations/start/details, actual chart/timeline, active table/health | reference hierarchy at 1672×941 and 1920×1080, coherent values vs API, meaningful null/stale states |
| G5.3 Investigation views | Incidents, Incident Details, Events & Correlation; linked raw/signal/revision/lifecycle evidence and commands; history read-only | real navigation/filters/action persists, severity vs cause/qualification and exact historical links |
| G5.4 Operational views | Logs, Metrics, Deployments, Services, Analytics; actual filtering/paging, unit/time/coverage charts, historical health drill and cohort semantics | test all view contracts and crosslinks, independent E vs record times, none fabricate causal/prod status |
| G5.5 Settings and real demo/import flow | create/select/catalog, upload/help/templates/input, batch/run status/retry, synthetic demo & reset with confirmation; loading/no-dataset and stale tabs, raw JSON send precision | full browser from no data to selected demo/analyze without curl; import and errors genuine, imported data protected |
| G5.6 UI gate verification | all 10 screens keyboard/accessibility/error/empty/loading tests (G1.5 §7); actual screenshots and responsive; review vs reference, actual API values and no external calls | ten screens and 15 feature behavior mapped, screenshot set actual app; fix layout or behavior before G6 |

### G5 reference checklist (not a new design)
- Same composition: dark navy sidebar/topbar, light workspace, four top KPI cards, wide focal incident with intelligence analysis and key evidence left/center, recommendation card right; metric chart next to correlated event timeline; active incidents table and service health row below.
- At reference 1672×941 and user laptop target 1920×1080, readable compact operations layout. Check narrower ~1024 and mobile width: no overlap/clipping, keyboard nav/focus, usable scrollbar/pagination, text status and contrast. Use genuine actual screenshot after code, not render static image as dashboard.
- The screenshot has uncalibrated 82% "AI Generated", demo numbers and notification/avatar decoration; G0/G1 approve replacing misleading claims with qualitative evidence strength and removing non-functional decoration. Keep analysis/evidence panel prominence. Chart labels percent vs ms separate scales/synchronized panels. Each action real.
- No extra paid assets, React replacement, external font/CDN, artificial chart data, empty "coming soon" view, or reduced feature set for prettier screenshot. If visual design mismatch, compare and fix actual view; never relabel core feature as optional.

### G6 — End-to-end verification

**Entry:** G5 approved with all actual screens and backend connected; no known mandatory missing features.  
**Goal:** demonstrate complete local product against blueprint on clean DB, validate security boundary and visual fidelity.

1. Clean setup from README draft and pinned dependencies into separate temporary new directory/DB, install approved offline runtime prerequisites, migrate head and run cumulative Pytest. Verify target path never legacy/current valuable data; record actual environment + commands and results. No need paid network service to run. Test Windows setup on user's machine or clearly state pending user verification if remote executor only.
2. Browser walkthrough E2E-01 exactly as section 9, actual DB and API; no manual curl for normal user demo. Assert all 15 features and 10 screens, record screenshots, measured outcomes and evidence IDs; use fixture variants and browser actions. Test invalid/empty/stale/duplicate/late/recurrence, failed run recovery, resume/restart, imported demo isolation and confirmed reset. Browser security boundary tests: loopback listener/Host/origin/token, actual bytes/multipart, escaping/XSS/CSP/no external network, traversal and no DB/static exposure, error logs redacted, concurrency and FK isolation. This is specific local boundary verification, not security audit or production auth.
3. Compare screenshot to locked reference at required viewports; fix actual visual/interaction issues, rerun right tests then cumulative. Document limitations/known issues, severity and acceptance impact. Inspect complete clean diff for out-of-scope dependencies/features/old data. 
4. Gate exit: no unresolved mandatory failures; correct actual run and investigation result, exact cause/evidence/counters and status/history persistence, no fabricated values; scope/features/ten screens traceability confirmed; review approved. Stop for any actual environment incompatibility/security flaw/incorrect UI. Don't call product complete prematurely.

### G7 — Release

**Entry:** G6 verified and approved (including user-visible proof); ready to package.  
**Goal:** deliver reproducible complete project and clear known limitations, not just source ZIP.

| Release content | Acceptance |
|---|---|
| Complete fresh source and migrations | versioned Git checkpoint, approved dependencies/license assets, migration head, no old project or sensitive DB baked in |
| Demo generator and test fixtures | reproducible scenario/version/seed, documented units/formulas and raw input templates, actual validation results |
| README and docs | project idea, architecture/data flow, Windows PowerShell verified setup/run/migration/test/browser walkthrough, all screens/routes, JSON/CSV sample and semantics, data scopes/security boundary and limitations; no unsupported resume/AI claims |
| Tests and reports | cumulative tests, environment/version/checkpoint and actual outputs, gate results, traceability F01–F15 and 10 screens, known limitations and screenshots from real app |
| Delivery | clean ZIP of fresh project (exclude .venv, DB/private logs, caches, tokens/backup, legacy files), Git commit/tag local as approved, optional user-authorized remote only. Verify ZIP opens and clean smoke setup from delivered source; share exact filename/link. |

G7 is complete only when delivered artifact actually opens/can be installed and checked against G6 criteria; no claim of PostgreSQL verified unless tested, no deployment credentials/paid dependency, no cloud or production exposure. No automatic GitHub push/remote account action.

## 9. Canonical browser acceptance walkthrough and evidence checklist

This is the user-facing test sequence from locked blueprint, expanded without changing its intent. Expected results are design assertions, not current product output.

| Step | Operator action | Required evidence |
|---|---|---|
| 1 | Launch from verified local setup, new migrated DB at loopback | health process check, actual blank view informative, no fabricated KPI |
| 2 | Settings → Load demo & analyze, choose new demo dataset | demo provenance/seed/version and actual raw records, selected scope, import result and run status; no curl |
| 3 | Dashboard range/refetch | genuine four KPIs/units/ranges/coverage, actual prior comparison or unavailable reason, active count/table/focal coherent; recorded E and record R distinguished |
| 4 | Click critical order investigation | actual stable incident ID/top severity, source-backed hypothesis not proven cause, linked CPU/error/latency/DB and actual pool log, candidate preceding version v2.8.0 |
| 5 | Navigate related timeline, Logs, Metrics, Deployments, Events | every link opens correct scoped record/revision, filters/search/time work, metrics chart values/baseline/units correct, unrelated case separated |
| 6 | Review ranked advisory actions | evidence-linked distinct targeted guidance, limitations/no automatic remediation or fake probability |
| 7 | Acknowledge/start; resolve with note, reload/restart | exact current revision guard, status and note persisted, command retry idempotent, view prior revisions with no commands; no automatic recovery |
| 8 | Services and Analytics, compare health/status | actual fresh measured/persisted evidence health independent of human state; backlog/record trends and duration sample, event metrics separately labeled |
| 9 | Settings import valid/invalid mixed JSON and CSV into separate dataset; repeated import/analyze, missing data, stale action, unrelated and late/recurring test variants | valid counts, rejection atomic, no cross-scope/duplicate, explicit no-data/unknown/failure/limit, recurrence respects cutoff; no demo auto deletion |
| 10 | Test demo reset confirmation, revisit stale old link | selected demo only deleted on explicit confirm; imported intact; ID not recycled, old path not remapped; inspect all screens |
| 11 | Desktop/reference and responsive review, keyboard and real browser security checks | actual screenshots, all hierarchy/navigation/actions visible; no external runtime fetches, correct sanitized data and security error, no fake features |
| 12 | Clean launch again from release candidate | test report+actual setup proof, repeat walkthrough and persistence; all 15/10 pass, documented limitations |

Gate evidence collection use sanitized synthetic screenshots/test metadata, not user's unrelated sensitive logs. Verify each UI action against authoritative backend/persisted DB state rather than solely color/title.

## 10. Risk, constraints and controls

| Risk / limitation | Control and when verified |
|---|---|
| Previous project diverged from product | Fresh directory, blueprint + G1 contract authority and scope traceability, every gate artifact/diff; no old product reuse wholesale |
| False AI/root-cause claim | deterministic local rules, exact evidence IDs, structured reports not independent truth, qualitative strength/abstention/conflicts, no LLM/probability |
| Incorrect counts/graphs | exact request-weighted formulas, per-service CPU means, event vs record clock, coverage guard, null vs actual zero, true units, tests with independent arithmetic |
| Duplicate/overmerged incidents | scoped keys, core compatibility not proximity, idempotent imports/commands/runs, immutable revisions and exact cutoff, ambiguity needs review |
| Bad health/closure | fresh measurement requirements and conditions, separate workflow, historical revisions vs current observed data, Unknown and limits |
| Catalog temporal uncertainty | conservative historical freshness unknown where not reconstructible; no inaccurate historical claim |
| Resource limits | <=2 MiB body/1 MiB file/5k records, full replay 20k/50k, 5k chart/366 buckets, one admitted run, honest explicit bounds. Large dataset performance unverified, measure in G2/G3/G4/G6. |
| Interrupted writes | commit raw/import separate, guarded transactions and coherent read snapshots, run startup recovery, preserve previous result, SQLite busy/clock guard |
| Local security | loopback, no remote auth claim, origin/token/Host, escape/validate and bound, file/static safety, test actual dependencies/browser. Other local malicious processes not defended; no production exposure. |
| Technology/version availability | preflight actual environment, compatible pins/local licensed assets, no silent tech/cost change. PostgreSQL portability goal, not proven. |
| Visual mismatch or inaccessible controls | screenshot and live flow compare at reference and laptop sizes, responsive/keyboard and exact labels, no hardcoded mock values |
| Release incompleteness | clean setup and full browser walkthrough from new DB, tests/screenshots/docs/reproducible demo, package smoke, no final claim until required proof |
| Actual user's Windows environment unverified | report actual execution host; verify user Windows path/versions/run in G2.1 and G6; if unable, ask user for minimal confirmation/outputs rather than asserting success |

Budget: ₹0 for development/product local demonstration with existing laptop/software, excluding ordinary electricity/hardware; no paid dependency/API/LLM/hosting. Do not require software agent subscription. No live deployment, agents/on-call integration, account/tenant, automation triggering real external actions, optional cloud, production SLOs, forecasting, trained ML or unrelated feature. No use of real production logs in demo.

## 11. Gate reporting template and review procedure

For each substep/gate the implementation session first publishes short task brief (objective, approved authority sections, files allowed, expected baseline, acceptance tests, what must not be changed), then reports actual evidence:

- Gate and scope, explicit intent before code; current root, branch/HEAD and working tree status; exact migration head and target DB path/identity; legacy path untouched when verified.
- Changes (source/test/docs files list) and justified decisions, constraints/dependency changes only if approved. Any change to schema/threshold/route/UI/technology logged with explicit approval.
- Commands actually run and exit status, test collection/actual results/skips, focused then cumulative regression; exact acceptance IDs mapped, evidence from actual raw/derived facts and API or live UI; never claim tests executed when only planned. On failure explain actual diagnostic and correction, reverify after correction. No fake green status.
- Read-only review of diff/integrity and independent evidence; open issues by severity and product impact, limitations and test omissions; stop if material or required output missing. Verify no unintended writes to old or non-test DB.
- Gate verdict ready/pending/blocked; ask user to approve major gate transition. Record explicit approval in chat + gate report, preserving original design documents. Never skip a locked G2–G7 checkpoint.

At G2.1 user may need to identify actual fresh folder and legacy folder (or choose fresh authorized execution environment). That information is needed only then; not a reason to start editing or infer paths now. Validate actual target before creating. G2.1 preflight report requests approval before creating source in G2.2 if path/dependency choice not verified. 

## 12. G1 exit checklist and next action

| G1 criterion | Design review result |
|---|---|
| G0 locked blueprint and reference | Confirmed |
| G1.1 architecture and system modules | Approved, retained |
| G1.2 domain, normalized input and schema | Approved, 23 application tables |
| G1.3 intelligence and observed_revision_id | Approved, retained |
| G1.4 lifecycle, health, analytics and qualification_state | Approved, retained |
| G1.5 API, UI and local security | Approved, retained |
| Cross-contract review | Completed; listed CR-01–12 explicit clarifications proposed for G1.6 approval |
| 15 mandatory features traceability | 15/15 mapped (design not implemented) |
| 10 functional screens traceability | 10/10 mapped (design not implemented) |
| Input, metric, correlation, lifecycle/API, security and test strategy | Documented across approved contracts + G1.6 validation plan |
| Fresh workspace, ₹0, original stack and visual direction | Preserved in plan, actual environment/folder pending G2.1 |
| G2–G7 sequence and stop conditions | Specified, no gates skipped |
| Actual test/runtime/security/visual verification | Not started or executed; required G2–G7 |
| G1.6 user approval / complete G1 authorization | Pending; stop now |

**Proposed decision:** Approve G1.6 — Consolidated G1 Review, Test Strategy & Implementation Plan, including CR-01–12 and the deterministic raw-demo plan. Mark entire G1 design approved and authorize G2.1 — Fresh Workspace and Environment Preflight only as the next action. Verify actual target and versions before creating source or running migrations, then obtain any needed approval to implement G2.2 and proceed with the locked gate sequence. No automatic code start on this turn.

No original blueprint, image, approved design files or old product source have been edited. G1.6 is a design-only deliverable. Remaining real-world verification includes actual Python/package compatibility and licenses, local SQLite transaction/identity behavior, deterministic demo runtime cost/results, security boundary and all browser/reference checks. We have not verified production deployment or PostgreSQL parity. 
