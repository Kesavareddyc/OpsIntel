"""G2.3 create-only registry use cases, with explicit selection and revision CAS.

The application owns a guarded write transaction for each command. No public
HTTP route is registered here. All body objects are strict contract objects;
use validation.strict_json for raw body bytes before calling from transport.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, update

from app.domain.ingestion import validation as v
from app.domain.telemetry.metrics import (
    CANONICAL, CANONICAL_BY_KEY, SEMANTICS, REPRESENTATIONS,
    validate_unit, validate_representation,
)
from app.persistence import schema as s
from app.persistence.repositories import scoped_get, NotFoundInScope


@dataclass(frozen=True)
class CatalogResult:
    row: dict
    replayed: bool
    input_revision: int


def _now():
    return datetime.now(timezone.utc)


def _row(session, table, *conditions):
    result = session.execute(select(table).where(*conditions)).mappings().one_or_none()
    return None if result is None else dict(result)


def _insert(session, table, values):
    new_id = session.execute(table.insert().values(**values)).inserted_primary_key[0]
    return _row(session, table, table.c.id == new_id)


def require_dataset(session, dataset_id):
    v.internal_id(dataset_id, "dataset_id")
    dataset = _row(session, s.datasets, s.datasets.c.id == dataset_id)
    if dataset is None:
        v.fail("dataset_id", "Dataset not found in scope.", "not_found_in_scope")
    return dataset


def require_active_imported(session, dataset_id):
    dataset = require_dataset(session, dataset_id)
    settings = _row(session, s.local_settings, s.local_settings.c.id == 1)
    if settings is None:
        v.fail("settings", "Local settings unavailable.", "storage_unavailable")
    if settings["active_dataset_id"] != dataset_id:
        v.fail("dataset_id", "Active dataset changed; select this dataset explicitly.", "active_dataset_changed")
    if dataset["kind"] != "imported":
        v.fail("dataset_id", "Imported catalog/input writes are not allowed in a demo dataset.", "forbidden_operation")
    return dataset


def _scoped(session, table, dataset_id, row_id, field):
    try:
        return dict(scoped_get(session, table, dataset_id=dataset_id, row_id=row_id))
    except NotFoundInScope:
        v.fail(field, "Record not found in scope.", "not_found_in_scope")


def _advance(session, dataset, *, conflict_code="catalog_key_conflict"):
    revision = dataset["input_revision"]
    if revision >= v.MAX_I64:
        v.fail("input_revision", "Input revision limit reached.", "storage_unavailable")
    result = session.execute(update(s.datasets).where(s.datasets.c.id == dataset["id"],
        s.datasets.c.input_revision == revision).values(input_revision=revision + 1))
    if result.rowcount != 1:
        v.fail("input_revision", "Input revision changed.", conflict_code)
    return revision + 1


def _seed_canonical(session, dataset_id):
    # Used inside dataset creation transaction; no independent revision bump.
    for definition in CANONICAL:
        _insert(session, s.metric_definitions, dict(dataset_id=dataset_id,
            metric_key=definition.metric_key, display_name=definition.display_name,
            unit=definition.unit, semantic_kind=definition.semantic_kind,
            definition_version=definition.definition_version, description=definition.description))


def _register(session, dataset, table, key_conditions, values, *, compare, field):
    existing = _row(session, table, *key_conditions)
    if existing is not None:
        if any((v.canonical_json(existing[k]) != v.canonical_json(values[k])) if k == "metadata"
               else existing[k] != values[k] for k in compare):
            v.fail(field, "Catalog identity already exists with different content.", "catalog_key_conflict")
        return CatalogResult(existing, True, dataset["input_revision"])
    row = _insert(session, table, values)
    revision = _advance(session, dataset)
    return CatalogResult(row, False, revision)


class Catalog:
    def __init__(self, database):
        self.database = database

    def create_dataset(self, body):
        v.fields(body, ("dataset_key", "name"))
        key = v.slug(body["dataset_key"], "dataset_key")
        name = v.text_value(body["name"], "name", 128)
        with self.database.transaction(write=True) as session:
            existing = _row(session, s.datasets, s.datasets.c.dataset_key == key)
            if existing is not None:
                if existing["kind"] != "imported" or existing["name"] != name:
                    v.fail("dataset_key", "Dataset identity already exists with different content or kind.", "catalog_key_conflict")
                return CatalogResult(existing, True, existing["input_revision"])
            dataset = _insert(session, s.datasets, dict(dataset_key=key, name=name,
                kind="imported", created_at=_now(), input_revision=0))
            _seed_canonical(session, dataset["id"])
            revision = _advance(session, dataset)
            dataset["input_revision"] = revision
            return CatalogResult(dataset, False, revision)

    def select_dataset(self, body, *, projection=None):
        """Minimal explicit selection prerequisite for catalog writes.

        No automatic dataset selection on creation, no stale-tab remapping.
        The optional internal projection returns the committed selection snapshot
        from this transaction for the G4.4 transport; existing callers unchanged.
        """
        v.fields(body, ("active_dataset_id", "expected_revision"))
        dataset_id = None if body["active_dataset_id"] is None else v.decimal_id(body["active_dataset_id"], "active_dataset_id")
        expected = v.decimal_id(body["expected_revision"], "expected_revision", allow_zero=True)
        with self.database.transaction(write=True) as session:
            settings = _row(session, s.local_settings, s.local_settings.c.id == 1)
            if settings is None:
                v.fail("settings", "Local settings unavailable.", "storage_unavailable")
            if settings["revision"] != expected:
                v.fail("expected_revision", "Local selection revision changed.", "settings_conflict")
            if dataset_id is not None:
                require_dataset(session, dataset_id)
            if settings["active_dataset_id"] == dataset_id:
                return projection(session) if projection is not None else settings
            if expected >= v.MAX_I64:
                v.fail("expected_revision", "Settings revision limit reached.", "storage_unavailable")
            result = session.execute(update(s.local_settings).where(s.local_settings.c.id == 1,
                s.local_settings.c.revision == expected).values(active_dataset_id=dataset_id,
                revision=expected+1, updated_at=_now()))
            if result.rowcount != 1:
                v.fail("expected_revision", "Local selection revision changed.", "settings_conflict")
            return projection(session) if projection is not None else _row(session, s.local_settings, s.local_settings.c.id == 1)

    def register_source(self, dataset_id, body):
        with self.database.transaction(write=True) as session:
            dataset = require_active_imported(session, dataset_id)
            return _register_source(session, dataset, body)

    def register_service(self, dataset_id, body):
        with self.database.transaction(write=True) as session:
            dataset = require_active_imported(session, dataset_id)
            return _register_service(session, dataset, body)

    def register_definition(self, dataset_id, body):
        v.fields(body, ("metric_key", "display_name", "unit", "semantic_kind"), ("description",))
        key = v.slug(body["metric_key"], "metric_key")
        name = v.text_value(body["display_name"], "display_name", 128)
        unit = v.text_value(body["unit"], "unit", 32)
        if v.has_control(unit):
            v.fail("unit", "Unit must not contain control characters.")
        semantic = v.choice(body["semantic_kind"], SEMANTICS, "semantic_kind")
        description = v.text_value(body.get("description"), "description", 2000, optional=True)
        validate_unit(semantic, unit, "unit")
        with self.database.transaction(write=True) as session:
            dataset = require_active_imported(session, dataset_id)
            values = dict(dataset_id=dataset_id, metric_key=key, display_name=name, unit=unit,
                          semantic_kind=semantic, definition_version=1, description=description)
            canonical = CANONICAL_BY_KEY.get(key)
            if canonical is not None:
                expected = dict(display_name=canonical.display_name, unit=canonical.unit,
                                semantic_kind=canonical.semantic_kind, definition_version=canonical.definition_version,
                                description=canonical.description)
                if any(values[k] != expected[k] for k in expected):
                    v.fail("metric_key", "Canonical metric definition is immutable.", "catalog_key_conflict")
                # An imported dataset must have got all four immutable seeds.
                existing = _row(session, s.metric_definitions,
                    s.metric_definitions.c.dataset_id == dataset_id, s.metric_definitions.c.metric_key == key)
                if existing is None:
                    v.fail("metric_key", "Canonical catalog integrity failure.", "storage_unavailable")
            return _register(session, dataset, s.metric_definitions,
                (s.metric_definitions.c.dataset_id == dataset_id, s.metric_definitions.c.metric_key == key),
                values, compare=("display_name", "unit", "semantic_kind", "definition_version", "description"),
                field="metric_key")

    def register_stream(self, dataset_id, body):
        with self.database.transaction(write=True) as session:
            dataset = require_active_imported(session, dataset_id)
            return _register_stream(session, dataset, body)


# Bound, transaction-scoped helpers shared by normal imported catalog commands
# and the private deterministic demo loader. No caller-supplied dataset kind.
def _register_source(session, dataset, body):
    v.fields(body, ("source_key", "name"))
    key = v.slug(body["source_key"], "source_key")
    name = v.text_value(body["name"], "name", 128)
    dataset_id = dataset["id"]
    kind = "demo" if dataset["kind"] == "demo" else "import"
    values = dict(dataset_id=dataset_id, source_key=key, name=name, kind=kind, created_at=_now())
    return _register(session, dataset, s.telemetry_sources,
        (s.telemetry_sources.c.dataset_id == dataset_id, s.telemetry_sources.c.source_key == key),
        values, compare=("name", "kind"), field="source_key")


def _register_service(session, dataset, body):
    v.fields(body, ("service_key", "display_name"), ("description", "metadata"))
    key = v.slug(body["service_key"], "service_key")
    name = v.text_value(body["display_name"], "display_name", 128)
    description = v.text_value(body.get("description"), "description", 2000, optional=True)
    metadata = v.json_object(body.get("metadata"), "metadata")
    dataset_id = dataset["id"]
    values = dict(dataset_id=dataset_id, service_key=key, display_name=name,
                  description=description, metadata=None if metadata is None else metadata.mapping(),
                  created_at=_now())
    return _register(session, dataset, s.services,
        (s.services.c.dataset_id == dataset_id, s.services.c.service_key == key),
        values, compare=("display_name", "description", "metadata"), field="service_key")


def _register_stream(session, dataset, body):
    v.fields(body, ("service_id", "metric_definition_id", "source_id", "representation"))
    service_id = v.decimal_id(body["service_id"], "service_id")
    definition_id = v.decimal_id(body["metric_definition_id"], "metric_definition_id")
    source_id = v.decimal_id(body["source_id"], "source_id")
    rep = v.choice(body["representation"], REPRESENTATIONS, "representation")
    dataset_id = dataset["id"]
    _scoped(session, s.services, dataset_id, service_id, "service_id")
    definition = _scoped(session, s.metric_definitions, dataset_id, definition_id, "metric_definition_id")
    source = _scoped(session, s.telemetry_sources, dataset_id, source_id, "source_id")
    expected_kind = "demo" if dataset["kind"] == "demo" else "import"
    if source["kind"] != expected_kind:
        v.fail("source_id", "Source is incompatible with dataset.", "forbidden_operation")
    validate_unit(definition["semantic_kind"], definition["unit"], "unit")
    validate_representation(definition["semantic_kind"], rep, "representation")
    canonical = CANONICAL_BY_KEY.get(definition["metric_key"])
    if canonical and any(definition[k] != getattr(canonical, k) for k in ("unit", "semantic_kind", "definition_version")):
        v.fail("metric_definition_id", "Canonical catalog integrity failure.", "storage_unavailable")
    values = dict(dataset_id=dataset_id, service_id=service_id, metric_definition_id=definition_id,
                  source_id=source_id, representation=rep)
    return _register(session, dataset, s.metric_streams,
        (s.metric_streams.c.dataset_id == dataset_id, s.metric_streams.c.service_id == service_id,
         s.metric_streams.c.metric_definition_id == definition_id), values,
        compare=("source_id", "representation"), field="representation")
