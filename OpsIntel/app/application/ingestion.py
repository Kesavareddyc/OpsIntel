"""G2.4 atomic local import and trusted demo batch acceptance.

Only original validated JSON/CSV bytes enter the public import methods.
All planning, conflict checks, typed payload inserts and ledger publication
occur under the existing single-writer transaction. No analysis is triggered.
"""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import sqlite3

from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError

from app.application.catalog import _advance, _row
from app.application.normalization import _import_scope, _resolve_bound, ResolvedRecord
from app.domain.ingestion import validation as v
from app.domain.ingestion.normalize import (
    parse_json_batch, parse_csv_batch, MetricData, LogData, DeploymentData, OperationalData,
)
from app.persistence import schema as s

# Smaller than SQLite's older variable limit even with scoped predicates.
QUERY_CHUNK = 400
REJECTION_CODES = frozenset({
    "invalid_input", "unknown_service", "unknown_metric", "unknown_stream",
    "unsupported_semantic", "event_key_conflict", "metric_slot_conflict", "interval_overlap",
})
CHILD_TABLES = {
    "metric": s.metric_observations,
    "log": s.log_events,
    "deployment": s.deployments,
    "operational": s.operational_events,
}


@dataclass(frozen=True)
class BatchResult:
    batch_id: int
    dataset_id: int
    source_id: int
    batch_key: str
    payload_digest: str
    status: str
    received_at: datetime
    completed_at: datetime
    submitted_count: int
    accepted_count: int
    duplicate_count: int
    rejected_count: int
    error_summary: dict | None
    replayed: bool
    current_input_revision: int


class EventConflict(v.ContractError):
    def __init__(self, code, field, message, existing_event_id=None):
        super().__init__(code, field, message)
        self.existing_event_id = existing_event_id


def _conflict(code, index, suffix, message, existing_event_id=None):
    raise EventConflict(code, f"records[{index}].{suffix}", message, existing_event_id)


def _now():
    return datetime.now(timezone.utc)


def _clock_time(clock, *, not_before=None):
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        v.fail("record_time", "Local record clock unavailable.", "storage_unavailable")
    try:
        value = value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        v.fail("record_time", "Local record clock unavailable.", "storage_unavailable")
    if not_before is not None and value < not_before:
        v.fail("record_time", "Local record clock moved backward during import.", "clock_order_conflict")
    return value


@contextmanager
def _write_boundary(database):
    """Map known DB infrastructure failures after rollback, not raw SQL details."""
    try:
        with database.transaction(write=True) as session:
            yield session
    except OperationalError as exc:
        code = getattr(exc.orig, "sqlite_errorcode", None)
        if isinstance(code, int) and (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            v.fail("storage", "Local database is busy; retry the same request.", "storage_busy")
        v.fail("storage", "Local database unavailable.", "storage_unavailable")
    except (IntegrityError, StatementError):
        v.fail("storage", "Storage integrity conflict; no batch committed.", "storage_conflict")


def _chunks(values, size=QUERY_CHUNK):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start+size]


@dataclass(frozen=True)
class _Candidate:
    index: int
    resolved: ResolvedRecord
    document: bytes
    content_digest: str

    @classmethod
    def from_record(cls, index, record):
        document = v.canonical_json(record.content_document())
        return cls(index, record, document, hashlib.sha256(document).hexdigest())

    @property
    def event_key(self):
        return self.resolved.record.external_event_key


def _existing_events(session, dataset_id, source_id, keys):
    existing = {}
    for chunk in _chunks(keys):
        rows = session.execute(select(s.telemetry_events).where(
            s.telemetry_events.c.dataset_id == dataset_id,
            s.telemetry_events.c.source_id == source_id,
            s.telemetry_events.c.external_event_key.in_(chunk))).mappings()
        existing.update((row["external_event_key"], row) for row in rows)
    return existing


def _existing_children(session, existing):
    ids = defaultdict(list)
    result = {}
    for row in existing.values():
        ids[row["kind"]].append(row["id"])
    for kind, event_ids in ids.items():
        table = CHILD_TABLES[kind]
        for piece in _chunks(event_ids):
            for row in session.execute(select(table).where(table.c.event_id.in_(piece))).mappings():
                result[row["event_id"]] = row
    return result


def _stored_document(candidate, event, child):
    """Reconstruct actual stored content independently of the digest column."""
    r = candidate.resolved
    if (event["service_id"] != r.service_id or event["kind"] != r.record.kind
            or event["dataset_id"] != r.dataset_id or event["source_id"] != r.source_id):
        return None
    if child is None or child["event_kind"] != event["kind"]:
        v.fail("storage", "Existing event has no matching typed payload.", "storage_conflict")
    if child["dataset_id"] != event["dataset_id"] or child["service_id"] != event["service_id"]:
        v.fail("storage", "Existing typed payload scope is inconsistent.", "storage_conflict")
    if event["kind"] == "metric":
        if child["metric_stream_id"] != r.metric_stream_id:
            return None
        if child["source_id"] != event["source_id"] or child["observed_at"] != event["event_at"]:
            v.fail("storage", "Existing metric payload identity is inconsistent.", "storage_conflict")
        data = {k: child[k] for k in ("representation", "scalar_value", "numerator_count",
                                      "denominator_count", "total_value", "sample_count")}
        data["metric_key"] = r.metric_definition.metric_key
        data["window_start"] = None if child["window_start"] is None else v.utc_text(child["window_start"])
    else:
        fields = {
            "log": ("level", "message", "error_code", "trace_id", "context"),
            "deployment": ("version", "deployment_status", "previous_version", "change_ref", "summary", "metadata"),
            "operational": ("event_type", "summary", "severity", "context"),
        }
        data = {key: child[key] for key in fields[event["kind"]]}
    return v.canonical_json({
        "dataset_id": event["dataset_id"], "source_id": event["source_id"], "service_id": event["service_id"],
        "service_key": r.record.service_key, "kind": event["kind"], "event_at": v.utc_text(event["event_at"]),
        "data": data, "metric_semantics": None if r.metric_definition is None else r.metric_definition.identity(),
    })


def _check_metric_conflicts(session, candidates):
    """Validate slots and half-open intervals across new and committed facts.

    Adjacent intervals coalesce into exact unions for indexed overlap queries;
    no sparse range is materialized and no future/earlier facts are truncated.
    """
    groups = defaultdict(list)
    for c in candidates:
        if isinstance(c.resolved.record.data, MetricData):
            groups[c.resolved.metric_stream_id].append(c)
    table = s.metric_observations
    for stream_id, group in groups.items():
        by_end = {}
        for c in group:
            end = c.resolved.record.event_at
            if end in by_end:
                _conflict("metric_slot_conflict", c.index, "event_at",
                          "Different event keys target the same canonical metric slot.")
            by_end[end] = c
        for piece in _chunks(by_end):
            conflict = session.execute(select(table.c.event_id, table.c.observed_at).where(
                table.c.metric_stream_id == stream_id, table.c.observed_at.in_(piece))
                .order_by(table.c.observed_at).limit(1)).mappings().first()
            if conflict is not None:
                c = by_end[conflict["observed_at"]]
                _conflict("metric_slot_conflict", c.index, "event_at",
                          "Canonical metric slot is already occupied by another event key.", conflict["event_id"])
        intervals = sorted((c for c in group if c.resolved.record.data.window_start is not None),
            key=lambda c: (c.resolved.record.data.window_start, c.resolved.record.event_at, c.index))
        segments = []
        for c in intervals:
            start, end = c.resolved.record.data.window_start, c.resolved.record.event_at
            if segments and start < segments[-1][1]:
                _conflict("interval_overlap", c.index, "data.window_start",
                          "New metric intervals overlap in the same canonical stream.")
            if segments and start == segments[-1][1]:
                segments[-1][1] = end
                segments[-1][2].append(c)
            else:
                segments.append([start, end, [c]])
        for start, end, members in segments:
            conflict = session.execute(select(table.c.event_id, table.c.window_start, table.c.observed_at).where(
                table.c.metric_stream_id == stream_id, table.c.observed_at > start, table.c.window_start < end)
                .order_by(table.c.observed_at).limit(1)).mappings().first()
            if conflict is not None:
                # An exact contiguous union intersects iff some member intersects.
                c = next(c for c in members if c.resolved.record.data.window_start < conflict["observed_at"]
                         and c.resolved.record.event_at > conflict["window_start"])
                _conflict("interval_overlap", c.index, "data.window_start",
                          "Metric interval overlaps an existing interval.", conflict["event_id"])


def _plan(session, resolved):
    # Preserve submitted multiplicity for counters; collapse only exact
    # normalized content at the same scoped external event key.
    staged = {}
    for index, record in enumerate(resolved.records):
        c = _Candidate.from_record(index, record)
        prior = staged.get(c.event_key)
        if prior is not None and prior.document != c.document:
            _conflict("event_key_conflict", index, "external_event_key",
                      "Same event key has different canonical content within batch.")
        if prior is None:
            staged[c.event_key] = c
    existing = _existing_events(session, resolved.batch.dataset_id, resolved.source_id, staged)
    children = _existing_children(session, existing)
    new = []
    for key, c in staged.items():
        row = existing.get(key)
        if row is None:
            new.append(c)
            continue
        # Hash equality alone cannot establish content equality.
        if row["content_digest"] != c.content_digest or _stored_document(c, row, children.get(row["id"])) != c.document:
            _conflict("event_key_conflict", c.index, "external_event_key",
                      "Event key is already bound to different canonical content.", row["id"])
    _check_metric_conflicts(session, new)
    return new


def _child_values(candidate, event_id):
    r = candidate.resolved
    record = r.record
    data = record.data
    common = dict(event_id=event_id, dataset_id=r.dataset_id, service_id=r.service_id, event_kind=record.kind)
    if isinstance(data, MetricData):
        values = dict(source_id=r.source_id, observed_at=record.event_at, metric_stream_id=r.metric_stream_id,
                      representation=data.representation, window_start=data.window_start,
                      scalar_value=data.scalar_value, numerator_count=data.numerator_count,
                      denominator_count=data.denominator_count, total_value=data.total_value, sample_count=data.sample_count)
    elif isinstance(data, (LogData, DeploymentData, OperationalData)):
        values = data.document()
    else:
        raise RuntimeError("unsupported internal typed payload")
    return dict(**common, **values)


def _persist_new(session, new, batch_id, input_revision, ingested_at):
    if not new:
        return
    values = [
        dict(dataset_id=c.resolved.dataset_id, service_id=c.resolved.service_id, source_id=c.resolved.source_id,
             first_batch_id=batch_id, external_event_key=c.event_key, kind=c.resolved.record.kind,
             event_at=c.resolved.record.event_at, ingested_at=ingested_at, input_revision=input_revision,
             content_digest=c.content_digest) for c in new
    ]
    # RETURNING maps the generated IDs by unique source-local event key rather
    # than assuming executemany RETURNING order; no caller-provided IDs.
    inserted = session.execute(s.telemetry_events.insert().returning(
        s.telemetry_events.c.external_event_key, s.telemetry_events.c.id), values).all()
    ids = dict(inserted)
    if len(ids) != len(new) or set(ids) != set(c.event_key for c in new):
        v.fail("storage", "Raw event identity allocation was incomplete.", "storage_conflict")
    children = defaultdict(list)
    for c in new:
        children[c.resolved.record.kind].append(_child_values(c, ids[c.event_key]))
    for kind, rows in children.items():
        session.execute(CHILD_TABLES[kind].insert(), rows)


def _audit_batch(session, dataset_id, source_id, batch_id, accepted_count):
    events = s.telemetry_events
    scope = (events.c.dataset_id == dataset_id, events.c.source_id == source_id,
             events.c.first_batch_id == batch_id)
    if session.scalar(select(func.count()).select_from(events).where(*scope)) != accepted_count:
        v.fail("storage", "Batch event count is inconsistent.", "storage_conflict")
    for kind, child in CHILD_TABLES.items():
        missing = session.scalar(select(events.c.id).where(*scope, events.c.kind == kind,
            ~select(child.c.event_id).where(child.c.event_id == events.c.id).exists()).limit(1))
        if missing is not None:
            v.fail("storage", "Batch has an orphan event.", "storage_conflict")


def _batch_result(row, *, replayed, revision):
    return BatchResult(row["id"], row["dataset_id"], row["source_id"], row["batch_key"], row["payload_digest"],
                       row["status"], row["received_at"], row["completed_at"],
                       row["accepted_count"] + row["duplicate_count"] + row["rejected_count"],
                       row["accepted_count"], row["duplicate_count"], row["rejected_count"],
                       row["error_summary"], replayed, revision)


def _existing_batch(session, batch, dataset, source, payload_digest):
    table = s.import_batches
    row = _row(session, table, table.c.dataset_id == dataset["id"], table.c.source_id == source["id"],
               table.c.batch_key == batch.batch_key)
    if row is None:
        return None
    if row["payload_digest"] != payload_digest:
        v.fail("batch_key", "Batch key is already bound to different canonical input.", "batch_key_conflict")
    if row["status"] == "received":
        v.fail("batch_key", "Batch has incomplete persisted state; no automatic overwrite.", "storage_conflict")
    accepted, duplicates, rejected = row["accepted_count"], row["duplicate_count"], row["rejected_count"]
    valid = (row["completed_at"] is not None and
             ((row["status"] == "accepted" and accepted + duplicates == len(batch.records)
               and rejected == 0 and row["error_summary"] is None) or
              (row["status"] == "rejected" and rejected == len(batch.records) and accepted == duplicates == 0
               and isinstance(row["error_summary"], dict) and row["error_summary"].get("code") in REJECTION_CODES)))
    if not valid:
        v.fail("batch_key", "Persisted batch result is inconsistent.", "storage_conflict")
    _audit_batch(session, dataset["id"], source["id"], row["id"], accepted)
    return _batch_result(row, replayed=True, revision=dataset["input_revision"])


def _rejected_batch(session, batch, dataset, source, payload_digest, received_at, clock, exc):
    error = {"code": exc.code, "message": exc.message, "details": exc.details, "submitted_count": len(batch.records)}
    if isinstance(exc, EventConflict) and exc.existing_event_id is not None:
        error["existing_event_id"] = str(exc.existing_event_id)
    completed_at = _clock_time(clock, not_before=received_at)
    result = session.execute(s.import_batches.insert().values(
        dataset_id=dataset["id"], source_id=source["id"], batch_key=batch.batch_key,
        payload_digest=payload_digest, status="rejected", received_at=received_at, completed_at=completed_at,
        accepted_count=0, duplicate_count=0, rejected_count=len(batch.records), error_summary=error))
    row = _row(session, s.import_batches, s.import_batches.c.id == result.inserted_primary_key[0])
    return _batch_result(row, replayed=False, revision=dataset["input_revision"])


def _accept_bound(session, batch, dataset, source, *, received_at, clock, record_rejection):
    """Single transaction-bound path for public import and private demo chunks.

    record_rejection is a trusted internal policy: demo failures abort the whole
    creation transaction; imported validation conflicts commit only a ledger.
    """
    payload_digest = batch.payload_digest
    replay = _existing_batch(session, batch, dataset, source, payload_digest)
    if replay is not None:
        return replay
    # Planning is completely read-only. Only anticipated data errors with
    # valid scoped identity and digest may persist a rejected result.
    try:
        resolved = _resolve_bound(session, batch, dataset, source)
        new = _plan(session, resolved)
    except v.ContractError as exc:
        if record_rejection and exc.code in REJECTION_CODES:
            return _rejected_batch(session, batch, dataset, source, payload_digest, received_at, clock, exc)
        raise

    ingested_at = _clock_time(clock, not_before=received_at)
    # Received exists only INSIDE this transaction. No partial ledger or raw
    # input can be visible if an exception/crash occurs before commit.
    table = s.import_batches
    batch_id = session.execute(table.insert().values(
        dataset_id=dataset["id"], source_id=source["id"], batch_key=batch.batch_key,
        payload_digest=payload_digest, status="received", received_at=received_at,
        accepted_count=0, duplicate_count=0, rejected_count=0)).inserted_primary_key[0]
    revision = _advance(session, dataset, conflict_code="storage_conflict") if new else dataset["input_revision"]
    _persist_new(session, new, batch_id, revision, ingested_at)
    _audit_batch(session, dataset["id"], source["id"], batch_id, len(new))
    completed_at = _clock_time(clock, not_before=ingested_at)
    result = session.execute(update(table).where(table.c.id == batch_id, table.c.status == "received")
        .values(status="accepted", completed_at=completed_at, accepted_count=len(new),
                duplicate_count=len(batch.records)-len(new), rejected_count=0, error_summary=None))
    if result.rowcount != 1:
        v.fail("storage", "Batch ledger publication failed.", "storage_conflict")
    row = _row(session, table, table.c.id == batch_id)
    return _batch_result(row, replayed=False, revision=revision)


class Ingestion:
    """Application boundary. No arbitrary caller-provided resolved record entry."""
    def __init__(self, database, *, clock=_now):
        self.database = database
        self.clock = clock

    def ingest_json(self, raw: bytes, *, dataset_id: int):
        received_at = _clock_time(self.clock)
        batch = parse_json_batch(raw, dataset_id=dataset_id)
        return self._ingest(batch, received_at)

    def ingest_csv(self, raw: bytes, *, dataset_id: int, source_key: str, batch_key: str):
        received_at = _clock_time(self.clock)
        batch = parse_csv_batch(raw, dataset_id=dataset_id, source_key=source_key, batch_key=batch_key)
        return self._ingest(batch, received_at)

    def _ingest(self, batch, received_at):
        with _write_boundary(self.database) as session:
            dataset, source = _import_scope(session, batch)
            return _accept_bound(session, batch, dataset, source, received_at=received_at,
                                 clock=self.clock, record_rejection=True)
