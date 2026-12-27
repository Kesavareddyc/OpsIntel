from datetime import timedelta
import pytest
from sqlalchemy import select,func,update

from app.application.catalog import Catalog
from app.application import catalog as catalog_module
from app.domain.ingestion.validation import ContractError, MAX_I64, strict_json
from app.domain.telemetry.metrics import CANONICAL_BY_KEY
from app.persistence import schema as s
from app.persistence.database import Database
from conftest import NOW,add


def code(expected, call, *args, **kwargs):
    with pytest.raises(ContractError) as exc:
        call(*args,**kwargs)
    assert exc.value.code==expected
    assert len(exc.value.details)==1
    return exc.value


def current(db,table):
    with db.transaction() as session:
        return [dict(row) for row in session.execute(select(table).order_by(table.c.id)).mappings()]


def choose(c,ident,revision=0):
    return c.select_dataset({"active_dataset_id":None if ident is None else str(ident),"expected_revision":str(revision)})


def create_selected(db):
    c=Catalog(db)
    dataset=c.create_dataset({"dataset_key":" Imported-A ","name":"Import A"})
    choose(c,dataset.row["id"])
    return c,dataset.row["id"]


def stream_body(service,definition,source,rep):
    return {"service_id":str(service),"metric_definition_id":str(definition),"source_id":str(source),"representation":rep}


def test_create_seed_atomic_and_exact_revision(db):
    c=Catalog(db)
    result=c.create_dataset(strict_json(b'{"dataset_key":" Imported-A ","name":" Import A "}'))
    assert not result.replayed and result.input_revision==1 and result.row["kind"]=="imported"
    assert result.row["dataset_key"]=="imported-a"
    definitions=current(db,s.metric_definitions)
    assert len(definitions)==4
    for row in definitions:
        known=CANONICAL_BY_KEY[row["metric_key"]]
        assert (row["unit"],row["semantic_kind"],row["definition_version"],row["description"])==(
            known.unit,known.semantic_kind,1,known.description)
        assert row["dataset_id"]==result.row["id"]
    assert current(db,s.local_settings)[0]["active_dataset_id"] is None
    replay=c.create_dataset({"dataset_key":"IMPORTED-A","name":"Import A"})
    assert replay.replayed and replay.row["id"]==result.row["id"] and replay.input_revision==1
    code("catalog_key_conflict",c.create_dataset,{"dataset_key":"imported-a","name":"Changed"})
    assert len(current(db,s.datasets))==1 and len(current(db,s.metric_definitions))==4


def test_seed_failure_rolls_back_dataset(db,monkeypatch):
    c=Catalog(db)
    original=catalog_module._insert
    def injected(session,table,values):
        if table is s.metric_definitions and values["metric_key"]=="error_rate":
            raise RuntimeError("injected failure")
        return original(session,table,values)
    monkeypatch.setattr(catalog_module,"_insert",injected)
    with pytest.raises(RuntimeError,match="injected"):
        c.create_dataset({"dataset_key":"a","name":"A"})
    assert not current(db,s.datasets) and not current(db,s.metric_definitions)


def test_selection_revision_scope_and_clear(db):
    c=Catalog(db)
    a=c.create_dataset({"dataset_key":"a","name":"A"}).row["id"]
    b=c.create_dataset({"dataset_key":"b","name":"B"}).row["id"]
    code("active_dataset_changed",c.register_service,a,{"service_key":"x","display_name":"X"})
    code("not_found_in_scope",choose,c,MAX_I64)
    x=choose(c,a)
    assert x["revision"]==1 and x["active_dataset_id"]==a
    assert choose(c,a,1)==x
    code("settings_conflict",choose,c,a,0)
    code("settings_conflict",choose,c,b,0)
    choose(c,b,1)
    code("active_dataset_changed",c.register_source,a,{"source_key":"s","name":"S"})
    choose(c,None,2)
    assert current(db,s.local_settings)[0]["revision"]==3
    assert current(db,s.local_settings)[0]["active_dataset_id"] is None
    assert all(r["input_revision"]==1 for r in current(db,s.datasets))


def test_catalog_replay_key_conflict_and_revision(db):
    c,d=create_selected(db)
    source=c.register_source(d,{"source_key":" LOCAL ","name":"Local"})
    assert source.input_revision==2 and source.row["kind"]=="import"
    assert c.register_source(d,{"source_key":"local","name":"Local"}).replayed
    code("catalog_key_conflict",c.register_source,d,{"source_key":"LOCAL","name":"Other"})
    service=c.register_service(d,{"service_key":"Order-Service","display_name":"Order","description":"  ","metadata":{"b":2,"a":True}})
    assert service.input_revision==3 and service.row["description"] is None
    replay=c.register_service(d,{"service_key":"order-service","display_name":"Order","metadata":{"a":True,"b":2}})
    assert replay.replayed and replay.input_revision==3
    code("catalog_key_conflict",c.register_service,d,{"service_key":"order-service","display_name":"Order","metadata":{"a":1,"b":2}})
    metric=c.register_definition(d,{"metric_key":"queue","display_name":"Queue","unit":"jobs","semantic_kind":"gauge"})
    assert metric.input_revision==4 and metric.row["definition_version"]==1
    assert c.register_definition(d,{"metric_key":"QUEUE","display_name":"Queue","unit":"jobs","semantic_kind":"gauge","description":None}).replayed
    code("catalog_key_conflict",c.register_definition,d,{"metric_key":"queue","display_name":"Queue","unit":"requests","semantic_kind":"gauge"})
    body=stream_body(service.row["id"],metric.row["id"],source.row["id"],"gauge")
    stream=c.register_stream(d,body)
    assert stream.input_revision==5 and c.register_stream(d,body).replayed
    extra=c.register_source(d,{"source_key":"other","name":"Other"})
    assert extra.input_revision==6
    code("catalog_key_conflict",c.register_stream,d,{**body,"source_id":str(extra.row["id"])})
    assert current(db,s.datasets)[0]["input_revision"]==6
    assert len(current(db,s.services))==1 and len(current(db,s.metric_streams))==1
    assert not current(db,s.telemetry_events) and not current(db,s.import_batches)


def test_canonical_definitions_cannot_be_overwritten(db):
    c,d=create_selected(db)
    for known in CANONICAL_BY_KEY.values():
        body={"metric_key":known.metric_key,"display_name":known.display_name,"unit":known.unit,
              "semantic_kind":known.semantic_kind,"description":known.description}
        assert c.register_definition(d,body).replayed
        code("catalog_key_conflict",c.register_definition,d,{**body,"display_name":"Different"})
    assert current(db,s.datasets)[0]["input_revision"]==1
    assert len(current(db,s.metric_definitions))==4


@pytest.mark.parametrize("semantic,unit,rep",[
    ("gauge","custom unit","gauge"),("count_ratio","percent","count_ratio"),
    ("count_ratio","percent","reported_point"),("mean_duration","ms","sample_mean"),
    ("mean_duration","ms","reported_point"),
])
def test_supported_stream_matrix(db,semantic,unit,rep):
    c,d=create_selected(db)
    a=c.register_service(d,{"service_key":"service","display_name":"Service"}).row["id"]
    b=c.register_source(d,{"source_key":"source","name":"Source"}).row["id"]
    m=c.register_definition(d,{"metric_key":"custom","display_name":"Custom","unit":unit,"semantic_kind":semantic}).row["id"]
    assert c.register_stream(d,stream_body(a,m,b,rep)).row["representation"]==rep
    if rep in ("sample_mean","count_ratio"):
        code("catalog_key_conflict",c.register_stream,d,stream_body(a,m,b,"reported_point"))


@pytest.mark.parametrize("semantic,unit,rep",[
    ("gauge","count","sample_mean"),("gauge","count","reported_point"),
    ("gauge","percent","count_ratio"),("count_ratio","percent","gauge"),
    ("count_ratio","percent","sample_mean"),("mean_duration","ms","gauge"),
    ("mean_duration","ms","count_ratio"),
])
def test_unsupported_stream_matrix(db,semantic,unit,rep):
    c,d=create_selected(db)
    a=c.register_service(d,{"service_key":"service","display_name":"Service"}).row["id"]
    b=c.register_source(d,{"source_key":"source","name":"Source"}).row["id"]
    m=c.register_definition(d,{"metric_key":"custom","display_name":"Custom","unit":unit,"semantic_kind":semantic}).row["id"]
    code("unsupported_semantic",c.register_stream,d,stream_body(a,m,b,rep))
    assert not current(db,s.metric_streams)
    assert current(db,s.datasets)[0]["input_revision"]==4


@pytest.mark.parametrize("semantic,unit",[("count_ratio","ratio"),("count_ratio","%"),("mean_duration","s"),("mean_duration","MS")])
def test_incompatible_unit_is_not_converted(db,semantic,unit):
    c,d=create_selected(db)
    code("unsupported_semantic",c.register_definition,d,{"metric_key":"custom","display_name":"Custom","unit":unit,"semantic_kind":semantic})
    assert len(current(db,s.metric_definitions))==4


def test_cross_dataset_catalog_keys_and_scoped_references(db):
    c,a=create_selected(db)
    a_src=c.register_source(a,{"source_key":"same","name":"Source"}).row["id"]
    a_svc=c.register_service(a,{"service_key":"same","display_name":"Service"}).row["id"]
    a_metric=next(r for r in current(db,s.metric_definitions) if r["metric_key"]=="cpu_usage")["id"]
    b=c.create_dataset({"dataset_key":"b","name":"B"}).row["id"]
    choose(c,b,1)
    b_src=c.register_source(b,{"source_key":"same","name":"Source"}).row["id"]
    b_svc=c.register_service(b,{"service_key":"same","display_name":"Service"}).row["id"]
    b_metric=next(r for r in current(db,s.metric_definitions) if r["dataset_id"]==b and r["metric_key"]=="cpu_usage")["id"]
    assert a_src!=b_src and a_svc!=b_svc
    for combo in ((a_svc,b_metric,b_src),(b_svc,a_metric,b_src),(b_svc,b_metric,a_src)):
        code("not_found_in_scope",c.register_stream,b,stream_body(*combo,"gauge"))
    c.register_stream(b,stream_body(b_svc,b_metric,b_src,"gauge"))
    assert len(current(db,s.metric_streams))==1


def test_demo_catalog_is_not_writable_through_import_commands(db):
    c=Catalog(db)
    # Direct minimal storage fixture only: no demo generation yet.
    with db.transaction(write=True) as session:
        d=add(session,s.datasets,dataset_key="demo",name="Synthetic",kind="demo",created_at=NOW,
              demo_scenario="operations_incident_v1",demo_seed=42,demo_version="1")
    choose(c,d)
    code("forbidden_operation",c.register_source,d,{"source_key":"source","name":"Source"})
    code("forbidden_operation",c.register_service,d,{"service_key":"x","display_name":"X"})
    code("catalog_key_conflict",c.create_dataset,{"dataset_key":"demo","name":"Synthetic"})
    assert not current(db,s.services) and not current(db,s.telemetry_sources)


@pytest.mark.parametrize("body",[
    {"dataset_key":"", "name":"A"}, {"dataset_key":"x y","name":"A"},
    {"dataset_key":"K","name":"A"},{"dataset_key":"a\n","name":"A"},
    {"dataset_key":"a"*65,"name":"A"},{"dataset_key":"_a","name":"A"},
    {"dataset_key":"a","name":" "},{"dataset_key":"a","name":"x"*129},
    {"dataset_key":"a","name":"A","kind":"demo"},{"dataset_key":"a","name":"A","path":"/tmp/db"},
    {"dataset_key":"a","name":"\ud800"},{"dataset_key":"a","name":True},
])
def test_invalid_dataset_contract_no_writes(db,body):
    code("invalid_input",Catalog(db).create_dataset,body)
    assert not current(db,s.datasets)


@pytest.mark.parametrize("field,value",[
    ("metadata",[]),("metadata",{"x":"z"*8192}),("metadata",{"a":{"b":{"c":{"d":{"e":{"f":{"g":{"h":{"i":1}}}}}}}}}),
    ("description","x"*2001),("display_name","x"*129),("service_key","ß"),
])
def test_invalid_service_fields_no_revision(db,field,value):
    c,d=create_selected(db)
    code("invalid_input",c.register_service,d,{"service_key":"a","display_name":"A",field:value})
    assert not current(db,s.services) and current(db,s.datasets)[0]["input_revision"]==1


def test_revision_overflow_rolls_back_catalog_insert(db):
    c,d=create_selected(db)
    with db.transaction(write=True) as session:
        session.execute(update(s.datasets).where(s.datasets.c.id==d).values(input_revision=MAX_I64))
    code("storage_unavailable",c.register_source,d,{"source_key":"x","name":"X"})
    assert not current(db,s.telemetry_sources) and current(db,s.datasets)[0]["input_revision"]==MAX_I64


def test_catalog_persistence_across_reopen(target):
    with Database(target).open() as db:
        c,d=create_selected(db)
        first=c.register_service(d,{"service_key":"a","display_name":"A"})
    with Database(target).open() as db:
        second=Catalog(db).register_service(d,{"service_key":"a","display_name":"A"})
        assert second.replayed and second.row["id"]==first.row["id"]
        assert second.input_revision==2


def test_custom_unit_control_character_refused(db):
    c,d=create_selected(db)
    code("invalid_input",c.register_definition,d,{"metric_key":"m","display_name":"M","unit":"jobs\nper second","semantic_kind":"gauge"})
