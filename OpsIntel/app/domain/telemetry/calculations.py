"""G3.1 shared metric math: exact counts, truthful range coverage/comparison.

Pure domain calculations over an explicit immutable catalog and raw facts.
No incident/health/read DTO, no database mutation.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from .observations import Observation, Stream, finite, instant, micros, ordered_stream

BIN_US=5*60*1_000_000
MIN_COMPARISON_COVERAGE=Fraction(4,5)


@dataclass(frozen=True)
class TimeRange:
    start: datetime
    end: datetime

    def __post_init__(self):
        object.__setattr__(self,"start",instant(self.start))
        object.__setattr__(self,"end",instant(self.end))
        if self.start >= self.end:
            raise ValueError("Range must have positive duration.")

    @property
    def duration_us(self):
        return micros(self.end-self.start)

    def previous(self):
        try:
            return TimeRange(self.start-(self.end-self.start),self.start)
        except OverflowError as exc:
            raise ValueError("Previous range is not representable.") from exc

    def contains(self,o: Observation):
        if o.window_start is None:
            return self.start <= o.ref.event_at < self.end
        return self.start <= o.window_start and o.ref.event_at <= self.end

    @classmethod
    def default(cls, latest: datetime | None):
        if latest is None:
            return None
        try:
            end=instant(latest)+timedelta(microseconds=1)
            return cls(end-timedelta(hours=24),end)
        except OverflowError as exc:
            raise ValueError("Default event range is not representable.") from exc


@dataclass(frozen=True)
class StreamCoverage:
    stream: Stream
    kind: str
    covered: int
    expected: int
    observation_count: int
    contributing_count: int
    first_at: datetime | None
    last_at: datetime | None
    first_window_start: datetime | None
    last_window_end: datetime | None
    numerator_count: int | None
    denominator_count: int | None
    total_value: float | None
    sample_count: int | None
    value: float | None
    reason: str | None
    exact_value: Fraction | None
    exact_total: Fraction | None
    total_reason: str | None

    @property
    def fraction(self):
        return Fraction(self.covered,self.expected)

    @property
    def ratio(self):
        return float(self.fraction)


@dataclass(frozen=True)
class MetricSummary:
    dataset_id: int
    service_ids: tuple[int,...]
    metric_key: str
    window: TimeRange
    unit: str | None
    representation: str | None
    value: float | None
    reason: str | None
    partial: bool
    coverage: tuple[StreamCoverage,...]
    reporting_service_ids: tuple[int,...]
    contributing_stream_ids: tuple[int,...]
    contributing_service_ids: tuple[int,...]
    numerator_count: int | None
    denominator_count: int | None
    total_value: float | None
    sample_count: int | None
    exact_value: Fraction | None
    aggregation: str | None
    total_reason: str | None


@dataclass(frozen=True)
class MetricComparison:
    current: MetricSummary
    previous: MetricSummary | None
    delta: float | None
    unit: str | None
    reason: str | None
    partial: bool


def stream_coverage(stream, observations, window: TimeRange):
    rows=tuple(o for o in ordered_stream(stream,observations) if window.contains(o))
    rep=stream.representation
    values=[o.exact_value for o in rows]
    valid=[(o,v) for o,v in zip(rows,values) if v is not None and finite(v) is not None]
    numeric_invalid=any(v is not None and finite(v) is None for v in values)
    weighted=rep in ("count_ratio","sample_mean")
    if weighted:
        covered=sum(o.duration_us for o in rows)
        expected=window.duration_us
    else:
        expected=(window.duration_us+BIN_US-1)//BIN_US
        covered=len({micros(o.ref.event_at-window.start)//BIN_US for o,_ in valid})
    numerator=denominator=samples=None
    total=None
    exact=None
    reason=None
    if not rows:
        reason="no_data"
    elif numeric_invalid:
        reason="numeric_limit"
    elif rep=="reported_point":
        reason="unavailable_weights"
    elif rep=="count_ratio":
        numerator=sum(o.numerator_count for o in rows)
        denominator=sum(o.denominator_count for o in rows)
        exact=Fraction(100*numerator,denominator) if denominator else None
        reason=None if denominator else "zero_denominator"
    elif rep=="sample_mean":
        total=sum((Fraction(o.total_value) for o in rows),Fraction())
        samples=sum(o.sample_count for o in rows)
        exact=total/samples if samples else None
        reason=None if samples else "zero_denominator"
    elif stream.canonical and stream.definition.metric_key=="db_connections":
        exact=valid[-1][1] if valid else None
        reason=None if valid else "no_data"
    else:
        exact=sum((v for _,v in valid),Fraction())/len(valid) if valid else None
        reason=None if valid else "no_data"
    value=finite(exact)
    if exact is not None and value is None:
        reason="numeric_limit"
        exact=None
    return StreamCoverage(stream,"time" if weighted else "sampling",covered,expected,len(rows),
                          len(valid) if rep!="reported_point" else 0,
                          rows[0].ref.event_at if rows else None,rows[-1].ref.event_at if rows else None,
                          rows[0].window_start if rows and weighted else None,
                          rows[-1].ref.event_at if rows and weighted else None,
                          numerator,denominator,finite(total),samples,value,reason,exact,total,
                          "numeric_limit" if total is not None and finite(total) is None else None)


def summarize(*,dataset_id,service_ids,metric_key,streams,observations,window: TimeRange):
    """Selected service IDs include services lacking configured streams.

    Stream identity is canonical one per service/definition; explicitly reject
    unknown scope and duplicate input, never average incompatible definitions.
    """
    services=tuple(sorted(set(service_ids)))
    configured=tuple(sorted(streams,key=lambda st:st.id))
    if any(st.dataset_id!=dataset_id or st.service_id not in services or
           st.definition.metric_key!=metric_key for st in configured):
        raise ValueError("Metric summary scope mismatch.")
    by_id={st.id:st for st in configured}
    if len(by_id)!=len(configured) or len({st.service_id for st in configured})!=len(configured):
        raise ValueError("Duplicate configured metric stream.")
    grouped={st.id:[] for st in configured}
    seen=set()
    for o in observations:
        if o.stream.id not in by_id or o.stream!=by_id[o.stream.id] or o.ref.event_id in seen:
            raise ValueError("Observation outside requested metric scope or duplicate.")
        seen.add(o.ref.event_id)
        grouped[o.stream.id].append(o)
    cov=tuple(stream_coverage(st,grouped[st.id],window) for st in configured)
    reporting=tuple(sorted(c.stream.service_id for c in cov if c.observation_count))
    contributors=tuple(c for c in cov if c.exact_value is not None)
    definition_ids={tuple(sorted(st.definition.identity().items())) for st in configured}
    canonical_bad=any(st.definition.metric_key in ("cpu_usage","error_rate","response_time","db_connections") and not st.canonical for st in configured)
    reps={st.representation for st in configured if st.representation!="reported_point"}
    representation=next(iter(reps)) if len(reps)==1 else ("reported_point" if configured and not reps else None)
    units={st.definition.unit for st in configured}
    unit=next(iter(units)) if len(units)==1 else None
    exact=None
    reason=None
    numerator=denominator=samples=None
    total=None
    aggregation=None
    if len(definition_ids)>1 or canonical_bad or len(reps)>1:
        reason="incompatible_definition"
        contributors=()
    elif any(c.reason=="numeric_limit" for c in cov):
        reason="numeric_limit"
        contributors=()
    elif not contributors:
        reason=next((r for r in ("unavailable_weights","zero_denominator","no_data")
                     if any(c.reason==r for c in cov)),"no_data")
    elif representation=="count_ratio":
        numerator=sum(c.numerator_count for c in contributors)
        denominator=sum(c.denominator_count for c in contributors)
        exact=Fraction(100*numerator,denominator)
        aggregation="weighted_ratio"
    elif representation=="sample_mean":
        total=sum((c.exact_total for c in contributors),Fraction())
        samples=sum(c.sample_count for c in contributors)
        exact=total/samples
        aggregation="weighted_mean"
    elif metric_key=="db_connections" and len(contributors)>1:
        # Count is per service; do not fabricate fleet pool capacity or average
        # of latest counts. Individual streams remain available.
        reason="unsupported_aggregation"
        contributors=()
    else:
        exact=sum((c.exact_value for c in contributors),Fraction())/len(contributors)
        aggregation="latest_count" if metric_key=="db_connections" else "service_sample_mean"
    value=finite(exact)
    if exact is not None and value is None:
        reason="numeric_limit"
        exact=None
        contributors=()
    partial=(len(contributors)!=len(configured) or len(configured)!=len(services)
             or any(c.fraction<1 for c in cov))
    return MetricSummary(dataset_id,services,metric_key,window,unit,representation,value,reason,partial,cov,reporting,
                         tuple(c.stream.id for c in contributors),tuple(sorted(c.stream.service_id for c in contributors)),
                         numerator,denominator,finite(total),samples,exact,aggregation,
                         "numeric_limit" if total is not None and finite(total) is None else None)


def compare(current: MetricSummary, previous: MetricSummary | None):
    unit="pp" if current.unit=="percent" else current.unit
    partial=current.partial or (previous.partial if previous else True)
    reason=None
    delta=None
    if previous is None:
        reason="no_previous_period"
    elif (current.dataset_id,current.service_ids,current.metric_key)!=(previous.dataset_id,previous.service_ids,previous.metric_key):
        reason="incompatible_scope"
    elif (current.window.start!=previous.window.end or current.window.duration_us!=previous.window.duration_us):
        reason="incompatible_period"
    elif (current.unit,current.representation,tuple(c.stream for c in current.coverage))!=(
            previous.unit,previous.representation,tuple(c.stream for c in previous.coverage)):
        reason="incompatible_definition"
    elif current.exact_value is None or previous.exact_value is None:
        reason=current.reason or previous.reason or "no_data"
    elif set(current.contributing_stream_ids)!=set(previous.contributing_stream_ids):
        reason="different_contributors"
    elif any(c.fraction<MIN_COMPARISON_COVERAGE for c in current.coverage+previous.coverage):
        reason="insufficient_coverage"
    else:
        delta=finite(current.exact_value-previous.exact_value)
        if delta is None:
            reason="numeric_limit"
    return MetricComparison(current,previous,delta,unit,reason,partial)
