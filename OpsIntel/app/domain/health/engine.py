"""G4.2 pure recorded health: independent of incidents, causes and run state."""
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import datetime
from fractions import Fraction
from statistics import median

from app.domain.correlation.qualification import MetricSignal, REQUEST, near
from app.domain.detection.logs import classify_log
from app.domain.detection.oie import (PAIR_WINDOW, PAIR_US, PROFILES, DB_PROFILE,
    eligibility, evaluate_stream, _adjacent)
from app.domain.telemetry.observations import EventRef, Observation, Stream, finite, instant, ordered_stream

CORE = {"cpu_usage": "gauge", "error_rate": "count_ratio", "response_time": "sample_mean"}
HEALTH_STREAMS = CORE | {DB_PROFILE: "gauge"}
WINDOW = PAIR_WINDOW


def eligible(o: Observation):
    """Shared detector eligibility plus approved health representation/duration."""
    key = o.stream.definition.metric_key
    if not o.stream.canonical or HEALTH_STREAMS.get(key) != o.stream.representation:
        return False, "incompatible_core_representation"
    valid, reason = eligibility(o)
    if not valid:
        return valid, reason
    if o.duration_us is not None and o.duration_us > PAIR_US:
        return False, "interval_too_long"
    return True, None


@dataclass(frozen=True)
class CoreCoverage:
    metric_key: str
    stream_id: int | None
    latest_raw: EventRef | None
    latest_eligible: EventRef | None
    eligible_age_seconds: float | None
    eligible_pair: tuple[EventRef, ...]
    normal_pair: tuple[EventRef, ...]
    reason: str
    baseline_reason: str | None


@dataclass(frozen=True)
class Condition:
    code: str
    level: str
    metric_key: str | None
    anchor_at: datetime
    evidence: tuple[EventRef, ...]
    explanation: str
    confirmed: bool
    baseline: tuple[EventRef, ...] = ()
    baseline_median: float | None = None
    pressure_boundary: float | None = None
    cleared_by: tuple[EventRef, ...] = ()

    @property
    def active(self):
        return not self.cleared_by


@dataclass(frozen=True)
class Recorded:
    status: str
    reason: str
    coverage: tuple[CoreCoverage, ...]
    conditions: tuple[Condition, ...]
    context: tuple[EventRef, ...]

    @property
    def complete_core_coverage(self):
        return len(self.coverage) == len(CORE) and all(c.eligible_pair for c in self.coverage)

    @property
    def complete_normal_coverage(self):
        return len(self.coverage) == len(CORE) and all(c.normal_pair for c in self.coverage)


def _refs(*refs):
    return tuple(sorted(set(refs), key=lambda r: r.order))


def _pair_after(pair, anchor):
    return bool(pair) and all(r.event_at > anchor for r in pair)


def _condition(code, level, key, evidence, explanation, confirmed, **kwargs):
    refs = _refs(*evidence)
    return Condition(code, level, key, max(r.event_at for r in refs), refs, explanation, confirmed, **kwargs)


def _eligible_pair(rows,start):
    if len(rows)<2:
        return ()
    a,b=rows[-2:]
    return (a.ref,b.ref) if a.ref.event_at>=start and eligible(a)[0] and eligible(b)[0] and _adjacent(a,b) else ()


def _normal(stream, rows, start):
    if stream is None:
        return (), "missing_core_stream"
    if not stream.canonical or CORE.get(stream.definition.metric_key) != stream.representation:
        return (), "incompatible_core_representation"
    if not rows:
        return (), "no_observations"
    last = rows[-1]
    if last.ref.event_at < start:
        return (), "stale_observation"
    ok, why = eligible(last)
    if not ok:
        return (), why
    warning = PROFILES[stream.definition.metric_key].warning
    if last.exact_value >= warning:
        return (), "latest_adverse_threshold"
    if len(rows) < 2:
        return (), "insufficient_normal_samples"
    prior = rows[-2]
    if prior.ref.event_at < start:
        return (), "insufficient_fresh_pair"
    ok, why = eligible(prior)
    if not ok:
        return (), why
    if not _adjacent(prior, last):
        return (), "nonadjacent_observations"
    if prior.exact_value >= warning:
        return (), "insufficient_normal_samples"
    return (prior.ref, last.ref), "normal_pair"


def unavailable(reason):
    return Recorded("unknown", reason, tuple(CoreCoverage(k, None, None, None, None, (), (), reason, None)
                    for k in CORE), (), ())


def evaluate(*, streams: tuple[Stream, ...], observations: tuple[Observation, ...],
             logs, context, latest_eligible, event_as_of, record_as_of):
    """Evaluate bounded prior history and actual fresh observations. No writes.

    latest_eligible is separate metadata (one actual eligible observation per
    required core stream, even if older than the computation lookback).
    """
    if event_as_of is None:
        return unavailable("no_telemetry")
    end, record = instant(event_as_of), instant(record_as_of)
    start = end - WINDOW
    def fresh(ref):
        return start <= ref.event_at <= end

    indexed = {s.id: s for s in streams}
    if len(indexed) != len(streams):
        raise ValueError("Duplicate stream identity.")
    by_key = {s.definition.metric_key: s for s in streams}
    if len(by_key) != len(streams):
        raise ValueError("Duplicate metric stream.")
    buckets = defaultdict(list)
    for o in observations:
        if indexed.get(o.stream.id) != o.stream or o.ref.event_at > end:
            raise ValueError("Out-of-scope observation.")
        buckets[o.stream.id].append(o)
    grouped = {s.id: ordered_stream(s, buckets[s.id]) for s in streams}
    conditions = []
    contexts = [ref for ref in context if fresh(ref)]
    evaluations = {}
    harmful = []
    pressure_limits = {}
    for s in streams:
        rows = grouped[s.id]
        key = s.definition.metric_key
        if not s.canonical or HEALTH_STREAMS.get(key) != s.representation:
            contexts.extend(o.ref for o in rows if fresh(o.ref))
            continue
        by_id = {o.ref.event_id: o for o in rows}
        results = evaluate_stream(s, rows, detected_at=record)
        if results:
            evaluations[key] = results[-1]
        for e in results:
            o, f = e.observation, e.flags
            if not fresh(o.ref):
                continue
            if not eligible(o)[0]:
                if e.signal:
                    contexts.append(o.ref)
                continue
            # Confirmation is only a health witness when BOTH adjacent ends
            # are inside the inclusive health window.
            support = e.support if e.support is not None and fresh(e.support) else None
            if f.absolute_candidate is not None:
                confirmed = f.absolute_confirmed if support else None
                critical = confirmed == "critical" and key in REQUEST
                code = "critical_request" if critical else "metric_warning"
                description = (f"{key}: confirmed {confirmed} threshold." if confirmed else
                               f"{key}: single eligible {f.absolute_candidate} threshold observation; unconfirmed.")
                conditions.append(_condition(code, "unhealthy" if critical else "degraded", key,
                    (o.ref, support) if confirmed else (o.ref,), description, bool(confirmed)))
            if key == DB_PROFILE and f.pressure_confirmed and support:
                # Reconstruct exact original baseline from the detector's
                # actual witness IDs, not its lossy display float.
                m = median([by_id[r.event_id].exact_value for r in e.baseline])
                boundary = m + max(Fraction(10), m/2)
                cond = _condition("db_pressure", "degraded", key, (support, o.ref),
                    "Confirmed relative database connection pressure; configured capacity and pool exhaustion are unverified.",
                    True, baseline=e.baseline, baseline_median=finite(m), pressure_boundary=finite(boundary))
                pressure_limits[cond] = boundary
                conditions.append(cond)
            if e.signal:
                m = MetricSignal(e.signal, key)
                if m.harmful:
                    harmful.append(m)
                elif not f.absolute_candidate:
                    contexts.append(o.ref)

    coverage = []
    for key in CORE:
        stream = by_key.get(key)
        rows = grouped[stream.id] if stream else ()
        pair, why = _normal(stream, rows, start)
        recent = latest_eligible.get(key)
        if recent is not None and (stream != recent.stream or not eligible(recent)[0] or recent.ref.event_at > end):
            raise ValueError("Invalid eligible metadata.")
        prev = evaluations.get(key)
        coverage.append(CoreCoverage(key, stream.id if stream else None, rows[-1].ref if rows else None,
            recent.ref if recent else None, (record-recent.ref.event_at).total_seconds() if recent else None,
            _eligible_pair(rows,start), pair, why, prev.flags.baseline_reason if prev else None))
    pairs = {c.metric_key: c.normal_pair for c in coverage}
    db = by_key.get(DB_PROFILE)
    db_rows = grouped[db.id] if db and db.canonical and db.representation == "gauge" else ()

    # Q3: same service, independent harmful canonical metric types. The
    # detector/qualification's shared harmful predicate and radius are reused.
    # Emit each later-anchor witness so early clearing cannot hide newer harm.
    prior = {}
    for m in sorted(harmful, key=lambda m: m.signal.anchor.order):
        for other in prior.values():
            if other.metric_key != m.metric_key and (other.request_impact or m.request_impact) and near(other.signal, m.signal):
                conditions.append(_condition("compound_metric", "degraded", None,
                    (other.signal.anchor, m.signal.anchor), "Independent harmful measured metric types; shared cause unverified.", True))
        prior[m.metric_key] = m

    repeats = defaultdict(lambda: deque(maxlen=3))
    for log in sorted(logs, key=lambda l: l.ref.order):
        if not fresh(log.ref):
            continue
        signal = classify_log(log, detected_at=record)
        if signal is None:
            contexts.append(log.ref)
        elif signal.flags.impact_reported:
            conditions.append(_condition("reported_unavailable", "unhealthy", None,
                (log.ref,), "Source reports service unavailable; no external probe.", False))
        elif signal.signal_type == "classified_log":
            conditions.append(_condition("classified_error", "degraded", None, (log.ref,), signal.explanation, False))
        else:
            contexts.append(log.ref)
            group = repeats[signal.flags.signature]
            group.append(signal)
            if len(group) == 3 and near(group[0],group[-1]) and len({x.anchor.event_id for x in group}) == 3:
                conditions.append(_condition("repeated_errors", "degraded", None,
                    tuple(x.anchor for x in group), "Three distinct same-signature source errors; impact unknown.", True))

    cleared = []
    for c in conditions:
        evidence = ()
        if c.code in ("critical_request","metric_warning"):
            pair = pairs[c.metric_key]
            if _pair_after(pair,c.anchor_at):
                evidence = pair
        elif c.code == "db_pressure":
            if len(db_rows) >= 2:
                a,b = db_rows[-2:]
                if (fresh(a.ref) and fresh(b.ref) and _pair_after((a.ref,b.ref),c.anchor_at)
                        and eligible(a)[0] and eligible(b)[0] and _adjacent(a,b)
                        and max(a.exact_value,b.exact_value) < pressure_limits[c]):
                    evidence = (a.ref,b.ref)
        elif all(_pair_after(pair,c.anchor_at) for pair in pairs.values()):
            evidence = _refs(*(r for pair in pairs.values() for r in pair))
        cleared.append(replace(c,cleared_by=evidence))
    conditions = tuple(sorted(cleared, key=lambda c: (c.anchor_at,c.code,c.metric_key or "",
                                                       tuple(r.order for r in c.evidence))))
    active = [c for c in conditions if c.active]
    if any(c.level == "unhealthy" for c in active):
        status, reason = "unhealthy", "active_critical_request_or_reported_unavailability"
    elif active:
        status, reason = "degraded", "active_adverse_observations"
    elif all(pairs.values()):
        status, reason = "healthy", "all_required_latest_normal_pairs"
    else:
        status, reason = "unknown", "insufficient_fresh_core_evidence"
    return Recorded(status,reason,tuple(coverage),conditions,_refs(*contexts))
