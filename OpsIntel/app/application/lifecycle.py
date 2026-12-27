"""Guarded local lifecycle commands and scoped history (G4.1 only).

No HTTP routes, historical analytics, health computation or automatic actions.
The same SQLite write guard serializes these commands with G3.4 publication.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3

from sqlalchemy import select, or_
from sqlalchemy.exc import OperationalError, IntegrityError, StatementError

from app.application.catalog import require_dataset
from app.domain.detection.oie import STRATEGY_VERSION
from app.domain.incidents.lifecycle import Command, allowed, transition
from app.domain.ingestion import validation as v
from app.domain.telemetry.observations import instant
from app.persistence import schema as s, publication as p


@dataclass(frozen=True)
class Warning:
    code: str
    message: str


@dataclass(frozen=True)
class Freshness:
    status: str
    current_input_revision: int
    analyzed_input_revision: int
    latest_success_run_id: int
    last_attempt_run_id: int
    last_attempt_status: str
    warnings: tuple[Warning, ...]


@dataclass(frozen=True)
class Snapshot:
    incident: dict
    latest_revision: dict
    viewed_revision: dict
    selected_dataset: bool
    historical_view: bool
    valid_actions: tuple[str, ...]
    freshness: Freshness


@dataclass(frozen=True)
class CommandResult:
    event: dict
    current_snapshot: Snapshot
    replayed: bool


class LifecycleConflict(v.ContractError):
    """Safe scoped conflict attached for later DTO mapping; no foreign details."""
    def __init__(self, code, field, message, current_snapshot):
        super().__init__(code, field, message)
        self.current_snapshot = current_snapshot


def _now():
    return datetime.now(timezone.utc)


def _clock(clock, *previous):
    try:
        at = instant(clock())
    except (ValueError, TypeError, OverflowError, AttributeError):
        v.fail("record_time", "Local record clock is invalid.", "clock_order_conflict")
    if any(at < t for t in previous if t is not None):
        v.fail("record_time", "Local record clock moved backwards; retry after clock is corrected.", "clock_order_conflict")
    return at


@contextmanager
def _boundary(database, *, write=False):
    try:
        with database.transaction(write=write) as session:
            yield session
    except OperationalError as exc:
        code = getattr(exc.orig, "sqlite_errorcode", None)
        if isinstance(code, int) and (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            v.fail("storage", "Local database is busy; retry the same command.", "storage_busy")
        v.fail("storage", "Local database unavailable.", "storage_unavailable")
    except (IntegrityError, StatementError):
        v.fail("storage", "Lifecycle storage integrity conflict; no command committed.", "storage_conflict")


def _row(session, table, *where):
    row = session.execute(select(table).where(*where)).mappings().one_or_none()
    return dict(row) if row is not None else None


def _selected(session):
    row = _row(session, s.local_settings, s.local_settings.c.id == 1)
    if row is None:
        v.fail("settings", "Local settings unavailable.", "storage_unavailable")
    return row["active_dataset_id"]


def _scope(table, incident):
    return (table.c.dataset_id == incident["dataset_id"], table.c.service_id == incident["service_id"],
            table.c.incident_id == incident["id"])


def _incident(session, dataset_id, incident_id):
    i = _row(session, s.incidents, s.incidents.c.dataset_id == dataset_id, s.incidents.c.id == incident_id)
    if i is None:
        v.fail("incident_id", "Incident not found in scope.", "not_found_in_scope")
    return i


def _revision(session, i, revision_id, *, field="observed_revision_id"):
    r = _row(session, s.incident_revisions, *_scope(s.incident_revisions, i), s.incident_revisions.c.id == revision_id)
    if r is None:
        v.fail(field, "Investigation revision not found in scope.", "not_found_in_scope")
    return r


def _integrity():
    v.fail("incident_id", "Stored lifecycle or revision history is inconsistent; review storage.",
           "storage_conflict")


def _latest(session, i):
    t = s.incident_revisions
    r = session.execute(select(t).where(*_scope(t, i)).order_by(t.c.revision_no.desc()).limit(1)).mappings().one_or_none()
    if r is None:
        _integrity()
    return dict(r)


def _history(session, i, latest):
    """Small bounded ledger (at most opened/acknowledged/started/resolved).
    Validate the materialized state against immutable facts before any command.
    """
    t = s.lifecycle_events
    history = tuple(dict(r) for r in session.execute(select(t).where(*_scope(t, i)).order_by(
        t.c.sequence_no).limit(5)).mappings())
    if not history or len(history) > 4 or len(history) != i["lifecycle_version"]:
        _integrity()
    first = history[0]
    initial = _revision(session, i, first["observed_revision_id"])
    if (first["sequence_no"], first["action"], first["from_status"], first["to_status"],
        first["command_key"], first["note"], first["occurred_at"], initial["revision_no"],
        initial["generated_at"], initial["first_detected_at"]) != (
            1, "opened", None, "open", None, None, i["opened_at"], 1, i["opened_at"], i["opened_at"]):
        _integrity()
    status, ack, resolved = "open", None, None
    previous, prior_revision = first["occurred_at"], 1
    keys = set()
    actions = {"acknowledged": "acknowledge", "started": "start", "resolved": "resolve"}
    for n, ev in enumerate(history[1:], 2):
        r = _revision(session, i, ev["observed_revision_id"])
        if (ev["sequence_no"] != n or ev["from_status"] != status or ev["occurred_at"] < previous
                or r["generated_at"] > ev["occurred_at"] or not prior_revision <= r["revision_no"] <= latest["revision_no"]
                or ev["action"] not in actions or ev["command_key"] is None or ev["command_key"] in keys):
            _integrity()
        try:
            v.opaque_key(ev["command_key"], "command_key")
            normalized = v.text_value(ev["note"], "note", 2000, optional=True)
            if normalized != ev["note"] or (ev["action"] == "resolved" and normalized is None):
                _integrity()
            change = transition(status, ack, resolved, actions[ev["action"]], ev["occurred_at"])
        except v.ContractError:
            _integrity()
        if change.to_status != ev["to_status"]:
            _integrity()
        keys.add(ev["command_key"])
        status, ack, resolved = change.to_status, change.acknowledged_at, change.resolved_at
        previous, prior_revision = ev["occurred_at"], r["revision_no"]
    if (status, ack, resolved) != (i["status"], i["acknowledged_at"], i["resolved_at"]):
        _integrity()
    if latest["first_detected_at"] != i["opened_at"] or latest["generated_at"] < initial["generated_at"]:
        _integrity()
    return history


def _freshness(session, dataset, incident, revision):
    """Command-local warning semantics, not general dashboard read model.

    A subsequent current successful replay may leave the material revision
    unchanged: freshness follows latest applicable successful coverage, not
    the older revision's originating input revision.
    """
    t = s.analysis_runs
    scope = (t.c.dataset_id == dataset["id"], or_(t.c.service_id.is_(None), t.c.service_id == incident["service_id"]))
    success = session.execute(select(t).where(*scope, t.c.status == "succeeded")
        .order_by(t.c.finished_at.desc(), t.c.id.desc()).limit(1)).mappings().one_or_none()
    attempt = session.execute(select(t).where(*scope).order_by(t.c.requested_at.desc(), t.c.id.desc())
        .limit(1)).mappings().one_or_none()
    origin = _row(session, t, *scope, t.c.id == revision["analysis_run_id"], t.c.status == "succeeded")
    if success is None or attempt is None or origin is None or origin["finished_at"] is None or success["finished_at"] is None:
        _integrity()
    warnings = []
    refresh = review = False
    if success["input_revision"] != dataset["input_revision"]:
        refresh = True
        warnings.append(Warning("new_data_not_analyzed",
            f"New data not yet analyzed; action is based on investigation revision {revision['revision_no']}."))
    if success["strategy_version"] != STRATEGY_VERSION:
        refresh = True
        warnings.append(Warning("strategy_changed", "Last successful analysis used another strategy; review required."))
    summary = success["result_summary"]
    if not isinstance(summary, dict):
        review = True
        warnings.append(Warning("coverage_unavailable", "Last successful coverage is unavailable; review required."))
    elif summary.get("reconciliation_conflict") or summary.get("coverage_errors"):
        # Keep precise incident IDs when reliably available, otherwise mark
        # the applicable run scope conservatively. Unknown coverage errors
        # cannot be interpreted as successful coverage.
        ids = summary.get("conflict_incident_ids")
        exact = (isinstance(ids, list) and ids and not summary.get("conflict_scope_needs_review")
                 and summary.get("conflict_incident_count") == len(ids)
                 and summary.get("coverage_errors", []) in ([], ["reconciliation_conflict"]))
        if not exact or incident["id"] in ids:
            review = True
            warnings.append(Warning("reconciliation_conflict", "Analysis reported disputed investigation identity; review required."))
    if revision["qualification_state"] == "no_longer_qualifies":
        review = True
        warnings.append(Warning("qualification_withdrawn", "Prior qualification withdrawn; severity is last known, workflow unchanged."))
    elif revision["investigation_state"] == "insufficient_evidence":
        warnings.append(Warning("cause_insufficient", "Qualified investigation has insufficient cause evidence; severity is not a cause probability."))
    if attempt["status"] in ("queued", "running"):
        warnings.append(Warning("analysis_in_progress", "Analysis is pending; action considers only the committed revision."))
    elif attempt["status"] == "failed":
        warnings.append(Warning("last_analysis_failed", "Last analysis attempt failed; last successful evidence is retained."))
    return Freshness("needs_review" if review else "needs_refresh" if refresh else "current",
        dataset["input_revision"], success["input_revision"], success["id"], attempt["id"], attempt["status"], tuple(warnings))


def _snapshot(session, dataset, i, latest, selected, *, viewed=None):
    historical = viewed is not None
    return Snapshot(i, latest, latest if viewed is None else viewed, selected, historical,
                    allowed(i["status"], i["acknowledged_at"]) if selected and not historical else (),
                    _freshness(session, dataset, i, latest))


class Lifecycle:
    def __init__(self, database, *, clock=_now):
        self.database = database
        self.clock = clock

    def get(self, dataset_id, incident_id, *, revision_id=None):
        """Read current workflow, optionally inspect exact read-only revision."""
        v.internal_id(dataset_id, "dataset_id")
        v.internal_id(incident_id, "incident_id")
        if revision_id is not None:
            v.internal_id(revision_id, "revision_id")
        with _boundary(self.database) as session:
            dataset = require_dataset(session, dataset_id)
            i = _incident(session, dataset_id, incident_id)
            latest = _latest(session, i)
            _history(session, i, latest)
            viewed = _revision(session, i, revision_id, field="revision_id") if revision_id is not None else None
            return _snapshot(session, dataset, i, latest, _selected(session) == dataset_id, viewed=viewed)

    def history(self, dataset_id, incident_id):
        v.internal_id(dataset_id, "dataset_id")
        v.internal_id(incident_id, "incident_id")
        with _boundary(self.database) as session:
            require_dataset(session, dataset_id)
            i = _incident(session, dataset_id, incident_id)
            return _history(session, i, _latest(session, i))

    def command(self, dataset_id, incident_id, body):
        v.internal_id(dataset_id, "dataset_id")
        v.internal_id(incident_id, "incident_id")
        cmd = Command.parse(body)
        with _boundary(self.database, write=True) as session:
            dataset = require_dataset(session, dataset_id)
            if _selected(session) != dataset_id:
                v.fail("dataset_id", "Active dataset changed; select this dataset explicitly.", "active_dataset_changed")
            i = _incident(session, dataset_id, incident_id)
            # Scope even a historical observed revision before any replay lookup.
            observed = _revision(session, i, cmd.observed_revision_id)
            latest = _latest(session, i)
            history = _history(session, i, latest)
            snapshot = _snapshot(session, dataset, i, latest, True)
            prior = next((ev for ev in history if ev["command_key"] == cmd.command_key), None)
            if prior is not None:
                if not cmd.matches(prior):
                    raise LifecycleConflict("command_key_conflict", "command_key",
                        "Command key already belongs to different command content.", snapshot)
                return CommandResult(prior, snapshot, True)
            if i["lifecycle_version"] != cmd.expected_lifecycle_version:
                raise LifecycleConflict("stale_lifecycle", "expected_lifecycle_version",
                    "Lifecycle changed; review current state before retrying with a new command.", snapshot)
            if observed["id"] != latest["id"]:
                raise LifecycleConflict("stale_investigation_revision", "observed_revision_id",
                    "Investigation evidence changed; review latest revision before acting.", snapshot)
            try:
                # Check transition eligibility before touching the record clock.
                if cmd.action not in allowed(i["status"], i["acknowledged_at"]):
                    transition(i["status"], i["acknowledged_at"], i["resolved_at"], cmd.action, i["opened_at"])
            except v.ContractError as exc:
                raise LifecycleConflict(exc.code, exc.field, exc.message, snapshot) from None
            if i["lifecycle_version"] >= v.MAX_I64:
                v.fail("expected_lifecycle_version", "Lifecycle version limit reached.", "storage_unavailable")
            at = _clock(self.clock, history[-1]["occurred_at"], latest["generated_at"])
            change = transition(i["status"], i["acknowledged_at"], i["resolved_at"], cmd.action, at)
            seq = i["lifecycle_version"] + 1
            t = s.incidents
            r = s.incident_revisions
            latest_id = select(r.c.id).where(*_scope(r, i)).order_by(r.c.revision_no.desc()).limit(1).scalar_subquery()
            # Explicit compare-and-swap even though BEGIN IMMEDIATE owns the
            # SQLite writer slot. Never update a newer lifecycle/revision.
            changed = session.execute(t.update().where(t.c.id == incident_id, t.c.dataset_id == dataset_id,
                t.c.service_id == i["service_id"], t.c.lifecycle_version == cmd.expected_lifecycle_version,
                t.c.status == i["status"], latest_id == cmd.observed_revision_id).values(
                    status=change.to_status, acknowledged_at=change.acknowledged_at,
                    resolved_at=change.resolved_at, lifecycle_version=seq))
            if changed.rowcount != 1:
                current = _incident(session, dataset_id, incident_id)
                current_latest = _latest(session, current)
                current_snapshot = _snapshot(session, dataset, current, current_latest, True)
                code = "stale_lifecycle" if current["lifecycle_version"] != cmd.expected_lifecycle_version else "stale_investigation_revision"
                field = "expected_lifecycle_version" if code == "stale_lifecycle" else "observed_revision_id"
                raise LifecycleConflict(code, field, "Incident changed; review the latest committed state.", current_snapshot)
            event_id = p.insert(session, s.lifecycle_events, dataset_id=dataset_id, service_id=i["service_id"],
                incident_id=incident_id, sequence_no=seq, action=change.event_action, from_status=change.from_status,
                to_status=change.to_status, occurred_at=at, note=cmd.note, command_key=cmd.command_key,
                observed_revision_id=observed["id"])
            current = _incident(session, dataset_id, incident_id)
            verified = _history(session, current, latest)
            if verified[-1]["id"] != event_id:
                _integrity()
            return CommandResult(verified[-1], _snapshot(session, dataset, current, latest, True), False)
