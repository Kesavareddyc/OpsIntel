"""G4.3 pure record-time arithmetic and ordering (never event-onset counts)."""
from datetime import timedelta
from fractions import Fraction
from app.domain.telemetry.observations import micros
from app.domain.ingestion import validation as v

ACTIVE = ("open", "in_progress")
SEVERITIES = ("critical", "high", "medium", "low")


def rank(item):
    r, i, f = item["revision"], item["incident"], item["freshness"]["status"]
    quality = (3 if r["qualification_state"] == "no_longer_qualifies" else
               2 if f != "current" else 0 if r["investigation_state"] == "supported" else 1)
    # Timedelta from a same-zone minimum gives exact microsecond ordering.
    return (0, SEVERITIES.index(r["severity"]), quality,
            -micros(r["last_evidence_at"] - r["last_evidence_at"].replace(year=1, month=1, day=1,
                hour=0, minute=0, second=0, microsecond=0)),
            r["first_detected_at"], i["id"]) if i["status"] in ACTIVE else (
            1, -micros(i["resolved_at"] - i["resolved_at"].replace(year=1, month=1, day=1,
                hour=0, minute=0, second=0, microsecond=0)), i["id"])


def duration(values):
    values = sorted(values)
    if any(n < 0 for n in values):
        v.fail("history", "Negative recorded duration.", "storage_conflict")
    n = len(values)
    return {"sample_count": n, "mean_us": float(Fraction(sum(values), n)) if n else None,
            "median_us": float(Fraction(values[(n-1)//2]+values[n//2], 2)) if n else None}


def buckets(window):
    span = window.end-window.start
    if span <= timedelta(hours=48):
        step, grain = timedelta(hours=1), "hour"
        start = window.start.replace(minute=0, second=0, microsecond=0)
    else:
        start = window.start.replace(hour=0, minute=0, second=0, microsecond=0)
        if span <= timedelta(days=31):
            step, grain = timedelta(days=1), "day"
        else:
            step, grain = timedelta(days=7), "week"
            start -= timedelta(days=start.weekday())
    out = []
    while start < window.end:
        if len(out) == 366:
            v.fail("record_range", "At most 366 trend buckets; narrow the range.", "range_too_large")
        try:
            end = start+step
        except OverflowError:
            end = window.end
        lo, hi = max(start,window.start), min(end,window.end)
        out.append({"from":lo,"to":hi,"partial":lo!=start or hi!=end})
        start = end
    return grain, out
