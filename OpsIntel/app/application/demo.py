"""G2.4 explicit atomic creation of the approved deterministic raw demo."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, func

from app.application.catalog import (
    _advance, _insert, _register_service, _register_source, _register_stream, _row, _seed_canonical,
)
from app.application.ingestion import _accept_bound, _clock_time, _now, _write_boundary
from app.domain.demo import scenario as ds
from app.domain.ingestion import validation as v
from app.domain.ingestion.normalize import parse_json_batch
from app.persistence import schema as s


@dataclass(frozen=True)
class DemoResult:
    dataset_id: int
    dataset_key: str
    scenario: str
    seed: int
    demo_version: str
    input_revision: int
    service_count: int
    metric_stream_count: int
    event_count: int
    batch_count: int
    event_from: datetime
    event_to: datetime
    replayed: bool


def _manifest(session, dataset, *, replayed):
    d = dataset["id"]
    def count(table):
        return session.scalar(select(func.count()).select_from(table).where(table.c.dataset_id == d))
    def inconsistent():
        v.fail("dataset_key", "Stored demo manifest is incomplete or inconsistent; no automatic repair.", "storage_conflict")

    services = count(s.services)
    streams = count(s.metric_streams)
    events = s.telemetry_events
    total, first, last = session.execute(select(func.count(), func.min(events.c.event_at),
        func.max(events.c.event_at)).where(events.c.dataset_id == d)).one()
    b = s.import_batches
    batches, accepted, duplicates, rejected = session.execute(select(func.count(), func.sum(b.c.accepted_count),
        func.sum(b.c.duplicate_count), func.sum(b.c.rejected_count)).where(b.c.dataset_id == d)).one()
    nonaccepted = session.scalar(select(b.c.id).where(b.c.dataset_id == d, b.c.status != "accepted").limit(1))
    if (services != 4 or streams != 13 or count(s.telemetry_sources) != 1 or count(s.metric_definitions) != 4
            or total != ds.EVENT_COUNT or accepted != total or duplicates != 0 or rejected != 0
            or batches < 1 or nonaccepted is not None
            or count(s.metric_observations) != ds.METRIC_COUNT or count(s.log_events) != 6
            or count(s.deployments) != 1 or count(s.operational_events) != 1
            or last != ds.ANCHOR or first != ds.ANCHOR - timedelta(minutes=ds.MINUTES-1)):
        inconsistent()
    return DemoResult(d, dataset["dataset_key"], dataset["demo_scenario"], dataset["demo_seed"],
                      dataset["demo_version"], dataset["input_revision"], services, streams,
                      total, batches, first, last, replayed)


class Demo:
    def __init__(self, database, *, clock=_now):
        self.database = database
        self.clock = clock

    def create(self, body):
        v.fields(body, ("dataset_key", "scenario"), ("seed",))
        key = v.slug(body["dataset_key"], "dataset_key")
        scenario = v.choice(body["scenario"], (ds.SCENARIO,), "scenario")
        seed = ds.validate_seed(body.get("seed", ds.DEFAULT_SEED))
        with _write_boundary(self.database) as session:
            existing = _row(session, s.datasets, s.datasets.c.dataset_key == key)
            if existing is not None:
                if (existing["kind"], existing["demo_scenario"], existing["demo_version"], existing["demo_seed"]) != (
                        "demo", scenario, ds.VERSION, seed):
                    v.fail("dataset_key", "Dataset key belongs to different demo provenance or kind.", "demo_scope_conflict")
                return _manifest(session, existing, replayed=True)
            dataset = _insert(session, s.datasets, dict(dataset_key=key, name=f"Operations Incident Demo — {key}",
                kind="demo", created_at=_clock_time(self.clock), input_revision=0,
                demo_scenario=scenario, demo_version=ds.VERSION, demo_seed=seed))
            d = dataset["id"]
            _seed_canonical(session, d)
            dataset["input_revision"] = _advance(session, dataset)
            result = _register_source(session, dataset, dict(source_key=ds.SOURCE_KEY, name="Local deterministic demo"))
            source = result.row
            dataset["input_revision"] = result.input_revision
            definitions = {r["metric_key"]: r["id"] for r in session.execute(select(s.metric_definitions).where(
                s.metric_definitions.c.dataset_id == d)).mappings()}
            for service_key, display_name in ds.SERVICES:
                result = _register_service(session, dataset, dict(service_key=service_key, display_name=display_name))
                service_id = result.row["id"]
                dataset["input_revision"] = result.input_revision
                for metric_key, representation in ds.streams(service_key):
                    result = _register_stream(session, dataset, dict(service_id=str(service_id),
                        metric_definition_id=str(definitions[metric_key]), source_id=str(source["id"]),
                        representation=representation))
                    dataset["input_revision"] = result.input_revision
            previous = dataset["created_at"]
            for raw in ds.iter_batches(d, seed):
                received_at = _clock_time(self.clock, not_before=previous)
                batch = parse_json_batch(raw, dataset_id=d)
                result = _accept_bound(session, batch, dataset, source, received_at=received_at,
                                       clock=self.clock, record_rejection=False)
                if (result.replayed or result.status != "accepted" or result.accepted_count != len(batch.records)
                        or result.duplicate_count or result.rejected_count):
                    v.fail("records", "Synthetic batch was not fully accepted.", "storage_conflict")
                dataset["input_revision"] = result.current_input_revision
                previous = result.completed_at
            return _manifest(session, dataset, replayed=False)
