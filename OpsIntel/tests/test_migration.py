from alembic import command
from sqlalchemy import inspect, text, select
import pytest

from app.persistence import schema as s
from app.persistence.database import Database
from app.persistence.migrate import migration_config, upgrade_head

# Independent field registry transcribed from G1.2 plus the two approved CR-01 fields.
FIELDS = {
"datasets": "id dataset_key name kind created_at input_revision demo_scenario demo_seed demo_version",
"telemetry_sources": "id dataset_id source_key name kind created_at",
"services": "id dataset_id service_key display_name description metadata created_at",
"metric_definitions": "id dataset_id metric_key display_name unit semantic_kind definition_version description",
"metric_streams": "id dataset_id service_id metric_definition_id source_id representation",
"import_batches": "id dataset_id source_id batch_key payload_digest status received_at completed_at accepted_count duplicate_count rejected_count error_summary",
"telemetry_events": "id dataset_id service_id source_id first_batch_id external_event_key kind event_at ingested_at input_revision content_digest",
"metric_observations": "event_id dataset_id service_id event_kind source_id observed_at metric_stream_id representation window_start scalar_value numerator_count denominator_count total_value sample_count",
"log_events": "event_id dataset_id service_id event_kind level message error_code trace_id context",
"deployments": "event_id dataset_id service_id event_kind version deployment_status previous_version change_ref summary metadata",
"operational_events": "event_id dataset_id service_id event_kind event_type summary severity context",
"analysis_runs": "id dataset_id service_id range_from range_to input_revision strategy_version configuration_snapshot request_fingerprint attempt_no status requested_at started_at finished_at result_summary error_summary",
"detected_signals": "id dataset_id service_id first_run_id anchor_event_id detector_key detector_version signal_fingerprint signal_type event_at detected_at severity observed_value baseline_value deviation direction metric_definition_id explanation",
"signal_evidence": "id dataset_id service_id signal_id event_id role reason",
"incidents": "id dataset_id service_id episode_key status opened_at acknowledged_at resolved_at lifecycle_version",
"incident_revisions": "id dataset_id service_id incident_id analysis_run_id revision_no content_fingerprint title summary severity started_at last_evidence_at first_detected_at generated_at investigation_state limitations qualification_state",
"incident_evidence": "id dataset_id service_id incident_revision_id event_id signal_id relationship explanation",
"cause_hypotheses": "id dataset_id service_id incident_revision_id rule_key rank summary explanation evidence_strength limitations rule_version",
"hypothesis_evidence": "id dataset_id service_id incident_revision_id hypothesis_id incident_evidence_id role rationale",
"recommendations": "id dataset_id service_id incident_revision_id hypothesis_id recommendation_key priority title advice rationale",
"recommendation_evidence": "id dataset_id service_id incident_revision_id recommendation_id incident_evidence_id rationale",
"lifecycle_events": "id dataset_id service_id incident_id sequence_no action from_status to_status occurred_at note command_key observed_revision_id",
"local_settings": "id active_dataset_id updated_at revision",
}


def test_all_tables_and_fields(target, db):
    with db.transaction() as session:
        inspector = inspect(session.connection())
        names = set(inspector.get_table_names())
        assert names == set(FIELDS) | {"alembic_version"}
        raw = set(session.scalars(text("SELECT name FROM sqlite_master WHERE type='table'")))
        assert raw == names | {"sqlite_sequence"}
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "0001_foundation"
        assert session.execute(text("PRAGMA foreign_key_check")).all() == []
        assert session.scalar(text("PRAGMA integrity_check")) == "ok"
        for table, cols in FIELDS.items():
            assert set(c["name"] for c in inspector.get_columns(table)) == set(cols.split())
            assert set(s.metadata.tables[table].c.keys()) == set(cols.split())
        for tbl, field in [("lifecycle_events", "observed_revision_id"), ("incident_revisions", "qualification_state")]:
            assert next(c for c in inspector.get_columns(tbl) if c["name"] == field)["nullable"] is False


@pytest.mark.parametrize("name", sorted(FIELDS))
def test_physical_constraints_indexes_and_pk(db, name):
    table = s.metadata.tables[name]
    with db.transaction() as session:
        ins = inspect(session.connection())
        assert set(ins.get_pk_constraint(name)["constrained_columns"]) == set(table.primary_key.columns.keys())
        actual = {f["name"]: (tuple(f["constrained_columns"]), f["referred_table"],
                              tuple(f["referred_columns"]), f["options"].get("ondelete"))
                  for f in ins.get_foreign_keys(name)}
        expected = {f.name: (tuple(f.columns.keys()), f.referred_table.name,
                            tuple(e.column.name for e in f.elements), "RESTRICT")
                    for f in table.foreign_key_constraints}
        assert actual == expected
        assert {c["name"] for c in ins.get_check_constraints(name)} == {c.name for c in table.constraints if c.__class__.__name__=="CheckConstraint"}
        assert {c["name"]: tuple(c["column_names"]) for c in ins.get_unique_constraints(name)} == {
            c.name: tuple(c.columns.keys()) for c in table.constraints if c.__class__.__name__=="UniqueConstraint"}
        assert {i["name"]: tuple(i["column_names"]) for i in ins.get_indexes(name)} == {
            i.name: tuple(i.columns.keys()) for i in table.indexes}
        ddl = session.scalar(text("SELECT sql FROM sqlite_master WHERE type='table' AND name=:name"), {"name": name})
        assert ("AUTOINCREMENT" in ddl) == (name != "local_settings" and "event_id" not in table.primary_key.columns.keys())


def test_settings_initial_only_and_migration_idempotent(target):
    upgrade_head(target)
    command.check(migration_config(target))
    with Database(target).open() as db, db.transaction() as session:
        settings = session.execute(select(s.local_settings)).mappings().one()
        assert settings["id"] == 1 and settings["active_dataset_id"] is None and settings["revision"] == 0
        assert settings["updated_at"].utcoffset().total_seconds() == 0
        for table in s.metadata.tables.values():
            if table.name != "local_settings":
                assert session.execute(select(table)).first() is None


def test_destructive_downgrade_refused(target):
    with pytest.raises(RuntimeError, match="destructive"):
        command.downgrade(migration_config(target), "base")
    with Database(target).open() as db, db.transaction() as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "0001_foundation"


def test_initial_migration_failure_rolls_back_ddl(tmp_path):
    import sqlite3
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from app.config import DatabaseTarget
    target=DatabaseTarget.temporary(tmp_path)
    def inject(connection,cursor,statement,parameters,context,executemany):
        if "CREATE TABLE incident_revisions" in statement:
            raise RuntimeError("injected migration failure")
    event.listen(Engine,"before_cursor_execute",inject)
    try:
        with pytest.raises(RuntimeError,match="injected migration"):
            upgrade_head(target)
    finally:
        event.remove(Engine,"before_cursor_execute",inject)
    with sqlite3.connect(target.path) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[]
    upgrade_head(target)
    with Database(target).open() as db, db.transaction() as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version"))=="0001_foundation"
