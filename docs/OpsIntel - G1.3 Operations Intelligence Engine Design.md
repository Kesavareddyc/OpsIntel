# OpsIntel — G1.3 Operations Intelligence Engine Design

**Revision:** 0.1 — proposed algorithm and metric contracts, pending user approval  
**Date:** 19 December 2026  
**Parent gate:** G1 — Architecture/data contracts  
**Predecessors:** G0 locked; G1.1 architecture and G1.2 domain/database design explicitly approved in conversation.  
**Implementation status:** Design only. No application source code, migrations, database, dependencies or project initialization.

## 1. Authority and objective

- [Locked Master Product Blueprint v1.0](https://chatgpt.com/library?file_id=libfile_75bd1500d550819193944f9894b34e22&account_id=personal), reviewed.
- [Approved G1.1 — System Architecture Design](https://chatgpt.com/library?file_id=libfile_f30ef15c40ec8191ac489c51fffbe8e4&account_id=personal), reviewed.
- [Approved G1.2 — Domain Model and Database Design](https://chatgpt.com/library?file_id=libfile_d7481497dab08191bfab559c2ca21568&account_id=personal), reviewed.
- [Locked dashboard visual reference](https://chatgpt.com/library?file_id=libfile_03067c5a8bdc8191afc7ad4109f86371&account_id=personal), visually checked during G1.1; all visual and functional requirements remain unchanged.

The approved documents' original pending-approval labels are superseded by the user's explicit approvals, not by silent edits. The engine supports investigation across metrics, logs, deployments and operational events. It is deterministic, local, statistical/rule-based and explainable. It is not a trained model, LLM, standalone CPU monitor or proof of causation. All 15 features and ten screens remain in scope. The stack and ₹0 budget remain unchanged.

G1.3 specifies metric semantics, detector thresholds, grouping, ranked hypotheses, recommendations and re-analysis invariants. Exact numbers below are proposed engineering defaults for an illustrative local scenario, not universal production SLOs or prior locked requirements. Use versioned, explicit configuration in the run; no new settings toggle is implied.

## 2. Engine pipeline and ownership

```mermaid
flowchart TD
    A[Validated immutable telemetry] --> B[Metric calculation and coverage]
    A --> C[Structured log signal rules]
    B --> D[Statistical and sustained-threshold detection]
    C --> E[Compatible scoped core evidence]
    D --> E
    A --> F[Deployment and operational context]
    E --> G[Correlation and episode candidates]
    F --> G
    G --> H[Incident qualification and severity]
    H --> I[Reconcile existing investigation identity]
    I --> J[Evaluate and rank hypotheses]
    J --> K[Evidence-linked advisory actions]
    K --> L[Atomic investigation publication]
    L --> M[Read models and user workflow]
```

Application services orchestrate a run from an immutable input snapshot; detector, grouping, hypothesis evaluation and recommendation modules operate on normalized records. Persist raw evidence, analysis provenance, signal fingerprints, investigation revisions and action rationale using approved G1.2 entities. UI/API consumes canonical read models; templates do not re-implement algorithms. User lifecycle updates never automatically stop/restart/deploy applications or alter telemetry.

## 3. Time and metric contracts

### 3.1 Time domains

- Event time: recorded telemetry timestamp in UTC. Gauge/reported point is an instant; count/mean observation event_at is the end of its interval [window_start, observed_at).
- Ingestion time, first detection time, investigation revision generation time and lifecycle time are separate actual application timestamps. Never present detection as if it happened at original synthetic event time.
- User-selected telemetry range is [F,T) with T > F. Previous equivalent period is [F-(T-F),F). Point membership F <= event_at < T. For a count/mean interval, include only if F <= window_start and observed_at <= T (fully contained). This intentionally permits an end exactly T for a bucket entirely before T. Do not prorate counts or durations at a boundary. Chart label explains interval end and covered start/end.
- Dashboard default: latest 24 hours of available dataset event time, ending just after latest recorded event (one microsecond, validated representable); no selected dataset/telemetry gives empty state. Manual choices stay explicit. Demo dataset uses its reproducible event clock, never server wall clock to falsely mark synthetic history real-time.
- Dashboard KPI telemetry, comparison, charts and range-filtered logs/events show event ranges. Current active incident count/table/focal investigation and operational lifecycle use actual recorded investigation state at refresh; label "Current investigations — as of [record time]". The focal incident timeline can show its full associated evidence even outside the chart filter, explicitly label "Incident evidence timeline". Focal chart uses focal service and selected period; link to investigate period if outside it.
- Current active count comparison uses previous record-time snapshot at refresh minus chosen duration, not counts of event-time anomalies. Only report historical comparison if that scope/dataset existed and successful analysis was recorded at/before the comparison instant; otherwise unavailable. Resolve status using last lifecycle event <= snapshot by sequence on ties, and only incidents first opened by that instant. Do not count undiscovered historical failures as known earlier. G1.4 will finalize state/health read model details.
- Health panel proposed as newest dataset-observed context with explicit as-of time; imported data additionally shows actual age/staleness relative to local UTC now. Historical health inspection and exact freshness/conditions are finalized in G1.4. This avoids reporting a historical imported or demo snapshot as live production health.

### 3.2 Canonical metrics and formulas

| Metric | Input representation | Aggregation | Interpretation |
|---|---|---|---|
| error_rate | count_ratio, failed and total eligible counts per nonoverlapping service interval | 100 × sum(failed_count) / sum(eligible_count) | Percent of eligible service request attempts; not percentage of unique fleet transactions. |
| response_time | sample_mean, sum_ms and sample_count per interval | sum(total_duration_ms) / sum(sample_count) | Request-duration mean (ms), not p95/p99. |
| cpu_usage | gauge, finite scalar percent [0,100] | Arithmetic mean of valid points per service; fleet = arithmetic mean of reporting service means | Sample mean, not time-weighted utilization; equal service weighting prevents a faster exporter dominating fleet view. |
| db_connections | gauge, nonnegative integer in-use connections | Chart true points; latest valid observed count as of T; optional sample mean explicitly named | No capacity or pool limit inferred. |
| reported_point | source-reported percent or mean without weights | Plot point trend only; no request-weighted KPI or delta from it | Do not manufacture numerator/denominator or sample count. |
| custom metrics | catalog-supported explicit representation/unit | Per semantic gauge/count_ratio/sample_mean as above, except no cross-unit/family aggregation | Plot, filter, and evaluate only if supported detector semantics apply. |

Eligible requests: service-level terminal request attempts at defined instrumentation boundary, including 2xx/3xx/4xx/5xx and terminal transport/application timeouts/failures, excluding pending/incomplete and non-request health-check probes (source must supply this definition); failure numerator = 5xx, uncaught terminal application/transport errors and timeouts, counted once per attempt. Ordinary 4xx counted in denominator, not failure numerator. Retries are separate terminal attempts, not unique user transactions; source must avoid duplicate count within stream. Counts from separate services are service-attempt totals, not end-user business transactions. Imported definitions must declare these semantics or use a distinct definition; cannot claim equivalent fleet KPI if definitions differ. Response time includes terminal attempts whose elapsed duration in ms is actually measured, both successful and failed; sample count is measured responses/terminal attempts, not copied from error_rate. Missing durations excluded with coverage caveat; no invented latency for zero samples.

Weighted examples: intervals with 2 failed/1,000 and 7 failed/20 yield 9/1,020×100 = 0.8823529% (not (0.2+35)/2); response durations 120,000ms/1,000 and 90,000ms/20 yield 210,000/1,020 = 205.88235ms. Round only for display. Accumulate integer counts exactly in application arithmetic (no unchecked fixed-width SUM overflow); aggregate finite duration sums deterministically and guard against nonfinite/overflow results, returning unavailable with numeric_limit reason if a valid finite result cannot be represented. Exact persisted count bounds remain a G1 ingestion/API compatibility check. A recorded zero denominator/sample count yields unavailable rate/mean for that observation. A positive denominator with zero failures is measured 0%. Never compare numbers with incompatible unit, metric definition version or representation.

### 3.3 Range coverage and comparison

- Expected streams = canonical configured streams for that metric in the selected dataset and service scope. Report total selected services, configured streams, reporting services and metric contributors; distinguish absent stream and zero-denominator data.
- Count/mean interval coverage per stream = sum of fully-contained nonoverlapping interval durations / range duration (zero-count intervals cover time but do not contribute a value). Gauge/reported-point coverage = fraction of successive 5-minute bins relative to F (last partial bin allowed) containing at least one valid point. This is sampling coverage, not known continuous coverage. Return actual first/last sample or interval times and sample counts.
- Fleet KPI may be computed from available valid contributors, explicitly label partial coverage if expected streams missing/less than complete coverage or selected services have no configured stream. If no contributors, return null and reason (no_data, unavailable_weights, zero_denominator, incompatible_definition). No fake zeros, or silently average reported_point and count_ratio/sample_mean together.
- Valid comparison requires both current and previous values, same dataset/service selection, same canonical definition/version and representation, identical contributing stream set, AND for all configured streams in each period at least 80% time coverage (interval) or sampling coverage (gauge). Explicitly show coverage and reporting subset; no comparison to a different reporting fleet. Zero-denominator-only configured stream may be covered but not contribute; contributor set must match across both periods. If coverage is incomplete but comparison permitted, label partial. 80% is a proposed comparison guard, not a guarantee of representativeness.
- Error and CPU deltas = current minus previous in percentage points (pp); duration delta in ms; active count delta integer. No division by previous zero, no invented percent improvement. Show comparison period and reason if unavailable. Fleet definitions must match across services; incompatible metric versions are not pooled.
- Time series uses actual observation points and interval summaries at true timestamps; gaps remain gaps. If aggregation for a chart bucket is needed, apply the same representation formula and full-containment rule, with visible partial coverage. Show unlike units on separate labeled axes or synchronized panels. Baseline overlays are based on eligible preceding observations, not a fitted future line.
- Explicit no-data and insufficient-data metadata travels in response contracts; do not render a plotted zero when no value exists.

## 4. Detector contract

### 4.1 Baselines

Strategy version: proposed OIE-1. For each service/metric stream, sort normalized observations by event_at, then stable event identity. Calculate observed x from scalar, valid ratio or mean. For count_ratio require at least 20 eligible terminal requests for a detector-eligible bucket. For sample_mean require at least 10 measured terminal durations. Small/zero buckets remain legitimate raw/chart/KPI records, but zero yields no point and low counts do not support threshold escalation/statistical baselines. Reported_point x is usable only for clearly labeled statistical trend evidence, not confirmed request impact. Canonical gauges are valid if finite and within domain bounds.

For each eligible point:
1. Candidate history = at most 30 nearest preceding detector-eligible observations in same dataset/service/metric stream, strictly earlier event_at, within last 6 event-hours. For interval count/mean compare only within same representation and durations between 0.5× and 2× candidate duration inclusive. Minimum 10 points.
2. Median m of candidate history and MAD = median(|xi−m|). For canonical profile calculate robust scale s = max(1.4826×MAD, metric scale floor). Signed robust deviation z = (x−m)/s, not probability. Require finite values; native effect = x−m.
3. Statistical deviation when |z| >= 3.5 AND |x−m| >= metric minimum material effect. High-magnitude when |z| >= 6.0 with same effect guard. Exact equality qualifies; use unrounded calculation.
4. Below ten history points = insufficient_baseline. A valid absolute threshold can still emit evidence; do not fabricate baseline, z or normal value. Zero variance canonical scale floors permit a meaningful deviation; tiny changes below minimum effect do not alert. Keep historical abnormal samples in rolling window; baseline adapts and prolonged fault may normalize statistically, therefore lack of statistical alert is not proof of recovery.
5. Additional named metric: no arbitrary production threshold/unit guess. If supported representation and at least 10 samples with MAD > 0, permit statistical deviation using s = 1.4826×MAD and material effect >= 3.5×s; no critical/impact semantics and no standalone incident trigger. If constant or undefined variability and no reviewed profile, report unsupported/insufficient baseline and plot trend. Add reviewed profiles later without modifying raw data.

| Metric | Scale floor | Minimum effect | Harmful direction | Absolute warning / critical |
|---|---:|---:|---|---|
| cpu_usage | 2 pp | 10 pp | Higher | >=80% / >=90% |
| error_rate | 0.2 pp | 2 pp | Higher | >=5% / >=20% |
| response_time | 20 ms | 100 ms | Higher | >=500 ms / >=2,000 ms |
| db_connections | 2 count | 10 count | Higher pressure only | No absolute capacity threshold |

Pressure qualifier for db_connections: positive statistical deviation with effect >= max(10, 50% of m) (m >=0). This is increased pressure, not exhausted capacity. Negative deviations and unusual custom metrics emitted at low/medium evidence severity when statistically significant, never taken as outage or automatic recovery. Plausible operational improvement is not treated as harmful.

### 4.2 Absolute conditions and persistence

For error_rate/response_time, threshold evidence uses detector-eligible count/mean buckets of duration <=10 minutes. For gauges use actual sample time. A valid sample reaching warning/critical threshold immediately yields a candidate signal even with no baseline. Confirmation requires current and immediately previous raw observation in the same stream meet respective absolute threshold, both eligible, event-time gap >0 and <=10 minutes. Interval buckets must be contiguous (previous end == current start) and individually <=10 minutes. No skipping a missing/low-count intervening observation. A candidate with previous warning but current critical has confirmed warning, not confirmed critical. Confirmation is anchored to current observation and links prior observation. Two consecutive pressure-qualified database points with same gap give confirmed relative pressure; each must have valid baseline. Statistical-only single high excursion is not automatic outage. Reported_point with unknown counts cannot confirm request threshold; label reported-only. A single warning/critical raw point therefore remains unconfirmed evidence.

### 4.3 Signal output and severity

One canonical metric signal per anchor/version/material evidence for either significant statistical deviation, absolute threshold candidate/confirmation, or pressure qualifier. Store detector_key/version, signal_type, severity, raw anchor, actual observed metric value, baseline m if valid, deviation = signed native x−m if baseline valid, direction, event_at, detected_at and explanation (includes calculation eligibility, robust score if valid, absolute candidate/confirmed level and why). Anchor/baseline/support links retain exact input IDs; dedup material fingerprint from G1.2 excludes wall-clock/run ID. Gaps/unsupported/insufficient results live in run coverage metadata, not synthetic positive signals. Keep determinate detector flags (statistical level/direction, absolute candidate/confirmed level, pressure confirmation, representation/eligibility) in the typed in-memory detector result for correlation and fingerprinting, not by parsing prose explanations. Persist signal_type as the dominant rule class (metric_threshold_confirmed, metric_threshold_candidate, metric_pressure_confirmed, metric_deviation, metric_reported_trend, classified_log or unclassified_error); detector_key/version, normalized source and support/baseline links plus immutable run configuration enable replay. If both candidate and confirmed conditions exist, confirmed outranks candidate; pressure only for DB; reported trend only for reported_point; log class for logs. Persist rationale for display. No new signal column is required; exact flag reconstruction comes from the deterministic engine and persisted source evidence.

Severity of signal (not yet incident severity):
- low: unusual statistical decline or custom metric with lower deviation significance; no harmful inference.
- medium: isolated absolute threshold candidate, positive statistical deviation, or reported trend signal; and custom/negative high magnitude as evidence only.
- high: harmful canonical high-magnitude statistical deviation with valid weighted counts/gauge, confirmed warning request/CPU threshold, or confirmed DB pressure; still not proof of outage.
- critical: confirmed critical absolute request/CPU threshold. CPU critical signal denotes resource utilization, not necessarily critical service failure.
- reported_point remains <=medium, cannot qualify weighted request-impact confirmation.
When multiple conditions apply take highest truthful signal severity; persist all reasons. Explicit log signals below have separate provenance; raw log level is not incident severity.

## 5. Structured log and change evidence

### 5.1 Initial interpretable rules (reported facts, not guaranteed truth)

For level error or critical and canonical, case-normalized exact error_code, emit classified signal. Preserve code and message verbatim for viewing; do not execute/interpret text as instructions. No arbitrary free-text root-cause inference. Other error/critical logs yield medium unclassified_error signals; warn/info/debug remain raw context unless explicit conflict pattern below. Logs with absent or malformed optional target/trace have unknown discriminator. Unknown code does not become a recognized fault. Distinct accepted event IDs count as observations; repeated import of same key never increases occurrence count.

| Structured code | Core family | Meaning of observation | Signal severity |
|---|---|---|---|
| DB_POOL_EXHAUSTED | database | Source reports connection pool exhaustion | high |
| DB_CONNECTION_TIMEOUT, DB_CONNECTION_REFUSED | database | Source reports failed/timed-out DB connection | high |
| UPSTREAM_TIMEOUT, UPSTREAM_UNAVAILABLE | upstream | Source reports upstream dependency trouble | high |
| CPU_THROTTLED, OUT_OF_MEMORY | compute | Source reports resource pressure/failure | high |
| CONFIG_LOAD_FAILED, DEPLOYMENT_FAILED | deployment_config | Source reports configuration/deploy failure | high |
| SERVICE_UNAVAILABLE | availability | Source explicitly reports service unavailability | high, impact-reported |
| Other/absent code at error/critical level | unclassified_error | Application error; causal class/impact unknown | medium |

For each specific family, use target discriminator when normalized structured context includes a nonblank controlled identifier (database: dependency then pool then component; upstream: dependency then component; compute/config/availability: component). If unavailable, explicit unknown target. Do not equate different known targets or unknown with known merely based on proximity; exact same trace_id may strengthen association only if target not explicitly conflicting. Generic log signature = normalized unrecognized error_code if present, else digest of exact trimmed message with its case preserved, plus normalized target if present. Distinct signatures are not assumed same failure. Rule metadata identifies evidence nature; normalized keys/source-supplied context/trace are untrusted reports, not independently verified real-world facts.

### 5.2 Deployments and operational events

Deployment and operational events remain factual context unless a separate registered signal rule has sufficient evidence. A succeeded/unknown/failed release timestamp alone is not a positive failure signal or cause. Within same dataset/service, attach preceding deployment/config_change up to 30 minutes before candidate onset inclusive, only if target compatible when explicit; record candidate_change reason "preceded onset; causal relation unverified." Attach relevant same-scope changes after onset through last primary/assigned evidence as context, not a proposed trigger. Other compatible operational records (restart/dependency_warning) may be contextual if within ±10 minutes of a core anchor, never alone create incident. A deployment version/change_ref can support a specific configuration hypothesis only with explicit matching diagnostic log context; temporal proximity alone is insufficient. Display all raw events in their views; only selected related events in incident timeline.

## 6. Correlation and incident grouping

### 6.1 Scope and constants

| Parameter | Proposed v0.1 value |
|---|---|
| Dataset and service | Exact match required for every relationship |
| Core continuity gap | <=15 minutes between successive compatible primary core signals |
| Shared/context matching radius | <=10 minutes from a compatible primary core signal |
| Prior deployment/config change lookback | <=30 minutes before first primary signal |
| Repeated log window | <=10 minutes (including endpoint; at least three distinct accepted log events) |
| Threshold persistence | two immediate eligible samples, gap <=10 minutes per section 4 |
| Fresh/late handling | full scoped event-time replay; never silently truncate |

A signal is not an incident. Same time, shared CPU/error spike, same service name in another dataset, or a deployment alone is not enough for causal grouping. Never correlate across services even if identical trace_id; cross-service causal analysis is out of this approved scope. Same-service episodes may differ by family/target/time; no unique active incident per service or metric.

### 6.2 Deterministic candidate construction

Use stable sorted event time and canonical event key, not ingestion order or row ID alone. Correlation runs over all qualifying scoped data as explained in section 9.

1. **Specific cores:** group classified logs by dataset, service, family and target discriminator. Continue a core when gap to last core signal <=15m; otherwise create new core. Database, upstream, compute, deployment/config and availability are distinct compatible families internally; known different targets and unknown target are not merged by proximity. Core grouping is based only on core signals, not attached context. Unclassified log signatures form their own cores by exact signature/target and gap. Keep unrelated same-service logs separate. Optional exact trace match can attach an unclassified log to a specific core for a documented unique compatible match (never contrary explicit target); do not use trace to merge two existing different families.
2. **Shared metric symptoms:** positive canonical metric signals are candidates for unique compatible specific core within ±10m of at least one core anchor. Use the compatibility table. If there is exactly one compatible core, attach; if multiple and no explicit unambiguous discriminator, mark unassigned/ambiguous and retain in Events & Correlation / Metrics. No closest-time arbitrary choice, no double-credit across candidate incidents, no bridging cores through shared symptoms. CPU is contextual in a DB episode, never evidence of exhaustion by itself. Negative/custom/reported-only trends may be contextual if compatible but cannot independently trigger canonical observed request impact.
3. **No specific core:** unassigned positive error_rate and response_time impact signals can form a general request-impact core with gap <=15m. Attach unclaimed CPU/DB-pressure signals within ±10m of a unique such core as context (may be meaningful symptoms, not proof). Remaining CPU-only and DB-only canonical pressure candidates form their own resource cores by metric and gap; custom/negative anomaly alone remains a signal. Unclassified logs only become part of a specific core through unique trace/compatible target proof as above; otherwise use independent signature core. For ambiguous shared symptoms with competing specific cores, do not create a third incident just to duplicate evidence; if no competing core independently qualifies and request impact itself meets qualification, publish one general request-impact investigation with limitation that attribution is ambiguous. Keep ambiguous signals visible and do not credit them to multiple investigations.
4. **Associate raw context:** attach actual logs/deployments/operational events using scope, target and temporal criteria; context cannot extend core continuity, merge candidates or qualify alone. Explicit contemporaneous conflicting raw observations per section 7 must be included so they can be evaluated; no guessing missing target.
5. **Qualify and reconcile:** candidates that meet a documented incident gate are reconciled to persisted identity. Nonqualifying candidates remain signals or raw context accessible in appropriate screens. Multiple related anomalies may become one incident; separate unrelated problems stay separate.

| Core family | Compatible shared positive metrics | Use for diagnostic support |
|---|---|---|
| database | db_connections, error_rate, response_time; CPU contextual | DB pressure, request impact |
| upstream | error_rate, response_time | request impact |
| compute | cpu_usage, error_rate, response_time | CPU pressure and impact |
| deployment_config | error_rate, response_time | request impact; matching change additionally required for causal hypothesis |
| availability | error_rate, response_time | request impact |
| unclassified_error | no automatic metric attachment by time alone | matching trace/explicit context only; unknown impact |

For specific cores store classified primary log signals as incident_evidence relationship symptom (membership). Attached shared signals may use context with explanation "compatible associated metric symptom" and their own metrics/roles exposed in UI. For general request/resource cores store primary metric signal membership as symptom; context does not define identity. For unclassified log core symptom membership is the exact-signature signals. Use raw context/candidate_change/conflicting roles for facts. This convention makes primary anchor membership recoverable from the approved revision/evidence schema without adding a membership table. All underlying signal evidence is navigable; use actual stable raw anchor event identities in reconciliation. No artificial related event IDs.

### 6.3 Incident qualification

Candidate qualifies if it meets at least one gate using evidence assigned to this candidate (not an ambiguous second core); gates can coincide but do not create multiple incidents:
- Q1: confirmed warning or critical error_rate/response_time (actual count/mean inputs) or confirmed warning or critical CPU absolute threshold.
- Q2: one explicit SERVICE_UNAVAILABLE structured error/critical log; the incident is source-reported unavailability, not externally verified.
- Q3: at least two distinct canonical harmful positive metric types within 10m, at least one detector-eligible request impact (error_rate or response_time), and the other gauge/weighted detector-eligible meaningful deviation or threshold candidate. Independent metric types, not two signals from the same raw point.
- Q4: recognized family error log plus within 10m one independently eligible compatible diagnostic metric signal (see table, exclude reported-only and contextual CPU for database); or at least three recognized logs with same family/target/code within 10m.
- Q5: confirmed relative database pressure from two qualifying consecutive gauge observations (no capacity assertion).
- Q6: three distinct unclassified error/critical log events of identical signature/target within 10m; descriptive repeated-error investigation, impact unknown.

A lone unclassified log, one statistical CPU spike, one DB pressure observation, a single critical metric threshold candidate without independent evidence, reported_point alone, or a deployment alone do not qualify.

### 6.4 Incident severity and display ordering

Highest applicable condition determines severity at latest valid investigation revision. No automatically summed "severity score" or log-count inflation.

| Incident severity | Required evidence |
|---|---|
| Critical | Q1 confirmed critical error_rate or response_time; or Q2 explicit outage plus confirmed warning request impact. High CPU alone does not qualify critical service failure. |
| High | Confirmed warning error_rate/response_time; explicit Q2 service unavailability without measured confirmed impact; or confirmed critical CPU utilization (resource-pressure title, not outage claim). |
| Medium | Confirmed warning CPU, Q3 corroborated harmful metrics without confirmed absolute impact, Q4 recognized corroborated/repeated fault, or Q5 confirmed relative DB pressure, unless higher condition applies. |
| Low | Q6 repeated unclassified errors without qualifying higher evidence; impact may be unknown. |

Severity on a long continuing episode represents highest supported impact within current correlated episode; label "episode severity", not instantaneous health. Do not auto-close or overwrite human resolution status on better signals. A later re-evaluation that invalidates supporting evidence can append revised severity if still qualifies; if no longer qualifies, append an insufficient-evidence revision showing last known severity explicitly as historical, not a fresh confirmed condition. G1.4 defines how such cases are presented in active filters and health.

Title generated deterministically from service display name and known fault/symptom family (e.g. "Order Processing Service — request failures with database-pressure evidence"); use "service failure" only when observed/explicitly reported impact supports it. Incident priority sort: active only (open/in_progress), severity critical > high > medium > low, then most recent last evidence descending, then first detection ascending, then stable ID. Label current vs historical/insufficient result; prioritize supported current investigations over insufficient/stale at same severity. Dashboard focal incident is first in same scoped active table, not a hardcoded ID. Display counts from persisted lifecycle status, not anomaly count. Exact lifecycle/health filters G1.4.

## 7. Cause hypothesis rules

Root cause is a hypothesis. Rule match is evidence strength (strong/moderate/weak), not calibrated probability. Do not present a single percent or fabricated confidence. A direct structured diagnostic log is a report, not proof of root cause; generic metrics show impact, not explanation. If no rule's mandatory direct evidence exists, abstain even with severe incident. Store rule_key/version, rank, explanation, rationale per relationship, limitations and all actual source links.

### 7.1 Evidence atoms

- Direct = classified diagnostic code inside the candidate's same-family primary members at error/critical; exact code listed below.
- Pressure = qualifying observed db_connections positive pressure signal with valid baseline.
- CPU = confirmed warning or critical cpu_usage for compute, not a single spike.
- Impact = confirmed warning or critical error_rate/response_time for same candidate (count/mean eligible).
- Change match = raw deployment/config change <=30m preceding onset and structured diagnostic log explicitly references exact nonempty version or change_ref of same service/compatible target; unknown/timestamp-only does not match.
- For "linked" atoms require same candidate, compatible target and <=10m from a relevant direct log anchor. Do not score independent metrics not assigned to candidate, or double-count raw logs/derived signals as separate modalities. Repeated identical log occurrence can provide recurrence gate, not independent proof.
- Conflicting = raw structured report of opposite condition contemporaneous to exact direct code, same dataset/service and known same target (or exact matching nonempty trace and no conflicting target), with exact same event timestamp. Recognize DB_POOL_AVAILABLE vs DB_POOL_EXHAUSTED; DB_CONNECTIVITY_OK vs DB_CONNECTION_REFUSED/TIMEOUT; UPSTREAM_OK vs UPSTREAM_TIMEOUT/UNAVAILABLE; CPU_NOT_THROTTLED vs CPU_THROTTLED; CONFIG_LOAD_OK vs CONFIG_LOAD_FAILED when exact version/change_ref matched. These may be info-level reports; associate via raw incident_evidence conflicting. Later recovery or different component is context, not contradiction of earlier state. No inference from mere absence of errors. Contradictory source reports lower strength, not proof that either is false.

### 7.2 Rules and ranking

| Rule | Required direct evidence | Moderate | Strong | Limitation |
|---|---|---|---|---|
| H_DB_POOL | DB_POOL_EXHAUSTED | direct + pressure OR impact | direct + pressure + impact | Connection count alone does not prove exhaustion; verify pool limits and leaks. |
| H_DB_CONNECTIVITY | DB_CONNECTION_TIMEOUT/REFUSED | direct + pressure OR impact | direct + impact + independent compatible DB pressure (still cannot assert network vs server cause) | Connectivity symptom; exact failure mechanism unknown. |
| H_UPSTREAM | UPSTREAM_TIMEOUT/UNAVAILABLE | direct + impact | not awarded in v0.1 without distinct verified dependency telemetry | Dependency issue is reported, not verified upstream health. |
| H_CPU | CPU_THROTTLED | direct + CPU | direct + CPU + impact | CPU association is not proof of bottleneck; inspect workload/limits. |
| H_MEMORY | OUT_OF_MEMORY | direct + impact | not awarded without compatible memory/capacity evidence | OOM report alone does not establish memory leak or resource limit. |
| H_CONFIG_CHANGE | CONFIG_LOAD_FAILED/DEPLOYMENT_FAILED AND change match | direct + exact change association + impact | not awarded in v0.1; no controlled causal proof | Matching change is a candidate contributor, validate actual diff and failure. |

Weak: mandatory direct evidence exists but no additional required atom for moderate; only emit within an already qualifying candidate, label limited/source-reported. H_CONFIG_CHANGE requires exact change association even for weak. A cause hypothesis always needs at least one supporting raw/derived evidence link. For a hypothesis with a recognized conflict, demote one category; if weak becomes unsupported, omit hypothesis and record conflict/abstention limitation. Also, if direct support invalidates under replay, omit. Alternative rules with different direct evidence can coexist if supported; conflicting evidence is linked even if cause uncertain. No negative correlation score or magic percentage. Rank strong before moderate before weak; then count distinct actually used independent supporting modalities (structured log, measured metric families counted once as a modality for ranking, matched change) descending; then stable alphabetical rule key. Repetition of log line does not increase rank. Deterministic ranking across same data/version; do not assign score as probability.

If zero defensible cause hypotheses: investigation_state insufficient_evidence, "Insufficient evidence to identify a probable cause", retain meaningful incident and symptoms. If any eligible hypotheses: supported indicates a hypothesis is defensible, not proven. Display strength with limitation, including contradictory observations. User may investigate or resolve; never claim root cause confirmed by this engine.

## 8. Evidence-linked recommendation rules

Generate templates from the supported rule and actual source references. Every recommendation must have at least one same-revision incident_evidence link and clear rationale. Optional hypothesis_id only when actually based on hypothesis. Dynamic service/metric/change values resolved from catalog and stored evidence, escaped as untrusted text. Do not produce system-executable commands, automatically remediate, claim rollback executed, or instruct unsafe changes without operator/organizational approval.

| Basis | Ordered advisory guidance (examples/templates) |
|---|---|
| H_DB_POOL | Inspect pool saturation vs configured maximum and active/waiting connections; review connection open/close and timeout paths, check logs and recent relevant change; evaluate remediation only after evidence confirms mechanism. |
| H_DB_CONNECTIVITY | Verify service-to-database connectivity/connection errors; check endpoint/configuration/timeouts and database availability with approved read-only operational checks. |
| H_UPSTREAM | Inspect upstream status, latency/errors and relevant requests/trace; check timeout/retry behavior without automatically changing it. |
| H_CPU | Inspect workload/process utilization and resource limits/throttling; compare request volume and deployment changes; consider sizing/scheduling changes only after verification. |
| H_MEMORY | Inspect memory usage/limits and OOM/crash diagnostics; collect evidence before attributing a leak. |
| H_CONFIG_CHANGE | Compare actual referenced release/configuration diff and diagnostic errors; verify affected component; evaluate approved rollback only if investigation confirms change-related failure and safe rollback plan. |
| No supported hypothesis | Inspect highest severity measured symptom and associated logs/trace; collect conflicting or missing signals (e.g. pool capacity/connection wait metrics); verify service status. Never invent a cause to create advice. |
| Supported preceding change but no version match | "Review recent change and compare timestamps/configuration"; context only, no claim that change caused outage, no unconditional rollback. |

Prioritization stable: (1) verify direct observed impact/source report if not already addressed, (2) top-ranked hypothesis's targeted diagnostic actions, (3) missing/conflicting evidence collection and next supported hypotheses, (4) conditional change review/approved remediation evaluation only when relevant. Within class sort by hypothesis rank, template order, stable recommendation_key; deduplicate semantic template key per incident revision and assign contiguous positive priorities. No filler actions that repeat the same step; cap visible primary actions at top three (dashboard), show full relevant actions in Incident Details. Proposed bounded max six distinct meaningful recommendations per revision; if fewer supported, show fewer. Include evidence references for diagnostic advice without hypothesis; if no meaningful evidence-linked recommendation, show no recommendation rather than generic placeholder. Advice is not status transition; human must explicitly change lifecycle.

## 9. Re-analysis, identity, late data and recurrence

### 9.1 Analysis scope and bounded replay

A local write-producing run analyzes the selected dataset or a registered individual service over its full available event-time history, needed for reproducible baseline/grouping and late ingestion. Persist analysis_runs.range_from/range_to covering actual earliest/latest raw event (interval start may precede earliest end; include it); end just after latest event, representable. UI historical metric/log/analytics filters are read-only and never publish partial incident reconciliation. For empty scope, return a successful explicit no-data result with a valid recorded empty request interval and no derived writes; exact API representation G1.5. Do not silently truncate older evidence to fit limits.

Proposed bounded v0.1 limit: at most 20,000 telemetry events per service per analysis, and 50,000 total raw events per dataset-scoped analysis (including all used history/context). Count before materializing; if exceeded, fail with analysis_limit_exceeded and preserve prior successful results/raw data. Individual service analysis may be used where it fits; no incomplete result mislabeled complete. Historical range browsing still supported. Large histories are a disclosed local demo limitation; incremental/repartitioned replay requires review, not automatic truncation or deletion. G1 validation/testing will evaluate resource usage and bounds. No worker queue, cloud or dependency change.

Snapshot immutable accepted telemetry, dataset input_revision, selected service scope and strategy/configuration version. Sort canonical inputs. Capture relevant existing incident revision/lifecycle preconditions. Serialize publication/verify dataset revision and preconditions before commit; if changed, fail retryably without publishing partial writes. A stale result after later import remains visible as last successful investigation with "new data not yet analyzed" and actual scope/version/date. No current data freshness implied. Per-run result summary includes scope, input revision, counts of valid/evaluable/insufficient/no_metric_profile observations, emitted/reused signals, qualifying/unqualified candidates, ambiguous associations, created/updated/unchanged incident counts, limitations, and coverage errors. Bound summary size; detailed source evidence remains navigable. Exact request/command concurrency contract G1.5.

### 9.2 Candidate identity and matching

The approved incidents.episode_key is stable when first assigned, not recalculated on every new anchor or severity. Initial key = versioned deterministic digest of dataset/service, family/target signature and initial earliest stable core raw event identity; a recurrence key includes prior incident reference and first qualifying fresh anchor (avoid collisions). Use G1.2 scope uniqueness. Fingerprint raw evidence and meaningful derived content, not run ID or wall-clock. Reuse existing signal fingerprint; new baseline/content creates new immutable signal, old retained.

Full replay constructs event-time candidates before reconciling. Primary membership = stable raw anchor IDs of symptom-class membership signal links; recover from current and prior revisions, using actual source keys, not mutable signal fingerprint (baseline change must not create incident). Context cannot define identity except a unique general-to-specific promotion as below.

Proposed deterministic matching:
1. Scope filter existing records by exact dataset/service. Compare candidate primary anchors with historical membership anchors. Exact unique eligible overlap matches existing incident regardless of a newly earlier anchor. Where a previously general-impact candidate gains a unique specific core, permit promotion only if its old primary anchors become uniquely assigned related impact context of that specific candidate, no conflicting explicit family/target, and neither candidate nor incident has another competing match. Preserve original episode key and history; new revision may change title/hypothesis.
2. Candidate-to-existing incident and existing-to-candidate must be one-to-one. If several matches, competing family, split/merge, or no overlapping anchor but same family/known target and overlapping episode neighborhood with formerly qualifying evidence now invalidated, do not force match, combine histories, transfer lifecycle state, or publish duplicate case over the disputed anchors. Record reconciliation_conflict in run coverage, keep relevant previous revisions available with needs-review indicator; publish disjoint unambiguous candidates only. Do not hide ambiguity. This conservative limitation prioritizes correctness; future explicit merge/split workflow needs review. 
3. A new candidate with disjoint primary evidence and no ambiguous match creates a new incident, initial revision and opened lifecycle event atomically; the episode key uses the scoped stable first anchor of this candidate under the strategy, and for recurrence includes the prior incident reference. Same-service different incompatible family or known target can independently qualify even during simultaneous failure.
4. If matched active incident, compare material content fingerprint against latest revision (not all historical revisions, as legitimate A→B→A can recur). Append only if material evidence/severity/title/hypothesis/actions/limitations changes. Preserve prior first_detected_at, lifecycle status, notes and episode key. Later earlier event may refine started_at with explanation. Reruns of identical snapshot/rule versions do not duplicate signal, evidence membership, incident, revisions, or lifecycle.
5. If an existing case no longer qualifies after complete successful unambiguous replay (e.g. late data changes baseline), append an insufficient-evidence revision only on material change, preserve old anchors as raw context (not falsely confirmed positive signals), explain previous result no longer supported, omit unsupported hypotheses and give evidence-linked diagnostic advice when useful. Preserve last-known severity marked historical, not fresh confirmed; leave human status unchanged. Partial/failed/ambiguous runs cannot invalidate prior findings.

### 9.3 Resolved cases, continued failure and late telemetry

Resolved is terminal. Never silently reopen or modify status on analysis. Late accepted events remain immutable with event_at and newer input_revision. At resolution, capture exact observed investigation revision, its originating run input_revision and last_evidence_at as the evidence cutoff (see one explicit schema refinement in section 10).

- If matched resolved case and new/recalculated evidence belongs at or before its resolution evidence cutoff, update historical investigation revision as justified; do not add lifecycle events or change resolution note/state. Re-analysis of unchanged evidence does not create a case.
- A genuinely new qualified episode separated by >15m compatible-core gap, or fresh qualifying continuing condition past cutoff, can create another incident (distinct stable episode identity, never reopen old). For continuing same replay cluster, consider post-cutoff anchors/confirmation as fresh subset, not the old incident's qualifying evidence: all anchors/confirming samples/logs used for its initiation are strictly after cutoff, and at least one primary/qualifying raw fact has input_revision > the run revision examined at resolution. If not independently qualified, keep as new context/observations with no duplicate case. Clearly label "continuing/recurrent condition after resolution" as event-time evidence beyond prior observed cutoff, not a claim about when real production outage happened relative to operator's wall time.
- First reconcile already-existing fresh episodes by primary anchor membership; use split boundaries from every matched resolved case's observed revision; never assign the same primary evidence to old and new cases as fresh membership. If post-cutoff evidence already exists in a newer active/recurrent incident, update that identity, not another. If membership cannot be unambiguously partitioned, report reconciliation_conflict; no speculative duplicate/merge.
- Input arriving later with old event_at is historical evidence, not automatically a new outage. If no overlap and clear separate event-time episode, create distinct historical-detected investigation per normal qualification with original event time and actual detection time; label delayed detection, avoid claiming it is current health. Historical analysis and current human investigation state are distinct.
- A manual resolution with newer input still unanalyzed must be treated as "resolved based on revision X"; later fresh qualifying evidence unknown to that revision may open another investigation according to cutoff. Confirmed duplicate run without new facts cannot by itself create recurrence.

## 10. Explicit proposed compatibility refinement to approved schema

The G1.2 schema has lifecycle_events with occurred_at and incident sequence, but not an exact immutable reference to the analysis revision an operator reviewed. Comparing timestamps alone is fragile around concurrent/near-simultaneous analysis and resolution. To make recurrence cutoff auditable, propose one additive field to existing lifecycle_events:

- observed_revision_id: scoped FK to incident_revisions of the SAME dataset/service/incident. Every newly generated lifecycle event records the currently viewed/currently validated revision; opened action references the initial revision. Resolve validates the revision is still current before committing (stale view returns a conflict for review, not silent resolution).
- Resolve cutoff derives from that immutable revision's last_evidence_at and analysis_run_id/input_revision; no second episode/history table, no new service or technology.
- Enforce parent integrity with corresponding scoped unique reference on incident_revisions, and atomic status/lifecycle write. Full command contract G1.4.

This is an explicit proposal to refine G1.2 data contract before migrations; no approved G1.2 file has been changed. Approval must be explicit with G1.3 (or reviewed during G1.4). If not approved, recurrence design must be reconciled with an equally durable cutoff representation before implementation. Do not approximate with wall-clock guesses. No other new table or scope change is proposed.

## 11. Canonical scenario — expected designed result, not executed

Deterministic demo creates >30 recent normal observations for order-service metrics, successive eligible 1-minute failing buckets/point observations, deployment v2.8.0 preceding onset within 30m, classified DB_POOL_EXHAUSTED log with stable compatible target inside 10m, and independent healthy/degraded telemetry and unrelated issue for other services. Generator writes raw counts/sums/points/logs/deployments only, not precomputed incident/hypothesis rows. Correlated evidence windows and sample thresholds must be satisfied by real generated timestamps.

| Metric | Illustrative median | Example eligible observation | Approximate robust z if MAD=0 |
|---|---:|---:|---:|
| CPU usage | 25% | 95% | (95−25)/2 = 35 |
| Error rate | 0.2% | 35% (35/100 requests, for example) | (35−0.2)/0.2 = 174 |
| Response time | 120ms | 4,500ms (450,000ms/100 measured attempts) | (4500−120)/20 = 219 |
| DB connections | 20 | 100 | (100−20)/2 = 40 |

Numbers are illustrative for flat, valid prior histories; actual MAD and eligible data will differ. Two eligible contiguous failing request buckets confirm thresholds; DB pressure signal and explicit pool code + confirmed request impact support H_DB_POOL as strong qualitative evidence if no conflicts. CPU associated context, recent deployment candidate change (not cause proof). One qualified database-core order-service investigation, critical due to confirmed request impact. If pool code is removed, pure metric degradation remains a service-impact investigation; abstain on exhaustion as probable cause and suggest collecting connection diagnostics. If competing upstream and DB cores exist with shared unscoped metrics, keep independent core membership and disclose ambiguous attribution. Healthy services do not get false incidents; independent web CPU pressure and unrelated log issue may qualify separately under the gates, never merged with order-service. Demo results must be computed from records; exact dashboard values/IDs not copied.

## 12. Data model and feature traceability

| Engine output | Approved G1.2 persistence |
|---|---|
| Valid observation values and coverage | telemetry_events, typed metric_observations, metric_streams, metric_definitions; computed read model |
| Snapshot/version/attempt outcome | analysis_runs and input_revision/configuration snapshot |
| Signal and trigger/baseline references | detected_signals, signal_evidence |
| Stable service episode and analysis revisions | incidents, incident_revisions |
| Correlation and raw/change links | incident_evidence and signal_evidence |
| Ranked grounded explanation | cause_hypotheses, hypothesis_evidence |
| Prioritized rationale and advice | recommendations, recommendation_evidence |
| Lifecycle and exact resolution cutoff | lifecycle_events (observed_revision_id additive proposal pending approval) |
| Dataset isolation and demo provenance | datasets, sources, services, imports and scoped keys |
| Health/analytics/settings | derived read models; lifecycle history and local_settings; G1.4/G1 API contracts |

| ID | Locked feature | G1.3 responsibility / retained dependency |
|---|---|---|
| F01 | Service inventory | Scoped identity from G1.2; no name guesses |
| F02 | Telemetry ingestion | Consume validated complete immutable normalized inputs; no duplicate import changes |
| F03 | Anomaly detection | Section 4 baseline, material effect, persistence and signals |
| F04 | Event correlation | Section 6 scope, compatibility, chronology, explanations, context |
| F05 | Incident investigation | Qualification, identity, severity and versioned revision |
| F06 | Cause hypotheses | Explicit rules/rank/conflict/abstain |
| F07 | Recommended actions | Prioritized distinct evidence-linked advice, human decision |
| F08 | Incident lifecycle | Never overwritten by analysis; precise recurrence boundary; G1.4 full state machine |
| F09 | Service health | Inputs, coverage and time provenance; G1.4 state/freshness and condition rules |
| F10 | Metrics and trends | Weighted formulas, range/coverage and baseline markers |
| F11 | Logs | Structured record and selected evidence linkage; filtering later API |
| F12 | Deployments | Genuine raw versions/time/deployment status, change context vs causation |
| F13 | Analytics | Metric formulas, consistent scope and event/record time; G1.4 lifecycle analytics |
| F14 | Local demo experience | Deterministic raw input strategy and explicit scenario acceptance |
| F15 | Settings | Supported local settings retained; strategy versions explicit; no fictitious controls |

Ten screens retained: Dashboard, Incidents, Incident Details, Events & Correlation, Logs, Metrics, Deployments, Services, Analytics, Settings. No new mandatory UI screen or altered visual hierarchy. Dashboard uses honest compute outputs, strength label, correlated timeline and prioritized actions; detailed evidence and history remains navigable. G1.5 API/UI contracts map all ten screens. G1.4 health/lifecycle/analytics finalization will not conflate status, event time and record time.

## 13. Design acceptance cases (not executed tests)

| ID | Design validation | Expected result |
|---|---|---|
| IE-01 | Unequal count/mean intervals across services | Correct weighted ratios and means, not average of rates/means |
| IE-02 | No counts, zero requests, missing samples, different units | Unavailable/partial truthful output, never fake 0 or invented weights |
| IE-03 | Interval ends at T; neighboring point at T; straddling bucket | Include fully contained bucket, exclude point at T and straddling bucket; clear coverage |
| IE-04 | Prior/current different reporting sets or below coverage; count/duration accumulation overflow | No misleading comparison or nonfinite value; reason provided |
| IE-05 | 9 vs 10 baseline points; flat baseline, small meaningful/nonmeaningful change | Insufficient before minimum; positive floor handles flat canonical profile; material guard |
| IE-06 | z exactly 3.5/6; threshold equality; low count or zero; irregular interval gaps | Exact inclusive rules, no biased or skipped confirmation |
| IE-07 | Single critical CPU spike vs two consecutive | Signal only for isolated (absent independent qualification); sustained resource case is high max unless request evidence supports critical |
| IE-08 | Canonical order-service database scenario | One meaningful critical incident with linked DB log, actual metrics, change context and supported H_DB_POOL |
| IE-09 | Same scenario without DB code | General measured impact, no unsupported root-cause claim |
| IE-10 | Prior release alone, unrelated log, another service/scope, future change | No false association/incident/causal attribution |
| IE-11 | Competing same-service DB/upstream targets, simultaneous shared impact | No unjustified core merge or double-credit, explicit ambiguous relationship warning |
| IE-12 | Recognized contradictory same-target contemporaneous code | Strength demotion or abstention with linked conflict; later recovery not treated as contradiction |
| IE-13 | Run identical input/version multiple times | Stable signal/incident identity, no duplicate evidence/lifecycle/revision |
| IE-14 | Late earlier evidence shifts baseline or onset | Correct revision or insufficient state; identity preserved if unambiguous; no silent status overwrite |
| IE-15 | New data after resolved cutoff, old late event, repeated analysis | Old late evidence historical; repeat no duplicate; independently new qualification produces distinct recurrence |
| IE-16 | Ambiguous many-to-many replay match | Explicit conflict warning, previous history intact, no speculative duplicate or merge |
| IE-17 | Dataset/service mutation concurrent with publishing analysis | Stale input failure/rollback, previous successful results and raw import intact |
| IE-18 | Input exceeds replay bound | Fail clearly, no silent partial publish, raw data retained |
| IE-19 | Empty service / data | Honest no-data result and no false detections |
| IE-20 | Scope or lifecycle revision stale on resolve | Conflict to review current revision before recording action (requires section 10 approval) |
| IE-21 | Every recommendation and hypothesis has all necessary evidence | Valid same-revision scoped FK links; no autonomous execution or fabricated fact |
| IE-22 | Observed timestamp differs from ingestion/detection/resolve | Distinct display and calculation; no fabricated historical status |
| IE-23 | Default 24h demo range and real record-time active history | Computed real metrics, event-time and lifecycle snapshot visibly distinguished |

These are test design requirements. They will be implemented and verified in later gates, not claimed as executed. Include boundary, negative, persistence, security, integration and desktop screenshot checks in full G1 test strategy.

## 14. Review and gate outcome

| Check | Status |
|---|---|
| G0 blueprint locked; G1.1 and G1.2 approved | Confirmed |
| Exact KPI aggregation and honest range/coverage policy | Proposed for approval |
| Baseline and absolute threshold algorithm | Proposed for approval |
| Correlation qualification/severity and conservative identity reconciliation | Proposed for approval |
| Evidence-strength hypotheses and advisory recommendations | Proposed for approval |
| Complete F01–F15 and 10-screen traceability | Pass — design mapping, not implementation |
| Proposed additive lifecycle observed_revision_id FK | Explicit approval required; original G1.2 unaffected |
| Runtime, performance, accuracy and demo result verification | Pending G2/G3/G4/G6 |
| G1.3 approval | Pending |
| Entire G1 / authorization to code | Not complete |

Known local v0.1 limitations: fixed threshold defaults are illustrative rather than production SLOs; robust baseline adapts with prolonged failures; logs are source-reported not verified causal diagnosis; unknown targets can fragment episodes; ambiguous matches intentionally need investigator review rather than guessing; no cross-service causal analysis; bounded replay rejects oversize history; coverage is approximate for point samples; no new account/LLM/external dependency. All canonical mandatory features remain required.

Next proposed design step: G1.4 — Incident Lifecycle, Service Health and Analytics Contracts (complete state/commands, resolution version guard, fresh/stale/unknown rules, historical counts/severity/resolution stats). Later G1 completes precise API/UI/ingestion transport/orchestration, security boundaries, test plan, clean workspace and dependency verification, and final cross-contract review. G0–G7 delivery gates remain unchanged. Approval of G1.3, including the explicit schema refinement if accepted, authorizes continued design only. No source implementation before the entire G1 plan is reviewed and approved.

