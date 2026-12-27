"""G1.3 scoped deterministic candidate construction, not incident publication.

Signal membership is exclusive. Raw context can be relevant to multiple
investigations but cannot qualify, extend primary continuity or establish cause.
No persisted identity is allocated here; core keys identify one replay only.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.domain.detection.logs import (LogFlags, Target, classify_log, exact_code,
                                       exact_trace, target_from_context)
from app.domain.detection.oie import MetricFlags, Signal, fingerprint
from app.domain.telemetry.observations import EventRef, LogObservation, instant
from .context import ContextEvent, exact_attribute
from .qualification import COMPATIBLE, REQUEST, RADIUS, MetricSignal, Qualification, qualify, near

CORE_GAP=timedelta(minutes=15)
CHANGE_LOOKBACK=timedelta(minutes=30)
SPECIFIC=frozenset(("database","upstream","compute","deployment_config","availability"))
CONFLICTS={
    "DB_POOL_AVAILABLE":frozenset(("DB_POOL_EXHAUSTED",)),
    "DB_CONNECTIVITY_OK":frozenset(("DB_CONNECTION_REFUSED","DB_CONNECTION_TIMEOUT")),
    "UPSTREAM_OK":frozenset(("UPSTREAM_TIMEOUT","UPSTREAM_UNAVAILABLE")),
    "CPU_NOT_THROTTLED":frozenset(("CPU_THROTTLED",)),
    "CONFIG_LOAD_OK":frozenset(("CONFIG_LOAD_FAILED",)),
}


def scope(ref):
    return ref.dataset_id,ref.service_id


def _offset(at, amount):
    # Accepted UTC data may be near the datetime boundary. The correlation
    # window saturates rather than overflowing or silently skipping evidence.
    try:
        return at+amount
    except OverflowError:
        return (datetime.max if amount>timedelta(0) else datetime.min).replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class SignalAssociation:
    signal: Signal
    metric_key: str | None
    relationship: str
    reason: str


@dataclass(frozen=True)
class RawAssociation:
    raw: ContextEvent | LogObservation
    relationship: str
    reason: str
    related_anchors: tuple[EventRef,...] = ()


@dataclass(frozen=True)
class Candidate:
    core_key: str
    dataset_id: int
    service_id: int
    family: str
    target: Target | None
    signature: str | None
    title: str
    started_at: datetime
    last_primary_at: datetime
    last_evidence_at: datetime
    signals: tuple[SignalAssociation,...]
    raw_context: tuple[RawAssociation,...]
    qualification: Qualification
    limitations: tuple[str,...]

    @property
    def primary_anchors(self):
        return tuple(a.signal.anchor for a in self.signals if a.relationship=="symptom")

    @property
    def qualified(self):
        return self.qualification.qualified

    @property
    def severity(self):
        return self.qualification.severity


@dataclass(frozen=True)
class Ambiguity:
    signal: Signal
    competing_count: int
    stage: str
    assigned_core_key: str | None


@dataclass(frozen=True)
class Unassigned:
    signal: Signal
    reason: str


@dataclass(frozen=True)
class CorrelationResult:
    candidates: tuple[Candidate,...]
    unassigned: tuple[Unassigned,...]
    ambiguities: tuple[Ambiguity,...]

    @property
    def qualified(self):
        return tuple(c for c in self.candidates if c.qualified)


@dataclass(eq=False)
class _Core:
    family: str
    target: Target | None
    signature: str | None
    primary: list[SignalAssociation]
    attached: list[SignalAssociation] = field(default_factory=list)
    raw: dict[int,RawAssociation] = field(default_factory=dict)
    ambiguous_attribution: bool = False

    @property
    def first(self):
        return self.primary[0].signal.anchor

    @property
    def last(self):
        return self.primary[-1].signal.anchor

    @property
    def key(self):
        return fingerprint({"correlation":"OIE-1","scope":scope(self.first),
                            "family":self.family,"target":None if self.target is None else self.target.__dict__,
                            "signature":self.signature,"first":self.first.document()})

    def all_signals(self):
        return self.primary+self.attached

    def qualifies(self):
        return qualify(self.family,
                       (MetricSignal(a.signal,a.metric_key) for a in self.all_signals() if a.metric_key is not None),
                       (a.signal for a in self.primary if isinstance(a.signal.flags,LogFlags)))

    def add(self,signal,metric_key,reason):
        self.attached.append(SignalAssociation(signal,metric_key,"context",reason))


def _group(entries, family, target=None, signature=None):
    cores=[]
    for a in sorted(entries,key=lambda a:a.signal.anchor.order):
        if not cores or a.signal.event_at-cores[-1].last.event_at>CORE_GAP:
            cores.append(_Core(family,target,signature,[a]))
        else:
            cores[-1].primary.append(a)
    return cores


class _Index:
    """Scoped core interval lookup. A <=15m continuous core has no holes in
    the union of its +/-10m primary neighbourhoods. Attached evidence never
    affects these intervals. Prefix max permits early exit for disjoint cores.
    """
    def __init__(self,cores):
        groups=defaultdict(list)
        for c in cores:
            groups[scope(c.first)].append(c)
        self.groups={}
        for key,rows in groups.items():
            rows.sort(key=lambda c:(c.first.order,c.family,c.key))
            starts=[]; ends=[]; latest=None
            for c in rows:
                starts.append(c.first.event_at)
                latest=c.last.event_at if latest is None else max(latest,c.last.event_at)
                ends.append(latest)
            self.groups[key]=(rows,starts,ends)

    def near(self,ref):
        rows,starts,ends=self.groups.get(scope(ref),((),(),()))
        idx=bisect_right(starts,_offset(ref.event_at,RADIUS))-1
        while idx>=0 and ref.event_at-ends[idx]<=RADIUS:
            c=rows[idx]
            if ref.event_at-c.last.event_at<=RADIUS:
                yield c
            idx-=1


def _metric_primary(m):
    return SignalAssociation(m.signal,m.metric_key,"symptom","Primary canonical metric symptom")


def _log_primary(s):
    return SignalAssociation(s,None,"symptom","Primary structured log family/signature symptom")


def _explicit_target(context,family):
    # If another controlled target is supplied but is not valid for this
    # family, it is not a scope-wide (targetless) report.
    key=family if family in SPECIFIC else "unclassified_error"
    return target_from_context(context,key) or target_from_context(context,"unclassified_error")


def _trace_compatible(a,b):
    return a is None or b is None or a==b


def _near_primary_logs(core,ref):
    lo=bisect_left(core.primary,_offset(ref.event_at,-RADIUS),key=lambda a:a.signal.event_at)
    hi=bisect_right(core.primary,_offset(ref.event_at,RADIUS),key=lambda a:a.signal.event_at)
    return (a.signal for a in core.primary[lo:hi] if isinstance(a.signal.flags,LogFlags))


def _trace_match(core,log):
    trace=exact_trace(log.trace_id)
    target=_explicit_target(log.context,core.family)
    return bool(trace and any(s.flags.trace_id==trace and _trace_compatible(s.flags.target,target)
                              for s in _near_primary_logs(core,log.ref)))


def _raw_log_association(core,log,source_logs):
    """Conflict precedence; unrelated log text and other diagnostic cores are
    not generic time-only context. A same known target or exact trace is proof
    of compatibility, not proof of the content of the report.
    """
    target=_explicit_target(log.context,core.family)
    trace=exact_trace(log.trace_id)
    conflict_codes=CONFLICTS.get(exact_code(log.error_code),())
    if log.level in ("error","critical") and not conflict_codes:
        return None
    conflict=[]
    related=[]
    for s in _near_primary_logs(core,log.ref):
        f=s.flags
        known=target is not None and target==f.target
        traced=bool(trace and trace==f.trace_id and _trace_compatible(f.target,target))
        if not (known or traced):
            continue
        related.append(s.anchor)
        if s.event_at!=log.ref.event_at or f.normalized_code not in conflict_codes:
            continue
        if f.normalized_code=="CONFIG_LOAD_FAILED":
            direct=source_logs[s.anchor.event_id]
            if not any((value:=exact_attribute(log.context,key)) is not None and
                       value==exact_attribute(direct.context,key) for key in ("version","change_ref")):
                continue
        conflict.append(s.anchor)
    if conflict:
        return RawAssociation(log,"conflicting","Contemporaneous opposite structured source report; truth unverified.",tuple(conflict))
    if related and log.level not in ("error","critical"):
        return RawAssociation(log,"context","Compatible target or exact trace at a nearby primary log; context only.",tuple(related))
    return None


def _associate_raw(cores,contexts,logs,source_logs):
    idx=_Index(cores)
    for log in logs:
        if log.level in ("error","critical") and exact_code(log.error_code) not in CONFLICTS:
            continue
        for c in idx.near(log.ref):
            association=_raw_log_association(c,log,source_logs)
            if association:
                c.raw[log.ref.event_id]=association
    # Changes have a distinct lookback, and after onset only through the
    # latest ASSIGNED SIGNAL (not through other raw context).
    by_scope=defaultdict(list)
    for change in contexts:
        if change.is_change:
            by_scope[scope(change.ref)].append(change)
        elif change.event_type in ("restart","dependency_warning"):
            for c in idx.near(change.ref):
                target=_explicit_target(change.context,c.family)
                if target is None or (c.target is not None and c.target==target):
                    c.raw[change.ref.event_id]=RawAssociation(change,"context","Compatible operational record within primary neighbourhood.")
    for c in cores:
        end=max(a.signal.event_at for a in c.all_signals())
        changes=by_scope.get(scope(c.first),())
        first=bisect_left(changes,_offset(c.first.event_at,-CHANGE_LOOKBACK),key=lambda change:change.ref.event_at)
        last=bisect_right(changes,end,key=lambda change:change.ref.event_at)
        for change in changes[first:last]:
            t=change.ref.event_at
            if t>end or c.first.event_at-t>CHANGE_LOOKBACK:
                continue
            target=_explicit_target(change.context,c.family)
            if target is not None and target!=c.target:
                continue
            if t<c.first.event_at:
                c.raw[change.ref.event_id]=RawAssociation(change,"candidate_change","Preceded onset; causal relation unverified.",(c.first,))
            else:
                c.raw[change.ref.event_id]=RawAssociation(change,"context","Change recorded during assigned evidence window; not a proposed trigger.")


def _title(core,q,name):
    text={
        "database":"database diagnostic evidence",
        "upstream":"upstream dependency report",
        "compute":"compute resource report",
        "deployment_config":"configuration/deployment fault report",
        "availability":"source-reported service unavailability",
        "unclassified_error":"repeated application errors (impact unknown)" if q.qualified else "unclassified application errors",
        "request_impact":"measured request degradation",
        "cpu_pressure":"CPU resource pressure",
        "database_pressure":"relative database connection pressure",
    }[core.family]
    if core.family in SPECIFIC and core.family!="availability" and any(
            a.metric_key in REQUEST and MetricSignal(a.signal,a.metric_key).harmful for a in core.all_signals()):
        text="request degradation with "+text
    return f"{name} — {text}"


def _freeze(core,service_names):
    q=core.qualifies()
    limits=[]
    if core.ambiguous_attribution:
        limits.append("Request impact qualifies independently; competing fault attribution is ambiguous.")
    if core.family=="availability":
        limits.append("Unavailability is source-reported; not independently verified.")
    if core.family=="unclassified_error":
        limits.append("Application error signature only; cause and impact unknown.")
    if core.family in ("database","database_pressure"):
        limits.append("Connection use does not establish configured capacity or pool exhaustion.")
    if not q.qualified:
        limits.append("No approved incident qualification gate met; retain evidence as signals/context.")
    assocs=tuple(sorted(core.all_signals(),key=lambda a:a.signal.anchor.order))
    return Candidate(core.key,*scope(core.first),core.family,core.target,core.signature,
                     _title(core,q,service_names[scope(core.first)]),
                     core.first.event_at,core.last.event_at,max(a.signal.event_at for a in assocs),
                     assocs,tuple(sorted(core.raw.values(),key=lambda a:a.raw.ref.order)),q,tuple(limits))


def correlate(metric_evaluations, logs, contexts, *, service_names, detected_at):
    """Replay immutable evidence; service_names maps (dataset_id,service_id).
    Results are deterministic in input ordering, no data modification or
    lifecycle action. Every emitted signal belongs to at most one candidate.
    """
    detected_at=instant(detected_at)
    seen=set(); stable_keys=set(); metrics=[]; all_signals={}; source_logs={}
    def accepted(ref):
        key=(ref.dataset_id,ref.source_id,ref.external_event_key)
        if ref.event_id in seen or key in stable_keys or scope(ref) not in service_names:
            raise ValueError("Duplicate raw anchor or scope outside accepted input.")
        seen.add(ref.event_id)
        stable_keys.add(key)
    for ev in metric_evaluations:
        accepted(ev.observation.ref)
        s=ev.signal
        if s is None:
            continue
        if (s.anchor!=ev.observation.ref or s.flags!=ev.flags or not isinstance(s.flags,MetricFlags)
                or s.metric_definition_id!=ev.observation.stream.definition_id
                or any(scope(link.ref)!=scope(s.anchor) for link in s.evidence)):
            raise ValueError("Metric signal differs from normalized evaluation.")
        m=MetricSignal(s,ev.observation.stream.definition.metric_key)
        metrics.append(m); all_signals[s.anchor.event_id]=s
    logs=tuple(sorted(logs,key=lambda l:l.ref.order))
    contexts=tuple(sorted(contexts,key=lambda c:c.ref.order))
    specific_groups=defaultdict(list); generic=[]
    for log in logs:
        accepted(log.ref)
        source_logs[log.ref.event_id]=log
        s=classify_log(log,detected_at=detected_at)
        if s is None:
            continue
        all_signals[s.anchor.event_id]=s
        if s.signal_type=="classified_log":
            specific_groups[(*scope(s.anchor),s.flags.family,s.flags.target)].append(_log_primary(s))
        else:
            generic.append(s)
    for context in contexts:
        accepted(context.ref)
    specific=[]
    for (*_,fam,target),entries in specific_groups.items():
        specific.extend(_group(entries,fam,target))
    idx=_Index(specific)
    generic_groups=defaultdict(list)
    assigned={}
    ambiguous={}  # id -> (signal, competing count, stage); no competing membership
    for c in specific:
        for a in c.primary:
            assigned[a.signal.anchor.event_id]=c
    for s in generic:
        matches=[c for c in idx.near(s.anchor) if _trace_match(c,source_logs[s.anchor.event_id])]
        if len(matches)==1:
            c=matches[0]
            c.add(s,None,"Exact trace and nonconflicting target uniquely associate unclassified report.")
            assigned[s.anchor.event_id]=c
        else:
            if len(matches)>1:
                ambiguous[s.anchor.event_id]=(s,len(matches),"trace")
            generic_groups[(*scope(s.anchor),s.flags.signature,s.flags.target)].append(_log_primary(s))
    cores=list(specific)
    for (*_,signature,target),entries in generic_groups.items():
        for c in _group(entries,"unclassified_error",target,signature):
            cores.append(c)
            for a in c.primary:
                assigned[a.signal.anchor.event_id]=c

    metrics.sort(key=lambda m:m.signal.anchor.order)
    # Specific core matching takes priority. Non-harmful metrics cannot
    # create primary cores, but compatible canonical trends may be context.
    blocked=set()
    for m in metrics:
        s=m.signal; ident=s.anchor.event_id
        if not m.harmful:
            continue
        matches=[c for c in idx.near(s.anchor) if m.metric_key in COMPATIBLE[c.family]]
        if len(matches)==1:
            c=matches[0]
            c.add(s,m.metric_key,"Compatible associated metric symptom; correlation is not causation.")
            assigned[ident]=c
        elif len(matches)>1:
            blocked.add(ident)
            ambiguous[ident]=(s,len(matches),"specific_metric")

    # Evaluate competing cores on EXCLUSIVELY assigned evidence before any
    # fallback. Ambiguous request signals cannot create a third incident if
    # any contender qualifies independently.
    qualified_specific={c for c in specific if c.qualifies().qualified}
    request_groups=defaultdict(list)
    eligible_fallback=set()
    for m in metrics:
        ident=m.signal.anchor.event_id
        if ident in assigned or not m.request_impact:
            continue
        if ident in blocked:
            if any(c in qualified_specific and m.metric_key in COMPATIBLE[c.family]
                   for c in idx.near(m.signal.anchor)):
                continue
            eligible_fallback.add(ident)
        request_groups[scope(m.signal.anchor)].append(_metric_primary(m))

    requests=[]
    for entries in request_groups.values():
        for c in _group(entries,"request_impact"):
            has_ambiguous=any(a.signal.anchor.event_id in eligible_fallback for a in c.primary)
            if has_ambiguous and not c.qualifies().qualified:
                # Failed fallback must not bridge independent unclaimed cores.
                requests.extend(_group([a for a in c.primary if a.signal.anchor.event_id not in eligible_fallback],
                                       "request_impact"))
            else:
                c.ambiguous_attribution=has_ambiguous
                requests.append(c)
    for c in requests:
        for a in c.primary:
            assigned[a.signal.anchor.event_id]=c
    cores.extend(requests)

    request_index=_Index(requests)
    remaining=defaultdict(list)
    for m in metrics:
        s=m.signal; ident=s.anchor.event_id
        if ident in assigned or ident in blocked or not m.harmful:
            continue
        if not (m.metric_key=="cpu_usage" or (m.metric_key=="db_connections" and m.flags.pressure_qualified)):
            continue
        matches=list(request_index.near(s.anchor))
        if len(matches)==1:
            c=matches[0]
            c.add(s,m.metric_key,"Compatible resource symptom near unique request-impact core; context, not cause.")
            assigned[ident]=c
        elif len(matches)>1:
            blocked.add(ident)
            ambiguous[ident]=(s,len(matches),"request_resource")
        else:
            family="cpu_pressure" if m.metric_key=="cpu_usage" else "database_pressure"
            remaining[(*scope(s.anchor),family)].append(_metric_primary(m))
    for (*_,family),entries in remaining.items():
        for c in _group(entries,family):
            cores.append(c)
            for a in c.primary:
                assigned[a.signal.anchor.event_id]=c

    idx_all=_Index(cores)
    for m in metrics:
        s=m.signal; ident=s.anchor.event_id
        if ident in assigned or ident in blocked:
            continue
        # Negative and reported-only canonical trends can contextualize a
        # unique compatible core. Custom metrics have no reviewed mapping.
        if m.flags.canonical and not m.harmful and m.metric_key in COMPATIBLE["database"]:
            matches=[c for c in idx_all.near(s.anchor) if m.metric_key in COMPATIBLE[c.family]]
            if len(matches)==1:
                c=matches[0]
                c.add(s,m.metric_key,"Compatible trend context; not independent confirmed impact.")
                assigned[ident]=c
            elif len(matches)>1:
                ambiguous[ident]=(s,len(matches),"trend_context")

    _associate_raw(cores,contexts,logs,source_logs)
    result=tuple(sorted((_freeze(c,service_names) for c in cores),
                        key=lambda c:(c.dataset_id,c.service_id,c.primary_anchors[0].order,c.family,c.core_key)))
    leftovers=tuple(Unassigned(s,"ambiguous_association" if ident in ambiguous else "no_compatible_core")
                    for ident,s in sorted(all_signals.items(),key=lambda x:x[1].anchor.order) if ident not in assigned)
    ambiguities=tuple(Ambiguity(s,n,stage,assigned[ident].key if ident in assigned else None)
                      for ident,(s,n,stage) in sorted(ambiguous.items(),key=lambda x:x[1][0].anchor.order))
    return CorrelationResult(result,leftovers,ambiguities)
