"""G1.3 §7: six explicit, falsifiable, evidence-linked cause hypotheses.

No free-text inference, probability, health/status decision, or persistence.
The result is computed only from qualified G3.2 evidence and the same
accepted log snapshot. Metric and change witnesses are linked to a relevant
direct log; repetition is not an independent supporting modality.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from app.domain.correlation.context import ContextEvent, exact_attribute
from app.domain.correlation.engine import CHANGE_LOOKBACK, CONFLICTS
from app.domain.correlation.qualification import REQUEST, RADIUS
from app.domain.detection.logs import (LogFlags, classify_log, exact_code, exact_trace,
                                       target_from_context)
from app.domain.detection.oie import MetricFlags
from app.domain.ingestion.validation import has_control
from app.domain.telemetry.observations import LogObservation
from .evidence import CandidateEvidence, HypothesisLink, signal_ref, raw_ref, unique_links

RULE_VERSION="OIE-1"
STRENGTHS=("weak","moderate","strong")
INSUFFICIENT="Insufficient evidence to identify a probable cause"


@dataclass(frozen=True)
class Rule:
    key: str
    family: str
    codes: frozenset[str]
    summary: str
    limitations: tuple[str,...]


RULES=(
    Rule("H_DB_POOL","database",frozenset(("DB_POOL_EXHAUSTED",)),
         "Possible database connection-pool saturation",
         ("Connection count alone does not establish configured pool capacity or exhaustion.",
          "Verify pool limits, waiters and connection handling before attributing a leak.")),
    Rule("H_DB_CONNECTIVITY","database",frozenset(("DB_CONNECTION_TIMEOUT","DB_CONNECTION_REFUSED")),
         "Possible database connectivity problem",
         ("A connectivity symptom does not distinguish network, endpoint, pool or server failure.",)),
    Rule("H_UPSTREAM","upstream",frozenset(("UPSTREAM_TIMEOUT","UPSTREAM_UNAVAILABLE")),
         "Possible upstream dependency problem",
         ("The dependency issue is source-reported; upstream health is not independently verified.",)),
    Rule("H_CPU","compute",frozenset(("CPU_THROTTLED",)),
         "Possible CPU resource contention",
         ("Throttling and CPU association do not prove the bottleneck; inspect workload and limits.",)),
    Rule("H_MEMORY","compute",frozenset(("OUT_OF_MEMORY",)),
         "Possible memory resource failure",
         ("An out-of-memory report does not establish a memory leak or resource limit.",)),
    Rule("H_CONFIG_CHANGE","deployment_config",frozenset(("CONFIG_LOAD_FAILED","DEPLOYMENT_FAILED")),
         "Possible configuration or deployment contributor",
         ("An exact change association is not controlled causal proof; validate the actual diff and failure.",)),
)


@dataclass(frozen=True)
class Hypothesis:
    rule_key: str
    rule_version: str
    rank: int
    summary: str
    explanation: str
    evidence_strength: str
    limitations: tuple[str,...]
    evidence: tuple[HypothesisLink,...]
    # Internal categorical ranking atoms, not a probability or display score.
    modalities: tuple[str,...]

    @property
    def supports(self):
        return tuple(l for l in self.evidence if l.role=="supports")

    @property
    def conflicts(self):
        return tuple(l for l in self.evidence if l.role=="conflicts")


@dataclass(frozen=True)
class Abstention:
    rule_key: str
    reason: str
    evidence: tuple[HypothesisLink,...]


@dataclass(frozen=True)
class HypothesisAnalysis:
    core_key: str
    dataset_id: int
    service_id: int
    evidence_identity: str
    investigation_state: str
    summary: str
    hypotheses: tuple[Hypothesis,...]
    abstentions: tuple[Abstention,...]
    limitations: tuple[str,...]


def _offset(at,amount):
    try:
        return at+amount
    except OverflowError:
        return (datetime.max if amount>timedelta(0) else datetime.min).replace(tzinfo=timezone.utc)


def _valid_measured(a):
    f=a.signal.flags
    return isinstance(f,MetricFlags) and f.canonical and f.eligible and not f.reported_only


def confirmed_request(a):
    if not _valid_measured(a) or a.metric_key not in REQUEST:
        return False
    f=a.signal.flags
    return (f.absolute_confirmed in ("warning","critical") and
            f.representation=={"error_rate":"count_ratio","response_time":"sample_mean"}[a.metric_key])


def confirmed_cpu(a):
    return (_valid_measured(a) and a.metric_key=="cpu_usage" and a.signal.flags.representation=="gauge"
            and a.signal.flags.absolute_confirmed in ("warning","critical"))


def db_pressure(a):
    if not _valid_measured(a) or a.metric_key!="db_connections":
        return False
    s=a.signal
    f=s.flags
    return (f.representation=="gauge" and f.pressure_qualified and f.baseline_reason is None
            and f.statistical_direction=="high" and s.baseline_value is not None
            and s.observed_value is not None)


def metric_description(a):
    s=a.signal
    label,unit={
        "error_rate":("Error rate","%"),
        "response_time":("Response time","ms"),
        "cpu_usage":("CPU utilization","%"),
        "db_connections":("Observed used database connections",""),
    }.get(a.metric_key,("Metric observation",""))
    if s.observed_value is None:
        return label+" (value unavailable)"
    value=f"{s.observed_value:g}"+(f" {unit}" if unit else "")
    text=f"{label}: {value}"
    if s.flags.absolute_confirmed:
        text+=f" (confirmed {s.flags.absolute_confirmed} threshold)"
    elif db_pressure(a):
        text+=f" (relative pressure vs baseline {s.baseline_value:g}; capacity unknown)"
    elif isinstance(s.flags,MetricFlags) and s.flags.statistical_direction=="high":
        text+=" (positive measured deviation)"
    elif isinstance(s.flags,MetricFlags) and s.flags.absolute_candidate:
        text+=" (single threshold candidate)"
    return text


class _MetricIndex:
    """One deterministic measured witness per atom/type/strength, within
    +/-10m of the same direct anchor. No quadratic log-by-metric scan.
    """
    def __init__(self,associations):
        groups=defaultdict(list)
        for a in associations:
            if confirmed_request(a):
                key=(a.metric_key,a.signal.flags.absolute_confirmed)
            elif confirmed_cpu(a):
                key=("cpu_usage",a.signal.flags.absolute_confirmed)
            elif db_pressure(a):
                key=("db_connections","pressure")
            else:
                continue
            groups[key].append(a)
        self.groups={}
        for k,rows in groups.items():
            rows.sort(key=lambda a:a.signal.anchor.order)
            self.groups[k]=(tuple(a.signal.event_at for a in rows),rows)

    def _find(self,key,at):
        times,rows=self.groups.get(key,((),()))
        lo=bisect_left(times,_offset(at,-RADIUS))
        hi=bisect_right(times,_offset(at,RADIUS))
        return rows[lo] if lo<hi else None

    def metric(self,key,at):
        return self._find((key,"critical"),at) or self._find((key,"warning"),at)

    def witnesses(self,rule,at):
        impact=tuple(a for key in sorted(REQUEST) if (a:=self.metric(key,at)) is not None)
        if rule.key in ("H_DB_POOL","H_DB_CONNECTIVITY"):
            p=self._find(("db_connections","pressure"),at)
            strength="strong" if p and impact else "moderate" if p or impact else "weak"
            return strength,((p,) if p else ())+impact
        if rule.key=="H_CPU":
            cpu=self.metric("cpu_usage",at)
            if not cpu:
                # Impact alone cannot establish CPU contention.
                return "weak",()
            return ("strong" if impact else "moderate"),(cpu,)+impact
        return ("moderate" if impact else "weak"),impact


def _target(context,family):
    return target_from_context(context,family) or target_from_context(context,"unclassified_error")


def _literal(value):
    return value if type(value) is str and value.strip() and not has_control(value) else None


def _change_value(change,key):
    if change.kind=="deployment":
        return _literal(change.version if key=="version" else change.change_ref)
    # Only canonical operational config_change may have identifier metadata.
    return exact_attribute(change.context,key)


class _ChangeIndex:
    """Exact matching on literal version OR change_ref, never fuzzy text.
    Scope/target/time must already be candidate_change eligible and checked.
    """
    def __init__(self,candidate):
        self.groups=defaultdict(list)
        for a in candidate.raw_context:
            c=a.raw
            if (a.relationship!="candidate_change" or not isinstance(c,ContextEvent)
                    or not c.is_change or not timedelta(0)<candidate.started_at-c.ref.event_at<=CHANGE_LOOKBACK):
                continue
            t=_target(c.context,"deployment_config")
            if t is not None and t!=candidate.target:
                continue
            for key in ("version","change_ref"):
                if (value:=_change_value(c,key)) is not None:
                    self.groups[(key,value)].append(a)

    @staticmethod
    def _identifiers(log):
        return tuple((k,exact_attribute(log.context,k)) for k in ("version","change_ref"))

    def has_match(self,log):
        # During ranking, only the existence of an exact pair is needed.
        # Avoid building every log-by-change pair when many logs cite a build.
        return any(value is not None and (key,value) in self.groups
                   for key,value in self._identifiers(log))

    def match(self,log):
        # Materialize all actually used exact matches only for the selected
        # direct witness; no arbitrary nearest-change attribution.
        found={}
        for key,value in self._identifiers(log):
            if value is not None:
                for a in self.groups.get((key,value),()):
                    found.setdefault(raw_ref(a),(a,[]))[1].append(key)
        return tuple((a,tuple(keys)) for a,keys in sorted(found.values(),key=lambda x:x[0].raw.ref.order))


def _directs(candidate,logs_by_id):
    out=[]
    for a in sorted(candidate.signals,key=lambda a:a.signal.anchor.order):
        s=a.signal
        f=s.flags
        if (a.relationship!="symptom" or s.signal_type!="classified_log"
                or not isinstance(f,LogFlags) or f.family!=candidate.family or f.target!=candidate.target):
            continue
        log=logs_by_id.get(s.anchor.event_id)
        # Do not interpret an old derived flag against a different log
        # snapshot. An actual replay removing a code has no classified direct.
        if log is None or log.ref!=s.anchor or classify_log(log,detected_at=s.detected_at)!=s:
            raise ValueError("Direct signal does not match accepted raw log snapshot.")
        out.append((a,log))
    return out


def _conflicts(candidate,directs):
    """Recheck exact recognized raw reports against their actual direct
    anchors, including target or nonconflicting trace and exact timestamp.
    """
    by_ref={a.signal.anchor:(a,log) for a,log in directs}
    result=defaultdict(list)
    for assoc in candidate.raw_context:
        raw=assoc.raw
        if assoc.relationship!="conflicting" or not isinstance(raw,LogObservation):
            continue
        opposite=CONFLICTS.get(exact_code(raw.error_code),())
        trace=exact_trace(raw.trace_id)
        target=_target(raw.context,candidate.family)
        for ref in assoc.related_anchors:
            if ref not in by_ref:
                continue
            a,log=by_ref[ref]
            f=a.signal.flags
            compatible=(target is not None and target==f.target) or (
                trace is not None and trace==f.trace_id and (target is None or f.target is None or target==f.target))
            if (raw.ref.event_at!=ref.event_at or f.normalized_code not in opposite or not compatible):
                continue
            if f.normalized_code=="CONFIG_LOAD_FAILED" and not any(
                    (value:=exact_attribute(raw.context,key)) is not None
                    and value==exact_attribute(log.context,key) for key in ("version","change_ref")):
                continue
            result[ref].append(assoc)
    return result


def _direct_link(a):
    return HypothesisLink(signal_ref(a),"supports",f"Exact error/critical source report: {a.signal.flags.normalized_code}; truth not independently established.")


def _metric_link(a):
    return HypothesisLink(signal_ref(a),"supports",metric_description(a)+
                          "; eligible assigned measurement within ten minutes of the selected direct report.")


def _conflict_links(directs,conflicts):
    links={}
    for a,_ in directs:
        records=conflicts.get(a.signal.anchor,())
        if records:
            direct=_direct_link(a)
            links[direct.evidence]=direct
        for raw in records:
            ref=raw_ref(raw)
            if ref not in links:
                links[ref]=HypothesisLink(ref,"conflicts",
                         "Recognized contemporaneous opposite source report on compatible target or exact trace; neither report is independently verified.")
    return list(links.values())


def evaluate_hypotheses(candidate,logs_by_id):
    """Qualified candidate + same-snapshot raw logs -> deterministic analysis."""
    evidence=CandidateEvidence(candidate)
    limits=list(candidate.limitations)
    identity=evidence.identity
    if not candidate.qualified:
        return HypothesisAnalysis(candidate.core_key,candidate.dataset_id,candidate.service_id,identity,
                                  "insufficient_evidence",INSUFFICIENT,(),(),tuple(limits))
    for assoc in candidate.raw_context:
        if isinstance(assoc.raw,LogObservation) and logs_by_id.get(assoc.raw.ref.event_id)!=assoc.raw:
            raise ValueError("Raw log context does not match accepted log snapshot.")
    directs=_directs(candidate,logs_by_id)
    conflict_map=_conflicts(candidate,directs)
    metrics=_MetricIndex(candidate.signals)
    changes=_ChangeIndex(candidate) if candidate.family=="deployment_config" else None
    hypotheses=[]; abstentions=[]
    for rule in RULES:
        if rule.family!=candidate.family:
            continue
        reports=[(a,log) for a,log in directs if a.signal.flags.normalized_code in rule.codes]
        if not reports:
            continue
        valid=[]
        unmatched=[]
        best=None
        best_score=None
        for a,log in reports:
            matched=changes.has_match(log) if rule.key=="H_CONFIG_CHANGE" else False
            if rule.key=="H_CONFIG_CHANGE" and not matched:
                unmatched.append((a,log))
                continue
            valid.append((a,log))
            strength,ws=metrics.witnesses(rule,a.signal.event_at)
            modalities=("structured_log",)+(("measured_metrics",) if ws else ())+(
                ("matched_change",) if matched else ())
            score=STRENGTHS.index(strength),len(modalities)
            if best is None or score>best_score:
                best=(a,log,strength,ws,matched,modalities)
                best_score=score
        if not valid:
            links=[_direct_link(a) for a,_ in unmatched]+_conflict_links(unmatched,conflict_map)
            # A direct code is only context for an abstained rule.
            links=[replace(l,role="context") if l.role=="supports" else l for l in unique_links(links)]
            abstentions.append(Abstention(rule.key,"No exact compatible preceding version/change_ref match; timing alone is insufficient.",tuple(links)))
            continue
        a,log,strength,ws,has_match,modalities=best
        matched=changes.match(log) if has_match else ()
        links=[_direct_link(a),*(_metric_link(m) for m in ws)]
        for assoc,keys in matched:
            links.append(HypothesisLink(raw_ref(assoc),"supports",
                         f"Exact {' and '.join(keys)} match to the selected diagnostic log; change preceded onset, causation unverified."))
        if not matched:
            # Retain a representative latest preceding change as context, not
            # a supporting modality. Full candidate evidence remains visible.
            preceding=[r for r in candidate.raw_context if r.relationship=="candidate_change"]
            if preceding:
                r=max(preceding,key=lambda r:r.raw.ref.order)
                links.append(HypothesisLink(raw_ref(r),"context","Preceding related change only; no demonstrated causal match."))
        conflicts=_conflict_links(valid,conflict_map)
        rule_limits=list(rule.limitations)
        explanation=f"Source reports {a.signal.flags.normalized_code}."
        if ws:
            explanation+=" Linked measurements: "+"; ".join(metric_description(m) for m in ws)+"."
        if matched:
            explanation+=" Exact change identifier association exists with preceding change evidence."
            if len(matched)>1:
                rule_limits.append("Multiple preceding records match the exact identifier; the particular causal change is not established.")
        if strength=="weak":
            explanation+=" Only limited direct evidence supports this hypothesis."
        if conflicts:
            links.extend(conflicts)
            if strength=="weak":
                # Preserve the actual conflicting and direct evidence for
                # diagnostic actions, but do not expose an unsupported cause.
                abstentions.append(Abstention(rule.key,"Contemporaneous contradictory source evidence demotes weak support to unsupported.",
                                             unique_links(links)))
                continue
            strength=STRENGTHS[STRENGTHS.index(strength)-1]
            explanation+=" Contradictory contemporaneous source evidence reduces strength by one category."
            if strength=="weak":
                explanation+=" Remaining support is limited and source-reported."
            rule_limits.append("Contemporaneous opposite structured reports conflict; neither is established as true.")
        explanation+=" Evidence strength is heuristic, not a probability or a confirmed root cause."
        hypotheses.append(Hypothesis(rule.key,RULE_VERSION,0,rule.summary,explanation,strength,tuple(rule_limits),
                                     unique_links(links),modalities))

    hypotheses=tuple(replace(h,rank=i) for i,h in enumerate(
        sorted(hypotheses,key=lambda h:(-STRENGTHS.index(h.evidence_strength),-len(h.modalities),h.rule_key)),1))
    for h in hypotheses:
        if not h.supports:
            raise ValueError("Hypothesis lacks supporting candidate evidence.")
        for link in h.evidence:
            evidence.require(link.evidence)
    for ab in abstentions:
        for link in ab.evidence:
            evidence.require(link.evidence)
        limits.append(f"{ab.rule_key}: {ab.reason}")
    if not hypotheses:
        limits.append(INSUFFICIENT)
    return HypothesisAnalysis(candidate.core_key,candidate.dataset_id,candidate.service_id,identity,
                              "supported" if hypotheses else "insufficient_evidence",
                              "Defensible cause hypotheses; not confirmed causes." if hypotheses else INSUFFICIENT,
                              hypotheses,tuple(abstentions),tuple(dict.fromkeys(limits)))
