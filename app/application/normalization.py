"""Resolve normalized records against an explicit, consistent catalog snapshot.

Read-only resolution, reused inside G2.4 guarded acceptance transactions.
No acceptance ledger, raw payload rows, demo data or detector are created here.
"""
from dataclasses import dataclass
from sqlalchemy import select

from app.application.catalog import require_active_imported
from app.domain.ingestion.normalize import NormalizedBatch, NormalizedRecord, MetricData, digest
from app.domain.ingestion import validation as v
from app.domain.telemetry.metrics import (
    CANONICAL_BY_KEY, Definition, validate_representation, validate_scalar, validate_unit,
)
from app.persistence import schema as s


@dataclass(frozen=True)
class ResolvedRecord:
    record: NormalizedRecord
    service_id: int
    source_id: int
    dataset_id: int
    metric_stream_id: int | None = None
    metric_definition: Definition | None = None

    def content_document(self):
        # Excludes external event key, ingest time, batch and run ids; those
        # are identity/provenance, not observed content. Includes actual
        # normalized storage values and metric semantic identity.
        doc = self.record.document()
        del doc["external_event_key"]
        doc["dataset_id"] = self.dataset_id
        doc["source_id"] = self.source_id
        doc["service_id"] = self.service_id
        doc["metric_semantics"] = None if self.metric_definition is None else self.metric_definition.identity()
        return doc

    @property
    def content_digest(self):
        return digest(self.content_document())


@dataclass(frozen=True)
class ResolvedBatch:
    batch: NormalizedBatch
    source_id: int
    input_revision: int
    records: tuple[ResolvedRecord, ...]


def _lookup(session, table, *conditions):
    return session.execute(select(table).where(*conditions)).mappings().one_or_none()


def _import_scope(session, batch: NormalizedBatch):
    """Imported operator boundary; disallow demo input and stale selection."""
    dataset_id = batch.dataset_id
    dataset = require_active_imported(session, dataset_id)
    source = _lookup(session, s.telemetry_sources,
        s.telemetry_sources.c.dataset_id == dataset_id,
        s.telemetry_sources.c.source_key == batch.source_key)
    if source is None:
        v.fail("source_key", "Registered source not found in this dataset.", "unknown_source")
    if source["kind"] != "import":
        v.fail("source_key", "Source is incompatible with imported dataset.", "forbidden_operation")
    return dataset, source


def resolve_batch(session, batch: NormalizedBatch) -> ResolvedBatch:
    """Internal transaction-scoped imported resolution; consumes validated bytes."""
    dataset, source = _import_scope(session, batch)
    return _resolve_bound(session, batch, dataset, source)


def _resolve_bound(session, batch: NormalizedBatch, dataset, source) -> ResolvedBatch:
    """Resolve only a previously guarded, transaction-bound import/demo scope."""
    dataset_id = batch.dataset_id
    expected_kind = "demo" if dataset["kind"] == "demo" else "import"
    if (dataset["id"] != dataset_id or source["dataset_id"] != dataset_id
            or source["source_key"] != batch.source_key or source["kind"] != expected_kind):
        v.fail("source_key", "Bound source does not match batch scope.", "forbidden_operation")
    # Cache scoped, encountered keys only; do not load whole catalogs.
    services = {}
    definitions = {}
    streams = {}
    resolved = []
    for index, record in enumerate(batch.records):
        field = f"records[{index}]"
        if record.service_key not in services:
            service = _lookup(session, s.services, s.services.c.dataset_id == dataset_id,
                              s.services.c.service_key == record.service_key)
            if service is None:
                v.fail(f"{field}.service_key", "Registered service not found in dataset.", "unknown_service")
            services[record.service_key] = service["id"]
        service_id = services[record.service_key]
        metric_stream_id = None
        definition = None
        if isinstance(record.data, MetricData):
            data = record.data
            if data.metric_key not in definitions:
                metric = _lookup(session, s.metric_definitions, s.metric_definitions.c.dataset_id == dataset_id,
                                 s.metric_definitions.c.metric_key == data.metric_key)
                if metric is None:
                    v.fail(f"{field}.data.metric_key", "Registered metric not found in dataset.", "unknown_metric")
                definition = Definition(metric["metric_key"], metric["display_name"], metric["unit"],
                                        metric["semantic_kind"], metric["description"], metric["definition_version"])
                canonical = CANONICAL_BY_KEY.get(data.metric_key)
                if canonical and definition.identity() != canonical.identity():
                    v.fail(f"{field}.data.metric_key", "Canonical catalog integrity failure.", "storage_unavailable")
                definitions[data.metric_key] = (metric["id"], definition)
            definition_id, definition = definitions[data.metric_key]
            validate_unit(definition.semantic_kind, definition.unit, f"{field}.data.metric_key")
            validate_representation(definition.semantic_kind, data.representation, f"{field}.data.representation")
            stream_key = (service_id, definition_id)
            if stream_key not in streams:
                stream = _lookup(session, s.metric_streams, s.metric_streams.c.dataset_id == dataset_id,
                    s.metric_streams.c.service_id == service_id, s.metric_streams.c.metric_definition_id == definition_id)
                if stream is None:
                    v.fail(f"{field}.data.metric_key", "Register a canonical metric stream before import.", "unknown_stream")
                streams[stream_key] = stream
            stream = streams[stream_key]
            if stream["source_id"] != source["id"]:
                v.fail(f"{field}.data.metric_key", "Canonical stream belongs to a different source.", "unknown_stream")
            if stream["representation"] != data.representation:
                v.fail(f"{field}.data.representation", "Representation differs from registered stream.", "unsupported_semantic")
            if data.exact_scalar is not None:
                validate_scalar(data.metric_key, definition.semantic_kind, data.exact_scalar,
                                data.scalar_value, f"{field}.data.scalar_value")
            metric_stream_id = stream["id"]
        resolved.append(ResolvedRecord(record, service_id, source["id"], dataset_id, metric_stream_id, definition))
    return ResolvedBatch(batch, source["id"], dataset["input_revision"], tuple(resolved))


def validate_batch(database, batch: NormalizedBatch) -> ResolvedBatch:
    """Read-only validation entry point. Not an ingestion success response."""
    with database.transaction() as session:
        return resolve_batch(session, batch)
