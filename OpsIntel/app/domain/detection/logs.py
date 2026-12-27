"""Exact structured diagnostic-code classification, never free-text inference."""
from dataclasses import dataclass
from hashlib import sha256
import re

from app.domain.ingestion.validation import has_control
from app.domain.telemetry.observations import LogObservation, instant
from .oie import EvidenceLink, Signal, STRATEGY_VERSION, fingerprint

DETECTOR_KEY="oie_log"
RULES={
    "DB_POOL_EXHAUSTED":("database","Source reports connection pool exhaustion"),
    "DB_CONNECTION_TIMEOUT":("database","Source reports timed-out DB connection"),
    "DB_CONNECTION_REFUSED":("database","Source reports refused DB connection"),
    "UPSTREAM_TIMEOUT":("upstream","Source reports upstream timeout"),
    "UPSTREAM_UNAVAILABLE":("upstream","Source reports upstream unavailability"),
    "CPU_THROTTLED":("compute","Source reports CPU throttling"),
    "OUT_OF_MEMORY":("compute","Source reports out-of-memory failure"),
    "CONFIG_LOAD_FAILED":("deployment_config","Source reports configuration load failure"),
    "DEPLOYMENT_FAILED":("deployment_config","Source reports deployment failure"),
    "SERVICE_UNAVAILABLE":("availability","Source reports service unavailability"),
}
TARGET_FIELDS={
    "database":("dependency","pool","component"),
    "upstream":("dependency","component"),
    "compute":("component",),
    "deployment_config":("component",),
    "availability":("component",),
    "unclassified_error":("dependency","pool","component"),
}
# Optional controlled identifiers are conservative ASCII tokens. Do not turn
# prose/nested objects/Unicode lookalikes into specific diagnostic targets.
IDENTIFIER=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}\Z",re.ASCII)


@dataclass(frozen=True)
class Target:
    field: str
    value: str


@dataclass(frozen=True)
class LogFlags:
    normalized_code: str | None
    family: str
    target: Target | None
    trace_id: str | None
    signature: str
    impact_reported: bool


def target_from_context(context,family):
    """Same controlled identifier normalization for signal and raw context."""
    ctx=context.mapping() if context is not None else {}
    for key in TARGET_FIELDS[family]:
        raw=ctx.get(key)
        if type(raw) is str and not has_control(raw) and IDENTIFIER.fullmatch(raw.strip()):
            return Target(key,raw.strip().lower())
    return None


def exact_code(raw):
    """Only safe ASCII structured codes participate in exact diagnostic rules."""
    stripped=raw.strip() if raw else ""
    return stripped.upper() if stripped and stripped.isascii() and not has_control(raw) else None


def exact_trace(trace):
    return trace if trace and trace==trace.strip() and not has_control(trace) else None


def classify_log(log: LogObservation, *, detected_at):
    if log.level not in ("error","critical"):
        return None
    raw=log.error_code
    stripped=raw.strip() if raw else ""
    code=stripped.upper() if stripped else None
    rule=RULES.get(exact_code(raw))
    family,meaning=rule if rule else ("unclassified_error","Application error; cause and impact unknown")
    target=target_from_context(log.context,family)
    trace=exact_trace(log.trace_id)
    signature=fingerprint({"code":code,"message_digest":None if code else sha256(log.message.strip().encode()).hexdigest(),
                           "target":None if target is None else target.__dict__})
    flags=LogFlags(code,family,target,trace,signature,bool(rule and code=="SERVICE_UNAVAILABLE"))
    kind="classified_log" if rule else "unclassified_error"
    severity="high" if rule else "medium"
    explanation=meaning+". Source report, not verified root cause or measured service impact."
    if target is None:
        explanation+=" Target unknown."
    evidence=(EvidenceLink(log.ref,"anchor","Exact structured log anchor"),)
    doc={"detector":DETECTOR_KEY,"version":STRATEGY_VERSION,
         "configuration":{"rules":RULES,"target_fields":TARGET_FIELDS,"target_pattern":IDENTIFIER.pattern},
         "anchor":log.ref.document(),"flags":{**flags.__dict__,"target":None if target is None else target.__dict__},
         "output":[kind,severity]}
    return Signal(DETECTOR_KEY,STRATEGY_VERSION,kind,severity,log.ref,instant(detected_at),None,None,None,None,None,
                  explanation,evidence,fingerprint(doc),flags)
