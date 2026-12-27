"""Immutable detector/read-math inputs from accepted, scoped telemetry.

Only normalized persisted values are used; no inference from raw text, no DB
access. Corrupt/mixed snapshots fail rather than silently dropping history.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from math import isfinite

from .metrics import Definition, CANONICAL_BY_KEY, SEMANTICS
from app.domain.ingestion.validation import FrozenObject, MAX_I64


def instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("An explicit aware event time is required.")
    return value.astimezone(timezone.utc)


def micros(span: timedelta) -> int:
    return (span.days * 86400 + span.seconds) * 1_000_000 + span.microseconds


def finite(value: Fraction | None) -> float | None:
    """Finite binary64 public/storage projection; exact arithmetic stays internal."""
    if value is None:
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not isfinite(number) or (number == 0.0 and value != 0):
        return None
    return number


@dataclass(frozen=True)
class EventRef:
    dataset_id: int
    service_id: int
    source_id: int
    event_id: int
    external_event_key: str
    event_at: datetime
    content_digest: str

    def __post_init__(self):
        if any(type(i) is not int or not 1 <= i <= MAX_I64
               for i in (self.dataset_id, self.service_id, self.source_id, self.event_id)):
            raise ValueError("Invalid persisted identity.")
        if not self.external_event_key or not self.content_digest:
            raise ValueError("Missing raw event identity.")
        object.__setattr__(self, "event_at", instant(self.event_at))

    @property
    def order(self):
        return self.event_at, self.external_event_key, self.source_id, self.event_id

    def document(self):
        return (self.dataset_id, self.service_id, self.source_id, self.event_id,
                self.external_event_key, self.event_at.isoformat(), self.content_digest)


@dataclass(frozen=True)
class Stream:
    dataset_id: int
    service_id: int
    source_id: int
    id: int
    definition_id: int
    definition: Definition
    representation: str

    def __post_init__(self):
        if any(type(i) is not int or not 1 <= i <= MAX_I64
               for i in (self.dataset_id, self.service_id, self.source_id, self.id, self.definition_id)):
            raise ValueError("Invalid stream identity.")
        if self.representation not in SEMANTICS.get(self.definition.semantic_kind, ()):
            raise ValueError("Incompatible stream representation.")
        if self.definition.semantic_kind in ("mean_duration", "count_ratio") and self.definition.unit != {
                "mean_duration":"ms", "count_ratio":"percent"}[self.definition.semantic_kind]:
            raise ValueError("Incompatible metric unit.")

    @property
    def canonical(self):
        canonical = CANONICAL_BY_KEY.get(self.definition.metric_key)
        return canonical is not None and canonical.identity() == self.definition.identity()


@dataclass(frozen=True)
class Observation:
    ref: EventRef
    stream: Stream
    window_start: datetime | None = None
    scalar_value: float | None = None
    numerator_count: int | None = None
    denominator_count: int | None = None
    total_value: float | None = None
    sample_count: int | None = None

    def __post_init__(self):
        a, b = self.ref, self.stream
        if (a.dataset_id, a.service_id, a.source_id) != (b.dataset_id, b.service_id, b.source_id):
            raise ValueError("Observation scope differs from stream.")
        if self.window_start is not None:
            object.__setattr__(self, "window_start", instant(self.window_start))
        fields = dict(window_start=self.window_start, scalar_value=self.scalar_value,
                      numerator_count=self.numerator_count, denominator_count=self.denominator_count,
                      total_value=self.total_value, sample_count=self.sample_count)
        required = {"gauge":{"scalar_value"}, "reported_point":{"scalar_value"},
                    "count_ratio":{"window_start","numerator_count","denominator_count"},
                    "sample_mean":{"window_start","total_value","sample_count"}}[b.representation]
        if {k for k,v in fields.items() if v is not None} != required:
            raise ValueError("Invalid normalized observation shape.")
        for n in (self.numerator_count,self.denominator_count,self.sample_count):
            if n is not None and (type(n) is not int or not 0 <= n <= MAX_I64):
                raise ValueError("Invalid normalized count.")
        for n in (self.scalar_value,self.total_value):
            if n is not None and (type(n) not in (float,int) or not isfinite(n)):
                raise ValueError("Invalid finite scalar.")
        if self.window_start is not None and self.window_start >= a.event_at:
            raise ValueError("Invalid interval.")
        if self.numerator_count is not None and self.numerator_count > self.denominator_count:
            raise ValueError("Invalid rate counts.")
        if self.total_value is not None and (self.total_value < 0 or (not self.sample_count and self.total_value != 0)):
            raise ValueError("Invalid duration total.")
        x = self.scalar_value
        if x is not None:
            if (b.definition.semantic_kind=="count_ratio" or (b.canonical and b.definition.metric_key=="cpu_usage")) and not 0 <= x <= 100:
                raise ValueError("Invalid percentage.")
            if b.definition.semantic_kind=="mean_duration" and x < 0:
                raise ValueError("Invalid duration.")
            if b.canonical and b.definition.metric_key=="db_connections" and (x < 0 or int(x)!=x):
                raise ValueError("Invalid connection count.")

    @property
    def duration_us(self):
        return None if self.window_start is None else micros(self.ref.event_at-self.window_start)

    @property
    def exact_value(self) -> Fraction | None:
        if self.scalar_value is not None:
            return Fraction(self.scalar_value)
        if self.stream.representation=="count_ratio":
            return Fraction(100*self.numerator_count,self.denominator_count) if self.denominator_count else None
        return Fraction(self.total_value)/self.sample_count if self.sample_count else None

    @property
    def value(self):
        return finite(self.exact_value)


@dataclass(frozen=True)
class LogObservation:
    ref: EventRef
    level: str
    message: str
    error_code: str | None = None
    trace_id: str | None = None
    context: FrozenObject | None = None


def ordered_stream(stream: Stream, observations):
    """Reject duplicate, overlapping or wrong-stream accepted data before math."""
    rows=tuple(sorted(observations,key=lambda o:o.ref.order))
    ids=set()
    previous=None
    for o in rows:
        if o.stream != stream or o.ref.event_id in ids:
            raise ValueError("Mixed stream or duplicate event.")
        ids.add(o.ref.event_id)
        if previous is not None:
            if o.ref.event_at <= previous.ref.event_at:
                raise ValueError("Duplicate stream slot.")
            if o.window_start is not None and o.window_start < previous.ref.event_at:
                raise ValueError("Overlapping stream intervals.")
        previous=o
    return rows
