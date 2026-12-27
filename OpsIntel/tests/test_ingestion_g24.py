"""G1.2/G1.5/G1.6 atomic input, replay, conflict, isolation and recovery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from threading import Barrier

import pytest
from sqlalchemy import select, update

from app.application.ingestion import Ingestion
from app.application import ingestion as impl
from app.persistence import schema as s
from app.persistence.invariants import audit_telemetry
from app.persistence.database import Database
from test_catalog_g23 import choose, stream_body, code
from test_resolution_g23 import setup  # shared migrated registered import fixture
from test_normalization_g23 import metric, gauge, ratio, mean, event, envelope, raw, csv_bytes, GOOD_ROW, TIME, START


def current(db, table):
    with db.transaction() as session:
        return [dict(row) for row in session.execute(select(table).order_by(*table.primary_key.columns)).mappings()]


def send(db, d, records, key="batch", source="source", **kwargs):
    return Ingestion(db, **kwargs).ingest_json(raw(envelope(records, dataset_id=str(d),
        batch_key=key, source_key=source)), dataset_id=d)


def rev(db, d):
    return next(r["input_revision"] for r in current(db, s.datasets) if r["id"] == d)


def assert_rejected(db, result, code_, count, revision):
    assert result.status == "rejected" and result.rejected_count == count
    assert result.accepted_count == result.duplicate_count == 0 and not result.replayed
    assert result.error_summary["code"] == code_
    assert result.current_input_revision == rev(db, result.dataset_id) == revision
    assert not [r for r in current(db, s.telemetry_events) if r["first_batch_id"] == result.batch_id]


def test_all_typed_storage_replay_and_revision(db, setup):
    c,d,source,service,definitions,streams = setup
    c_service = c.register_service(d, dict(service_key="reported", display_name="Reported")).row["id"]
    c.register_stream(d, stream_body(c_service, definitions["response_time"], source, "reported_point"))
    records = [
        metric(), metric(ratio(numerator_count="9007199254740993", denominator_count=2**63-1), external_event_key="ratio"),
        metric(mean(total_value=0, sample_count=0), external_event_key="mean"),
        metric(gauge(metric_key="response_time", representation="reported_point",scalar_value=120),
               service_key="reported", external_event_key="reported"),
        event("log", dict(level="error",message="  pool warning\n",error_code="DB_POOL_EXHAUSTED",
                          trace_id="A",context={"dependency":"db","count":1}), external_event_key="log"),
        event("deployment", dict(version="v2.8.0",deployment_status="succeeded",metadata={"component":"api"}),
              external_event_key="deploy"),
        event("operational", dict(event_type="dependency_warning",summary="warning",severity="medium",
                                  context={"dependency":"db"}),external_event_key="op"),
    ]
    before = rev(db,d)
    a = send(db,d,records)
    assert (a.status,a.accepted_count,a.duplicate_count,a.rejected_count,a.current_input_revision)==("accepted",7,0,0,before+1)
    parents = current(db,s.telemetry_events)
    assert all(r["first_batch_id"]==a.batch_id and r["input_revision"]==before+1 and
               a.received_at<=r["ingested_at"]<=a.completed_at for r in parents)
    m = {r["representation"]:r for r in current(db,s.metric_observations)}
    assert m["count_ratio"]["numerator_count"]==9007199254740993
    assert m["count_ratio"]["denominator_count"]==2**63-1
    assert m["sample_mean"]["sample_count"]==0 and m["sample_mean"]["scalar_value"] is None
    assert m["reported_point"]["sample_count"] is None and m["reported_point"]["scalar_value"]==120
    assert current(db,s.log_events)[0]["message"]=="  pool warning\n"
    assert current(db,s.deployments)[0]["metadata"]=={"component":"api"}
    assert current(db,s.operational_events)[0]["context"]=={"dependency":"db"}
    records[0]=metric(gauge(scalar_value=95.0),event_at="2026-12-19T20:31:00+05:30",service_key=" ORDER ")
    replay = send(db,d,records)
    assert replay.replayed and replay.batch_id==a.batch_id and replay.received_at==a.received_at
    assert replay.completed_at==a.completed_at and replay.payload_digest==a.payload_digest
    duplicates = send(db,d,records,key="another")
    assert duplicates.accepted_count==0 and duplicates.duplicate_count==7 and rev(db,d)==before+1
    new=event("log",{"level":"info","message":"new"},external_event_key="later")
    mix=send(db,d,[records[0],new,new],key="mixed")
    assert (mix.accepted_count,mix.duplicate_count,mix.current_input_revision)==(1,2,before+2)
    replay=send(db,d,records)
    assert replay.current_input_revision==before+2 and replay.completed_at==a.completed_at
    assert current(db,s.telemetry_events)[:7]==parents
    with db.transaction() as session:
        audit_telemetry(session)
    for table in (s.analysis_runs,s.detected_signals,s.incidents,s.recommendations):
        assert current(db,table)==[]


def test_csv_json_canonical_interop(db,setup):
    _,d,*_=setup
    first=Ingestion(db).ingest_csv(csv_bytes([GOOD_ROW]),dataset_id=d,source_key="source",batch_key="batch")
    replay=send(db,d,[metric()])
    assert replay.replayed and replay.batch_id==first.batch_id
    b=Ingestion(db).ingest_csv(csv_bytes([GOOD_ROW,GOOD_ROW]),dataset_id=d,source_key="source",batch_key="csv-two")
    assert b.duplicate_count==2 and b.accepted_count==0 and rev(db,d)==8


def test_changed_batch_and_durable_rejection(db,setup):
    c,d,*_=setup
    bad_records=[metric(),event("log",dict(level="error",message="unknown"),service_key="missing",external_event_key="bad")]
    first=send(db,d,bad_records)
    assert_rejected(db,first,"unknown_service",2,7)
    c.register_service(d,dict(service_key="missing",display_name="Missing"))
    a=send(db,d,bad_records)
    assert a.replayed and a.error_summary==first.error_summary and a.completed_at==first.completed_at
    assert a.current_input_revision==8
    code("batch_key_conflict",send,db,d,[metric()])
    assert len(current(db,s.import_batches))==1
    fixed=send(db,d,bad_records,key="corrected")
    assert fixed.accepted_count==2 and rev(db,d)==9
    code("batch_key_conflict",send,db,d,[metric(gauge(scalar_value=96))],key="corrected")
    assert len(current(db,s.telemetry_events))==2


def test_invalid_or_unbound_inputs_have_no_ledger(db,setup):
    c,d,*_=setup
    code("malformed_json", Ingestion(db).ingest_json,b"{",dataset_id=d)
    code("unknown_source",send,db,d,[metric()],source="missing")
    code("invalid_input",send,db,d,[metric(gauge(scalar_value=101))])
    choose(c,None,1)
    code("active_dataset_changed",send,db,d,[metric()])
    assert current(db,s.import_batches)==[] and rev(db,d)==7


@pytest.mark.parametrize("different", [
    metric(gauge(scalar_value=94)),
    metric(event_at="2026-12-19T15:02:00Z"),
    event("log",dict(level="error",message="changed kind")),
])
def test_event_key_conflicts_atomic(db,setup,different):
    _,d,*_=setup
    first=send(db,d,[metric(),different])
    assert_rejected(db,first,"event_key_conflict",2,7)
    assert current(db,s.telemetry_events)==[]
    send(db,d,[metric()],key="valid")
    before=current(db,s.telemetry_events)
    result=send(db,d,[event("log",dict(level="info",message="new"),external_event_key="new"),different],key="conflict")
    assert_rejected(db,result,"event_key_conflict",2,8)
    assert result.error_summary["existing_event_id"]==str(before[0]["id"])
    assert current(db,s.telemetry_events)==before


def test_hash_equality_does_not_override_actual_content(db,setup):
    _,d,*_=setup
    send(db,d,[metric()])
    # Intentional DB corruption in isolated test only: original hash retained.
    with db.transaction(write=True) as session:
        session.execute(update(s.metric_observations).values(scalar_value=15))
    result=send(db,d,[metric()],key="new")
    assert_rejected(db,result,"event_key_conflict",1,8)
    assert current(db,s.metric_observations)[0]["scalar_value"]==15


def test_same_metric_slot_different_keys(db,setup):
    _,d,*_=setup
    result=send(db,d,[metric(),metric(external_event_key="other")])
    assert_rejected(db,result,"metric_slot_conflict",2,7)
    send(db,d,[metric()],key="valid")
    result=send(db,d,[metric(external_event_key="other")],key="conflict")
    assert_rejected(db,result,"metric_slot_conflict",1,8)


def r(start,end,key):
    return metric(ratio(window_start=f"2026-12-19T15:{start}:00Z"),event_at=f"2026-12-19T15:{end}:00Z",
                  external_event_key=key)


def test_weighted_overlap_and_exact_adjacency(db,setup):
    _,d,*_=setup
    result=send(db,d,[r("02","05","a"),r("04","06","b")])
    assert_rejected(db,result,"interval_overlap",2,7)
    assert send(db,d,[r("02","05","a"),r("05","06","b")],key="adjacent").accepted_count==2
    result=send(db,d,[r("01","03","c")],key="overlap")
    assert_rejected(db,result,"interval_overlap",1,8)
    result=send(db,d,[r("03","04","contained")],key="contained")
    assert_rejected(db,result,"interval_overlap",1,8)
    result=send(db,d,[r("01","07","cover")],key="cover")
    assert_rejected(db,result,"interval_overlap",1,8)
    assert send(db,d,[r("00","02","early"),r("06","07","later")],key="late").accepted_count==2
    assert len(current(db,s.metric_observations))==4 and rev(db,d)==9


def test_source_local_identity_and_independent_streams(db,setup):
    c,d,source,service,definitions,streams=setup
    c.register_source(d,dict(source_key="other",name="Other"))
    log=event("log",dict(level="info",message="test"))
    assert send(db,d,[log]).accepted_count==1
    assert send(db,d,[log],source="other").accepted_count==1
    result=send(db,d,[metric(external_event_key="metric")],source="other",key="wrong")
    assert_rejected(db,result,"unknown_stream",1,10)
    result=send(db,d,[metric(external_event_key="metric"),
                      metric(gauge(metric_key="db_connections",scalar_value=90),external_event_key="db")],key="ok")
    assert result.accepted_count==2


def test_persist_failure_rolls_back_and_retry(db,setup,monkeypatch):
    _,d,*_=setup
    original=impl._persist_new
    def fail_after(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError("injected after typed insertion")
    monkeypatch.setattr(impl,"_persist_new",fail_after)
    with pytest.raises(RuntimeError,match="injected"):
        send(db,d,[metric()])
    assert rev(db,d)==7 and current(db,s.import_batches)==current(db,s.telemetry_events)==current(db,s.metric_observations)==[]
    monkeypatch.setattr(impl,"_persist_new",original)
    assert send(db,d,[metric()]).accepted_count==1


def test_missing_child_audited_before_publication(db,setup,monkeypatch):
    _,d,*_=setup
    original=impl._persist_new
    def orphan(session,*args,**kwargs):
        original(session,*args,**kwargs)
        session.execute(s.metric_observations.delete())
    monkeypatch.setattr(impl,"_persist_new",orphan)
    code("storage_conflict",send,db,d,[metric()])
    assert current(db,s.telemetry_events)==current(db,s.import_batches)==[] and rev(db,d)==7


def test_clock_regression_rolls_back(db,setup):
    _,d,*_=setup
    now=datetime.now(timezone.utc)
    clock=iter([now,now+timedelta(seconds=1),now])
    code("clock_order_conflict",send,db,d,[metric()],clock=lambda:next(clock))
    assert current(db,s.import_batches)==current(db,s.telemetry_events)==[] and rev(db,d)==7


def test_received_ledger_never_overwritten(db,setup):
    _,d,source,*_=setup
    from test_resolution_g23 import import_batch
    b=import_batch(d)
    with db.transaction(write=True) as session:
        session.execute(s.import_batches.insert().values(dataset_id=d,source_id=source,batch_key=b.batch_key,
            payload_digest=b.payload_digest,status="received",received_at=datetime.now(timezone.utc)))
    before=current(db,s.import_batches)
    code("storage_conflict",send,db,d,[metric()])
    assert current(db,s.import_batches)==before and rev(db,d)==7


@pytest.mark.parametrize("same_batch",[True,False])
def test_concurrent_writers_serialize(db,setup,same_batch):
    _,d,*_=setup
    gate=Barrier(2)
    def work(i):
        gate.wait(timeout=5)
        return send(db,d,[metric(external_event_key="e" if same_batch else f"e{i}")],key="batch" if same_batch else f"b{i}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(work,range(2)))
    if same_batch:
        assert {x.replayed for x in results}=={False,True}
        assert len({x.batch_id for x in results})==1
    else:
        assert sorted(x.status for x in results)==["accepted","rejected"]
        assert next(x for x in results if x.status=="rejected").error_summary["code"]=="metric_slot_conflict"
    assert len(current(db,s.telemetry_events))==1 and rev(db,d)==8


def test_busy_writer_preserves_retry(db,setup):
    _,d,*_=setup
    with db.transaction(write=True):
        code("storage_busy",send,db,d,[metric()])
    assert current(db,s.import_batches)==[] and rev(db,d)==7
    assert send(db,d,[metric()]).accepted_count==1


def test_persisted_replay_after_reopen(target):
    from test_catalog_g23 import create_selected
    with Database(target).open() as db:
        c,d=create_selected(db)
        c.register_source(d,dict(source_key="source",name="Source"))
        c.register_service(d,dict(service_key="order",display_name="Order"))
        record=event("log",dict(level="info",message="persisted"))
        first=send(db,d,[record])
    with Database(target).open() as db:
        replay=send(db,d,[record])
        assert replay.replayed and replay.batch_id==first.batch_id and replay.completed_at==first.completed_at
        assert len(current(db,s.telemetry_events))==1


def test_full_record_cap_exact_duplicate_multiplicity(db,setup):
    _,d,*_=setup
    result=send(db,d,[metric()]*5000)
    assert result.accepted_count==1 and result.duplicate_count==4999
    code("record_limit_exceeded",send,db,d,[metric()]*5001,key="overflow")
    assert len(current(db,s.import_batches))==1 and rev(db,d)==8


def test_cross_dataset_raw_identity_isolated(db,setup):
    c,d,*_=setup
    record=event("log",dict(level="info",message="same scoped key"))
    send(db,d,[record])
    a=current(db,s.telemetry_events)[0]
    other=c.create_dataset(dict(dataset_key="other",name="Other")).row["id"]
    choose(c,other,1)
    c.register_source(other,dict(source_key="source",name="Source"))
    c.register_service(other,dict(service_key="order",display_name="Order"))
    b=send(db,other,[record])
    assert b.accepted_count==1 and not b.replayed
    events=current(db,s.telemetry_events)
    assert len(events)==2 and events[0]==a and events[1]["dataset_id"]==other
    code("active_dataset_changed",send,db,d,[record])
