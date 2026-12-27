from dataclasses import replace
import pytest
from sqlalchemy import select, func, event as sa_event, update
from sqlalchemy.engine import Engine

from app.application.catalog import Catalog
from app.application.normalization import validate_batch, resolve_batch
from app.domain.ingestion.validation import ContractError
from app.domain.ingestion.normalize import parse_json_batch
from app.persistence import schema as s
from test_catalog_g23 import create_selected, choose, current, stream_body
from test_normalization_g23 import (
    metric, gauge, ratio, mean, event, raw, envelope, csv_bytes, csv_parse, GOOD_ROW, bad, TIME, START,
)


def import_batch(d,records=None,source="source",batch_key="batch"):
    return parse_json_batch(raw(envelope(records,dataset_id=str(d),source_key=source,batch_key=batch_key)),
                            dataset_id=d)


@pytest.fixture
def setup(db):
    c,d=create_selected(db)
    source=c.register_source(d,{"source_key":"source","name":"Source"}).row["id"]
    service=c.register_service(d,{"service_key":"order","display_name":"Order"}).row["id"]
    definitions={r["metric_key"]:r["id"] for r in current(db,s.metric_definitions) if r["dataset_id"]==d}
    streams={}
    for key,rep in (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean"),
                    ("db_connections","gauge")):
        streams[key]=c.register_stream(d,stream_body(service,definitions[key],source,rep)).row["id"]
    return c,d,source,service,definitions,streams


def assert_no_operational_writes(db):
    with db.transaction() as session:
        for table in (s.telemetry_events,s.metric_observations,s.log_events,s.deployments,s.operational_events,
                      s.import_batches,s.analysis_runs,s.detected_signals,s.incidents,s.incident_revisions,
                      s.signal_evidence,s.incident_evidence,s.cause_hypotheses,s.recommendations,s.lifecycle_events):
            assert session.scalar(select(func.count()).select_from(table))==0


def test_resolves_all_types_without_database_mutation(db,setup):
    c,d,source,service,definitions,streams=setup
    b=import_batch(d,[metric(),metric(ratio(),external_event_key="ratio"),metric(mean(),external_event_key="mean"),
       metric(gauge(metric_key="db_connections",scalar_value=100),external_event_key="db"),
       event("log",{"level":"error","message":"reported pool timeout","error_code":"POOL_TIMEOUT"},external_event_key="log"),
       event("deployment",{"version":"v2.8.0"},external_event_key="release"),
       event("operational",{"event_type":"restart","summary":"restart recorded"},external_event_key="op")])
    before=current(db,s.datasets)
    result=validate_batch(db,b)
    assert result.source_id==source and result.input_revision==7
    assert [r.service_id for r in result.records]==[service]*7
    assert [r.metric_stream_id for r in result.records]==[streams[k] for k in ("cpu_usage","error_rate","response_time","db_connections")]+[None]*3
    assert result.records[1].metric_definition.identity()=={"metric_key":"error_rate","unit":"percent","semantic_kind":"count_ratio","definition_version":1}
    assert result.records[4].record.data.error_code=="POOL_TIMEOUT"
    assert all(len(r.content_digest)==64 for r in result.records)
    assert current(db,s.datasets)==before
    assert_no_operational_writes(db)


def test_resolved_digest_storage_semantics_and_replay_independent_provenance(db,setup):
    c,d,source,service,definitions,streams=setup
    first=validate_batch(db,import_batch(d,[metric()]))
    second=validate_batch(db,import_batch(d,[metric(gauge(scalar_value=95.0),event_at="2026-12-19T20:31:00+05:30")],batch_key="other"))
    assert first.batch.payload_digest==second.batch.payload_digest
    assert first.records[0].content_digest==second.records[0].content_digest
    csv=csv_parse(csv_bytes([GOOD_ROW]),dataset_id=d)
    assert validate_batch(db,csv).records[0].content_digest==first.records[0].content_digest
    different_key=validate_batch(db,import_batch(d,[metric(external_event_key="other-key")]))
    assert different_key.batch.payload_digest!=first.batch.payload_digest
    assert different_key.records[0].content_digest==first.records[0].content_digest
    changed=validate_batch(db,import_batch(d,[metric(gauge(scalar_value=96))]))
    assert changed.records[0].content_digest!=first.records[0].content_digest
    derived=first.records[0]
    altered_definition=replace(derived.metric_definition, definition_version=2)
    assert replace(derived,metric_definition=altered_definition).content_digest!=derived.content_digest
    c.register_source(d,{"source_key":"new","name":"New"})
    refreshed=validate_batch(db,first.batch)
    assert refreshed.input_revision==first.input_revision+1
    assert refreshed.records[0].content_digest==first.records[0].content_digest
    assert_no_operational_writes(db)


def test_no_implicit_registry_creation_for_unknown_source_service_metric_stream(db,setup):
    c,d,source,service,definitions,streams=setup
    before={t.name:current(db,t) for t in (s.datasets,s.services,s.telemetry_sources,s.metric_definitions,s.metric_streams)}
    err=bad("unknown_source",validate_batch,db,import_batch(d,source="missing"))
    assert err.field=="source_key"
    err=bad("unknown_service",validate_batch,db,import_batch(d,[metric(),metric(service_key="missing")]))
    assert err.field=="records[1].service_key"
    err=bad("unknown_metric",validate_batch,db,import_batch(d,[metric(gauge(metric_key="unknown"))]))
    assert err.field=="records[0].data.metric_key"
    assert {t.name:current(db,t) for t in (s.datasets,s.services,s.telemetry_sources,s.metric_definitions,s.metric_streams)}==before
    c.register_definition(d,{"metric_key":"unmapped","display_name":"Unmapped","unit":"count","semantic_kind":"gauge"})
    bad("unknown_stream",validate_batch,db,import_batch(d,[metric(gauge(metric_key="unmapped"))]))
    other=c.register_source(d,{"source_key":"other","name":"Other"})
    bad("unknown_stream",validate_batch,db,import_batch(d,source="other"))
    assert_no_operational_writes(db)


def test_fixed_representation_and_custom_semantics(db,setup):
    c,d,source,service,definitions,streams=setup
    # Same canonical mean metric can be reported in general, but this service
    # has a sample_mean stream and cannot mix reported-only points.
    bad("unsupported_semantic",validate_batch,db,import_batch(d,[metric(gauge(metric_key="response_time",representation="reported_point"))]))
    ratio_def=c.register_definition(d,{"metric_key":"custom_ratio","display_name":"Ratio","unit":"percent","semantic_kind":"count_ratio"}).row["id"]
    c.register_stream(d,stream_body(service,ratio_def,source,"reported_point"))
    ok=validate_batch(db,import_batch(d,[metric(gauge(metric_key="custom_ratio",representation="reported_point",scalar_value=80))]))
    assert ok.records[0].record.data.sample_count is None
    assert ok.records[0].metric_definition.semantic_kind=="count_ratio"
    b=raw(envelope([metric(gauge(metric_key="custom_ratio",representation="reported_point",scalar_value=100))],
                   dataset_id=str(d))).replace(b'"scalar_value":100',b'"scalar_value":100.00000000000000001')
    bad("invalid_input",validate_batch,db,parse_json_batch(b,dataset_id=d))
    bad("unsupported_semantic",validate_batch,db,import_batch(d,[metric(gauge(metric_key="custom_ratio",representation="gauge"))]))
    temp=c.register_definition(d,{"metric_key":"temp","display_name":"Temperature","unit":"C","semantic_kind":"gauge"}).row["id"]
    c.register_stream(d,stream_body(service,temp,source,"gauge"))
    result=validate_batch(db,import_batch(d,[metric(gauge(metric_key="temp",scalar_value=-20))]))
    assert result.records[0].record.data.scalar_value==-20
    assert_no_operational_writes(db)


def test_catalog_resolution_is_scope_bound_and_stale_selection_blocks(db,setup):
    c,a,source,service,definitions,streams=setup
    batch_a=import_batch(a)
    b=c.create_dataset({"dataset_key":"b","name":"B"}).row["id"]
    choose(c,b,1)
    bad("active_dataset_changed",validate_batch,db,batch_a)
    bad("unknown_source",validate_batch,db,import_batch(b))
    bsource=c.register_source(b,{"source_key":"source","name":"Source"}).row["id"]
    bad("unknown_service",validate_batch,db,import_batch(b))
    bservice=c.register_service(b,{"service_key":"order","display_name":"Order"}).row["id"]
    bmetric=next(r["id"] for r in current(db,s.metric_definitions) if r["dataset_id"]==b and r["metric_key"]=="cpu_usage")
    c.register_stream(b,stream_body(bservice,bmetric,bsource,"gauge"))
    result_b=validate_batch(db,import_batch(b))
    choose(c,a,2)
    result_a=validate_batch(db,batch_a)
    assert result_a.records[0].service_id!=result_b.records[0].service_id
    assert result_a.records[0].content_digest!=result_b.records[0].content_digest
    assert_no_operational_writes(db)


def test_input_revision_and_lookup_cache_for_full_allowed_batch(db,setup):
    c,d,source,service,definitions,streams=setup
    batch=import_batch(d,[metric()]*5000)
    queries=[]
    def listen(conn,cursor,statement,parameters,context,executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)
    sa_event.listen(Engine,"before_cursor_execute",listen)
    try:
        result=validate_batch(db,batch)
    finally:
        sa_event.remove(Engine,"before_cursor_execute",listen)
    assert len(result.records)==5000
    assert len(queries)==6  # dataset/settings/source/service/definition/stream
    assert len({r.content_digest for r in result.records})==1
    assert_no_operational_writes(db)


def test_missing_semantic_integrity_and_source_mismatch_are_not_accepted(db,setup):
    c,d,source,service,definitions,streams=setup
    with db.transaction(write=True) as session:
        session.execute(update(s.metric_definitions).where(s.metric_definitions.c.id==definitions["cpu_usage"]).values(unit="fraction"))
    bad("storage_unavailable",validate_batch,db,import_batch(d))
    with db.transaction(write=True) as session:
        session.execute(update(s.telemetry_sources).where(s.telemetry_sources.c.id==source).values(kind="demo"))
    bad("forbidden_operation",validate_batch,db,import_batch(d))
    assert_no_operational_writes(db)
