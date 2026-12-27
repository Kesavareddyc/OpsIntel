"""Read-only structural audits for deferred cross-row constraints.

At G2.3/G2.4, the sole accepted write path must enforce these inside its
guarded transaction. G3 will add complete signal/evidence/history checks
at publication. A foreign key alone cannot ensure mandatory child existence.
"""
from sqlalchemy import select, and_, or_
from . import schema as s


class PersistenceInvariantError(RuntimeError):
    pass


def audit_telemetry(session):
    events = s.telemetry_events
    for kind, child in (("metric", s.metric_observations), ("log", s.log_events),
                        ("deployment", s.deployments), ("operational", s.operational_events)):
        missing = select(events.c.id).where(
            events.c.kind == kind,
            ~select(child.c.event_id).where(child.c.event_id == events.c.id).exists()
        ).limit(1)
        if session.scalar(missing) is not None:
            raise PersistenceInvariantError(f"missing matching {kind} payload")
    source, dataset = s.telemetry_sources, s.datasets
    mismatch = select(source.c.id).join(dataset, source.c.dataset_id == dataset.c.id).where(
        or_(and_(source.c.kind == "demo", dataset.c.kind != "demo"),
            and_(source.c.kind == "import", dataset.c.kind != "imported"))
    ).limit(1)
    if session.scalar(mismatch) is not None:
        raise PersistenceInvariantError("dataset/source kind mismatch")


def audit_run_scope(session):
    run = s.analysis_runs
    for child, run_id in ((s.detected_signals, "first_run_id"),
                          (s.incident_revisions, "analysis_run_id")):
        mismatch = select(child.c.id).join(run, child.c[run_id] == run.c.id).where(
            run.c.service_id.is_not(None), run.c.service_id != child.c.service_id
        ).limit(1)
        if session.scalar(mismatch) is not None:
            raise PersistenceInvariantError("derived record outside run service scope")
