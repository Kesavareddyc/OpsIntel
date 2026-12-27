from datetime import datetime, timezone, timedelta
from pathlib import Path
import pytest

from app.config import DatabaseTarget
from app.persistence.database import Database
from app.persistence.migrate import upgrade_head
from app.persistence import schema as s

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
EARLIER = NOW - timedelta(minutes=1)


@pytest.fixture
def target(tmp_path):
    assert tmp_path.is_absolute()
    target = DatabaseTarget.temporary(tmp_path)
    upgrade_head(target)
    return target


@pytest.fixture
def db(target):
    with Database(target).open() as database:
        yield database


def add(session, table, **kwargs):
    return session.execute(table.insert().values(**kwargs)).inserted_primary_key[0]


def graph(session, prefix="a"):
    """Complete tiny relational test fixture, NOT OpsIntel deterministic demo."""
    d = add(session, s.datasets, dataset_key=prefix, name=prefix, kind="imported", created_at=NOW)
    source = add(session, s.telemetry_sources, dataset_id=d, source_key="source", name="Source", kind="import", created_at=NOW)
    service = add(session, s.services, dataset_id=d, service_key="order", display_name="Order", created_at=NOW)
    ds = dict(dataset_id=d)
    ss = dict(**ds, service_id=service)
    metric = add(session, s.metric_definitions, **ds, metric_key="cpu_usage", display_name="CPU", unit="percent",
                 semantic_kind="gauge", definition_version=1)
    stream = add(session, s.metric_streams, **ss, metric_definition_id=metric, source_id=source, representation="gauge")
    batch = add(session, s.import_batches, **ds, source_id=source, batch_key="batch", payload_digest="a"*64,
                status="accepted", received_at=EARLIER, completed_at=NOW, accepted_count=4)
    event = {}
    for kind in ("metric", "log", "deployment", "operational"):
        event[kind] = add(session, s.telemetry_events, **ss, source_id=source, first_batch_id=batch,
                          external_event_key=kind, kind=kind, event_at=EARLIER, ingested_at=NOW,
                          input_revision=1, content_digest="b"*64)
    add(session, s.metric_observations, **ss, event_id=event["metric"], event_kind="metric",
        source_id=source, observed_at=EARLIER, metric_stream_id=stream, representation="gauge", scalar_value=30)
    add(session, s.log_events, **ss, event_id=event["log"], event_kind="log", level="error", message="test")
    add(session, s.deployments, **ss, event_id=event["deployment"], event_kind="deployment", version="test")
    add(session, s.operational_events, **ss, event_id=event["operational"], event_kind="operational", event_type="restart", summary="test")
    run = add(session, s.analysis_runs, **ss, range_from=EARLIER, range_to=NOW, input_revision=1,
              strategy_version="test", configuration_snapshot={}, request_fingerprint="c"*64,
              attempt_no=1, status="succeeded", requested_at=NOW, started_at=NOW, finished_at=NOW)
    signal = add(session, s.detected_signals, **ss, first_run_id=run, anchor_event_id=event["metric"],
                 detector_key="test", detector_version="test", signal_fingerprint="d"*64,
                 signal_type="metric_deviation", event_at=EARLIER, detected_at=NOW, severity="medium",
                 observed_value=30, baseline_value=10, deviation=20, direction="high",
                 metric_definition_id=metric, explanation="test")
    se = add(session, s.signal_evidence, **ss, signal_id=signal, event_id=event["metric"], role="anchor", reason="test")
    incident = add(session, s.incidents, **ss, episode_key="case", status="open", opened_at=NOW, lifecycle_version=1)
    revision = add(session, s.incident_revisions, **ss, incident_id=incident, analysis_run_id=run,
                   revision_no=1, content_fingerprint="e"*64, title="test", summary="test", severity="medium",
                   started_at=EARLIER, last_evidence_at=EARLIER, first_detected_at=NOW, generated_at=NOW,
                   investigation_state="supported", qualification_state="qualified")
    rs = dict(**ss, incident_revision_id=revision)
    evidence = add(session, s.incident_evidence, **rs, signal_id=signal, relationship="symptom", explanation="test")
    hypothesis = add(session, s.cause_hypotheses, **rs, rule_key="rule", rank=1, summary="test",
                     explanation="test", evidence_strength="weak", limitations="test", rule_version="test")
    he = add(session, s.hypothesis_evidence, **rs, hypothesis_id=hypothesis, incident_evidence_id=evidence,
             role="supports", rationale="test")
    rec = add(session, s.recommendations, **rs, hypothesis_id=hypothesis, recommendation_key="rec", priority=1,
              title="test", advice="test", rationale="test")
    re = add(session, s.recommendation_evidence, **rs, recommendation_id=rec,
             incident_evidence_id=evidence, rationale="test")
    life = add(session, s.lifecycle_events, **ss, incident_id=incident, sequence_no=1, action="opened",
               to_status="open", occurred_at=NOW, observed_revision_id=revision)
    return dict(dataset=d, source=source, service=service, metric=metric, stream=stream,
                batch=batch, event=event, run=run, signal=signal, signal_evidence=se, incident=incident,
                revision=revision, evidence=evidence, hypothesis=hypothesis, hypothesis_evidence=he,
                recommendation=rec, recommendation_evidence=re, lifecycle=life)
