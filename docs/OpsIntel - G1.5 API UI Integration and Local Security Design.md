# OpsIntel — G1.5 API, UI Integration & Local Security Design

**Date:** 19 December 2026 | **Status:** Design complete for review; approval pending  
**Product:** AI-Powered Operations Intelligence Platform (OpsIntel)  
**Gate:** G1.5, not implementation | **Budget:** ₹0, local-first

## 1. Authority, scope and decisions

Read the locked [Master Product Blueprint v1.0](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal), [Operations Dashboard Interface.png](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal) and approved [G1.1](https://chatgpt.com/library?file_id=libfile_f30ef15c40ec8191ac489c51fffbe8e4&account_id=personal), [G1.2](https://chatgpt.com/library?file_id=libfile_d7481497dab08191bfab559c2ca21568&account_id=personal), [G1.3](https://chatgpt.com/library?file_id=libfile_a08cbf30002c8191a90178e49940d61a&account_id=personal), [G1.4](https://chatgpt.com/library?file_id=libfile_cb49c57a1da081918741a4a6a1b87599&account_id=personal). User explicitly approved G1.4 including qualification_state, as well as G1.3 including observed_revision_id. Original saved documents are not overwritten; approvals supersede their original pending labels.

This step fixes the transport, view, orchestration and security contracts. It does not change detector mathematics, incident identity, qualification, lifecycle, service health, analytics, stack or features. All 23 approved tables remain; two approved refinements are lifecycle_events.observed_revision_id and incident_revisions.qualification_state. No new table or column proposed here. Exact design choices in this document are subject to G1.5 review.

| Decision | Contract |
|---|---|
| API | Versioned, same-origin JSON /api/v1; one domain application service per use case; durable raw and derived source of truth; server computes presentation read models |
| UI | Jinja2 pages + vanilla JS + CSS, local Chart.js; ten functional views, nine primary nav destinations; Incident Details reached via links |
| Scope | Explicit dataset path + current selected dataset guard for operational writes, no cross-dataset joins; service and revision parent verified |
| Write orchestration | Short guarded SQLite write transactions; at most one admitted analysis, no external worker or backlog; persisted run recovery |
| Data | Typed JSON for all four telemetry kinds + metric CSV adapter; registration/import controls in existing screens; atomic import |
| Local boundary | Single user, single local process on 127.0.0.1:8000 by default; exact origin and per-process request token; no remote support or production authentication |
| Visual | Reference composition and professional compact hierarchy; real computed values; no fake AI confidence/authentication or controls |
| Economics | Python/FastAPI/Uvicorn, SQLAlchemy/Alembic, SQLite, Jinja2/vanilla JS/locally served Chart.js, Pytest/Git. No CI/cloud/LLM subscription required; normal existing hardware/electricity excluded from nominal ₹0 |
| Project protection | New project directory at approved implementation start; old project untouched; no source, migrations, tests, frontend assets or runtime created in G1.5 |

## 2. Integration structure and invariant

```mermaid
flowchart LR
    B[Local browser] --> P[Jinja2 pages / local JS]
    P --> A[Versioned same-origin API]
    A --> V[Transport and scope validation]
    V --> W[Application use cases]
    W --> I[Ingestion / catalog]
    W --> X[Intelligence execution]
    W --> L[Lifecycle / settings]
    W --> Q[Read model services]
    I --> D[(Local SQLite)]
    X --> D
    L --> D
    Q --> D
    Q --> A
    A --> P
```

- Transport handlers validate request shape and map errors; application services own scope, transaction and domain invariants. Pure engine functions operate on normalized objects. Repositories participate in an application transaction; no autonomous commit by a child module.
- Page handlers construct the shared navigation shell, current scope and initial filter context; query endpoints supply live read models. A page may render initial read model server-side via the same application service (not an HTTP call to itself). JS never calculates a cause, assigns severity, decides incident state or guesses an aggregate.
- Read paths never run intelligence, launch import, acknowledge, resolve or persist a hidden setting. Metrics/health calculations are read-only. Mutations require an explicit operator action through a guarded endpoint.
- Persist canonical raw events and evidence-linked revisions before returning success; no chart data from hardcoded screenshot values. Demo generator outputs raw inputs and registers catalog through the validated path, not incidents or KPI fixtures.
- One process/worker; request-scoped database sessions; no shared SQLAlchemy session across asynchronous tasks. Separate bounded read transactions; consistent dashboard/analytics projection built in one database snapshot. Snapshot established by explicit read transaction (do not assume SQLite implicit SELECT snapshots). Guard writes including catalog/import/lifecycle/publication/settings. Foreign keys enabled on every connection. WAL/timeout choices and PostgreSQL dialect verification belong to implementation preflight, not assumed proven.

## 3. Routing and global API contract

### 3.1 Browser routes

Canonical local origin is http://127.0.0.1:8000. Pages are server-rendered shell + data from the corresponding API. Browser routes use /d/{dataset_id} where an existing selected dataset is required; root GET uses local_settings and redirects to the selected dashboard if present, else renders genuine empty dashboard with links to Settings/demo. GET /settings is usable before a dataset exists. The nine sidebar links are Dashboard, Incidents, Events & Correlation, Logs, Metrics, Deployments, Services, Analytics, Settings; no standalone Incident Details nav entry. Details link from incident ID/title, other references and evidence. Explicit path selection is not a hidden active-setting mutation.

| Screen | Browser route |
|---|---|
| Dashboard | /d/{dataset_id}/dashboard (or / with no dataset) |
| Incidents | /d/{dataset_id}/incidents |
| Incident Details | /d/{dataset_id}/incidents/{incident_id} |
| Events & Correlation | /d/{dataset_id}/events |
| Logs | /d/{dataset_id}/logs |
| Metrics | /d/{dataset_id}/metrics |
| Deployments | /d/{dataset_id}/deployments |
| Services | /d/{dataset_id}/services |
| Analytics | /d/{dataset_id}/analytics |
| Settings | /settings |

A link /d/.../incidents/...?...revision_id=... opens exact historical revision and read-only historical investigation contents; current incident workflow state clearly separately labeled, no commands from historical view. Explicit link to current revision. Service detail expanded within Services via service_id query; event detail drawer anchored from lists through event_id query; no eleventh screen. Filters in URL allow refresh/back/forward/share-on-local-machine. Remove obsolete filters on scope change. Unknown/foreign scope shows useful not-found page, not a silent redirect.

### 3.2 API conventions

Paths in following tables use B = /api/v1 and D = /api/v1/datasets/{dataset_id}. Braces denote actual path parameters; IDs are positive integer surrogates serialized as decimal **strings** at the JSON/URL boundary to preserve exact identity in JavaScript. A syntactically invalid ID is invalid_input; a valid absent ID is not_found_in_scope. Versions (lifecycle_version, input_revision, revision_no, settings revision, attempt_no), counts and sequence values likewise transported as decimal strings when integral persistence values may exceed JS safe precision; implementation may use safe integer limits for bounded UI pagination, rank/priority and schema_version. Do not coerce IDs/versions/64-bit observation counts through JavaScript Number. Decimal IDs are canonical (no signs, no padded zeros); positive signed 64-bit max; revisions/counts may be zero where specified. Schema-specific scalar metric values, percentages, durations and delta ratios are finite JSON numbers or null. Integer input counts in telemetry JSON accept integer JSON tokens parsed exactly on server or canonical decimal strings (browser authoring uses strings), never boolean, floating or exponent tokens for counts. Transport numbers are not authoritative rounded UI display values. Arithmetic uses safe accumulators and detects overflow/nonfinite derived results; no wraparound.

- JSON success: `{"data": {...}, "meta": {...}}`; list data has `items` and accompanying page metadata. meta includes request_id and appropriate dataset_id/service_id, input_revision, record_as_of, event_as_of, effective_range, analysis coverage/freshness and explicit provenance where relevant; never insert fabricated "last updated" times. All timestamps UTC ISO-8601 with six fractional digits and Z, date labels UTC unless explicitly converted; inputs offset required. Dataset-less settings/meta omit dataset-specific fields, not dummy values.
- Error: `{"error":{"code":"stable_code","message":"human-readable","details":[{"field":"records[0].data.scalar_value","code":"...","message":"..."}],"retryable":false},"meta":{"request_id":"..."}}`. Scoped conflict may include typed current_snapshot, original accepted run/batch reference, bounds and next action. No raw input echo beyond safe bounded identifiers, no credentials/internal stack trace/SQL/path.
- API reads GET only; mutation routes POST or PATCH. No PUT-based uncontrolled object update. Reject unknown body fields/duplicate JSON keys, unsupported request encodings/schema versions and query names; JSON required for non-upload mutations; multipart only as specified. Optional absent fields normalize null as specified. FastAPI validation mapped to consistent error contract, not framework-dependent error output.
- All operations have explicit typed inputs. No client-specified SQL, rule code, arbitrary sorting expression, source URL, filesystem path, configuration snapshot or database filename. Sort/filter values allowlisted. Text search is literal substring, trimmed, bounded 128 characters, case-insensitive Unicode casefold semantics defined consistently across DB adapters (may use bounded application filter or portable normalized SQL with documented tested behavior); no regex/free SQL; escaping wildcard literal semantics. Lists and count use same filters.
- List endpoints: limit integer 1..100 (default 50), offset nonnegative integer up to 50,000; return actual offset/limit, total matching count where available for paged data, has_more, deterministic stable ordering; use a bounded date/service/search filter if offset ceiling reached. No latest-N masquerading as all data. Query may be over more than the replay limit; do not cap totals at replay limit. New data or lifecycle revisions can shift offset pages; response revision/as-of displayed, UI starts page 1 after known mutation, refresh or filter change; no across-request snapshot promise. Detail tables can paginate independently; evidence never omitted because card preview is short. Default lists whole retained matching scope unless endpoint states range default.
- Range filters require both from/to (URL key `from`, not implementation variable name), valid UTC instants F<T, half-open. Point event at F included and T excluded; interval full containment G1.3 (window_start>=F and event_at<=T) for weighted metrics. Raw event feed uses point event_at even for interval event record, explicitly different from aggregate eligibility. Reject endpoint range ambiguities. Values outside representable UTC arithmetic range (including latest+1µs, required lookback or comparison subtraction) rejected at import or range validation rather than overflow. Reject reversed range, not silently swap.
- Response time and payload safeguards: detail string lengths as schema; cap validation detail entries at 20 (field/record location, total problems if cheaply known; otherwise "additional errors not enumerated"). Lists bounded; use evidence previews with total and links. Metric chart endpoints bound points and analytics bucket count (section 5), never silently truncate. Local SQLite query and analysis limits are to be profiled/tested in G2–G6. Reads don't increment revisions.
- Mutation guards: in-scope operational writes require path dataset == active local_settings.active_dataset_id and token/origin; settings selection and creation are explicit global management exceptions. A stale tab whose selection differs receives 409 active_dataset_changed with current selection, no write. In-scope reads may inspect a non-active dataset when explicitly linked, with prominent "Viewing [X], active dataset [Y]" and disabled write controls until select; every request scopes by path and child links. Dataset switching cannot silently remap an old incident ID. In-flight admitted analysis/import acts on its bound dataset, never switches targets if selected context changes afterward; publish under its data/revision guards, not new context.

### 3.3 Status codes

| HTTP | Semantics and stable codes |
|---|---|
| 200 | Successful GET, PATCH, command, idempotent replay; response explicitly distinguishes replay/new outcome |
| 201 | New dataset/catalog registration, committed import batch, demo dataset creation |
| 202 | New accepted analysis execution; status resource, Location; existing matching in-flight run can return 202 replay |
| 400 | malformed_json, malformed_csv, malformed_multipart, unsupported_schema_version/invalid_encoding, malformed request protocol |
| 403 | origin_not_allowed, csrf_invalid, forbidden_operation; do not leak scope from failed security guard |
| 404 | not_found_in_scope, unknown route; scoped reference absent; unknown registered keys in valid import reported as indexed validation error instead |
| 409 | active_dataset_changed, settings_conflict, catalog_key_conflict, batch_key_conflict, event_key_conflict, metric_slot_conflict, interval_overlap, command_key_conflict, stale_lifecycle, stale_investigation_revision, invalid_transition, already_acknowledged, clock_order_conflict, analysis_busy, analysis_state_changed, demo_scope_conflict |
| 413 | body_too_large, upload_too_large, record_limit_exceeded (or appropriate transport-level 413) |
| 415 | unsupported_media_type / unsupported_content_encoding |
| 422 | invalid_input, unknown_service/metric/source/stream, unsupported_semantic, range_too_large, analysis_limit_exceeded when detected pre-admission (persisted run failure if detected in execution) |
| 503 | storage_busy/unavailable, temporary local service error; retryable only where safe; Retry-After when known |
| 500 | internal_error generic, request ID; no implementation exception detail |

Host validation may reject with 400 before API parsing. Failed asynchronous execution is an explicit run.status=failed returned by successful GET of the run plus typed error summary; HTTP 200 does not imply its analysis succeeded. Error codes for exceptions mirror operation-specific semantics; a replay of original rejected batch returns its original rejection category/status, not 200 acceptance. Use no fake success alert on errors.

## 4. Dataset, catalog, import and demo management APIs

### 4.1 Catalog and settings routes

| Method/path | Request/query | Successful data / operation |
|---|---|---|
| GET B/settings | none | singleton active_dataset_id, revision, updated_at; active dataset summary; local operational limits, mode and strategy version read-only |
| PATCH B/settings | active_dataset_id (existing ID or null), expected_revision | CAS select/clear, increment revision only on actual change, return settings; stale different request -> conflict; same desired selection with stale version -> conflict with current settings, UI can recognize already-selected |
| GET B/datasets | pagination, kind optional | dataset ID/key/name/kind/created_at/input_revision/demo provenance and last applicable run summary |
| POST B/datasets | dataset_key,name | create imported dataset only, initial canonical metric definitions from G1.2, explicit names; key normalized unique; identical replay returns same dataset (200), conflicting name/type 409; selection separate |
| GET D | none | dataset summary, event-span, registered service count, provenance, analysis coverage |
| GET D/sources | pagination | registered source summaries |
| POST D/sources | source_key,name | imported source in imported dataset; kind assigned server, idempotent exact registration |
| GET D/services | pagination, q, health (optional) | service catalog plus computed health at dataset E with reasons and coverage; filter health by actual result |
| POST D/services | service_key, display_name, description?, metadata? | register explicitly, no silent service creation; exact replay 200, changed key contents 409 |
| GET D/services/{service_id} | none | catalog, health and last telemetry, links to scoped metrics/logs/deployments/incidents |
| GET D/metric-definitions | pagination | definitions with semantic kind, unit, definition version and description |
| POST D/metric-definitions | metric_key,display_name,unit,semantic_kind,description? | new explicitly registered definition, canonical keys protected; version 1 server-assigned for new key; no incompatible overwrite |
| GET D/metric-streams | service_id?, metric_definition_id?, pagination | service/definition/source/representation, actual supported eligibility |
| POST D/metric-streams | service_id,metric_definition_id,source_id,representation | register one canonical stream per service/definition; exact replay or conflict; reject incompatible semantics/source/scope |
| GET D/import-batches | source_id?,status?, pagination | actual batch key/status/timestamps/counters; latest first |
| GET D/import-batches/{batch_id} | none | bounded accepted/rejected result, errors, input scope; replay contract below |
| POST D/import-batches | strict JSON or defined multipart | atomic ingest; counters and input revision, status; existing identical batch returns stored outcome |
| POST B/demo-datasets | dataset_key, scenario, seed | deterministic raw-data generation/import; explicit scenario/version; create isolated dataset; identical dataset_key/scenario/seed/current demo version replay 200, conflict otherwise |
| POST D/demo-reset | confirm_dataset_key, expected_settings_revision, expected_input_revision | confirmed destructive reset of this demo dataset only, as specified below |

All catalog writes use validated normalized keys, stable meaning, no edit/delete of referenced raw telemetry or semantic meaning. Imported dataset creation seeds the four canonical definitions cpu_usage, response_time, error_rate, db_connections (G1.2), in same transaction; initial revision 0 before catalog install, increment once for committed semantic catalog creation. Each new catalog mutation advances input_revision once; no increment for replay; display metadata create-only in initial version so no unapproved update ambiguity. Source/metrics/forms available in Settings; service registration in Services; stream registration in Metrics and Settings (same contract). UI lets user choose names from dropdowns, not type DB IDs. Derived health/read models never trust client status.

Supported custom metric semantic_kind transport enum: gauge, mean_duration, count_ratio (map to G1.2 semantic meaning). Gauge uses finite scalar in explicitly defined supported unit, canonical CPU percent 0–100/DB connections integer >=0; duration mean uses nonnegative duration in ms and count; ratio uses percent 0–100 with numerator and denominator. Reported_point is permitted only for mean_duration/count_ratio with appropriate unit/range, labeled reported/unweighted. Custom gauges may use a bounded nonblank unit (up to 32 chars, explicitly displayed); custom duration/ratio units ms/percent respectively. Canonical metrics have approved detector profiles; other definitions can be viewed as trends without invented profile/threshold; no automatic conversion, arbitrary rule configuration or unapproved semantic types. For all noncanonical metrics, explain profile not supported if no G1.3 profile. Description/summary <=2,000 Unicode chars, name <=128, unit <=32, key <=64. Use ASCII slug pattern [a-z0-9][a-z0-9_-]{0,63} after trim/casefold ASCII; reject non-ASCII/control character. External event/batch/command keys opaque exact case, 1..128 chars, no leading/trailing whitespace/control chars. Free text treated as data only.

### 4.2 Canonical JSON

POST D/import-batches, Content-Type application/json, UTF-8 strict, no BOM (same for CSV to make contract deterministic), 1 MiB raw canonical payload cap. Multipart JSON file supported by same endpoint with multipart/form-data, exactly two parts: format=json and file (application/json or generic upload binary/plain text, parse bytes as JSON); scope/source/batch in envelope only. No extra conflicting parts. Direct JSON example (illustrative request shape, not generated data):

```json
{
  "schema_version": 1,
  "dataset_id": "4",
  "source_key": "local-import",
  "batch_key": "batch-observations-001",
  "records": [
    {
      "service_key": "order-service",
      "external_event_key": "order-cpu-001",
      "kind": "metric",
      "event_at": "2026-12-19T15:01:00Z",
      "data": {
        "metric_key": "cpu_usage",
        "representation": "gauge",
        "scalar_value": 95
      }
    },
    {
      "service_key": "order-service",
      "external_event_key": "order-errors-001",
      "kind": "metric",
      "event_at": "2026-12-19T15:01:00Z",
      "data": {
        "metric_key": "error_rate",
        "representation": "count_ratio",
        "window_start": "2026-12-19T15:00:00Z",
        "numerator_count": "35",
        "denominator_count": "100"
      }
    },
    {
      "service_key": "order-service",
      "external_event_key": "order-log-001",
      "kind": "log",
      "event_at": "2026-12-19T15:01:05Z",
      "data": {
        "level": "error",
        "message": "Connection acquisition timed out",
        "error_code": "POOL_TIMEOUT",
        "context": {"dependency": "database"}
      }
    },
    {
      "service_key": "order-service",
      "external_event_key": "order-release-001",
      "kind": "deployment",
      "event_at": "2026-12-19T14:59:00Z",
      "data": {"version": "v2.8.0", "deployment_status": "succeeded"}
    },
    {
      "service_key": "order-service",
      "external_event_key": "order-change-001",
      "kind": "operational",
      "event_at": "2026-12-19T14:59:30Z",
      "data": {"event_type": "config_change", "summary": "Configuration updated"}
    }
  ]
}
```

Every top-level key required; records nonempty, array up to 5,000. dataset_id must equal path; source must be registered and compatible with dataset. All record keys required. Each kind has strict data fields:

| kind | Required data | Optional data (absent/null accepted where applicable) |
|---|---|---|
| metric gauge/reported_point | metric_key,representation,scalar_value | none of the interval/count fields except null; reject incompatible value |
| metric count_ratio | metric_key,representation,window_start,numerator_count,denominator_count | other value fields absent/null only |
| metric sample_mean | metric_key,representation,window_start,total_value,sample_count | other value fields absent/null only |
| log | level,message | error_code,trace_id,context |
| deployment | version | deployment_status,previous_version,change_ref,summary,metadata |
| operational | event_type,summary | severity,context |

G1.2 log enum debug/info/warning/error/critical; deployment_status succeeded/failed/in_progress/unknown (omitted = not reported); optional operational severity low/medium/high/critical when known, omitted null. Event type stable ASCII slug; initially interpreted config_change/restart/dependency_warning, other valid labels retain raw event visibility but do not acquire rule meaning. Required free text nonblank; note/message limits preserved, optional normalized text blank -> null, version/error_code/trace_id/change_ref <=128. Context/metadata object <=8 KiB canonical UTF-8 and nesting depth <=8; reject duplicate keys, NaN, infinity and ambiguous numeric values. Explicitly classified log/context fields only interpreted as documented G1.3; no parsing of arbitrary instructions or execution. Representation validation is G1.2: positive duration, nonnegative counts, numerator<=denominator, zero count sum=0 and observed value null, nonoverlap; bool not number. Count values within signed 64-bit. A valid raw datum may not be detector-eligible (G1.3); record acceptance does not guarantee analysis signal.

### 4.3 CSV metrics adapter

POST D/import-batches multipart/form-data exactly fields format=csv, source_key, batch_key, file; dataset context path. File <=1 MiB UTF-8 strict, no BOM, comma delimiter, double-quote escaping per standard CSV rules, LF or CRLF, exact single header line, no duplicate/extra/missing column. The exact ordered header:

```text
service_key,metric_key,representation,event_at,window_start,scalar_value,numerator_count,denominator_count,total_value,sample_count,external_event_key
```

Example lines (not a generated file):

```text
order-service,cpu_usage,gauge,2026-12-19T15:01:00Z,,95,,,,,order-cpu-001
order-service,error_rate,count_ratio,2026-12-19T15:01:00Z,2026-12-19T15:00:00Z,,35,100,,,order-errors-001
order-service,response_time,sample_mean,2026-12-19T15:01:00Z,2026-12-19T15:00:00Z,,,,450000,100,order-latency-001
```

- Required values exactly those of typed JSON; blank optional cells -> null; required blank fails; unknown representations and inappropriate nonblank numeric columns fail. No row splitting by string concatenation; strict CSV parsing, malformed quote/control characters or row width fail; no empty records except terminal newline; max 5,000 data records, no header-only success. Date/decimal/count parser exact and locale-independent, no unit suffixes/thousands separator; finite numeric only. Adapter creates stable event key if cell empty using versioned hash of canonical scoped service/stream+UTC timestamp (compatible same slot independent of raw whitespace), prints adapter behavior in import help. Nonblank opaque external key same JSON contract; same-derived-key content change is conflict.
- Quoted fields allowed for syntactically valid text, but business validators still apply. CSV only metric observations; structured logs, deployments and other events require typed JSON. Do not imply "upload any log file" or treat CSV columns as commands. Provide copyable exact template examples and format guidance in Settings. Local user chooses file in browser; no file path sent to server, no archive extraction or arbitrary file access.
- Settings UI: choose active imported dataset, registered source, format, key; select file or paste JSON, show pre-submit format/limits and explicit "Import & analyze" and "Import only" actions. Input JSON already contains source/key and scope; browser can display those parsed fields for review but server is authoritative; mismatched scope is rejected. Templates show source setup steps when missing. The browser generates a UUID for CSV batch key and retains it until outcome confirmed. JSON author supplies stable batch key; transport retry resends same bytes/key.

### 4.4 Batch atomicity and replay

Request cap 2 MiB actual body for all methods; 1 MiB actual file/JSON input; validate before expensive parsing. Reject encoded/compressed bodies. Validate syntactic shape, keys, normalized timestamps/payload and canonical source identity. Canonical batch digest includes version, scope, source and ordered normalized records (including multiplicity; record order significant for exact batch replay, object order/formatting/offset equivalent). Use SHA-256 and compare normalized canonical content for raw event conflicts per G1.2. Same batch key+canonical hash returns persisted status/result, not repeated ingestion; altered hash 409. An invalid envelope with no stable canonical hash yields diagnostic without persisting batch; DB-dependent rejection with stable identity may retain rejected status/error summary separately, zero raw writes. Do not block corrected data merely because a syntactically malformed prior request had no canonical identity. Retry corrected committed-rejected batch with new key.

One guarded transaction validates scope, identities and intervals across batch and committed store, inserts parent and matching typed payload, marks accepted and increments input_revision once if any unique new raw event. Duplicate-only returns accepted_count=0, duplicate_count=N, unchanged revision; conflicting external key or metric slot with different key/interval overlap rejects entire batch. Repeated identical records collapse/duplicate count; no alias or overwrite. Batch result fields: batch_id, dataset_id, source_id, batch_key, status, received_at, completed_at, submitted_count (accepted+duplicate for accepted, submitted record count for rejected where known), accepted_count, duplicate_count, rejected_count, error_summary, replayed, current_input_revision, analysis freshness/run link. Do not fabricate the original post-commit input revision on replay if not stored: expose current_input_revision and original fact/batch times, and accepted raw events carry their committed input_revision; for duplicate-only no raw revision attributed. Rejected outcomes never imply partial acceptance. Use original batch status/error_summary to preserve category for replay. Count/error derivable from bounded persisted summary; no new schema field.

No routine persisted received state outside acceptance transaction needed; if interrupted before commit, no partial batch. If an incomplete received row exists due future recovery/invariant, report in-flight or explicit storage_conflict, never claim accepted; startup verify/reconcile only when transaction proves no accepted facts; return failure details not automatic overwrite. User can retry same canonical request after rollback/no row. Import success independent of analysis success.

### 4.5 Demo data and local settings

Supported scenario ID `operations_incident_v1` and deterministic integer seed (default 42, nonnegative <=2^31−1); version recorded server-side. Seed/version fixes raw relative timestamps, service identities, metrics, log/change/deployment content; use a documented fixed UTC scenario anchor (chosen and locked in G2 fixture, not current clock) so runs reproducible. Actual generated values must satisfy G1.3 canonical scenario and G1.4 health; all raw and derived records labeled synthetic/recorded as of E, not live. Same dataset_key + same demo inputs yields same existing dataset; explicit "Create fresh demo" generates a fresh valid key and isolated dataset; no reset/replacement of imported dataset. Dataset generation and catalog/import commit atomically in bounded local operation; generated input uses same validation, per-batch cap, transaction and revision rules; choose deterministic valid batch keys. If generation fails before commit no partially created selectable dataset. If analysis fails after successful generation, retain and show raw dataset with explicit analyze/retry. Browser then PATCH settings with current revision to select new demo, then invoke analysis as separate explicit workflow. If selection stale, ask user to select the new demo, do not silently overwrite another tab selection. Load demo from root/Settings without curl. Demo dataset source registration controlled by generator; imported uploads cannot write into synthetic dataset.

Settings controls: select active dataset, clear selection, create imported dataset/source, register streams and definitions, import and import history, load fresh demo, run/retry analysis, confirmed demo reset. No fictional account, cloud sync, notification preferences, passwords, arbitrary thresholds/timezones or unsafe environment edits. Display local mode, actual version and limits read-only, provenance and stale coverage. No imported-data delete API, no old-project filesystem operation.

Reset contract: optional destructive operation limited to selected demo only, explicit warning all its raw/history will be removed, operator types exact dataset_key, current settings revision and dataset input revision. Refuse if any run queued/running for that demo; under guarded transaction re-check scope/kind/key/revisions and no in-flight execution, clear active_dataset_id and increment settings revision, delete only that demo's own dependent rows in safe FK order then dataset. Import and other demo datasets untouched. Return removed dataset reference and current settings; user may create fresh demo separately. A lost response -> GET selection/dataset list (not recreate destructively); no reset by GET or automatic at restart. Reset is optional for user; loading a new demo never deletes old workspace. Tests verify dependency order, rollback on failure and imported-data rejection. No assumption of stored delete audit after confirmed demo deletion; history no longer available, disclosed before confirmation.

## 5. Telemetry, analysis and investigation API

### 5.1 Read and run routes

| Method/path | Query/input | Response |
|---|---|---|
| GET D/dashboard | service_id?, from?, to? | coherent composite dashboard snapshot (5.3) |
| GET D/health | service_id?, pagination | dataset E, record clock, per-service health reasons, evidence/links, total/coverage; not process liveness |
| GET D/events | service_id?, kind?, from/to?, q?, pagination, incident_id?, revision_id? | all raw event feed in scope or exact correlated revision feed; explains relation(s), excludes unrelated if revision mode |
| GET D/events/{event_id} | none | exact typed raw event, source, timestamps, payload and paged navigation links to associations |
| GET D/events/{event_id}/associations | pagination | linked incident revisions/evidence/anchor or baseline roles, current workflow status separately labeled; exact references |
| GET D/logs | service_id?, level?, from/to?, q?, incident_id?, revision_id?, pagination | typed logs with source, timestamps, metadata, exact related evidence links; q matches literal message/error_code/trace_id |
| GET D/deployments | service_id?, deployment_status?, version? (literal search), from/to?, incident_id?, revision_id?, pagination | version, previous version, status/null, change ref, event and related investigation link |
| GET D/metrics/observations | service_id?, metric_definition_id?, from/to?, pagination | raw metric points/intervals, representation, unit, counts/sum/scalar and computed value/null with reason |
| GET D/metrics/series | service_id (required), metric_definition_id (required), from/to? | actual points, eligible preceding baseline, anomaly markers and associated changes, range and coverage |
| GET D/metrics/summary | service_id?, from/to? | weighted error/latency, equal-service CPU, applicable prior period, units/contributors/coverage |
| GET D/signals/{signal_id} | none | immutable signal and anchor reference, observed/baseline/deviation/direction, severity, signal_type/version, explanation |
| GET D/signals/{signal_id}/evidence | role?, pagination | exact anchor/baseline/support/context source event IDs and reasons |
| GET D/analysis-runs | service_id?,status?, pagination | recent run ledger, attempt identity/scope, timestamp/coverage and errors; newest requested_at,id |
| POST D/analysis-runs | service_id? (null = all), expected_input_revision | explicit full-scoped replay at expected revision; no arbitrary time/rule override; admitted run ID or exact replay |
| GET D/analysis-runs/{run_id} | none | persisted run state/result coverage/limits/errors, strategy/config, input revision/range, actual times |
| GET D/incidents | service_id?,status?,severity?,q?,from/to?,pagination | current records and latest revision; opened record-time filter only |
| GET D/incidents/{incident_id} | revision_id? | incident current status & timestamps plus selected immutable investigation revision, latest revision pointer, allowed actions, evidence preview, hypotheses/actions and history links |
| GET D/incidents/{incident_id}/revisions | pagination | revision summaries latest first, qualification and cause certainty separate |
| GET D/incidents/{incident_id}/revisions/{revision_id}/evidence | relationship?,pagination | exact evidence IDs, factual event or signal, explain relationship |
| GET D/incidents/{incident_id}/revisions/{revision_id}/timeline | pagination | chronological correlated event timeline with role, reasons and links; deduplicate underlying actual event, preserve membership |
| GET D/incidents/{incident_id}/revisions/{revision_id}/hypotheses/{hypothesis_id}/evidence | pagination | supporting/conflicting/context links and reasons |
| GET D/incidents/{incident_id}/revisions/{revision_id}/recommendations/{recommendation_id}/evidence | pagination | exact evidence rationale and links |
| GET D/incidents/{incident_id}/lifecycle | pagination | append-only chronological history ordered sequence_no; command details/note/observed revision |
| POST D/incidents/{incident_id}/commands | action,expected_lifecycle_version,observed_revision_id,command_key,note? | atomic command result + current snapshot, replay indicator |
| GET D/analytics | service_id?,record_from?,record_to?,from?,to? | one coherent record-time analytics and separate event-time operational metrics partitions |

Process liveness GET /health is separate (minimal status only; no disk/path/internal information; not evidence of monitored service health); no public docs requirement. GET /api/v1/... list filters strictly typed; scalar status/severity/kind allowlisted by parent enums; one service scope or all (not arbitrary SQL expressions). Browser selectors use registered service names. For event/log/deployment correlation filter, incident_id + revision_id both required together; validate exact parent and service scope and return only matching evidence relations (raw event directly or signal's linked anchor/support/context, include baseline only when explicitly opening baseline evidence, not as a core incident event). If q provided for events, match bounded title/summary/message/type/version as applicable; no universal search beyond current view. Logs incident-linked search preserves reason/role. For metrics, links from exact event/signal include service, definition and range with event_id/signal_id focus in browser only; typed detail requests scope/validate actual IDs.

Sort raw events/logs/deployments/observations by event_at descending then id descending (correlated event feed, metric series and timeline chronological ascending and stable ID tie); revisions by revision_no descending, lifecycle sequence ascending, analysis latest request first. Incidents active focal/sorted current list follows G1.4 severity, qualification/cause/freshness tie and evidence time, first detected, ID; resolved entries after active by resolved_at descending, stable ID. Filter status/severity current latest (last-known severity for withdrawn, clearly labeled). Analytics record filters use separate record_from/record_to, and from/to applies event metrics. Dashboard and metrics defaults latest dataset event+1µs minus 24h, or no-event empty range with explicit missing values (never infer historical event window from present wall clock). Event/log/deployment lists default all retained if no dates. No history filter runs analysis.

Series response: each point observation has event_id, event_at, window_start nullable, exact representation, unit, value nullable, baseline_value nullable, baseline_eligible flag, detector_marker(s) with immutable signal IDs where applicable and last run freshness. If no applicable signal is persisted, do not invent an incident; baseline context can be reconstructed read-only using approved detector rules and preceding raw data, explicitly distinguished from persisted result; never publish from GET. If reconstructing requires more history than approved bounds, return raw series and unavailable baseline with reason. Use null gaps/no fabricated interpolation; actual timestamps, no bootstrapped points. Dashboard series: focal service CPU/error/latency, bounded raw points; dual axes percent vs ms or synchronized panels, DB count on its own chart in Metrics. Default maximum 5,000 points per stream per series request; if exceeded return range_too_large (or panel-local unavailable on composite endpoint, with actual count and link to narrower filter). No downsampling in v0.1 unless same approved aggregations and explicit choice later approved. Timeline and table still pageable. Analytics trend max 366 computed buckets; if range too long return explicit range_too_large and refine date range, no hidden truncation. Analytics bucket rule remains G1.4 hourly/daily/weekly. All-time raw history browse is supported with paging/ranges independently of analysis replay bound.

### 5.2 DTO vocabulary — stable fields, not tables exposed directly

| Model | Required public concepts |
|---|---|
| DatasetRef | id,key,name,kind,created_at,input_revision; demo scenario/seed/version when demo |
| ServiceRef | id,key,display_name; health_status healthy/degraded/unhealthy/unknown only when requested, explicit reason |
| Observation | event id/source/service/metric definition, representation/unit, actual event/interval time, raw scalar/count/sum, calculated value/null, eligibility reason |
| Event | event id, service/source, external key, kind, event_at, ingested_at, typed data, safe link context |
| Signal | id, anchor event, detector key/version/type, severity, actual event/detected times, observed/baseline/deviation/direction, unit, explanation; evidence URL (role/reference) |
| Run | id,dataset/service scope,input_revision,range_from/range_to,strategy_version,configuration_snapshot,request_fingerprint,attempt_no,status,requested/started/finished_at,result_summary,error_summary |
| Freshness | current/needs_refresh/not_analyzed/needs_review reason, latest applicable success and last attempt, scope coverage, analyzed input_revision vs current_input_revision, time/version; applicable failure not confused with stale redundant failed attempt |
| IncidentSummary | id,service ref,title,severity,status,opened_at,first_detected_at,started_at,last_evidence_at,revision_id/revision_no,lifecycle_version,acknowledged_at,resolved_at,qualification_state,investigation_state,freshness |
| Revision | id,revision_no,originating run,generated_at,summary,severity,started_at,last_evidence_at,first_detected_at,qualification_state qualified/no_longer_qualifies,investigation_state supported/insufficient_evidence,limitations; evidence/hypotheses/action links |
| Evidence | id, revision_id, event_id XOR signal_id, relationship, explanation, factual time and summary; underlying raw anchor/links |
| Hypothesis | id,rank,rule_key/version,summary,explanation,evidence_strength weak/moderate/strong,limitations, support/conflict/context counts/links (not probability) |
| Recommendation | id,priority,key,title,advice,rationale,hypothesis_id nullable,evidence count/link; advisory only |
| LifecycleEvent | id,sequence_no,action,from/to status,occurred_at,note nullable,observed_revision_id,command_key nullable |
| Health | service, status, dataset_event_as_of,last_telemetry_at,freshness and observed core coverage, adverse conditions/reason, eligible normal evidence refs, insufficient-data reasons; record time and import/demo scope |
| Kpi | name,unit,value/null, numerator/denominator or count/contributors where applicable, coverage, range, previous value/null, delta/null & delta_unit (percentage points for error rate/CPU, ms for response time, count for active investigations), unavailability_reason, provenance |
| Analytics | record_range, event_range, coherent R, coverage, start/end backlog, opened/resolved counts, active/status/severity/service distributions, withdrawn/stale counts, completion cohort numerator/denominator, mean/median/sample_count for duration, chronological trend buckets and separate event-time metric summary |

Meta may include exact local links generated from known routes, never source-supplied URLs. Link carries same dataset and service and selected revision. Human values formatted in UI after exact DTO parse (e.g. 35.2%); null displays "Unavailable" with reason, integer 0 displays 0 only when genuinely observed/recorded. Do not serialize database ORM objects or expose arbitrary internal columns; Pydantic-style typed output adapters in approved FastAPI stack. All evidence row links independently accessible with scope checks. Full hypotheses/actions and all eligible evidence reachable even if dashboard previews top 3 or first few items. G1.3 rule ranks and priorities unchanged.

### 5.3 Coherent dashboard and analytics snapshots

One GET D/dashboard consumes a single scoped read transaction anchored at actual record time R and dataset E per G1.4. Return: dataset+scope, filter/effective event range, current analysis coverage, 4 KPIs (active_count, error_rate, avg_response_time, cpu_usage), focal incident+current revision+hypothesis and real evidence preview+ranked action preview, chart data with true units/as-of, correlated timeline preview, active incidents preview (e.g. 5 highest ranked) and total, health preview and total. Focal = first of full active list by approved order, not a second hardcoded record. If no active incident, focal null; no service chart selected unless explicit service selection or genuine scope label. Active count/table/focal share the same snapshot and current workflow filter; current open cases with qualification withdrawn/stale still included. Count/table/focal comparison as G1.4 (record snapshot R−event duration only when comparable). KPIs use event-time filter and approved aggregation: error rate sum failed/sum eligible, latency sum durations/sum measured, CPU equal-service mean, full containment, comparison coverage >=80% + exact compatible contributor sets; null reasons for missing/incompatible reported-only. Service health from common E, not workflow resolution, not implied live. Show partial/unavailable panels honestly; a chart bound cannot turn a real count into zero. Timeline full focal evidence even outside chart period, clearly label. Links to full list/details retain canonical display context and exact revision. Charts are rendered from returned points, no client recomputation.

Analytics GET uses same R and scoped snapshot with record-time history default last24h; record_to<=R, boundary snapshots strictly before endpoint, recorded opened/resolved cohort formulas and durations only for eligible recorded members, G1.4 trend bucketing and unavailable/partial lifetime coverage. Event metric partition uses independent event range; clear different basis in UI. Return component coverage/denominator/limitations rather than inferred SLA. Backlog invariant tested; when violated flag error, not fill with made-up counter. No active historical revision projected using future acquisition knowledge. All current snapshots use only committed state. Link "View incidents" sets opened filter when linking opened cohort; resolved-cohort detail can be shown in Analytics using scoped paginated record-time action view rather than misuse current opened filter. For exact cohort drill-down add GET D/analytics/incidents with required record_from/record_to, cohort=opened|resolved|acknowledged|active_before_start|active_before_end, service_id?, pagination; return exact ID, applicable historical revision/status/action timestamps, current links separately. No extra screen.

## 6. Explicit execution, retry and lifecycle

### 6.1 Analysis orchestration

G1.3 determines algorithm, bounds and matching. Analysis writes always replay full available scope to representable latest+1µs including earliest interval start; user-selected history dates are read filters only. Caller body expected_input_revision matches current dataset input_revision; reject stale expected revision with current summary. Empty scope persists a successful explicit no-data run: record range [requested_at, requested_at+1µs), result_summary.no_data=true, event span absent, no signals/incidents or fabricated telemetry. Max 20,000 raw events per service and 50,000 per dataset-wide analysis. Count per service and total before materialization; fail with analysis_limit_exceeded, do not truncate; individual service run allowed only within its own cap.

One admitted run across app; no extra worker service, broker, daemon or waiting-job backlog. In-process controlled execution:
1. Validate security, selected dataset/scope, expected input revision and available local execution slot. Capture current data revision, strategy version OIE-1/configuration, actual scope/range, relevant incident revision/lifecycle preconditions under guarded read/short admission transaction. Logical request_fingerprint from versioned canonical snapshot identity (dataset, scope, full range, input revision, strategy/config). Attempt_no increments per actual new execution under guard. Reconciliation guard preconditions belong to execution snapshot; do not fingerprint volatile wall clock/attempt timestamp. Empty run fingerprint uses explicit empty-scope marker rather than changing synthetic interval.
2. Persist queued run before executing and return 202 + Location/status. Queued means immediate local admission until task begins, not a queue of future jobs. Track one application-owned in-process execution (using approved runtime abilities), separate computation/session, start after committed admission; transition running with actual started_at. No dependence on response delivery/browser connection. If dispatch fails, mark failed with bounded error; if process dies before status update, startup recovery below. No additional admissions while busy except matching replay.
3. If same fingerprint already in flight, return run ID/202/replayed=true. Different request while slot occupied -> analysis_busy 409, active run reference if permitted by same scope, prompt wait/refresh. Reuse latest applicable succeeded result when scope, input revision, strategy and relevance to current investigation/lifecycle preconditions are still valid (freshness per G1.4 and relevant later publication/lifecycle effects); don't resurrect failed/stale derived findings. If a successful same-fingerprint run exists but later relevant incident state can change reconciliation, admit fresh attempt with new guard snapshot, preserve invariant no material duplicates. Determine conservative reuse with persisted ledger: compare last applicable successful run boundary and subsequent applicable analysis publications and lifecycle events; if state ordering/equal-clock uncertainty cannot prove equivalent, rerun and deduplicate by material fingerprints. No new persistent fields. Failed attempt same fingerprint may be retried by explicit user action and increments attempt_no; repeated POST during active attempt returns same run. Never auto retry failed runs by refreshing. If transport response lost, check run list/fingerprint scope/revision first; resume polling if found; explicit new retry only after terminal failure or actual stale state.
4. Materialize scoped immutable input snapshot, compute outside long write lock. Use complete candidate reconciliation and exact evidence identity G1.3. At publish, guard dataset revision, relevant lifecycle_version/latest revision and scope preconditions; if changed, fail retryably analysis_state_changed, publish no partial evidence or incidents, keep raw input and previous successful findings. Guarded transaction commits new/reused signals, revisions, initial incident/lifecycle events and terminal success together. No material change -> no redundant revision; no auto resolve/reopen. Any failure rolls back derived writes, mark run failed in separate short transaction; error_summary typed bounds, prior success remains visible. Mark slot available only after terminal ledger persisted or service blocked for recovery if DB unavailable. If record clock invalid/regresses, use approved clock-order guard; no fabricated timestamps.
5. Start-up under sole process guard: reconcile queued/running rows left by interrupted previous process to failed with interrupted reason and actual restart recovery timestamp (if clock ordering invalid, report clock-order problem; do not invent), release slot after durable recovery; never automatically resume/publish old partial snapshots. Successful run and derived rows atomic so no run shown succeeded without results. Read-only health/dashboard independent of run admission. UI can close tab, return to Settings or dashboard, retrieve run status. Poll run resource every ~1 second while queued/running, with bounded backoff to 5s if transient error; stop on terminal, page leave or context change. No infinite spinner; polling failure gives retry status fetch, not assumed analysis failure.

Explicit flows:
- Import only: commit, show counts, mark findings stale as appropriate; no auto detection.
- Import & analyze: user authorizes both; commit batch first, refresh input revision/scope, then POST analysis (whole dataset default). If selection changes before second call do not start wrong scope; if analysis fails/busy show accepted batch + pending/failed analysis and real Retry/Analyze action, not rollback raw data. If duplicate-only input current run may reuse, show replay.
- Load demo & analyze: create isolated raw demo, guarded selection, then same run API. On failure after raw commit, demo data still selectable. Browser never fabricates success because 202 received.
- Analyze: Settings and Dashboard explicit control with selected service/all scope label; default dataset scope, not chart date. UI shows actual run scope/version/coverage and retry affordance. Do not allow stale tab to schedule for a replaced active dataset.

### 6.2 Incident commands

POST D/incidents/{incident_id}/commands accepts `{"action":"start","expected_lifecycle_version":"1","observed_revision_id":"45","command_key":"local-generated-uuid","note":null}`. Values illustrative only. Actions acknowledge (open, unacknowledged -> open with ack), start (open -> in_progress, implicitly acknowledge if needed), resolve (open or in_progress -> resolved, mandatory nonblank trimmed note max 2000 chars). Resolved terminal, no reopen/automatic remediation. Acknowledgement timestamp separate from lifecycle status; opening initial event sequence/version=1; no synthetic acknowledged or started event on direct resolve. All human timestamps actual record time. Body valid note/versions/opaque key and exact current revision. UI generates one key per intentional command; retains payload including key/revision/version until response known; if transport lost, retry exact payload, not fresh key.

Transaction:
- After host/origin/token/active dataset/body validation, find incident in exact dataset; validate observed_revision_id belongs to that incident. Find stored command_key first; identical normalized action, original expected version=sequence_no−1, observed revision and note -> 200 replay, original event plus scoped current incident snapshot now. Different payload same key -> 409.
- New key requires current lifecycle version and latest revision identity equal displayed values. Check action eligibility and note; stale state/version or revision -> 409 + scoped current summary (no silent retry or changing unseen evidence). On success update incident and append exactly one immutable event with observed_revision_id atomically. Verify both preconditions at commit. Clock order guard per G1.4. Return command result {replayed, event, current incident summary, latest_revision_id, allowed_actions[], freshness and current qualification}. No action with nonexistent revision or wrong dataset.
- New accepted but unanalyzed telemetry, reconciliation ambiguity or qualification withdrawn is explicit warning to operator. Valid resolution can still be recorded against current revision with intentional note and confirmation; show "resolving based on revision X, newer data not yet analyzed" and never imply service repaired. Stored observed_revision_id is exact resolution cutoff for G1.3. Historical revision selection disables action controls. After success update active snapshot via re-fetch, preserve scroll/filter as appropriate. Acknowledgement/start do not alter raw metrics/health. No button executes restart, rollback, shell commands or deployment.

## 7. Screen integration and visual acceptance

Retain all functional views with actual clickable routes and complete data. Desktop-first target reference and 1920×1080 Windows laptop. Use deep navy shared sidebar/topbar and light cool-gray workspace, restrained indigo accent, compact white cards, subtle borders, readable typography. Severity/status text with color. Reference topbar avatar/bell are not mandatory account/notification functionality; omit rather than fake. Dataset selector with demo/import indicator, explicit event/record time context, time range filter, refresh and analysis action. No claims of trained AI: "Intelligence Analysis", evidence strength Strong/Moderate/Weak or "Insufficient evidence"; replace visual reference's uncalibrated 82% with honest qualitative label. Do not copy reference ID, counts or precise metrics as placeholders.

| Screen | API data / on-screen controls and behavior |
|---|---|
| Dashboard | GET dashboard. Four KPI cards active count/error/latency/CPU + valid comparisons; wide severity-supported focal investigation, cause and evidence cards; right recommendations + start/view details; charts vs correlated chronological events; active table + service health. Scope/service/date controls, Refresh read-only, Analyze explicitly arms run. Active table & count consistent. If no active focal, useful empty card/links, no fake alert. If critical with insufficient cause show critical severity and unknown cause. |
| Incidents | GET incidents + detail/commands. Real current statuses, severity/service/search/opened record-time filters and pagination; select ID/title; ack/start/resolve via current-scoped command UI, notes required for resolve. Review labels and actual links, not action-colored decoration. |
| Incident Details | GET detail/revisions/evidence/timeline/hypotheses/recommendations/lifecycle. Summary + service, start/event time, detection and opened record time, current workflow/qualification/freshness; separate evidence timeline and human history; rank and evidence roles including conflicts/limitations; exact linked chart/log/change views, advisory guidance. Revision selector, current revision link; historical contents immutable and no mutation on history. |
| Events & Correlation | GET events/details/associations. Chronological raw events with actual metadata, selected service/time/kind/search, optional incident+revision mode, correlation rationale (symptom/context/candidate_change/conflicting), actual related incident links. Timeline ascending in correlated mode; all-event feed descending; explicit order label. |
| Logs | GET logs/event detail/associations. Severity/service/time/text filters, selected incident mode, pagination. Message/context plain escaped text, source/event/ingested time, related investigation links, relevant entries focus. No rendering embedded HTML or URLs as actions. |
| Metrics | GET definitions/streams/observations/series/summary/signals/evidence. Service and metric selection, range, chart with true units, baseline/markers, actual point/interval counts and eligibility, no-data gaps, tooltips and accessible data table; relevant deployment link. Register stream and custom supported catalog via Settings/Metrics controls, not fallback data. |
| Deployments | GET deployments/events/associations. Real release version/status nullable/previous version/time/service, version/service/status/time filters, exact related investigations and candidate-change explanation. No automatic rollback or deployment execution. |
| Services | GET services/detail/health. Inventory register form, health overview and observed E/freshness/unknown reasons; select service expands detail with navigable scoped metrics, incident, log and change links; search/filter and pagination. |
| Analytics | GET analytics and cohort drill-down. Distinct record-time range and event-range metric section, opened/resolved trend, severity/status, service investigation counts, resolution mean/median/n, coverage/empty, cohort/backlog. Select record range/subview, filters, real links; no uptime/downtime or SLA assumptions. |
| Settings | GET/PATCH settings, dataset/catalog/import/demo/run routes. Real dataset select/create, demo load/reset confirmation, registered source/metric/stream forms, upload or paste JSON, CSV template help, batch history, run history/retry and read-only limits. No inactive configuration placeholder. |

Visual layout hierarchy (not implementation artwork):
```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ OpsIntel / dataset context                    time range | refresh | analyze │
├─────────────┬────────────────────────────────────────────────────────────────┤
│ Dashboard   │ Operations Dashboard                                         │
│ Incidents   │ Active Incidents | Error Rate | Avg. Response Time | CPU Usage │
│ Events      │ Focal Incident: severity, title, service/time/status | Actions │
│ Logs        │ Intelligence Analysis + Key Evidence               | ranked   │
│ Metrics     │ Key Metrics (true units)        | Correlated Events Timeline   │
│ Deployments │ Active Incidents Table          | Service Health              │
│ Services    │                                                              │
│ Analytics   │                                                              │
│ Settings    │                                                              │
└─────────────┴────────────────────────────────────────────────────────────────┘
```

Desktop wide target: four KPI cards in one row, ~2/3 focal investigation with recommendations beside, chart and timeline side by side, active incident table/service-health cards beneath. At ~1024–1279 px allow 2-column KPI grid and stack panels if labels/table need; narrow widths collapse sidebar to accessible toggle, stack cards/chart/table, allow labeled horizontal table scroll without page horizontal overflow. No forced unreadable font, clipped alert text or overlap to mimic screenshot. Reference baseline visual comparison at at least 1672×941 and user 1920×1080, plus narrow checks. Colors and status labels consistently healthy green, degraded amber, unhealthy red, unknown gray; critical red/high orange/medium amber/low calm accent and text; workflow open/in_progress/resolved distinct text. Actual final palette/spacing only during G5, no UI code yet.

### 7.1 State and accessibility contract

- Initial empty database: topbar "No dataset selected", four KPI unavailable, no fictitious zero faults; Load demo/Create imported dataset actions route to Settings. Empty existing dataset: 0 recorded active investigations, no analysis label, health Unknown. Differentiate missing metric count from observed zero. No screenshot placeholder data.
- Loading: skeleton or labeled progress, disable duplicate submissions and maintain previous committed view marked refreshing if shown. Error: inline and page-level reason/request_id with Retry GET; retain valid filters/user notes on retry, not clear data as though empty. Local offline server error not "healthy". Scope switch resets previous data immediately and cancels/discards late UI responses; use request context/version to prevent out-of-order response showing previous scope. Back/forward reparse scope/filter. Refetch after commands/settings/import/run success; poll only active run status, no unapproved continuous monitoring. Dataset context change and nonactive dataset viewing explicitly show guard.
- Empty search/list: "No matching [records]" with clear filters, not "No data anywhere". Display row source/event/detection/record time labels; historical revision vs current state. Freshness and classification limitations visible at same evidence panel, not buried solely in Settings.
- Dialogs: focus management, keyboard escape/cancel, title/label, confirmation for resolve with note and revision warning, typed dataset name for destructive reset, actual pending/error states. Keyboard reachable nav/filter/table links, semantic landmarks/headings, button vs link roles, visible focus, text status and adequate contrast; charts have label and table with exact values/ranges, not color alone. Accessible status feedback when server action completes. Respect reduced motion.
- No inactive buttons or placeholder links. If a feature is still not implemented at a gate, say not delivered in gate report rather than present as fake functioning. Browser is not a security enforcement authority; every scope/validation/transition enforced server-side. No hidden write on a read or in chart event.
- Use local CSS/icons/fonts as feasible system fonts/local licensed assets, no CDN or external fonts, no network dependency at runtime beyond local origin. Chart.js pinned and served locally; configure charts to show timestamp-based x scales and correct gaps/units (can use linear epoch scale and format labels without adding dependency). No inline untrusted HTML/JS; labels/text via safe DOM text and JSON serialization.

## 8. Local security model and safeguards

Threat boundary: local single-user demonstration on existing OS account/laptop. Treat imported telemetry, browser requests, links/headers and file upload names as untrusted; account and other local processes with access to app/database are trusted OS boundary, not protected against by claimed authentication. No remote/LAN exposure, multiuser accounts, session passwords, TLS deployment, role management or external remediation approved. These are proposed requirements to be tested at G6, not verified security claims.

| Concern | Design requirement |
|---|---|
| Network exposure | Uvicorn explicitly bind 127.0.0.1:8000 (one worker). No 0.0.0.0, public/LAN proxy, forwarded port or automatic tunnel; startup rejects unsupported exposure config. Canonical URL exact scheme/host/port; if port changed intentionally future reviewed local config. Reject Host other than 127.0.0.1:8000 (including hostile DNS/duplicate/ambiguous Host), ignore forwarded host/proto/client headers, no trust in proxy. Localhost alias not silently allowed; docs show canonical URL. |
| Cross-origin writes | All mutations require exact Origin http://127.0.0.1:8000 and a cryptographically random per-process token delivered to legitimate same-origin Jinja shell (escaped meta/boot value), request header X-OpsIntel-CSRF. Missing/null/foreign Origin rejected, nonmatching token rejected; compare token safely, don't log. No cross-origin CORS grants, no state-changing GET. Explicit local CLI/test callers may obtain token from same-origin page and send canonical Origin/token; no production login claim. Reject unexpected cross-site fetch metadata when present; not rely on it alone. Browser restart/app restart token rotates; stale tabs refresh before retry, never auto-command with altered key. These measures address cross-site browser writes, not malicious local apps. |
| Browser rendering | Jinja autoescape, no mark-safe for raw event/log/note/metadata; safe JSON escaping preventing script context injection; static JS uses textContent/DOM methods, not untrusted innerHTML/eval. URLs built from validated route IDs; no executable link from imported payload. Local static assets only. |
| Browser headers | Planned Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'. Use external local CSS/JS and no inline executable scripts; validate Chart.js compatibility without weakening policy gratuitously. X-Content-Type-Options: nosniff; frame protection; Referrer-Policy: no-referrer; Cache-Control: no-store for dynamic pages/API with data/token; local static cache permitted. No external asset calls. |
| Request/body abuse | Check actual streamed body bytes <=2 MiB, including missing or dishonest Content-Length, precheck known length; stop oversized before parser/materialization, enforce bounded multipart parts/files and 1 MiB file/JSON, 5,000 records, strict UTF-8, no compressed input/archives. Reject unexpected media/parts, malformed dates/numbers, nonfinite/overflow, count ratios, context depth/size and invalid route params. Bounded parser error details and query list limits; no silent row drop. |
| DB/query | Parameterized SQLAlchemy operations, no interpolation of search/sort or SQL fragments; explicit filter allowlists; exact compound-scoped FKs and foreign_key checks; same transaction/revision guards for concurrency, no unscoped event/incident/hypothesis lookup. Treat raw string as data, not SQL. |
| Files and paths | Fresh project root and dedicated app DB/data location; no code loading/paths from user upload; original filename untrusted metadata only (not persisted as path), no extraction, network fetch, arbitrary file read, export traversal or shell execution. Store temporary parser data only within controlled bounded memory/temp handling, cleanup on failure. Static root contains explicitly local assets, DB/backup/notes/requirements not reachable via static mount or traversal. Reject invalid/dot traversal path variants as appropriate. |
| Data and logs | OS-user local DB protection where supported; no hardcoded secrets, no public sharing, no sensitive full log payload/upload/token/note in application diagnostic logs by default. Structured request ID, method/route/status, bounded timing/error code; sanitize newline/control sequences; original telemetry remains persisted by design. DB/backup not committed to Git. No secrets/API tokens needed to run product. |
| Recovery | Durable import/lifecycle/run publication transactions; startup controlled migration status checks; don't silently delete/replace DB or legacy workspace on error. If schema mismatch stop writes and explain explicit migration steps. Test on temporary clean DB, not legacy data. One process guard; contention finite timeout and controlled errors. |
| Docs/local API | OpenAPI JSON if enabled remains local same host, read-only; Swagger UI optional only if fully locally served (no CDN) and guarded mutations, otherwise disable UI docs in browser and provide written contract. No fake authentication layer. |

Validation order: host/scope-independent transport guard, body length/content-type and cross-origin/token checks before parsing expensive payload (reject early as appropriate), shape/schema validation, explicit parent dataset/service/incident/revision lookups, guarded domain preconditions, mutation commit, response adapter. GET also host checked and scoped, no token mutation requirement. Return sanitized errors. An unauthenticated loopback tool is **not** a production security solution; malware/other local user/process with filesystem/API access, network exposure due external configuration, and authentication/authorization for remote users out of scope. Do not market as remotely secure. Test real target OS/browser and actual dependency versions later; no security audit or guarantees today.

## 9. Query paths, consistency and limitations

Approved schema/indexes preserved. In G2 migration plan confirm supporting composite indexes for dataset/source/event key, dataset/service/event_at/id, kind/time, stream/observed_at, dataset/service/opened_at, dataset/service/status, incident revision_no, lifecycle incident+sequence and dataset/action/occurred_at, run dataset/service/requested_at/status, evidence FK and relationship references. Review query plans before adding redundant indexes; no extra analytical counters/cache tables. Offset lists stable sorted, count/table/focal share snapshot, aggregate raw data with safe sums rather than joins multiplying facts. Historical record-time snapshots use revisions/events that existed at boundary, including analysis success eligibility; not today's revised facts applied backwards. Data health bound uses G1.3/G1.4 and explicit unavailable reason, historical read ranges can narrow. DB engines: SQLite default tested first; PostgreSQL compatibility objective only, no verified deployment claim. No new dependency proposed; version/license/installed environment confirmation belongs to G2 preflight.

Product constraints: single local operator, one admitted analysis, replay bounds and bounded charts, no live monitoring, no authentication, no guaranteed root cause, no automated remediation or record SLA. Scope/freshness can be conservative when input_revision changes even for another service. Offset pages can change across refresh. Replay identity exact; duplicate-only raw import doesn't claim new input. All time/range and chart labels explicit. Reset only demo and deliberately deletes its local history; imported data intact. No old project touched.

## 10. Complete traceability and acceptance specification

| Feature | Routes / visible proof required |
|---|---|
| F01 Service inventory | Services register/list/detail, actual named service scope & drill-down |
| F02 Telemetry ingestion | Settings JSON mixed kinds and CSV metric adapter, validation/replay/conflict/batch counts |
| F03 Anomaly detection | Metric series/signal data + observed/baseline/direction/severity/actual evidence |
| F04 Event correlation | Events and incident timeline, scoped relationship and chronology, no causation claim |
| F05 Incident investigation | Incidents/Details/focal derived case, evidence links, distinct episodes |
| F06 Cause hypotheses | Details/hypothesis evidence, qualitative strength/limitations/conflicts or abstention |
| F07 Recommended actions | Dashboard/Details advisory ordered actual rationale/evidence links |
| F08 Incident lifecycle | Command route from actual buttons, exact revision/note/history, persistence/replay |
| F09 Service health | Dashboard and Services computed E/unknown/adverse with evidence, independent workflow |
| F10 Metrics and trends | Metrics/Dashboard/Analytics weighted calculations, time, coverage, axes and missing |
| F11 Logs | Logs filters, event/association links, actual raw content and timestamps |
| F12 Deployments | Deployments list & incident evidence, version/status/scope and unproven association |
| F13 Analytics | Actual record-time trends/cohorts/backlog/durations and separate operational event metrics |
| F14 Local demo | Browser load/create/select/analyze isolated deterministic scenario, normal/degraded/critical/unrelated |
| F15 Settings | Active dataset, actual catalog/import/run/demo controls, guarded demo reset, no fake settings |

All F01–F15 mapped; ten screens mapped in section 7. This is design coverage, not passage of implementation.

| Acceptance ID | Planned verification (not executed tests) |
|---|---|
| API-01 | All page routes and nav links render correct dataset scope, including root without dataset, correct detail revision; nonexistent/foreign IDs 404 and no data leak |
| API-02 | Typed JSON list/detail/meta/errors and stable pagination; malformed query, range, enum, unknown fields, invalid numeric ID, Unicode search, page reset; no write on GET |
| API-03 | Successful valid mixed JSON+CSV fixtures use canonical same raw/typed entities, counts match; schema/version/field error has record index, no partial facts |
| API-04 | Duplicate same batch/event and reordered object/timestamp offset canonical values, duplicate-only revision unchanged; contradictory keys/metric slot/interval, malformed no identity; replay original result |
| API-05 | 2 MiB body including chunked/missing/false length, 1 MiB payload, 5,001 records, malformed multipart, duplicate parts/JSON keys, invalid encoding/NaN, integer overflow/depth/size rejection |
| API-06 | Registered source/stream/metric/service explicit; cross-dataset parent, wrong source/representation, conflicting catalog key and unsupported semantics fail atomically |
| API-07 | Imported dataset vs demo isolated, create replay and scope guard; selected setting CAS and stale tab, lost response no wrong-scope mutation |
| RUN-01 | From actual UI Load demo & analyze, Import only, Import & analyze, Analyze; no analysis on GET/refetch; exact data revision/source and run result |
| RUN-02 | 202 persisted admission, status transitions/poll, matching duplicate reuses active run, different scope busy; user closes browser and run state recoverable; no backlog |
| RUN-03 | Successful repeat does not duplicate outputs; relevant lifecycle change may necessitate new run, material dedup holds; stale input or concurrent command at publication aborts whole derived result; retained raw |
| RUN-04 | Limit/service-scope/empty scope, failure during commit/dispatch, interrupted process/restart, failed retry attempt_no, previous success and stale coverage truthful; no fabricated partial signals |
| LC-API-01 | Ack/start/resolve via browser with note and revision exact; expected version conflict and stale investigation revision; replay original event after later command, mismatched key 409; direct resolve terminal |
| LC-API-02 | Current vs historical revisions, qualification withdrawn vs cause insufficient, newer raw data warning; resolved cutoff exact observed_revision_id; no auto-remediation/reopen |
| READ-01 | Dashboard single coherent snapshot under concurrent write; count/table/focal order and shared scope, chart bounds localized; health computed independently, resolve doesn't instantly turn Healthy |
| READ-02 | Event-time and record-time filters, fully-contained vs event feed, denominator zero, 80% comparison boundaries, equal-service CPU, interval/count precision, null vs actual zero; unit axes |
| READ-03 | Analytics cohort/backlog/trend and duration correctness before/boundaries/history unavailable, record and event clocks separate; links do not substitute wrong cohort |
| UI-01 | Ten screens all functional, keyboard links/filter reset/back/data pagination, source evidence exact, no dead buttons or fabricated numbers, demo end-to-end investigation |
| UI-02 | Loading/error/no dataset/no analysis/empty filter/no data/stale/failed run, retry keeps valid input, stale responses discarded on scope switch |
| UI-03 | Desktop reference compare (1672×941 plus 1920×1080), compact hierarchy, four KPI cards, focal analysis/key evidence/recommendations, metrics/timeline and bottom cards; responsive checks around 1024 and mobile; text/status, keyboard, chart table |
| SEC-01 | Confirm bound only to loopback; reject foreign/duplicate Host, forwarded headers don't alter trust, no LAN listener; direct local Origin/token accepted, foreign/missing Origin/token refused; no CORS permission |
| SEC-02 | XSS payload in logs/notes/metadata/keys rendered literal; CSP/frame/nosniff/referrer/cache headers verified in browser; no network resources fetched except local; injection/search parameters safe |
| SEC-03 | Traversal, file name/path tricks, untrusted URLs, archive/compressed payload, body bounds and sanitized error logs; no access to DB/backup/source via static route |
| SEC-04 | Concurrent write contention/rollback, command replay and interrupted analysis; SQLite FK enforce each session; clean migrated DB and old dataset/backup never targeted |
| SEC-05 | Demo reset confirmation, stale revisions/active run/wrong kind rejected; no imported deletion; atomic delete/selection clear, lost response verified by GET, new demo isolated |
| E2E-01 | Launch fresh local environment, genuine browser walkthrough from blank DB to data/correlated incident/hypothesis/evidence/actions/lifecycle and reload/restart; verify all 15 features and 10 screens, no paid/external dependency |

These complement G1.2–G1.4 engine/domain/analytics acceptance matrices, not replacements. Final G1 review consolidates gate-specific implementation order, dependencies, proof and stop conditions. Real tests, schema migration, source, setup, browser visuals and actual security behavior remain future work.

## 11. Review and progression

| Checkpoint | Current status |
|---|---|
| G0 locked; G1.1–G1.4 approved | Confirmed; both schema refinements approved |
| API paths and typed contracts, import formats, orchestration | Proposed in G1.5 for approval |
| 15 mandatory features, 10 screens, original dashboard composition | Covered at design level |
| Local-only security boundary, scope, pagination, limits | Proposed and test specifications recorded |
| Existing stack, ₹0 budget and fresh-project/backup policy | Preserved |
| New schema/table/scope change | None proposed |
| Implementation, migrations, runtime/visual/security tests | Not begun or executed |
| G1.5 approval | Pending |
| Entire G1 exit | Not yet complete |

Decisions not explicitly specified earlier: /api/v1 and /d/{dataset_id} route conventions, decimal-string identity and 64-bit count transport, strict CSV header/multipart+JSON contracts, paging caps, chart/bucket bounds, canonical loopback origin+request token, single admitted local execution with recoverable status, seed default and demo-only confirmed reset, custom metric transport enums and no unsupported profile claim. These are design defaults for review, not implemented behavior or scope expansion. There is no assertion of security audit, current software compatibility or verified runtime output.

**Next proposed step, subject to approval: G1.6 — Consolidated G1 Review, Test Strategy & Implementation Plan.** Reconcile all five documents and approved fields, validate cross-contract assumptions, finalize acceptance/checkpoints, technical preflight and ordered G2–G7 tasks. G1.6 is still design; G2 begins only when complete architecture/data contracts and implementation plan explicitly approved. Then follow the locked G2 data/demo, G3 intelligence, G4 incident/service workflows, G5 frontend/reference, G6 end-to-end, G7 release gates. Do not start coding, modify old project or create a runnable app in G1.5.
