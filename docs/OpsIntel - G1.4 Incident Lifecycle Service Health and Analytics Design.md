# OpsIntel — G1.4 Incident Lifecycle, Service Health & Analytics Design

**Revision:** 0.1 — proposed workflow, health and analytics contracts; pending user review  
**Date:** 19 December 2026  
**Parent gate:** G1 — Architecture/data contracts  
**Predecessors:** G0 locked; G1.1, G1.2 and G1.3 explicitly approved by user. G1.3's proposed observed_revision_id refinement was explicitly approved.  
**Implementation status:** Design only. No application source code, database creation, migrations, dependencies, or project initialization.

## 1. Authority, purpose and compatibility

- [Locked Master Product Blueprint v1.0](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal): reviewed; all F01–F15 and ten screens mandatory.
- [Approved G1.1 System Architecture Design](https://chatgpt.com/library?file_id=libfile_f30ef15c40ec8191ac489c51fffbe8e4&account_id=personal): reviewed; modular local monolith, application/domain separation.
- [Approved G1.2 Domain Model and Database Design](https://chatgpt.com/library?file_id=libfile_d7481497dab08191bfab559c2ca21568&account_id=personal): reviewed; 23 tables, immutable raw evidence/revisions and append-only lifecycle.
- [Approved G1.3 Operations Intelligence Engine Design](https://chatgpt.com/library?file_id=libfile_a08cbf30002c8191a90178e49940d61a&account_id=personal): reviewed; approved strategy, metric semantics, grouping, severity, hypotheses, recommendations, recurrence and explicit observed_revision_id FK refinement.
- [Locked dashboard visual reference](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal): visually inspected in G1.1; unchanged.

Original files' pending-approval labels are superseded by explicit user approvals, not edits. G1.4 defines human lifecycle commands, observed service-health rules and exact record-time versus event-time analytics. Preserve all product requirements, desktop visual identity, original stack and ₹0 local-first boundary; no remote monitoring, external model, automatic remediation, multi-user role system, new screen or analytics datastore. Proposed timing and health defaults are engineering contracts for demonstration, not production SLAs. G1.5 will finalize exact API transport, UI mapping, orchestration, security/error shapes and remaining G1 testing/review.

### Core separation

1. Incident status is human workflow (Open/In Progress/Resolved).
2. Episode severity describes measured/reported operational impact from analysis. It is not the instantaneous health of a service.
3. Cause hypothesis strength describes support for an explanation, not certainty or a calibrated probability.
4. Service health is an independently calculated observation of recent telemetry and recognized fault reports, with explicit unknown/no-data.
5. Analytics reports actual persisted lifecycle history and actual telemetry. It cannot infer customer downtime or automatically classify closing a case as recovery.

## 2. Lifecycle state machine

```mermaid
stateDiagram-v2
    [*] --> Open: Qualified engine episode (opened)
    Open --> Open: Acknowledge once
    Open --> In_Progress: Mark as In Progress
    Open --> Resolved: Resolve with note
    In_Progress --> Resolved: Resolve with note
    Resolved --> [*]
```

The public labels are Open, In Progress, Resolved; database values open, in_progress, resolved. Acknowledged is an action/time, not a fourth status. Opening is an internal engine publication; no manual create-incident command is introduced.

| From | Command/event action | To | Preconditions and result |
|---|---|---|---|
| none | opened | open | First qualifying analysis revision exists; one initial lifecycle event. No user command key. |
| open | acknowledged | open | Not previously acknowledged; sets acknowledged_at and appends action. Note optional. |
| open | started | in_progress | Sets acknowledged_at at action time only when null (implicit acknowledgement); appends one started action. Note optional. |
| open | resolved | resolved | Nonblank resolution note; sets resolved_at. Does not invent acknowledgement or in-progress time. |
| in_progress | resolved | resolved | Nonblank resolution note; sets resolved_at, retains acknowledgement. |
| open already acknowledged | acknowledged with new key | reject | Already acknowledged; no additional event. |
| in_progress | acknowledged or started with new key | reject | Acknowledgement already true; no same-state started action. |
| resolved | any user mutation with new key | reject | Terminal, no reopen, undo, duplicate resolution or note overwrite. |

An explicit acknowledgement is optional before starting; starting implies acknowledgement. Direct resolution from open is permitted because an engineer may already know the issue has been addressed; if no acknowledgement action/start happened, acknowledged_at remains null and acknowledgement-duration analytics exclude it. This avoids inferring a human decision/time retroactively. User can inspect prior notes in lifecycle history. No edit/delete of history, auto-resolution, automatic escalation of workflow status, or real-world action execution. Status only changes via valid command or initial engine publication.

### 2.1 Persistence and approved schema refinement

Source tables: incidents, incident_revisions, lifecycle_events; G1.2 + approved G1.3 refinement. Retirement of a hypothesis or new raw data does not mutate status or prior history.

- incidents.status, opened_at, acknowledged_at?, resolved_at?, lifecycle_version are transactionally consistent with event history. opened_at is actual initial publication/action time, not synthetic event time. first_detected_at on every revision retains actual first incident discovery/publication time; a detector signal may have its own earlier processing timestamp; started_at is earliest justified episode event-time and can change in a later revision.
- lifecycle_events.sequence_no starts at 1 for opened. lifecycle_version equals latest sequence_no; every accepted user action including same-state acknowledgement increments exactly once. Opened action has from_status NULL, to_status open, observed_revision_id = initial revision, occurred_at = opened_at, command_key NULL. Every later user action records from/to status, action, occurred_at, observed_revision_id, optional note (mandatory for resolve), non-null command_key.
- **observed_revision_id was explicitly approved in G1.3.** It is required for every lifecycle event, FK scoped by (dataset_id,service_id,incident_id,observed_revision_id) to the exact same-incident parent unique (dataset_id,service_id,incident_id,id) in incident_revisions. Add parent unique and FK to final migration design; no new table and no old G1.2 file edited. This links operator actions to the actual investigation evidence considered. A resolution note is stored on its immutable resolved event, not duplicated into mutable free text.
- UTC actual record time for human/engine publication; no fake demo action timestamps. Capture once after obtaining transaction/write guard; ensure nondecreasing relative to prior committed actions and revisions for incident. If wall clock moved backwards relative to persisted time, reject/retry with clock-order error; do not invent future time. Equal timestamps allowed and ordered by lifecycle sequence or revision number. As-of time including an instant includes all committed records at that instant; observed_revision_id disambiguates which revision a specific action considered despite timestamp ties.

## 3. User command contract and concurrency (transport paths in G1.5)

Required domain input: selected dataset_id, incident_id, action (acknowledge/start/resolve), expected_lifecycle_version, observed_revision_id, command_key; optional note. User-facing service name/read state shown, not numeric IDs as input; caller sends actual selected incident/revision through UI. Scope resolved server-side, never trust caller's arbitrary dataset/service context.

- expected_lifecycle_version positive integer; observed_revision_id positive and must belong to same incident; command_key opaque case-sensitive stable string <=128 chars, nonblank with no leading/trailing whitespace (browser may generate a local UUID once per user intent, retain across transport retry). User action command keys unique per incident; retry does not generate new key. Note normalized by trimming outer whitespace; optional blank -> null; resolve requires nonblank normalized note <=2,000 characters (G1.2). Treat note as untrusted text, escape on rendering. No invented actor identity; local operator workflow only.
- Check dataset selection/incident scope before any replay lookup; foreign/nonexistent incident or revision cannot disclose other dataset content. Validate shapes, bounds and normalized input.
- Within guarded transaction, lookup stored command_key for incident first. If present and same normalized action, expected version (stored sequence_no−1), observed_revision_id and normalized note, return idempotent replay with original immutable event ID/result and current scoped incident snapshot (which may have advanced); no additional history or changes. If same key but different payload -> command_key_conflict, no mutation. This is checked before current-version eligibility so actual retries after later actions can succeed.
- For a new command, check expected version equals incidents.lifecycle_version; observed_revision_id equals latest committed revision by revision_no; revision scope and from-state eligibility must pass. If stale state/revision, return conflict with latest scoped details and explain review required; do not automatically apply action to unseen evidence. If note invalid or action forbidden, no write. G1.3 allows operator to resolve a current revision despite newer *unanalyzed* telemetry; show clear warning "New data not yet analyzed; resolving based on revision X" and require intentional note/confirmation via resolve UI; do not pretend stale data was reviewed. Reconciliation-conflict or insufficient/withdrawn findings remain selectable for operator disposition with same explicit warning, as long as version current. No new persistent confirmation field is required.
- Update state/timestamps/expected version and append exactly one lifecycle event in one transaction, with observed_revision_id. Verify affected row/lifecycle_version and revision preconditions under write guard so simultaneous analysis publication, start, acknowledgement and resolve cannot trample one another. Roll back both changes on any failure. If lost commit response, retry same key; history dedup reconstructs original result.
- Analysis creation commits incident, initial revision/evidence and opened event atomically; subsequent analysis appends only material investigation revision, never lifecycle event or changes lifecycle_version; resolving detects revision mismatch even when lifecycle version unchanged. Analysis publisher validates dataset snapshot and original relevant lifecycle/revision preconditions as approved in G1.3; stale publication fails retryably, no partial derived result. New recurrence creates distinct incident identity and initial history instead of changing resolved case.

Proposed error categories for G1.5 API: invalid_input, not_found_in_scope, stale_lifecycle, stale_investigation_revision, command_key_conflict, invalid_transition/already_acknowledged, clock_order_conflict, storage_conflict/retryable. User-visible messages distinguish conflict vs bad note vs missing entity; no SQL/internal stack traces. Response should include latest revision ID/version/valid actions after success, whether replayed, original event and current state.

### 3.1 Resolved cutoff and late evidence

Use resolved lifecycle event.observed_revision_id (already approved) to reconstruct exact reviewed revision, last_evidence_at and originating analysis_run.input_revision in G1.3. Later revised historical onset/last evidence, hypothesis or severity is not the originally reviewed cutoff. A late fact with event-time at/before cutoff can revise historical evidence but cannot reopen incident or overwrite note/time. Fresh qualifying post-cutoff evidence creates separate recurrence only under G1.3 independent qualification/identity rules; same snapshot reruns do not create recurrence. If qualification later disappears, keep human status, history and previous evidence; operator must review rather than engine silently resolve.

## 4. Explicit G1.4 compatibility decision: investigation qualification vs cause certainty

During contract review we identified a narrow ambiguity in approved G1.2/G1.3. G1.3 uses investigation_state=insufficient_evidence in two situations:
1. A genuinely qualifying severe incident exists, but no cause hypothesis is defensible.
2. A previously qualifying episode no longer qualifies after complete replay (e.g., baseline changed due to late data). The prior severity is last known/historical.

These must not be treated identically by severity filters, analytics or service-health explanation. A critical confirmed request degradation with no cause still is a qualifying critical investigation. Parsing limitation text or finding zero hypothesis rows cannot reliably distinguish the cases.

**Proposed additive refinement (explicit user approval required):** add incident_revisions.qualification_state, required enum qualified | no_longer_qualifies. New initial revision always qualified; a complete, unambiguous successful G1.3 replay that invalidates qualification appends no_longer_qualifies with last-known severity and investigation_state insufficient_evidence. Requalification in same identity under approved G1.3 matching appends qualified, leaves status untouched. Ambiguous/failed/partial runs do NOT set no_longer_qualifies. They supply freshness/needs-review warnings from analysis_runs instead. investigation_state continues expressing whether a defensible hypothesis exists: supported/insufficient_evidence. If qualified with insufficient cause, severity remains truthful, recommendations may be diagnostic, not fake explanation. If no_longer_qualifies, no active supported cause and no new confirmed severity claimed; prior revisions retained.

No table added; 23 tables remain. This is a proposed column and constraint clarification, not a silent change to approved G1.2/G1.3. The existing files are unmodified. If not approved, an equally structured distinction must be approved before migration and historical analytics implementation.

## 5. Service health contract

### 5.1 Clocks, scope and read-only computation

Health measures source-observed conditions; it is not a production monitoring agent or real-time SLA. Compute on read from accepted canonical raw telemetry, not by simply counting open incidents, selecting severity or copying a stored label. Use the same pure G1.3 metric eligibility and detector rules for warning/critical confirmation and DB pressure; no divergent thresholds. Use recorded same-dataset/same-service raw evidence, never different service's telemetry. No new derived signals/incidents/hypotheses are persisted just by refreshing health. Scope current committed dataset snapshot at request start; respect ingestion visibility. Reuse shared calculation/detector functions read-only, independent of whether analysis has run or is stale.

Define R = actual record-time read snapshot anchor (UTC). E = latest normalized telemetry event timestamp among all services in selected dataset visible at R (including metric interval end). Do not shift E to each individual service's last event; otherwise a service with long missing history appears fresh. If no telemetry E unavailable; all registered services unknown. Demo: use E (synthetic event clock), show as-of, clearly label synthetic/demo, never compare demo dates to actual clock for live-status claim. Import: main recorded health as-of E with "Imported snapshot — not live monitoring"; show record arrival/actual wall-clock age and freshness separately, current health unknown if stale/clock-skew/insufficient. For historical drill-down at an explicit E' <= E, calculate health as reconstructed from accepted facts visible at R and event-time <= E'; label reconstructed, not what the system necessarily knew at E'. No history mutation. Record-time as-of analytics in section 7 is a separate concept.

Proposed freshness window W = [E−10 minutes, E] inclusive at both ends for snapshot (not range aggregation). A point or completed interval is fresh if its observation/end is inside W. Interval counts retain whole observation as recorded; the health snapshot tests completed observation, never prorates. Date/time values comparable UTC; future event-time imported compared to R triggers visible clock-skew context and no assertion of current health. For import annotate each service actual latest eligible core metric end and its age at R; if missing required core streams, any required latest eligible end outside [R−10m,R], or any relevant imported event timestamp future relative to R, current evidence incomplete/stale/clock skew (current health UNKNOWN, last recorded state may be displayed clearly). With recent complete core reports, label “Recent imported evidence, as-of E”, not live monitoring. Do not equate absence of report with service outage.

Bounded read-only evaluation: only fetch needed W and up to 6h preceding its earliest candidate for G1.3 baseline; required immediate preceding raw record for completeness. Use approved local per-service 20,000 and dataset 50,000 input-event bounds for health computation within this necessary lookback; on limit fail for affected evaluated scope visibly (calculation unavailable/unknown; no silent truncation, no misleading healthy). Service detail can evaluate smaller scope. Do not create run/revisions on this read. No new worker or external tool.

### 5.2 Core metric eligibility and normal evidence

Required core metric streams for asserting Healthy (per service): cpu_usage gauge, error_rate count_ratio, response_time sample_mean under canonical compatible definition. DB connections is diagnostic optional, no absolute saturation threshold. Other named metrics are contextual unless approved health profile, not guessed. Missing/unknown metric, reported_point without weights, zero denominator/sample, insufficient observations, stale point, or incompatible definition cannot count as core normal evidence. Low-count valid records can still be charted/KPI but are ineligible for health threshold confirmation.

| Metric | Eligibility from G1.3 | Warning | Critical |
|---|---|---:|---:|
| cpu_usage | finite gauge in 0–100%; valid observed points | >=80% | >=90% |
| error_rate | count_ratio bucket <=10m and >=20 terminal eligible requests; valid failed/total | >=5% | >=20% |
| response_time | sample_mean bucket <=10m and >=10 measured terminal durations; valid total/count | >=500ms | >=2,000ms |
| db_connections | finite nonnegative integer gauge; G1.3 valid relative baseline with >=10 eligible history | positive significant deviation >= max(10, 50% of median) | no absolute capacity threshold |

For each required stream, normal_pair(E) means latest and immediately preceding raw observations at/before E, both fresh in W, both detector-eligible and strictly below warning threshold; event-time spacing >0 and <=10m; intervals contiguous and each <=10m. Do NOT skip a newer zero/low-count/ineligible record to find older better values. One normal point is insufficient to assert sustained normal. A lack of statistical baseline does not invalidate absolute eligible normal thresholds; expose that statistical coverage is limited. Healthy means recent core indicators were within limits, not a guarantee of all possible faults or capacity.

A confirmed threshold adverse condition reuses G1.3 two adjacent eligible observations >= respective threshold; for health both confirming ends must be in W. Single eligible warning/critical metric point in W remains warning observation (unconfirmed, not proven critical impact). Source-reported trends without eligible counts can be shown as contextual concern, not confirmed impact or Healthy. Consecutive DB pressure uses the approved material effect, robust deviation and eligible preceding raw observations; no pool size inference.

### 5.3 Adverse conditions, clearing and precedence

Evaluate fresh adverse evidence within W using same approved raw representations, direct structured code/family rules and explicit explanations. For each condition its anchor is latest event-time used to support it (confirmed thresholds anchored at second sample; multiple logs/metric pair latest constituent).
- **Critical request condition:** confirmed critical error_rate or response_time within W; or error/critical structured SERVICE_UNAVAILABLE report within W (source-reported unavailable; no external probe).
- **Resource/request warning condition:** eligible canonical CPU/error/response_time reaches warning (single point = unconfirmed warning), confirmed warning or critical CPU, confirmed warning request impact; confirmed DB relative pressure as defined in G1.3; recognized specific non-availability classified error/critical log within W; or G1.3 Q3 pair of independent harmful measured metric types with at least one eligible request impact within 10m and W. Because health is per service, a combination only indicates degraded conditions, does not establish same root cause or change incident grouping.
- **Repeated unclassified errors:** >=3 distinct accepted error/critical log events of same normalized signature/target within W per G1.3 Q6, impact unknown; sufficient for Degraded, not outage. Isolated generic error or a change/deployment event alone contextual only. A deployment, low/decreasing metric, unsupported custom anomaly, lone unconfirmed reported-point metric, or a persisted incident with no fresh supporting condition never by itself proves Unhealthy, Degraded or recovery.

Clearing:
1. For a metric warning/critical condition, clear early only if latest same-stream normal_pair consists of two eligible points/buckets strictly after this adverse anchor. Earlier critical remains while within W if only one normal or missing/too-small data arrives; once clear, any newer valid adverse condition is independently considered. If no fresh adverse remains when anchor ages outside W, health becomes Healthy only if all required normal pairs are present, otherwise Unknown. Lack of new alerts is not evidence of recovery.
2. For SERVICE_UNAVAILABLE, classified/repeated log and compound metric Q3 conditions, clear early only if all three required latest normal pairs have both observations strictly after adverse anchor. No auto-clearing purely by closing incident, later deployment, generic "success" message or a normal point before error. Earlier error can remain linked as historical; measured normal core indicators do not prove root cause fixed.
3. For confirmed DB pressure, clear early only with last two valid fresh adjacent gauge observations strictly after the pressure anchor and both scalar values < original anchor baseline median + max(10, 0.5×median), or once anchor ages out of W. Do not treat adaptive baseline normalization alone as recovery. Unobserved DB capacity/health remains unverified even when core metrics qualify Healthy.
4. Use stable order and exact boundary checks. Conditions are active/fresh until cleared or age out; record reason, evidence IDs, actual anchor/freshness time. Do not erase raw evidence. If computation limits/invalid provenance block reliable evaluation, surface unavailable/unknown for affected scope instead of issuing a false classification.

Priority (highest applicable wins):

| Health state | Deterministic rule | Display |
|---|---|---|
| Unhealthy | At least one uncleared critical request condition or fresh explicit reported unavailability, even if other metric coverage incomplete | Unhealthy; reason "confirmed request degradation" or "reported service unavailable"; label partial coverage if applicable |
| Degraded | No Unhealthy condition; at least one uncleared warning/resource/repeated-log condition | Degraded; identify actual symptom(s), whether single warning/unconfirmed or sustained, possible unknown request impact |
| Healthy | No active adverse condition; all three required latest normal pairs valid | Healthy (observed core metrics within thresholds); quality/last observed times |
| Unknown | No fresh adverse evidence sufficient for classification and no complete normal pairs; no/low/stale/unweighted data, invalid source or evaluation limit | Unknown / no-data / stale / insufficient sample; explain missing streams or failure |

Active investigations may be shown beside health as separate count and links, even if recorded health currently Healthy (potential unresolved investigation with later normal telemetry) or Unknown (missing reports). Stale/withdrawn incident severity, cause strength and lifecycle status never override current raw health. Resolving a case does not clear health conditions; updated telemetry can clear health while incident remains Open/In Progress. Neither health change automatically changes workflow.

## 6. Dashboard, list and investigation read models

### 6.1 Coherent refresh

A dashboard refresh uses exactly one selected dataset and service context (all services by default), coherent request-scoped read snapshot and stable record-time anchor R. Enforce same server-side dataset identity for all related evidence. Every panel indicates relevant scope/time; not all timelines represent same clock. No UI-side duplicate severity or metric math.

| Panel | Scope and time basis |
|---|---|
| Active Incidents KPI, table, focal incident | Current recorded workflow status at R, not telemetry time filter; same service filter and total; subtitle "Current investigations — as of R" |
| Error Rate / Avg. Response Time / CPU Usage KPIs and chart | G1.3 telemetry event-time range [F,T), previous equal-duration telemetry period, coverage and weighted calculation rules preserved |
| Focal evidence and actions | Latest material investigation revision, hypothesis/evidence and recommendation links, whole correlated event chronology explicitly labeled even if outside chart range |
| Service health | Recorded dataset E snapshot, same service scope; demo/import provenance and age visible; optional historical service drill-down explicitly reconstructed |
| Lifecycle history | Actual record times and immutable observed revision links |

No dataset -> informative empty view, KPIs unavailable, no fabricated counts or alerts. Existing dataset with no incidents: 0 recorded active incidents, empty table; if no successful applicable analysis, label "No analysis recorded", not "All clear". Health unknown where telemetry inadequate. New accepted input, analysis running or failed: show latest successful findings, last analyzed range/strategy/input revision and reason stale/needs-review; measured metrics can already reflect new raw data. Refresh must not implicitly start analysis or change state; approved explicit import/demo/analyze workflow handles execution at G1.5. Output count/table and focal result come from same snapshot before pagination.

### 6.2 Analysis freshness and independent qualification

Use latest completed successful applicable analysis run for each relevant service (service-specific or all-dataset scope, appropriate version and input_revision). Current if successful coverage of the service at current dataset input revision/strategy and no applicable reconciliation_conflict. With newer input revision, old/failed attempt (without newer applicable success), missing scope or version mismatch, mark "last successful analysis / needs refresh" with details; a failed redundant run of identical input does not invalidate a still applicable successful result, but failure visible. Dataset-wide revision invalidation is conservatively scoped even when change may have been in another service; distinguish current health, which reads raw evidence directly.

analysis_runs.result_summary carries structured coverage/reconciliation outcome, affected service/incident identifiers when bounded; if ambiguity cannot be safely represented at per-incident granularity under bound, label affected service or run scope conservatively needs-review rather than silently show fresh. No parsing human prose. For historical snapshot use only successful runs completed by the record-time boundary. Do not infer historical completeness from present-day revision number. A no-longer-qualifies revision remains visible with last-known severity and explicit needs-review; cause-insufficient but qualified still a valid observed investigation. Use proposed qualification_state (section 4; require approval).

### 6.3 Active list and focal ordering

Current active count = distinct incident IDs in open or in_progress in selected dataset/service scope, including stale or no-longer-qualifies unresolved human cases (label counts needing review separately). Do not filter human cases out merely because telemetry improved or new analysis abstains. Severity displayed = latest episode revision; no-longer-qualifies severity explicitly "last known — needs review" not fresh supported severity. If no qualifying current focal case, show highest-priority open case with truthful limitations; if none, empty investigation panel.

Preserve approved G1.3 order: severity critical > high > medium > low, then current qualified supported cause > current qualified cause-insufficient > stale/ambiguous last valid > no-longer-qualifies last-known at same severity (as applicable), then last_evidence_at descending, first_detected_at ascending, stable incident ID. Cause uncertainty does not demote severity itself; valid critical with insufficient cause still critical. The focal result first of same full sorted active view, not a separately hardcoded record. User-selected list filters don't mutate data.

Incidents screen: default current records all statuses with explicit status/severity/service and text/title search; if time filter selected, label "Opened (record time)" and filter opened_at in [F,T). Status/severity filters operate on current latest state/revision (historical distributions are Analytics, not a hidden reinterpretation). Severity filter includes displayed last-known values of unresolved insufficient case but qualification/needs-review badges distinguish them. If a read model offers as-of detail, consistently use historical cutoff, never mix current state into it. Incident detail shows started/event time, detected/opened, acknowledgement/started/resolved record times distinctly; evidence and lifecycle timeline sections remain separate. History shows selected revision and action note. User commands use exact currently displayed revision and version; stale UI refresh required.

## 7. Analytics contracts (no new analytics tables)

### 7.1 Event-time operational metrics

Retain G1.3 weighted error rate/response-time formulas, equal-service mean CPU sample aggregation, DB count trend, exact fully-contained interval membership vs [F,T) point membership, 80% comparison coverage guard, same contributors/definitions/units and prior equal period; no changes to approved metric contracts. Null if denominators missing/zero; display partial coverage and reason. Graphs use actual recorded points/interval summaries, not count of incidents as metric. Unlike units separate axes or synchronized charts. Operational metric panels use event time; do not calculate resolution timing from telemetry event-time windows.

### 7.2 Record-time investigation analytics

Analytics screen's investigation-history range defaults to last 24 hours of actual record time, with explicit "Investigation record time (UTC)" label; range user-selectable [F_R,T_R), T_R <= read R (or inclusive current snapshot separately). Use same dataset/service scope. Current dashboard time picker remains G1.3 event-time for KPIs; different basis stated, not hidden. Historical incidence and resolution are when system recorded the events — demo imported historical telemetry can produce newly-recorded action today. Labels distinguish "opened/discovered" from "event onset".

For period start/end snapshots use records strictly before boundary (start F_R, end T_R) so exactly at F_R belongs to period and exactly at T_R belongs to next. Current dashboard as-of R uses <= R, as approved. Historical snapshot: incident exists only if opened lifecycle event before boundary; status = last lifecycle event ordered occurred_at then sequence; severity/qualification/cause explanation = latest revision generated_at before boundary by generated_at then revision_no (same-incident monotonic ordering); use observed_revision_id to recover exact revision examined at an individual action, e.g. severity at resolution, even when another revision shares timestamp. Never use today's status/revision as past status. If no required committed initial revision/history, explicit data integrity error, not fallback zeros.

| Metric | Exact definition |
|---|---|
| Opened in period | count distinct incident IDs with opened_at in [F_R,T_R); one initial event each |
| First acknowledged in period | distinct incidents whose first explicit acknowledged or first started-with-no-prior-ack event occurred in range; direct resolve with no ack excluded |
| Resolved in period | distinct incidents with resolved lifecycle event occurred_at in range (resolved terminal, once) |
| Backlog at start/end | distinct existing incident IDs in open/in_progress at strict-before-F_R or strict-before-T_R |
| Status distribution at end | counts of all existing records open/in_progress/resolved at strict-before-T_R; label all recorded vs backlog-only |
| Active severity distribution | among backlog as-of boundary, group by latest episode severity as of boundary for qualified investigations, plus separate "No longer qualifies — last known" category; mark stale/ambiguous subset of qualified severity count explicitly, these are last validated episode severity not real-time impact |
| Opened-cohort severity | severity recorded by initial opened action's observed_revision_id (at discovery), not updated severity; optional graph clearly named "Severity at discovery" |
| Resolution severity | observed_revision_id of resolve event, when shown; no later historical rewrite |
| Services with recorded investigations | distinct affected service IDs of opened-in-period cohort, plus per-service counts ranked count DESC, stable display name/key tie; count of investigated services, NOT number of failed services/outage proof |
| Services with qualifying investigations | distinct services from opened cohort whose latest revision as of period-end is qualified; separate stale subset and withdrawn category, never infer real customers impacted or downtime |
| Opened-cohort resolved by period end | of IDs opened in [F_R,T_R), count with resolution occurred_at < T_R divided by opened count ×100; if zero opened -> unavailable; label cohort completion, not resolution SLA |
| Average/median investigation resolution time | for IDs with resolved action in range, duration = resolved_at−opened_at (record clock). Return mean, median, sample count; if none -> unavailable. Open/unresolved excluded; direct resolution valid. Not time from outage onset or measured downtime. |
| Average/median time to acknowledge | for first acknowledgements in range, duration = first acknowledgement−opened_at. Include starts that implicitly acknowledge; exclude direct resolves without acknowledgement and missing/negative inconsistent times (flag integrity issue). Show count. |
| Time in progress (if shown) | resolved-in-period members with actual started action preceding resolution only; resolved_at−started_at. Exclude direct resolves; label sample count. |

Time metrics compute integer microsecond differences before converting to display minutes/hours to preserve precision; durations nonnegative, same timestamp equals measured zero. Median for even samples = average middle two; label mean versus median, no samples null not zero. Counts from actual distinct IDs only; do not count evidence rows or repeated events multiple times. No fictitious uptime/SLA, customer impact figures, predicted timeline or mean time to repair promise. Investigation resolution time is not service availability recovery duration. Service impact indicates recorded investigations per service with actual supporting episode evidence, not external production status.

### 7.3 Incident trends and history availability

- Incident trend uses opened/resolved record-time counts per shared chronological UTC bucket. Proposed bucket granularity by duration: <=48h UTC-hour buckets; >48h to <=31 days UTC-day; >31 days UTC-week (Monday start UTC). Clip first/last bucket to selected [F_R,T_R); half-open boundaries, no duplicate event at shared edge. Label partial first/last buckets. Use start/end backlog line if useful with explicitly snapshot semantics. A record-time trend counts observed investigations from current stored ledger, not all operational outages.
- Optional event-onset chart in Analytics is separately labeled "Reconstructed event onsets as of R"; order started_at from latest known qualifying revisions using event-time membership [F,T), one ID, include delayed discovery distinction. Exclude no-longer-qualifies from confirmed onset count, provide separate review count if shown. Late data can revise onset; never describe it as what OpsIntel already knew at that past event time. Do not blend onset counts into opened/resolved series. Required trend is record-time one; event-onset drill can be supported without separate screen.
- Before dataset.created_at, history unavailable (not zero before dataset existed). A period straddling dataset creation is partial, label observed portion; buckets wholly prior to dataset = no data. Within dataset lifetime with no analysis for scoped service(s), a count of recorded actions may truthfully be 0, but coverage "not analyzed"; don't imply no faults. For historically reconstructed service scope all registered within same dataset at snapshot; services created later cannot count as present earlier; scope changes explicitly represented. No comparison across demo reset/replacement datasets. Destructive confirmed demo reset removes its own history; cannot use it for cross-dataset trend.
- Backlog invariant for fixed selected scope with retained dataset history: active_before_T = active_before_F + opened_in_range − resolved_in_range. Acknowledgement/start same active membership. Include all unresolved cases even no-longer-qualifies, status never silently changes. A mismatch indicates contract/storage error; surface rather than patch with artificial counters.

### 7.4 Dashboard active comparison (record-time snapshot)

Current active_count(R) from lifecycle as of R inclusive. Prior snapshot R_prev = R − (T_event−F_event) by telemetry picker duration (24h default), same dataset and exact selected service set. Comparison available only if dataset and selection existed then and coverage exists (at least one completed successful applicable run for each scoped service by both snapshot instants; all-dataset run or service-specific equivalent, no hidden missing scope; if conflict/partial unresolved state disclose reason and omit comparison rather than guess). If set of all services changed or prior before dataset/first applicable run -> unavailable, no invented baseline. Return current_count − previous_count integer with both actual record-time instants. This differs from error/latency/CPU previous event period; label "recorded backlog change". Counts are known investigations, not comprehensive production faults; if new unanalyzed input visible, mark stale/partial beside current and deltas or omit comparison when scope history is uncertain. Never use onset timestamp as a fake prior opened record.

### 7.5 Example verified by design arithmetic (not executed application)

Suppose dataset and all selected services existed before a record-time period; analysis scope is recorded. Backlog before F_R = 2; during [F_R,T_R), 3 new cases and 2 valid resolutions. Then backlog before T_R = 2+3−2 = 3. Of the 3 newly opened cases, if 1 resolves by T_R, opened-cohort completion is 1/3×100 = 33.33%; total resolutions 2 may include a case opened before F_R, so 2/3 is not cohort completion. For two resolved cases' measured investigation durations 12 and 28 minutes: average = median = 20 min, n=2. A third active 60-minute-old case is excluded, not assumed 60-minute resolution. If resolving an order-service incident leaves latest eligible error/latency critical, count decreases by one and health remains Unhealthy until fresh normal evidence clears condition. Later telemetry recovery may turn health Healthy without changing any remaining investigation's status. Example values are for reasoning only; demo/production UI uses computed stored records.

## 8. Data model, integration and screens retained

| Responsibility | Existing G1.2 entities + approved refinement |
|---|---|
| Lifecycle state and event | incidents, lifecycle_events (observed_revision_id approved from G1.3, sequence/command unique/transaction rules) |
| Investigation version and severity | incident_revisions, analysis_runs, evidence, hypotheses; qualification_state distinction proposed in section 4 |
| Health | scoped telemetry_events, metric_streams/definitions/observations, log_events, shared read-only G1.3 algorithms; no health table |
| Operational analytics | weighted canonical observation data, service/source scope; derived read models |
| Historical workflow statistics | lifecycle event timestamps and sequences, observed revisions and incident IDs, no mutable counters |
| Local context | datasets, services, local_settings, explicit demo/import provenance |

No new table, distributed datastore or UI screen. Existing FK indexes for incident_id/sequence_no unique, (incident_id,revision_no), service/status and source event time remain. Add appropriate query-path indexes during G1.5/schema final review based on filters and tests (e.g. dataset/occurred_at/action and dataset/service/incidents.opened_at for bounded range scans; avoid redundant indexes). Scope all queries, deterministic ties, transaction-consistent dashboard. SQLite and SQLAlchemy remain approved; PostgreSQL portability not yet verified. Run tests on clean isolated migrated database after implementation.

| Functional screen | Lifecycle/health/analytics contribution |
|---|---|
| Dashboard | Current active count/table/focal, mark in progress, recorded health, computed KPI values and explicitly different clocks |
| Incidents | Actual status/severity/needs-review labels and filters, acknowledgement/start/resolve commands |
| Incident Details | Revision, observed evidence, resolution note/history, actions, separate health/status, late/recurrence context |
| Events & Correlation | Real event-time related evidence; linked incident and current workflow status labeled |
| Logs | Same-scope log search and incident evidence, raw timestamps not rewritten |
| Metrics | Canonical observations, coverage and detector eligibility/normal/warning evidence, units and baseline context |
| Deployments | Genuine deployment info and candidate-change evidence, lifecycle resolution not proof deployment fixed |
| Services | Computed observed health, as-of freshness/missing/insufficient reasons, independent incident drill-down |
| Analytics | Record-time incident trends/status/severity/service counts/resolution timing and clear event-time metric labeling |
| Settings | Real demo/data controls, active scope, no fake accounts or automatic recovery actions |

| ID | Mandatory feature | G1.4 traceability (previous engine/data features remain in scope) |
|---|---|---|
| F01 | Service inventory | Same dataset and named service health/drill-down |
| F02 | Telemetry ingestion | Health reads committed normalized facts; new inputs separate from workflow |
| F03 | Anomaly detection | Reuse approved rules and real observed/baseline values and timing |
| F04 | Event correlation | History retains related evidence and separate event clock |
| F05 | Incident investigation | Stable identity, material revisions, current status and historical episode severity |
| F06 | Cause hypotheses | Cause strength separate from qualification/status/health |
| F07 | Recommended actions | Advisory only, not simulated action execution or automatic state change |
| F08 | Incident lifecycle | Exact state/command, notes/history, idempotency, recurrence cutoff |
| F09 | Service health | Four derived states with fresh/normal/adverse/missing rules |
| F10 | Metrics and trends | Approved aggregation and time/coverage semantics |
| F11 | Logs | Health evidence/source and linked investigation context; raw record immutable |
| F12 | Deployments | Original event context, no inferred recovery/causation from change |
| F13 | Analytics | Recorded history snapshots, trends, cohort/latency counts, service impact |
| F14 | Local demo experience | Synthetic event clock and actual lifecycle timestamps; no hardcoded case data |
| F15 | Settings | Valid local context, explicit dataset and confirmed destructive controls |

## 9. Validation checkpoint — planned acceptance cases, not executed implementation

| ID | Scenario | Expected contract |
|---|---|---|
| LC-01 | First qualifying incident | One initial revision and opened event with sequence/version=1, observed_revision_id set |
| LC-02 | Acknowledge then start from open; direct start from open | Same-state ack then started; implicit ack on direct start; timestamps/events consistent |
| LC-03 | Resolve open or in_progress with valid note | Terminal resolved; immutable note, actual record-time, exact observed revision; direct resolve no invented start/ack |
| LC-04 | Blank/oversized note/illegal or redundant transition | Structured rejection, zero mutation |
| LC-05 | Replay identical command after state advances | Original event and current snapshot; no duplicate write, sequence unchanged |
| LC-06 | Reuse key with altered action/note/version/revision | Conflict; no write |
| LC-07 | Wrong scope/foreign revision, stale version or stale analysis revision | Not found/validation/conflict without leaking foreign data or changing record |
| LC-08 | Concurrent commands or analysis publication, failure between writes | Atomic one guarded operation; rollback state+event; no lost updates |
| LC-09 | Ingest late evidence or fresh qualifying recurrence after resolve | Immutable cutoff based on observed revision, old history stays terminal, G1.3 rules create distinct case only when justified |
| LC-10 | System clock regresses or equal record timestamps | No fabricated time; clock-order conflict or sequence/revision ordering |
| LC-11 | Severe measured condition with insufficient cause vs invalidated earlier incident | Qualification/cause distinction, valid severity remains, review cases counted as active human work; pending column approval |
| SH-01 | Two fresh normal eligible points per CPU/weighted error/latency, no adverse condition | Healthy with observed as-of and coverage; no production guarantee |
| SH-02 | Missing service/stream, reported-only/zero-count/low-sample/stale or only one normal | Unknown, reason; no false healthy |
| SH-03 | Fresh single threshold point, repeat warning CPU without impact, repeat critical CPU | Degraded; unconfirmed vs confirmed label; critical CPU alone not critical request outage |
| SH-04 | Two eligible confirmed critical request samples or explicit fresh unavailability | Unhealthy, evidence explanation, partial coverage allowed |
| SH-05 | Warning then one normal point or missing observation | Fresh adverse condition retained until two normals after anchor or expires |
| SH-06 | All observed core normal pairs after fresh outage/log report | Clear source-reported adverse condition; Healthy if no other active condition; prior logs/history retained |
| SH-07 | Confirmed DB relative pressure; adaptive baseline shift or low connections later | Degraded without capacity claim; clear early by two actual lower samples vs original pressure boundary, not adaptive baseline alone |
| SH-08 | Resolve while request thresholds still critical; fresh recovery while open | Backlog decreases or stays open respectively; health driven by telemetry not workflow |
| SH-09 | Service's old last event while another service has fresh telemetry; historical import/demo | Same E prevents stale service healthy; import age/current unknown, demo labeled recorded not live |
| SH-10 | Later accepted raw telemetry with stale/failed intelligence run | Health recomputes raw, investigations explicit stale; no mutation on read |
| SH-11 | Health bound exceeded, invalid timing/unsupported source/future import | Affected health computation unavailable/unknown, recorded/freshness reason, no silent truncation |
| AN-01 | Event-time metrics vs record-time lifecycle, period edge point/interval | Correct G1.3 aggregation and clear separate time bases; no historical knowledge fabrication |
| AN-02 | Opened exactly F, resolved exactly T, historical record before first detection | Half-open trend/cohort and before-boundary snapshots correct; undiscovered not counted |
| AN-03 | Acknowledged/start/resolved same time, later analysis changes severity | Ordered lifecycle sequence; record snapshot history, action's observed revision exact |
| AN-04 | Unequal opened/resolved cohorts, backlog arithmetic | Conservation invariant and correct cohort completion, no >100% rate by mixing cohorts |
| AN-05 | Active/opened/cohort severity and review/stale cases | Distinct IDs; qualify/review buckets truthful; no double-count or false outage claim |
| AN-06 | Resolved durations with open case and direct resolve without acknowledgment; empty samples | True mean/median/count, exclude unresolved and missing ack; unavailable if none |
| AN-07 | Prior active comparison before dataset/first run or changed service set | Unavailable/not comparable, not fictitious zero |
| AN-08 | Time bucket boundaries, partial initial dataset lifetime, periods with no analysis | UTC bucket counts, partial coverage and no-data vs 0 recorded distinguished |
| AN-09 | Selected dataset switched, same named services in other dataset | No cross-scope associations, health/counts/statistics leak |
| AN-10 | Coherent dashboard refresh with simultaneous state change | Count, table, focal, revision and service scope consistent read snapshot |
| AN-11 | Historical onset shifts due to late evidence | Reconstructed trend labeled as-of R, record-time opened/resolved history unchanged |
| AN-12 | Fresh local app/no data; restart after investigation | Informative empty state, persisted history/status, reproducible read calculations |

Test cases are design specifications; no code/migrations/test suite implemented or run. G1.5/G1 final review details API malformed inputs, idempotency responses, SQL constraints, concurrency, historical snapshot fixtures, isolated migrated test DBs, browser workflows, accessibility, screenshot comparison and security limitations. Actual G2–G6 verify.

## 10. Review outcome and remaining G1

| Review | Status |
|---|---|
| G0 locked; G1.1/G1.2/G1.3 explicitly approved | Confirmed |
| G1.3 observed_revision_id refinement | Approved and incorporated in contracts; original source documents unmodified |
| Human lifecycle, revision guard, idempotency and terminal recurrence | Proposed for G1.4 approval |
| Service health/freshness/separation from incident status | Proposed for G1.4 approval |
| Record-time analytics, coverage, snapshot and cohort formulas | Proposed for G1.4 approval |
| F01–F15 and ten screen mapping | Pass — design coverage only |
| incident_revisions.qualification_state clarification | Explicit new approval requested (one field, no new table) |
| Source implementation, DB migration, runtime tests | Not begun |
| G1.4 approval | Pending |
| Entire G1 exit | Not complete |

Limitations/decisions: 10-minute health freshness is a proposed demo threshold, not a production SLA; Healthy requires sufficient eligible CPU/error/latency evidence and is not a proof of all dependencies; source unavailability/error reports are not independently confirmed; imported data is not live monitoring; bounds on read-only health/analysis avoid silent partial computation; historical analytics describe recorded investigations and source-observed events, not true downtime or confirmed repair. All require tests. Qualification_state clarifies earlier design; approval is explicit.

Next proposed step: G1.5 — API, UI Integration and Local Security/Orchestration Contracts. Finalize exact routes/input/output/errors/pagination/view interactions/import CSV+JSON formats, run retry/concurrency, settings/demo controls, scope/security/size/numeric limits and final G1 test/development plan. G2–G7 remain unchanged. Approval here only authorizes continued design and, if accepted, the documented additive qualification_state refinement for future schema; do not start implementation or alter legacy project until full G1 reviewed/approved.

