"""Approved G1 relational contracts; Core tables are the persistence models.

Foreign keys explicitly carry dataset, service and incident/revision scope.
Cross-row semantic invariants (one matching payload, interval overlap, run
scope when service nullable, immutable facts, complete evidence/history) are
enforced by later application transaction services, not a misleading FK.
"""
from sqlalchemy import (
    BigInteger, Integer, String, Text, MetaData, Table, Column, CheckConstraint,
    ForeignKeyConstraint, UniqueConstraint, Index,
)
from .types import UTCDateTime, FiniteFloat, ExactInteger, JSONObject

metadata = MetaData(naming_convention={
    "pk": "pk_%(table_name)s", "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s", "ix": "ix_%(table_name)s_%(column_0_name)s",
})
ID = BigInteger().with_variant(Integer, "sqlite")


def ident():
    return Column("id", ID, primary_key=True, autoincrement=True)


def ref(name, nullable=False):
    return Column(name, ID, nullable=nullable)


def number(name, nullable=False, default=None):
    kw = {"server_default": str(default)} if default is not None else {}
    return Column(name, ExactInteger(), nullable=nullable, **kw)


def time(name, nullable=False):
    return Column(name, UTCDateTime(), nullable=nullable)


def string(name, length=128, nullable=False):
    return Column(name, String(length), nullable=nullable)


def prose(name, nullable=False):
    return Column(name, Text, nullable=nullable)


def obj(name, nullable=False, bounded=False):
    return Column(name, JSONObject(bounded), nullable=nullable)


def val(name):
    return Column(name, FiniteFloat(), nullable=True)


def check(name, expression):
    return CheckConstraint(expression, name=name)


def enum(name, *values):
    return check(name + "_enum", name + " IN (" + ", ".join(repr(v) for v in values) + ")")


def positive(name, minimum=1):
    return check(name + "_integer", f"{name} >= {minimum} AND {name} = CAST({name} AS BIGINT)")


def finite(name):
    return check(name + "_finite", f"{name} BETWEEN -1.7976931348623157e308 AND 1.7976931348623157e308")


def uq(name, *cols):
    return UniqueConstraint(*cols, name=name)


def fk(name, cols, target, target_cols):
    return ForeignKeyConstraint(cols, [f"{target}.{c}" for c in target_cols],
                                name=name, ondelete="RESTRICT")


def dataset_fk(table, col="dataset_id"):
    return fk("fk_" + table + "_dataset", [col], "datasets", ["id"])


def scoped(table, target, key, *scope, suffix=None):
    return fk("fk_" + table + "_" + (suffix or key), [*scope, key], target, [*scope, "id"])


DS = ("dataset_id",)
SS = ("dataset_id", "service_id")
RS = (*SS, "incident_revision_id")
REVISION_SCOPE = (*SS, "incident_id")
SEVERITY = ("low", "medium", "high", "critical")
STATUS = ("open", "in_progress", "resolved")
REPRESENTATION = ("gauge", "count_ratio", "sample_mean", "reported_point")
EVENT_KIND = ("metric", "log", "deployment", "operational")


def root(name, *elements):
    return Table(name, metadata, ident(), *elements, positive("id"),
                 sqlite_autoincrement=True)


def scope_unique(name, *scope):
    return uq("uq_" + name + "_scope", *scope, "id")


def service_fk(table):
    return scoped(table, "services", "service_id", *DS)


def revision_fk(table):
    return scoped(table, "incident_revisions", "incident_revision_id", *SS)


def run_fk(table, key):
    return scoped(table, "analysis_runs", key, *DS)


def nonblank(name, limit):
    return check(name + "_text", f"length(trim({name})) > 0 AND length({name}) <= {limit}")


datasets = root("datasets", string("dataset_key", 64), string("name"),
    string("kind", 16), time("created_at"), number("input_revision", default=0),
    string("demo_scenario", nullable=True), number("demo_seed", nullable=True),
    string("demo_version", nullable=True), uq("uq_datasets_key", "dataset_key"),
    enum("kind", "demo", "imported"), positive("input_revision", 0),
    nonblank("dataset_key", 64), nonblank("name", 128),
    check("demo_provenance", "(kind = 'demo' AND demo_scenario IS NOT NULL AND demo_seed IS NOT NULL AND demo_version IS NOT NULL) OR "
          "(kind = 'imported' AND demo_scenario IS NULL AND demo_seed IS NULL AND demo_version IS NULL)"))

telemetry_sources = root("telemetry_sources", ref("dataset_id"), string("source_key", 64),
    string("name"), string("kind", 16), time("created_at"), dataset_fk("telemetry_sources"),
    uq("uq_telemetry_sources_key", "dataset_id", "source_key"), scope_unique("telemetry_sources", *DS),
    enum("kind", "demo", "import"), nonblank("source_key", 64), nonblank("name", 128))

services = root("services", ref("dataset_id"), string("service_key", 64), string("display_name"),
    string("description", 2000, True), obj("metadata", True, True), time("created_at"),
    dataset_fk("services"), uq("uq_services_key", "dataset_id", "service_key"),
    scope_unique("services", *DS), nonblank("service_key", 64), nonblank("display_name", 128))

metric_definitions = root("metric_definitions", ref("dataset_id"), string("metric_key", 64),
    string("display_name"), string("unit", 32), string("semantic_kind", 32),
    number("definition_version"), string("description", 2000, True),
    dataset_fk("metric_definitions"), uq("uq_metric_definitions_key", "dataset_id", "metric_key"),
    scope_unique("metric_definitions", *DS), enum("semantic_kind", "gauge", "mean_duration", "count_ratio"),
    positive("definition_version"), nonblank("metric_key", 64), nonblank("display_name", 128),
    nonblank("unit", 32), check("semantic_unit", "semantic_kind = 'gauge' OR "
        "(semantic_kind = 'mean_duration' AND unit = 'ms') OR (semantic_kind = 'count_ratio' AND unit = 'percent')"))

metric_streams = root("metric_streams", ref("dataset_id"), ref("service_id"), ref("metric_definition_id"),
    ref("source_id"), string("representation", 32), service_fk("metric_streams"),
    scoped("metric_streams", "metric_definitions", "metric_definition_id", *DS),
    scoped("metric_streams", "telemetry_sources", "source_id", *DS),
    uq("uq_metric_streams_canonical", *SS, "metric_definition_id"),
    uq("uq_metric_streams_observation_scope", *SS, "source_id", "id", "representation"),
    enum("representation", *REPRESENTATION))

import_batches = root("import_batches", ref("dataset_id"), ref("source_id"),
    string("batch_key"), string("payload_digest", 64), string("status", 16),
    time("received_at"), time("completed_at", True), number("accepted_count", default=0),
    number("duplicate_count", default=0), number("rejected_count", default=0), obj("error_summary", True),
    scoped("import_batches", "telemetry_sources", "source_id", *DS),
    uq("uq_import_batches_key", *DS, "source_id", "batch_key"),
    scope_unique("import_batches", *DS, "source_id"), enum("status", "received", "accepted", "rejected"),
    *(positive(n, 0) for n in ("accepted_count", "duplicate_count", "rejected_count")),
    nonblank("batch_key", 128), nonblank("payload_digest", 64),
    check("completed_status", "(status = 'received' AND completed_at IS NULL) OR "
          "(status <> 'received' AND completed_at IS NOT NULL AND completed_at >= received_at)"))

telemetry_events = root("telemetry_events", ref("dataset_id"), ref("service_id"), ref("source_id"), ref("first_batch_id"),
    string("external_event_key"), string("kind", 16), time("event_at"), time("ingested_at"),
    number("input_revision"), string("content_digest", 64), service_fk("telemetry_events"),
    scoped("telemetry_events", "telemetry_sources", "source_id", *DS),
    scoped("telemetry_events", "import_batches", "first_batch_id", *DS, "source_id"),
    uq("uq_telemetry_events_external", *DS, "source_id", "external_event_key"),
    scope_unique("telemetry_events", *SS),
    uq("uq_telemetry_events_typed_scope", *SS, "id", "kind"),
    uq("uq_telemetry_events_metric_scope", *SS, "source_id", "id", "kind", "event_at"),
    enum("kind", *EVENT_KIND), positive("input_revision"), nonblank("external_event_key", 128),
    nonblank("content_digest", 64))

def payload(name, kind, *elements):
    return Table(name, metadata, Column("event_id", ID, primary_key=True, autoincrement=False),
        ref("dataset_id"), ref("service_id"), string("event_kind", 16), *elements,
        fk("fk_" + name + "_event", [*SS, "event_id", "event_kind"], "telemetry_events", [*SS, "id", "kind"]),
        check("fixed_kind", f"event_kind = '{kind}'"), positive("event_id"))

metric_observations = payload("metric_observations", "metric",
    ref("source_id"), time("observed_at"), ref("metric_stream_id"), string("representation", 32),
    time("window_start", True), val("scalar_value"), number("numerator_count", True),
    number("denominator_count", True), val("total_value"), number("sample_count", True),
    fk("fk_metric_observations_exact_event", [*SS, "source_id", "event_id", "event_kind", "observed_at"],
       "telemetry_events", [*SS, "source_id", "id", "kind", "event_at"]),
    fk("fk_metric_observations_stream", [*SS, "source_id", "metric_stream_id", "representation"],
       "metric_streams", [*SS, "source_id", "id", "representation"]),
    uq("uq_metric_observations_slot", "metric_stream_id", "observed_at"),
    enum("representation", *REPRESENTATION),
    finite("scalar_value"), finite("total_value"),
    *(positive(n, 0) for n in ("numerator_count", "denominator_count", "sample_count")),
    check("shape", """(
        representation IN ('gauge','reported_point') AND scalar_value IS NOT NULL
        AND window_start IS NULL AND numerator_count IS NULL AND denominator_count IS NULL
        AND total_value IS NULL AND sample_count IS NULL
    ) OR (
        representation = 'count_ratio' AND window_start IS NOT NULL AND window_start < observed_at
        AND scalar_value IS NULL AND numerator_count IS NOT NULL AND denominator_count IS NOT NULL
        AND numerator_count <= denominator_count AND total_value IS NULL AND sample_count IS NULL
    ) OR (
        representation = 'sample_mean' AND window_start IS NOT NULL AND window_start < observed_at
        AND scalar_value IS NULL AND numerator_count IS NULL AND denominator_count IS NULL
        AND total_value IS NOT NULL AND total_value >= 0 AND sample_count IS NOT NULL
        AND (sample_count > 0 OR total_value = 0)
    )"""))

log_events = payload("log_events", "log", string("level", 16), string("message", 4096),
    string("error_code", nullable=True), string("trace_id", nullable=True), obj("context", True, True),
    enum("level", "debug", "info", "warning", "error", "critical"), nonblank("message", 4096))
deployments = payload("deployments", "deployment", string("version"),
    string("deployment_status", 16, True), string("previous_version", nullable=True),
    string("change_ref", nullable=True), string("summary", 2000, True), obj("metadata", True, True),
    enum("deployment_status", "succeeded", "failed", "in_progress", "unknown"), nonblank("version", 128))
operational_events = payload("operational_events", "operational", string("event_type", 64),
    string("summary", 2000), string("severity", 16, True), obj("context", True, True),
    enum("severity", *SEVERITY), nonblank("event_type", 64), nonblank("summary", 2000))

analysis_runs = root("analysis_runs", ref("dataset_id"), ref("service_id", True),
    time("range_from"), time("range_to"), number("input_revision"), string("strategy_version"),
    obj("configuration_snapshot"), string("request_fingerprint", 64), number("attempt_no"),
    string("status", 16), time("requested_at"), time("started_at", True), time("finished_at", True),
    obj("result_summary", True), obj("error_summary", True), dataset_fk("analysis_runs"),
    service_fk("analysis_runs"), scope_unique("analysis_runs", *DS),
    uq("uq_analysis_runs_attempt", *DS, "request_fingerprint", "attempt_no"),
    positive("input_revision", 0), positive("attempt_no"), enum("status", "queued", "running", "succeeded", "failed"),
    check("range", "range_from < range_to"))

detected_signals = root("detected_signals", ref("dataset_id"), ref("service_id"), ref("first_run_id"),
    ref("anchor_event_id"), string("detector_key", 64), string("detector_version"), string("signal_fingerprint", 64),
    string("signal_type", 40), time("event_at"), time("detected_at"), string("severity", 16),
    val("observed_value"), val("baseline_value"), val("deviation"), string("direction", 16, True),
    ref("metric_definition_id", True), prose("explanation"),
    service_fk("detected_signals"), run_fk("detected_signals", "first_run_id"),
    scoped("detected_signals", "telemetry_events", "anchor_event_id", *SS),
    scoped("detected_signals", "metric_definitions", "metric_definition_id", *DS),
    scope_unique("detected_signals", *SS), uq("uq_detected_signals_fingerprint", *SS, "signal_fingerprint"),
    enum("severity", *SEVERITY),
    enum("signal_type", "metric_threshold_confirmed", "metric_threshold_candidate",
         "metric_pressure_confirmed", "metric_deviation", "metric_reported_trend", "classified_log", "unclassified_error"),
    *(finite(n) for n in ("observed_value", "baseline_value", "deviation")))

signal_evidence = root("signal_evidence", ref("dataset_id"), ref("service_id"), ref("signal_id"), ref("event_id"),
    string("role", 16), prose("reason"), scoped("signal_evidence", "detected_signals", "signal_id", *SS),
    scoped("signal_evidence", "telemetry_events", "event_id", *SS),
    uq("uq_signal_evidence_role", "signal_id", "event_id", "role"),
    enum("role", "anchor", "baseline", "support", "context"))

incidents = root("incidents", ref("dataset_id"), ref("service_id"), string("episode_key"),
    string("status", 16), time("opened_at"), time("acknowledged_at", True), time("resolved_at", True),
    number("lifecycle_version"), service_fk("incidents"), scope_unique("incidents", *SS),
    uq("uq_incidents_episode", *SS, "episode_key"), enum("status", *STATUS),
    positive("lifecycle_version"),
    check("state_times", "(acknowledged_at IS NULL OR acknowledged_at >= opened_at) AND "
          "((status = 'open' AND resolved_at IS NULL) OR "
          "(status = 'in_progress' AND acknowledged_at IS NOT NULL AND resolved_at IS NULL) OR "
          "(status = 'resolved' AND resolved_at IS NOT NULL AND resolved_at >= opened_at "
          "AND (acknowledged_at IS NULL OR resolved_at >= acknowledged_at)))"))

incident_revisions = root("incident_revisions", ref("dataset_id"), ref("service_id"), ref("incident_id"),
    ref("analysis_run_id"), number("revision_no"), string("content_fingerprint", 64),
    string("title", 256), prose("summary"), string("severity", 16), time("started_at"), time("last_evidence_at"),
    time("first_detected_at"), time("generated_at"), string("investigation_state", 32),
    prose("limitations", True), string("qualification_state", 32),
    scoped("incident_revisions", "incidents", "incident_id", *SS), run_fk("incident_revisions", "analysis_run_id"),
    scope_unique("incident_revisions", *SS),
    uq("uq_incident_revisions_incident_scope", *REVISION_SCOPE, "id"),
    uq("uq_incident_revisions_number", "incident_id", "revision_no"),
    positive("revision_no"), enum("severity", *SEVERITY),
    enum("investigation_state", "supported", "insufficient_evidence"),
    enum("qualification_state", "qualified", "no_longer_qualifies"),
    check("withdrawn_state", "qualification_state = 'qualified' OR investigation_state = 'insufficient_evidence'"),
    check("time_order", "started_at <= last_evidence_at AND first_detected_at <= generated_at"))

incident_evidence = root("incident_evidence", ref("dataset_id"), ref("service_id"), ref("incident_revision_id"),
    ref("event_id", True), ref("signal_id", True), string("relationship", 32), prose("explanation"),
    revision_fk("incident_evidence"), scoped("incident_evidence", "telemetry_events", "event_id", *SS),
    scoped("incident_evidence", "detected_signals", "signal_id", *SS),
    scope_unique("incident_evidence", *RS),
    uq("uq_incident_evidence_event", "incident_revision_id", "event_id"),
    uq("uq_incident_evidence_signal", "incident_revision_id", "signal_id"),
    check("one_reference", "(event_id IS NOT NULL AND signal_id IS NULL) OR (event_id IS NULL AND signal_id IS NOT NULL)"),
    enum("relationship", "symptom", "context", "candidate_change", "conflicting"))

cause_hypotheses = root("cause_hypotheses", ref("dataset_id"), ref("service_id"), ref("incident_revision_id"),
    string("rule_key", 64), number("rank"), prose("summary"), prose("explanation"),
    string("evidence_strength", 16), prose("limitations"), string("rule_version"),
    revision_fk("cause_hypotheses"), scope_unique("cause_hypotheses", *RS),
    uq("uq_cause_hypotheses_rank", "incident_revision_id", "rank"),
    uq("uq_cause_hypotheses_rule", "incident_revision_id", "rule_key"),
    positive("rank"), enum("evidence_strength", "weak", "moderate", "strong"))

hypothesis_evidence = root("hypothesis_evidence", ref("dataset_id"), ref("service_id"), ref("incident_revision_id"),
    ref("hypothesis_id"), ref("incident_evidence_id"), string("role", 16), prose("rationale"),
    scoped("hypothesis_evidence", "cause_hypotheses", "hypothesis_id", *RS),
    scoped("hypothesis_evidence", "incident_evidence", "incident_evidence_id", *RS),
    uq("uq_hypothesis_evidence_link", "hypothesis_id", "incident_evidence_id"),
    enum("role", "supports", "conflicts", "context"))

recommendations = root("recommendations", ref("dataset_id"), ref("service_id"), ref("incident_revision_id"),
    ref("hypothesis_id", True), string("recommendation_key", 128), number("priority"), string("title", 256),
    prose("advice"), prose("rationale"), revision_fk("recommendations"),
    scoped("recommendations", "cause_hypotheses", "hypothesis_id", *RS), scope_unique("recommendations", *RS),
    uq("uq_recommendations_key", "incident_revision_id", "recommendation_key"),
    uq("uq_recommendations_priority", "incident_revision_id", "priority"), positive("priority"))

recommendation_evidence = root("recommendation_evidence", ref("dataset_id"), ref("service_id"),
    ref("incident_revision_id"), ref("recommendation_id"), ref("incident_evidence_id"), prose("rationale"),
    scoped("recommendation_evidence", "recommendations", "recommendation_id", *RS),
    scoped("recommendation_evidence", "incident_evidence", "incident_evidence_id", *RS),
    uq("uq_recommendation_evidence_link", "recommendation_id", "incident_evidence_id"))

lifecycle_events = root("lifecycle_events", ref("dataset_id"), ref("service_id"), ref("incident_id"),
    number("sequence_no"), string("action", 16), string("from_status", 16, True), string("to_status", 16),
    time("occurred_at"), string("note", 2000, True), string("command_key", nullable=True), ref("observed_revision_id"),
    scoped("lifecycle_events", "incidents", "incident_id", *SS),
    scoped("lifecycle_events", "incident_revisions", "observed_revision_id", *REVISION_SCOPE),
    uq("uq_lifecycle_events_sequence", "incident_id", "sequence_no"),
    uq("uq_lifecycle_events_command", "incident_id", "command_key"),
    positive("sequence_no"), enum("action", "opened", "acknowledged", "started", "resolved"),
    enum("from_status", *STATUS), enum("to_status", *STATUS),
    check("transition", """(
      action = 'opened' AND sequence_no = 1 AND from_status IS NULL AND to_status = 'open' AND command_key IS NULL
    ) OR (
      action <> 'opened' AND sequence_no > 1 AND from_status IS NOT NULL
      AND command_key IS NOT NULL AND length(trim(command_key)) > 0
      AND ((action = 'acknowledged' AND from_status = 'open' AND to_status = 'open')
        OR (action = 'started' AND from_status = 'open' AND to_status = 'in_progress')
        OR (action = 'resolved' AND from_status IN ('open','in_progress') AND to_status = 'resolved'
            AND note IS NOT NULL AND length(trim(note)) > 0))
    )"""),
    check("note_length", "note IS NULL OR length(note) <= 2000"))

local_settings = Table("local_settings", metadata,
    Column("id", Integer, primary_key=True, autoincrement=False), ref("active_dataset_id", True),
    time("updated_at"), number("revision", default=0), dataset_fk("local_settings", "active_dataset_id"),
    check("singleton", "id = 1"), positive("revision", 0))

# Indexes for approved range and state paths, not speculative caches.
Index("ix_events_service_time", telemetry_events.c.dataset_id, telemetry_events.c.service_id, telemetry_events.c.event_at, telemetry_events.c.id)
Index("ix_events_kind_time", telemetry_events.c.dataset_id, telemetry_events.c.kind, telemetry_events.c.event_at, telemetry_events.c.id)
Index("ix_runs_status_time", analysis_runs.c.dataset_id, analysis_runs.c.status, analysis_runs.c.requested_at, analysis_runs.c.id)
Index("ix_runs_service_time", analysis_runs.c.dataset_id, analysis_runs.c.service_id, analysis_runs.c.requested_at)
Index("ix_signals_service_time", detected_signals.c.dataset_id, detected_signals.c.service_id, detected_signals.c.event_at, detected_signals.c.id)
Index("ix_incidents_status_service", incidents.c.dataset_id, incidents.c.status, incidents.c.service_id, incidents.c.id)
Index("ix_incidents_opened", incidents.c.dataset_id, incidents.c.service_id, incidents.c.opened_at, incidents.c.id)
Index("ix_lifecycle_record_time", lifecycle_events.c.dataset_id, lifecycle_events.c.action, lifecycle_events.c.occurred_at, lifecycle_events.c.id)
# Child FK index where no leading unique/PK/explicit index already covers it.
for table in metadata.tables.values():
    for constraint in sorted(table.foreign_key_constraints, key=lambda c: c.name):
        columns = tuple(c.name for c in constraint.columns)
        existing = [tuple(c.name for c in table.primary_key.columns)]
        existing += [tuple(c.name for c in x.columns) for x in table.constraints if isinstance(x, UniqueConstraint)]
        existing += [tuple(c.name for c in x.columns) for x in table.indexes]
        if not any(x[:len(columns)] == columns for x in existing):
            Index("ix_" + constraint.name[3:], *(table.c[c] for c in columns))
