"""G1.3 §8: deterministic, bounded, evidence-linked operator advice only.

No command generation/execution, lifecycle transition, network access,
probability or unconditional remediation. Presentation must escape plain text.
"""
from dataclasses import dataclass, replace

from app.domain.correlation.qualification import MetricSignal, REQUEST
from app.domain.detection.logs import LogFlags
from app.domain.detection.oie import MetricFlags, SEVERITIES
from app.domain.hypotheses.evidence import CandidateEvidence, EvidenceRef, raw_ref, signal_ref
from app.domain.hypotheses.engine import RULE_VERSION, confirmed_request, db_pressure, metric_description

MAX_ACTIONS=6
PRIMARY_ACTIONS=3


@dataclass(frozen=True)
class RecommendationEvidence:
    evidence: EvidenceRef
    rationale: str


@dataclass(frozen=True)
class Recommendation:
    recommendation_key: str
    priority: int
    title: str
    advice: str
    rationale: str
    hypothesis_rule_key: str | None
    evidence: tuple[RecommendationEvidence,...]


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    advice: str
    rationale: str
    conditional: bool=False


# Ordered; keys represent semantic intent, not rank or individual raw events.
TEMPLATES={
    "H_DB_POOL":(
        Template("inspect_pool_capacity","Inspect connection-pool saturation",
                 "Compare active and waiting connections with the configured maximum for the affected pool; inspect wait and timeout measurements.",
                 "The exact pool-exhaustion report supports inspecting real capacity; observed usage does not establish the limit."),
        Template("review_connection_lifecycle","Review connection lifecycle",
                 "Review connection acquisition, release and error-handling paths with the related request/diagnostic records. Evaluate changes only after confirming the mechanism.",
                 "Connection-pool reports justify examining connection handling; they do not prove a leak."),
    ),
    "H_DB_CONNECTIVITY":(
        Template("verify_database_connectivity","Verify database connectivity",
                 "Use approved read-only operational checks to examine service-to-database connectivity errors and database availability for the referenced dependency.",
                 "The structured timeout/refusal report indicates a connectivity symptom, not a verified failure mechanism."),
        Template("review_database_endpoint","Review database endpoint and timeout configuration",
                 "Compare the affected service's configured endpoint and timeout values with the accepted diagnostic records; verify with the database owner before any change.",
                 "Endpoint/configuration review can help distinguish possible connectivity mechanisms."),
    ),
    "H_UPSTREAM":(
        Template("inspect_upstream_health","Inspect upstream dependency evidence",
                 "Review dependency status, latency/errors and related request or trace records using approved read-only checks.",
                 "An upstream timeout/unavailability report warrants verifying the actual dependency state."),
        Template("review_upstream_retry","Review timeout and retry behavior",
                 "Compare existing timeout/retry behavior with the affected request records; do not change policy until the dependency issue and side effects are verified.",
                 "Timeout behavior may explain observed symptoms without proving upstream failure."),
    ),
    "H_CPU":(
        Template("inspect_cpu_workload","Inspect CPU workload and limits",
                 "Inspect process/workload utilization, CPU limits and throttling records for the affected service during the evidence window.",
                 "The structured throttling report and any linked CPU telemetry warrant diagnostic review."),
        Template("compare_cpu_load","Compare workload and request volume",
                 "Compare request volume and recent relevant deployments, if present, with the CPU evidence. Consider sizing or scheduling changes only after verification and approval.",
                 "Workload and capacity comparison can help distinguish resource contention from correlation."),
    ),
    "H_MEMORY":(
        Template("inspect_memory_limits","Inspect memory use and resource limits",
                 "Collect memory utilization, configured limits and process OOM/crash diagnostics for the reported component.",
                 "The out-of-memory report does not establish which limit was reached or why."),
        Template("review_memory_crashes","Review crash diagnostics",
                 "Inspect the relevant crash or allocation records for growth patterns and failure timing before attributing a memory leak.",
                 "Additional measured evidence is needed to distinguish memory failure mechanisms."),
    ),
    "H_CONFIG_CHANGE":(
        Template("compare_matched_change","Compare referenced release or configuration diff",
                 "Inspect the exact referenced change, diagnostic errors and affected component. Compare the recorded configuration before and after the change.",
                 "The literal version/change reference links prior change evidence, not proven causation."),
        Template("verify_change_failure","Verify the matched change failure",
                 "Validate the reported failure on the affected component using approved diagnostic checks and compare it with actual request outcomes.",
                 "A matching change and source report still require independent verification."),
        Template("evaluate_approved_rollback","Evaluate an approved remediation plan",
                 "Consider a rollback only if investigation confirms change-related failure, an authorized operator approves it, and a safe rollback and recovery-validation plan exists. Do not execute a change from this advice.",
                 "Exact matched change evidence supports conditional review, not an automatic rollback.",True),
    ),
}


def _links(rows):
    # Each incident evidence member appears once. Distinct raw and signal
    # association identities are intentionally different, not duplicate credit.
    by_ref={}
    for link in rows:
        by_ref.setdefault(link.evidence,link)
    return tuple(sorted(by_ref.values(),key=lambda l:l.evidence.order))


def _signal_basis(a,rationale):
    return RecommendationEvidence(signal_ref(a),rationale)


def _hypothesis_basis(h):
    return tuple(RecommendationEvidence(l.evidence,l.rationale) for l in h.evidence if l.role in ("supports","conflicts"))


def _best_measured(candidate):
    """Strongest real harmful canonical symptom, not a cause assertion."""
    best={}
    for a in sorted(candidate.signals,key=lambda a:a.signal.anchor.order):
        if a.metric_key is None or not isinstance(a.signal.flags,MetricFlags) or not MetricSignal(a.signal,a.metric_key).harmful:
            continue
        f=a.signal.flags
        order=(2 if f.absolute_confirmed=="critical" else 1 if f.absolute_confirmed=="warning" or f.pressure_confirmed else 0,
               SEVERITIES.index(a.signal.severity))
        if a.metric_key not in best or order>best[a.metric_key][0]:
            best[a.metric_key]=(order,a)
    return {key:val[1] for key,val in best.items()}


def _verify(candidate,evidence):
    best=_best_measured(candidate)
    # Confirmed measured request impact first; otherwise actual highest
    # severity measured observation. The source report is distinct evidence.
    request=[best[k] for k in sorted(REQUEST) if k in best and confirmed_request(best[k])]
    rows=request or sorted(best.values(),key=lambda a:(-SEVERITIES.index(a.signal.severity),
                                                       a.signal.anchor.order))[:1]
    reports=[a for a in sorted(candidate.signals,key=lambda a:a.signal.anchor.order)
             if a.relationship=="symptom" and isinstance(a.signal.flags,LogFlags)]
    if rows:
        detail="; ".join(metric_description(a) for a in rows)
        basis=[_signal_basis(a,"Actual assigned measured symptom; verify against original observation and supporting samples.") for a in rows]
        advice=f"Review the underlying observation windows and sample counts or gauges for {detail}. Verify actual request outcomes and service status rather than inferring impact from a resource metric."
        if reports:
            report=next((a for a in reports if a.signal.flags.impact_reported),reports[0])
            basis.append(_signal_basis(report,"Assigned source log; verify alongside measurements without treating it as ground truth."))
            advice+=" Compare the linked source report and available request or trace records."
        return Template("verify_observed_symptom","Verify observed operational symptoms",advice,
                        "Actual assigned measurements justify verification; episode severity is not a confirmed cause or live health."),basis
    # Q2/Q4/Q6 can qualify from source reports only. Tie directly to actual
    # qualification witnesses, not generic invented diagnostic records.
    refs={}
    for w in candidate.qualification.witnesses:
        for s in w.signals:
            a=evidence.signals[s.anchor.event_id]
            if isinstance(s.flags,LogFlags):
                refs[s.anchor.event_id]=a
    if refs:
        rows=sorted(refs.values(),key=lambda a:a.signal.anchor.order)
        outage=any(a.signal.flags.impact_reported for a in rows)
        text=("Verify the source-reported unavailability with approved service-status checks and actual request outcomes."
              if outage else "Review the linked qualifying error reports, available request or trace records and actual service status. Establish whether requests were affected.")
        return Template("verify_source_reports","Verify qualifying source reports",text,
                        "The linked source reports qualify this investigation; measured impact or true cause is not established by the reports alone."),[
            _signal_basis(a,"Actual source-report anchor used by qualification.") for a in rows]
    return None,()


def _missing(candidate):
    best=_best_measured(candidate)
    refs=[]
    for key in ("error_rate","response_time","db_connections","cpu_usage"):
        if key in best:
            refs.append(_signal_basis(best[key],"Actual measured symptom motivates collection of missing diagnostic evidence."))
    if not refs:
        rows=[a for a in candidate.signals if a.relationship=="symptom"]
        if rows:
            refs.append(_signal_basis(min(rows,key=lambda a:a.signal.anchor.order),"Actual primary symptom; causal evidence is insufficient."))
    if not refs:
        return None,()
    if "db_connections" in best and db_pressure(best["db_connections"]):
        t=Template("collect_pool_diagnostics","Collect database capacity and wait diagnostics",
                   "Collect configured connection limits, active/waiting connection measurements and database error records. Compare them with observed connection pressure; do not infer pool exhaustion from count alone.",
                   "Observed database pressure and missing causal evidence justify collecting capacity/wait measurements.")
    elif "cpu_usage" in best:
        t=Template("collect_cpu_diagnostics","Collect workload and CPU diagnostics",
                   "Collect per-process utilization, CPU limits and structured throttling reports during the measured window. Compare with request volume before attributing resource contention.",
                   "CPU evidence alone cannot identify the cause of degradation.")
    elif any(k in best for k in REQUEST):
        t=Template("collect_request_diagnostics","Collect request diagnostic evidence",
                   "Collect structured errors, matching request or trace records and dependency timing for the affected request windows.",
                   "Measured request degradation without a defensible diagnostic cause warrants collecting actual causal evidence.")
    else:
        t=Template("collect_impact_evidence","Collect measured service-impact evidence",
                   "Collect measured request counts, failure/latency observations and relevant structured logs or trace records during the reported window.",
                   "Source reports alone cannot establish the impact or cause.")
    return t,refs


def recommend(candidate,analysis):
    """Return at most six relevant actions with contiguous priorities.

    The optional hypothesis link is a replay-local rule key of an actual
    supported hypothesis in this candidate, to be resolved only in G3.4.
    """
    evidence=CandidateEvidence(candidate)
    if ((analysis.core_key,analysis.dataset_id,analysis.service_id)!=
            (candidate.core_key,candidate.dataset_id,candidate.service_id)):
        raise ValueError("Hypothesis analysis outside candidate scope.")
    if analysis.evidence_identity!=evidence.identity:
        raise ValueError("Hypothesis analysis differs from candidate evidence set.")
    if not candidate.qualified:
        return ()
    hypotheses=analysis.hypotheses
    if (tuple(h.rank for h in hypotheses)!=tuple(range(1,len(hypotheses)+1))
            or len({h.rule_key for h in hypotheses})!=len(hypotheses)
            or analysis.investigation_state!=("supported" if hypotheses else "insufficient_evidence")):
        raise ValueError("Invalid hypothesis analysis.")
    for h in hypotheses:
        if h.rule_version!=RULE_VERSION or h.rule_key not in TEMPLATES or not h.supports:
            raise ValueError("Unknown or unsupported hypothesis.")
        for link in h.evidence:
            evidence.require(link.evidence)
    for ab in analysis.abstentions:
        for link in ab.evidence:
            evidence.require(link.evidence)
    actions=[]
    def add(t,links,group,rank=0,order=0,hypothesis=None):
        if not t or not links:
            return
        links=_links(links)
        for link in links:
            evidence.require(link.evidence)
            if not link.rationale.strip():
                raise ValueError("Recommendation evidence has no rationale.")
        actions.append(((group,rank,order,t.key),Recommendation(t.key,0,t.title,t.advice,t.rationale,hypothesis,links)))

    t,links=_verify(candidate,evidence)
    add(t,links,1)
    for h in hypotheses:
        for i,t in enumerate(TEMPLATES[h.rule_key]):
            add(t,_hypothesis_basis(h),4 if t.conditional else 2 if h.rank==1 else 3,
                h.rank,i,h.rule_key)

    # Preserve contradiction collection even if a weak hypothesis was omitted.
    conflicting=[]
    for item in (*hypotheses,*analysis.abstentions):
        if any(l.role=="conflicts" for l in item.evidence):
            conflicting.extend(RecommendationEvidence(l.evidence,l.rationale) for l in item.evidence
                               if l.role in ("supports","conflicts") or
                               (l.role=="context" and l.evidence.kind=="signal"))
    if conflicting:
        add(Template("review_conflicting_reports","Reconcile conflicting source reports",
                     "Inspect the contemporaneous opposite diagnostic reports and their exact target or trace context. Collect independent measurements to establish the condition; do not assume either report is true.",
                     "Contradictory source reports reduce support and require independent verification."),
            conflicting,3,0,0)

    missing_change=[ab for ab in analysis.abstentions if ab.rule_key=="H_CONFIG_CHANGE"
                    and ab.reason.startswith("No exact compatible")]
    if missing_change:
        refs=[RecommendationEvidence(l.evidence,l.rationale) for ab in missing_change for l in ab.evidence]
        add(Template("collect_exact_change_reference","Collect exact change references",
                     "Collect the diagnostic log's exact version or change reference and the compatible preceding change record; compare them before attributing a configuration failure.",
                     "The source report has no exact compatible preceding change association; timing alone is insufficient."),
            refs,3,0,1)
    if not hypotheses:
        t,links=_missing(candidate)
        add(t,links,3,0,2)
    preceding=[r for r in candidate.raw_context if r.relationship=="candidate_change"]
    if preceding and not any(h.rule_key=="H_CONFIG_CHANGE" for h in hypotheses):
        r=max(preceding,key=lambda a:a.raw.ref.order)
        onset=min((a for a in candidate.signals if a.relationship=="symptom"),key=lambda a:a.signal.anchor.order)
        add(Template("review_preceding_change","Review recent related change",
                     "Review the linked preceding release or configuration record and compare timestamps and configuration with the observed symptoms. Treat temporal association as context only.",
                     "The change preceded onset but there is no defensible matched-change cause."),
            [RecommendationEvidence(raw_ref(r),"Actual preceding compatible change; causal relation unverified."),
             _signal_basis(onset,"Actual primary onset used to compare change timing.")],4)

    output=[]
    seen=set()
    for _,r in sorted(actions,key=lambda item:item[0]):
        if r.recommendation_key in seen:
            continue
        seen.add(r.recommendation_key)
        output.append(replace(r,priority=len(output)+1))
        if len(output)==MAX_ACTIONS:
            break
    return tuple(output)
