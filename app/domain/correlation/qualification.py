"""Approved Q1–Q6 and episode severity, independent from cause and workflow."""
from dataclasses import dataclass
from datetime import timedelta

from app.domain.detection.oie import Signal

RADIUS = timedelta(minutes=10)
REQUEST = frozenset(("error_rate", "response_time"))
COMPATIBLE = {
    "database": frozenset(("db_connections", "error_rate", "response_time", "cpu_usage")),
    "upstream": REQUEST,
    "compute": REQUEST | {"cpu_usage"},
    "deployment_config": REQUEST,
    "availability": REQUEST,
    "unclassified_error": frozenset(),
    "request_impact": REQUEST | {"cpu_usage", "db_connections"},
    "cpu_pressure": frozenset(("cpu_usage",)),
    "database_pressure": frozenset(("db_connections",)),
}


@dataclass(frozen=True)
class MetricSignal:
    signal: Signal
    metric_key: str

    @property
    def flags(self):
        return self.signal.flags

    @property
    def harmful(self):
        f = self.flags
        return (self.metric_key in COMPATIBLE["database"] and f.canonical and f.eligible
                and not f.reported_only
                and (f.absolute_candidate is not None or f.statistical_direction == "high"))

    @property
    def request_impact(self):
        return self.harmful and self.metric_key in REQUEST


@dataclass(frozen=True)
class Witness:
    gate: str
    signals: tuple[Signal, ...]


@dataclass(frozen=True)
class Qualification:
    witnesses: tuple[Witness, ...]
    severity: str | None

    @property
    def qualified(self):
        return bool(self.witnesses)

    @property
    def gates(self):
        return tuple(w.gate for w in self.witnesses)


def diagnostic(family, metric):
    if not metric.harmful or metric.metric_key not in COMPATIBLE[family]:
        return False
    if family == "database":
        return (metric.metric_key in REQUEST or
                (metric.metric_key == "db_connections" and metric.flags.pressure_qualified))
    return True


def near(a, b):
    return abs(a.event_at - b.event_at) <= RADIUS


def repeat_witness(logs, key):
    # Each sorted distinct accepted anchor appears once; it is enough to
    # retain the first exact three-event window for each qualifying gate.
    prior = {}
    for s in logs:
        group = prior.setdefault(key(s), [])
        group.append(s)
        if len(group) > 3:
            del group[0]
        if len(group) == 3 and near(group[0], group[-1]):
            return tuple(group)
    return ()


def qualify(family, metrics, primary_logs):
    """Inputs are assigned signals only; never raw context or inferred cause."""
    ms = sorted((m for m in metrics if m.harmful), key=lambda m: m.signal.anchor.order)
    logs = sorted(primary_logs, key=lambda s:s.anchor.order)
    witnesses = []

    def add(gate, signals):
        if signals:
            witnesses.append(Witness(gate, tuple(signals)))

    confirmed = [m for m in ms if m.flags.absolute_confirmed is not None]
    request = [m for m in confirmed if m.metric_key in REQUEST]
    cpu = [m for m in confirmed if m.metric_key == "cpu_usage"]
    best = lambda rows: max(rows, key=lambda m: m.flags.absolute_confirmed == "critical")
    if confirmed:
        add("Q1",(best(confirmed).signal,))
    outage = next((s for s in logs if s.flags.impact_reported),None)
    add("Q2",(outage,) if outage else ())

    # Sliding latest point per canonical type, sufficient for an inclusive
    # time-radius witness without a quadratic pair search.
    prior = {}
    pair = ()
    for m in ms:
        for other in prior.values():
            if (other.metric_key != m.metric_key and near(other.signal,m.signal)
                    and (other.request_impact or m.request_impact)):
                pair=(other.signal,m.signal)
                break
        if pair:
            break
        prior[m.metric_key]=m
    add("Q3",pair)

    specific = [s for s in logs if s.signal_type == "classified_log"]
    # Merge the two sorted timelines. Only an independently eligible
    # diagnostic metric, not contextual CPU on a DB core, may qualify Q4.
    ds = [m.signal for m in ms if diagnostic(family,m)]
    i=j=0
    corroboration=()
    while i < len(specific) and j < len(ds):
        a,b=specific[i],ds[j]
        if near(a,b):
            corroboration=(a,b)
            break
        if a.event_at < b.event_at:
            i+=1
        else:
            j+=1
    add("Q4",corroboration or repeat_witness(specific,lambda s:(s.flags.family,s.flags.target,s.flags.normalized_code)))
    pressure=next((m for m in ms if m.metric_key=="db_connections" and m.flags.pressure_confirmed),None)
    add("Q5",(pressure.signal,) if pressure else ())
    add("Q6",repeat_witness([s for s in logs if s.signal_type=="unclassified_error"],
                             lambda s:s.flags.signature))

    if not witnesses:
        severity=None
    elif any(m.flags.absolute_confirmed=="critical" for m in request) or (outage and request):
        severity="critical"
    elif request or outage or any(m.flags.absolute_confirmed=="critical" for m in cpu):
        severity="high"
    elif cpu or any(w.gate in ("Q3","Q4","Q5") for w in witnesses):
        severity="medium"
    else:
        severity="low"
    return Qualification(tuple(witnesses),severity)
