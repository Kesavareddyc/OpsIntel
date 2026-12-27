"""OIE-1 metric detector: pure, deterministic, one signal per raw anchor.

Time of detection is supplied by caller, never inferred from event time.
All threshold tests use exact rational arithmetic over normalized storage
values. Persistence, incident qualification and orchestration are later gates.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from hashlib import sha256
import json
from statistics import median
from collections import deque
from bisect import bisect_left
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .logs import LogFlags

from app.domain.telemetry.observations import EventRef, Observation, Stream, finite, instant, ordered_stream

STRATEGY_VERSION="OIE-1"
DETECTOR_KEY="oie_metric"
HISTORY_LIMIT=30
MIN_HISTORY=10
HISTORY_WINDOW=timedelta(hours=6)
PAIR_WINDOW=timedelta(minutes=10)
PAIR_US=600_000_000
RATIO_MIN=20
MEAN_MIN=10
MAD_MULTIPLIER=Fraction("1.4826")
Z_THRESHOLD=Fraction("3.5")
Z_HIGH=Fraction(6)
DB_PROFILE="db_connections"


@dataclass(frozen=True)
class Profile:
    floor: Fraction
    effect: Fraction
    warning: Fraction | None
    critical: Fraction | None


PROFILES={
    "cpu_usage":Profile(Fraction(2),Fraction(10),Fraction(80),Fraction(90)),
    "error_rate":Profile(Fraction("0.2"),Fraction(2),Fraction(5),Fraction(20)),
    "response_time":Profile(Fraction(20),Fraction(100),Fraction(500),Fraction(2000)),
    "db_connections":Profile(Fraction(2),Fraction(10),None,None),
}
SEVERITIES=("low","medium","high","critical")
LEVELS=(None,"warning","critical")


def configuration():
    return {"history_limit":HISTORY_LIMIT,"min_history":MIN_HISTORY,"history_seconds":21600,
            "pair_seconds":600,"ratio_min":RATIO_MIN,"mean_min":MEAN_MIN,
            "mad_multiplier":str(MAD_MULTIPLIER),"z_threshold":str(Z_THRESHOLD),"z_high":str(Z_HIGH),
            "duration_min": "1/2","duration_max":"2",
            "profiles":{k:{f:None if v is None else str(v) for f,v in p.__dict__.items()} for k,p in PROFILES.items()},
            "db_pressure_median_fraction":"1/2","db_pressure_min":"10"}


def fingerprint(document):
    return sha256(json.dumps(document,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class EvidenceLink:
    ref: EventRef
    role: str
    reason: str


@dataclass(frozen=True)
class MetricFlags:
    representation: str
    eligible: bool
    eligibility_reason: str | None
    baseline_reason: str | None
    baseline_size: int
    mad: float | None
    robust_scale: float | None
    robust_score: float | None
    statistical_level: str | None
    statistical_direction: str | None
    absolute_candidate: str | None
    absolute_confirmed: str | None
    pressure_qualified: bool
    pressure_confirmed: bool
    canonical: bool
    reported_only: bool


@dataclass(frozen=True)
class Signal:
    detector_key: str
    detector_version: str
    signal_type: str
    severity: str
    anchor: EventRef
    detected_at: datetime
    observed_value: float | None
    baseline_value: float | None
    deviation: float | None
    direction: str | None
    metric_definition_id: int | None
    explanation: str
    evidence: tuple[EvidenceLink,...]
    signal_fingerprint: str
    flags: MetricFlags | LogFlags

    @property
    def event_at(self):
        return self.anchor.event_at

    @property
    def dataset_id(self):
        return self.anchor.dataset_id

    @property
    def service_id(self):
        return self.anchor.service_id


@dataclass(frozen=True)
class MetricEvaluation:
    observation: Observation
    observed_value: float | None
    baseline_value: float | None
    deviation: float | None
    direction: str | None
    flags: MetricFlags
    baseline: tuple[EventRef,...]
    support: EventRef | None
    signal: Signal | None


def eligibility(o: Observation):
    value=o.exact_value
    if value is None:
        return False,"zero_denominator"
    if finite(value) is None:
        return False,"numeric_limit"
    if o.stream.representation=="count_ratio" and o.denominator_count<RATIO_MIN:
        return False,"low_request_count"
    if o.stream.representation=="sample_mean" and o.sample_count<MEAN_MIN:
        return False,"low_sample_count"
    return True,None


def _absolute(o, profile, eligible, x):
    if not eligible or profile is None or o.stream.representation=="reported_point" or profile.warning is None:
        return None
    if o.duration_us is not None and o.duration_us>PAIR_US:
        return None
    if x>=profile.critical:
        return "critical"
    return "warning" if x>=profile.warning else None


def _adjacent(previous, current):
    if previous is None:
        return False
    gap=current.ref.event_at-previous.ref.event_at
    if not timedelta(0)<gap<=PAIR_WINDOW:
        return False
    if current.window_start is not None:
        return (previous.ref.event_at==current.window_start and
                previous.duration_us<=PAIR_US and current.duration_us<=PAIR_US)
    return True


def _direction(x):
    return "high" if x>0 else "low" if x<0 else "flat"


def evaluate_stream(stream: Stream, observations, *, detected_at: datetime, confirmation_cutoffs=()):
    # G3.4 recurrence replay only: keep full-history baseline, but a pair
    # cannot confirm a fresh condition across an observed-resolution cutoff.
    cuts=tuple(sorted({instant(t) for t in confirmation_cutoffs}))
    detected_at=instant(detected_at)
    rows=ordered_stream(stream,observations)
    if not rows:
        return ()
    profile=PROFILES.get(stream.definition.metric_key) if stream.canonical else None
    reported=stream.representation=="reported_point"
    history=deque()
    previous=None
    previous_abs=None
    previous_pressure=False
    results=[]
    strategy=configuration()
    for o in rows:
        x=o.exact_value
        eligible,why=eligibility(o)
        while history and o.ref.event_at-history[0][0].ref.event_at>HISTORY_WINDOW:
            history.popleft()
        selected=[]
        if eligible:
            duration=o.duration_us
            for older,old_x in reversed(history):
                if duration is not None and not duration<=2*older.duration_us<=4*duration:
                    continue
                if older.ref.event_at<o.ref.event_at:
                    selected.append((older,old_x))
                    if len(selected)>=HISTORY_LIMIT:
                        break
        baseline_refs=()
        m=mad=scale=effect=z=None
        stat=stat_direction=None
        baseline_reason=why if not eligible else "insufficient_baseline"
        if eligible and len(selected)>=MIN_HISTORY:
            xs=[v for _,v in selected]
            m=median(xs)
            mad=median([abs(v-m) for v in xs])
            effect=x-m
            baseline_reason=None
            if profile is None and not mad:
                baseline_reason="no_metric_profile"
            else:
                scale= MAD_MULTIPLIER*mad
                if profile is not None:
                    scale=max(scale,profile.floor)
                z=effect/scale
                if any(finite(n) is None for n in (m,mad,scale,effect,z)):
                    baseline_reason="numeric_limit"
                elif abs(z)>=Z_THRESHOLD and (profile is None or abs(effect)>=profile.effect):
                    stat="high" if abs(z)>=Z_HIGH else "significant"
                    stat_direction=_direction(effect)
            # Exact IDs of every baseline observation used, oldest to newest.
            baseline_refs=tuple(row.ref for row,_ in reversed(selected))
            if baseline_reason is not None:
                # An unsupported or unrepresentable baseline must not be used
                # to establish statistical evidence or a fictitious z.
                z=None
                if baseline_reason=="numeric_limit":
                    if finite(effect) is None: effect=None
                    if finite(scale) is None: scale=None
                    if finite(mad) is None: mad=None
        absolute=_absolute(o,profile,eligible,x)
        adjacent=_adjacent(previous,o)
        if adjacent and cuts:
            k=bisect_left(cuts,previous.ref.event_at)
            if k<len(cuts) and cuts[k]<o.ref.event_at:
                adjacent=False
        confirmed=None
        pressure=(eligible and not reported and stream.canonical and stream.definition.metric_key==DB_PROFILE
                  and stat is not None and effect is not None and effect>=max(Fraction(10),m/2))
        pressure_confirmed=bool(pressure and adjacent and previous_pressure)
        if absolute is not None and previous_abs is not None and adjacent:
            confirmed=LEVELS[min(LEVELS.index(absolute),LEVELS.index(previous_abs))]
        support=previous.ref if confirmed or pressure_confirmed else None
        flags=MetricFlags(stream.representation,eligible,why,baseline_reason,len(selected),finite(mad),finite(scale),finite(z),
                          stat,stat_direction,absolute,confirmed,bool(pressure),pressure_confirmed,stream.canonical,reported)
        observed=finite(x)
        native=finite(effect)
        direction=_direction(effect) if effect is not None else ("high" if absolute else None)
        signal=None
        if stat or absolute or pressure:
            levels=[]
            if stat:
                if reported:
                    levels.append("medium")
                elif profile is None or stat_direction=="low":
                    levels.append("medium" if stat=="high" else "low")
                else:
                    levels.append("high" if stat=="high" else "medium")
            if absolute:
                levels.append("medium")
            if confirmed:
                levels.append("critical" if confirmed=="critical" else "high")
            if pressure_confirmed:
                levels.append("high")
            severity=max(levels,key=SEVERITIES.index)
            kind=("metric_threshold_confirmed" if confirmed else "metric_threshold_candidate" if absolute
                  else "metric_pressure_confirmed" if pressure_confirmed else "metric_reported_trend" if reported
                  else "metric_deviation")
            evidence=(EvidenceLink(o.ref,"anchor","Observed metric anchor"),)+tuple(
                EvidenceLink(r,"baseline","Eligible preceding baseline sample") for r in baseline_refs)
            if support is not None:
                evidence+=(EvidenceLink(support,"support","Immediately preceding confirming observation"),)
            explanation=(f"Observed {observed!r} {stream.definition.unit}; "
                         f"baseline {finite(m)!r} from {len(selected)} eligible preceding points; "
                         f"score {finite(z)!r}; statistical {stat or 'none'}; "
                         f"absolute candidate {absolute or 'none'}, confirmed {confirmed or 'none'}; "
                         f"relative DB pressure {'confirmed' if pressure_confirmed else 'candidate' if pressure else 'none'}.")
            if baseline_reason:
                explanation+=f" Baseline: {baseline_reason}."
            if reported:
                explanation+=" Reported trend only; request weights unavailable."
            if pressure:
                explanation+=" Relative connection pressure, not evidence of pool capacity or exhaustion."
            if stat_direction=="low" or profile is None:
                explanation+=" Statistical evidence only; no harmful impact inferred."
            if absolute and not confirmed:
                explanation+=" Unconfirmed absolute threshold evidence."
            doc={"detector":DETECTOR_KEY,"version":STRATEGY_VERSION,"configuration":strategy,
                 "definition":stream.definition.identity(),"definition_id":stream.definition_id,"stream_id":stream.id,
                 "evidence":[(e.ref.document(),e.role) for e in evidence],"flags":flags.__dict__,
                 "output":[kind,severity,observed,finite(m),native,direction]}
            signal=Signal(DETECTOR_KEY,STRATEGY_VERSION,kind,severity,o.ref,detected_at,observed,finite(m),native,
                          direction,stream.definition_id,explanation,evidence,fingerprint(doc),flags)
        results.append(MetricEvaluation(o,observed,finite(m),native,direction,flags,baseline_refs,support,signal))
        previous=o
        previous_abs=absolute
        previous_pressure=pressure
        if eligible:
            history.append((o,x))
    return tuple(results)
