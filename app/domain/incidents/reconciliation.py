"""G3.4 pure event-time reconciliation, without lifecycle transitions.

Primary anchors, never a signal's mutable baseline fingerprint, own identity.
A resolved incident's reviewed revision fixes an immutable cutoff.
"""
from collections import defaultdict
from dataclasses import dataclass, replace

from app.domain.correlation.engine import CORE_GAP, SPECIFIC, correlate
from app.domain.correlation.qualification import REQUEST
from app.domain.detection.logs import classify_log
from app.domain.detection.oie import fingerprint
from app.domain.telemetry.observations import LogObservation
from app.domain.hypotheses.engine import evaluate_hypotheses
from app.domain.recommendations.engine import recommend


@dataclass(frozen=True)
class History:
    incident: dict
    latest: dict
    qualified: dict
    anchors: frozenset
    last_anchors: frozenset
    family: str
    target: object
    signature: str | None
    cutoff: object = None
    reviewed_input_revision: int | None = None
    latest_record_at: object = None
    assigned_anchors: frozenset = frozenset()

    @property
    def id(self):
        return self.incident["id"]

    @property
    def scope(self):
        return self.incident["dataset_id"], self.incident["service_id"]


@dataclass(frozen=True)
class PreparedCase:
    candidate: object
    analysis: object
    recommendations: tuple


@dataclass(frozen=True)
class Reconciliation:
    # (investigation, existing incident or None, recurrent parent or None)
    publish: tuple
    withdraw: tuple
    conflicts: tuple
    suppressed: int


def primary(c):
    return frozenset(r.event_id for r in c.primary_anchors)


def kind(c):
    return c.family, c.target, c.signature


def same_kind(c, h):
    return kind(c) == (h.family, h.target, h.signature)


def scope(c):
    return c.dataset_id, c.service_id


def promotion(c, h):
    if h.family != "request_impact" or c.family not in SPECIFIC:
        return False
    related = {a.signal.anchor.event_id for a in c.signals
               if a.relationship == "context" and a.metric_key in REQUEST}
    return bool(h.last_anchors) and h.last_anchors <= related


def overlap(c, h):
    return scope(c) == h.scope and (bool(primary(c) & h.anchors) or promotion(c, h))


def touches(c, h):
    # Context takeover without the authorized promotion is disputed,
    # not an identity match or a reason to withdraw the old episode.
    return scope(c) == h.scope and any(a.signal.anchor.event_id in h.anchors for a in c.signals)


def near_history(c, h):
    # No overlap plus same known target in the old event-time neighbourhood:
    # never invent identity when late baseline changes remove old anchors.
    if scope(c) != h.scope or not same_kind(c, h) or h.target is None:
        return False
    return (c.started_at - h.qualified["last_evidence_at"] <= CORE_GAP
            and h.qualified["started_at"] - c.last_primary_at <= CORE_GAP)


def identify_history(primary_ids, logs, observations, detected_at):
    """Recover typed family/target from immutable raw primary membership."""
    log_flags = [classify_log(logs[i], detected_at=detected_at).flags
                 for i in sorted(primary_ids) if i in logs]
    if log_flags:
        identities = {(f.family, f.target, f.signature if f.family == "unclassified_error" else None)
                      for f in log_flags}
        if len(identities) != 1 or len(log_flags) != len(primary_ids):
            raise ValueError("Historical primary membership has incompatible identities.")
        return next(iter(identities))
    keys = {observations[i].stream.definition.metric_key for i in primary_ids}
    if keys and keys <= REQUEST:
        return "request_impact", None, None
    if keys == {"cpu_usage"}:
        return "cpu_pressure", None, None
    if keys == {"db_connections"}:
        return "database_pressure", None, None
    raise ValueError("Historical primary membership cannot be identified.")


def partition(c, cutoffs, evaluations, fresh_evaluations, logs, names, detected_at):
    """Replay only members of this originally exclusive core in each slice.

    Full-history baselines remain factual provenance. A signal whose required
    confirming sample crosses a resolution boundary cannot initiate a fresh
    case as confirmed evidence. It remains globally stored as a signal.
    Recorrelation of the remainder permits independent general request impact
    when no new specific report exists; no signal borrowed from another core.
    """
    raw_logs = {a.raw.ref.event_id: a.raw for a in c.raw_context
                if isinstance(a.raw, LogObservation) and a.raw.level not in ("error", "critical")}
    contexts = tuple(a.raw for a in c.raw_context if not isinstance(a.raw, LogObservation))
    for a in c.signals:
        ident = a.signal.anchor.event_id
        if ident in logs:
            raw_logs[ident] = logs[ident]
    boundaries = [None, *cutoffs, None]
    for lo, hi in zip(boundaries, boundaries[1:]):
        def inside(at):
            return (lo is None or at > lo) and (hi is None or at <= hi)
        ms = []
        for a in c.signals:
            s = a.signal
            if s.anchor.event_id not in evaluations or not inside(s.event_at):
                continue
            if lo is not None and any(e.role == "support" and e.ref.event_at <= lo for e in s.evidence):
                projected = fresh_evaluations[s.anchor.event_id]
                if projected.support is not None and projected.support.event_at <= lo:
                    raise ValueError("Fresh confirmation crosses the reviewed cutoff.")
                ms.append(projected)
            else:
                ms.append(evaluations[s.anchor.event_id])
        ls = [l for l in raw_logs.values() if inside(l.ref.event_at)]
        # Earlier changes can contextualize the fresh onset, but reports
        # from outside this slice cannot qualify or contradict it.
        cs = [v for v in contexts if hi is None or v.ref.event_at <= hi]
        result = correlate(ms, ls, cs, service_names=names, detected_at=detected_at)
        parts = []
        for part in result.candidates:
            refs = {a.signal.anchor for a in part.signals}
            # Error-level opposite reports can themselves be independent
            # signals. Retain their already-proven raw conflicting association,
            # never reclassify/assign another core's raw context as primary.
            added = [replace(a, related_anchors=tuple(r for r in a.related_anchors if r in refs))
                     for a in c.raw_context if isinstance(a.raw, LogObservation)
                     and a.raw.level in ("error", "critical") and a.relationship == "conflicting"
                     and inside(a.raw.ref.event_at) and refs.intersection(a.related_anchors)
                     and a.raw.ref not in {b.raw.ref for b in part.raw_context}]
            parts.append(replace(part, raw_context=tuple(sorted((*part.raw_context, *added),
                                                                 key=lambda a: a.raw.ref.order))))
        yield lo, tuple(parts)


def _fresh(c, h, revisions):
    # A new fact must actually qualify, not merely be extra context. The
    # gate witnesses select representative evidence, while a later new
    # primary can be independently qualifying in the same fresh cluster.
    used = {a.event_id for a in c.primary_anchors}
    used.update(e.ref.event_id for w in c.qualification.witnesses for s in w.signals
                for e in s.evidence if e.role in ("anchor", "support"))
    return any(revisions[i] > h.reviewed_input_revision for i in used)


def reconcile(correlation, histories, evaluations, logs, names, revisions, *, detected_at, fresh_evaluations=None):
    by_anchor = defaultdict(dict)
    by_kind = defaultdict(list)
    for h in histories:
        by_kind[(h.scope,(h.family,h.target,h.signature))].append(h)
        for anchor in h.anchors:
            by_anchor[(h.scope,anchor)][h.id]=h

    def touching(c):
        found={}
        for a in c.signals:
            found.update(by_anchor[(scope(c),a.signal.anchor.event_id)])
        return tuple(found[i] for i in sorted(found))
    fragments = []
    blocked = set()
    suppressed = 0
    # Partition on durable observed cutoffs, including earlier resolved
    # cases when a newer recurrent case is already part of this replay core.
    for c in correlation.candidates:
        hits = touching(c)
        resolved = sorted((h for h in hits if h.cutoff is not None), key=lambda h: (h.cutoff, h.id))
        if not resolved or c.last_evidence_at <= resolved[0].cutoff:
            fragments.append((c, None))
            continue
        if len({h.cutoff for h in resolved}) != len(resolved):
            blocked.update(h.id for h in hits)
            suppressed += 1
            continue
        for lo, cases in partition(c, [h.cutoff for h in resolved], evaluations, fresh_evaluations or {}, logs, names, detected_at):
            parent = next((h for h in resolved if h.cutoff == lo), None)
            for part in cases:
                # Carry the full replay's ambiguity limitation if applicable.
                if any("ambiguous" in lim for lim in c.limitations):
                    part = replace(part, limitations=tuple(dict.fromkeys(part.limitations + c.limitations)))
                fragments.append((part, parent))
    # Match exact primary overlaps or the explicitly authorized general to
    # specific promotion. Every candidate and incident may match at most one.
    matches = []
    inverse = defaultdict(list)
    for i, (c, parent) in enumerate(fragments):
        candidates = []
        incompatible = []
        for h in touching(c):
            if overlap(c, h):
                if same_kind(c, h) or promotion(c, h):
                    # Resolved old case can never acquire post-cutoff primary.
                    if h.cutoff is not None and any(a.event_at > h.cutoff for a in c.primary_anchors):
                        incompatible.append(h)
                    else:
                        candidates.append(h)
                else:
                    incompatible.append(h)
            elif touches(c,h):
                incompatible.append(h)
        matches.append(candidates)
        for h in candidates + incompatible:
            inverse[h.id].append(i)
        if incompatible or len(candidates) > 1:
            blocked.update(h.id for h in candidates + incompatible)
    for ident, indexes in inverse.items():
        if len(indexes) > 1:
            blocked.add(ident)
    # A replacement with no stable overlap in an overlapping known-target
    # neighbourhood is disputed only when the prior has no surviving match.
    disputed = set()
    unmatched_by_kind=defaultdict(list)
    for h in histories:
        if not inverse[h.id] and h.target is not None:
            unmatched_by_kind[(h.scope,(h.family,h.target,h.signature))].append(h)
    for i, (c, _) in enumerate(fragments):
        for h in unmatched_by_kind[(scope(c),kind(c))]:
            if near_history(c, h):
                blocked.add(h.id)
                disputed.add(i)
    # Ambiguous correlation may have stripped primary evidence from the old
    # case; never withdraw it just because attribution was unresolved.
    ambiguous_ids = {a.signal.anchor.event_id for a in correlation.ambiguities}
    ambiguous_scope=defaultdict(list)
    for a in correlation.ambiguities:
        ambiguous_scope[(a.signal.dataset_id,a.signal.service_id)].append(a.signal.event_at)
    for h in histories:
        if inverse[h.id] and all(fragments[i][0].qualified for i in inverse[h.id]):
            continue
        # Even a newly accepted ambiguous association can be relevant to a
        # formerly qualifying episode. Do not withdraw while attribution
        # in that event neighbourhood remains disputed.
        if ((h.anchors | h.assigned_anchors) & ambiguous_ids or any(
                at-h.qualified["last_evidence_at"]<=CORE_GAP and
                h.qualified["started_at"]-at<=CORE_GAP for at in ambiguous_scope[h.scope])):
            blocked.add(h.id)
    # Transitive propagation through match edges prevents speculative split/
    # merge in a many-to-many connected component.
    changed = True
    while changed:
        prev = len(blocked)
        for ident in tuple(blocked):
            disputed.update(inverse[ident])
        for i in disputed:
            blocked.update(h.id for h in matches[i])
        changed = len(blocked) != prev
    publish, withdraw = [], []
    matched = set()
    for i, (c, parent) in enumerate(fragments):
        if i in disputed or any(h.id in blocked for h in matches[i]):
            suppressed += 1
            continue
        h = matches[i][0] if len(matches[i]) == 1 else None
        if h:
            matched.add(h.id)
        if not c.qualified:
            if h:
                withdraw.append(h)
            continue
        if h is None and parent and not _fresh(c, parent, revisions):
            suppressed += 1
            continue
        # Independently separated compatible episodes can also be new
        # recurrences. Keep the latest unambiguous prior resolved case; never
        # relabel an already-open incident that preceded that resolution.
        if parent is None:
            earlier = [old for old in by_kind[(scope(c),kind(c))] if old.cutoff is not None
                       and old.cutoff < c.started_at and same_kind(c, old)
                       and c.started_at - old.cutoff > CORE_GAP
                       and (h is None or h.incident["opened_at"] >= old.incident["resolved_at"])]
            earlier.sort(key=lambda old: (old.cutoff,old.id),reverse=True)
            if earlier and (len(earlier)==1 or earlier[0].cutoff != earlier[1].cutoff):
                parent=earlier[0]
        if parent:
            c = replace(c, limitations=tuple(dict.fromkeys(c.limitations + (
                "Continuing/recurrent condition after resolution: event-time evidence beyond the reviewed cutoff, not operator wall time.",))))
        elif any(old.cutoff is not None and c.last_evidence_at < old.cutoff
                 and same_kind(c,old) and not overlap(c,old)
                 and (h is None or h.incident["opened_at"] >= old.incident["resolved_at"])
                 and any(revisions[r.event_id] > old.reviewed_input_revision for r in c.primary_anchors)
                 for old in by_kind[(scope(c),kind(c))]):
            c = replace(c, limitations=tuple(dict.fromkeys(c.limitations + (
                "Delayed detection of a separate historical event-time episode; not a claim of current outage.",))))
        analysis = evaluate_hypotheses(c, logs)
        publish.append((PreparedCase(c, analysis, recommend(c, analysis)), h, parent))
    withdraw.extend(h for h in histories if h.id not in matched and h.id not in blocked)
    return Reconciliation(tuple(publish), tuple(withdraw), tuple(sorted(blocked)), suppressed)


def episode_key(c, parent):
    if parent is None:
        return c.core_key
    return fingerprint({"version": "OIE-1", "recurrence_of": parent.id,
                        "scope": scope(c), "first": c.primary_anchors[0].document(),
                        "core": c.core_key})
