"""Independent raw manifest oracle, reproducibility, isolation and atomic failure."""
from collections import Counter, defaultdict
from datetime import timedelta, datetime, timezone
from hashlib import sha256

import pytest
from sqlalchemy import select, func

from app.config import DatabaseTarget
from app.persistence.database import Database
from app.persistence.migrate import upgrade_head
from app.persistence import schema as s
from app.persistence.invariants import audit_telemetry
from app.application.demo import Demo
from app.application import demo as impl
from app.application.catalog import Catalog
from app.application.ingestion import Ingestion
from app.domain.demo import scenario as ds
from app.domain.ingestion import validation as v
from app.domain.ingestion.normalize import parse_json_batch
from test_catalog_g23 import code, choose
from test_ingestion_g24 import current, send
from test_normalization_g23 import event

BODY = dict(dataset_key="canonical-demo", scenario="operations_incident_v1")
E = datetime(2026,1,15,12,tzinfo=timezone.utc)


def isolated(target, d, table):
    with target.transaction() as session:
        return [dict(r) for r in session.execute(select(table).where(table.c.dataset_id==d)).mappings()]


def assert_manifest(database, result):
    d=result.dataset_id
    assert (result.service_count,result.metric_stream_count,result.event_count,result.batch_count,
            result.input_revision,result.event_from,result.event_to)==(4,13,37448,38,57,E-timedelta(minutes=2879),E)
    services={r["id"]:r["service_key"] for r in isolated(database,d,s.services)}
    assert set(services.values())=={"order-service","payment-service","user-service","web-service"}
    definitions={r["id"]:r["metric_key"] for r in isolated(database,d,s.metric_definitions)}
    streams={r["id"]:(services[r["service_id"]],definitions[r["metric_definition_id"]],r["representation"])
             for r in isolated(database,d,s.metric_streams)}
    expected={(service,k,rep) for service in services.values() for k,rep in
              (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean"))}
    expected.add(("order-service","db_connections","gauge"))
    assert set(streams.values())==expected
    source=isolated(database,d,s.telemetry_sources)
    assert len(source)==1 and source[0]["kind"]=="demo" and source[0]["source_key"]=="local-demo"
    before=datetime.now(timezone.utc)
    parents={r["id"]:r for r in isolated(database,d,s.telemetry_events)}
    counts=Counter(services[r["service_id"]] for r in parents.values())
    assert counts=={"order-service":11525,"payment-service":8643,"user-service":8640,"web-service":8640}
    assert Counter(r["kind"] for r in parents.values())=={"metric":37440,"log":6,"deployment":1,"operational":1}
    assert len({r["external_event_key"] for r in parents.values()})==37448
    ledgers={r["id"]:r for r in isolated(database,d,s.import_batches)}
    assert len(ledgers)==38
    by_key={r["batch_key"]:r for r in ledgers.values()}
    for payload in ds.iter_batches(d,result.seed):
        parsed=parse_json_batch(payload,dataset_id=d)
        assert len(payload)<=1024*1024 and len(parsed.records)<=5000
        ledger=by_key[parsed.batch_key]
        assert ledger["payload_digest"]==parsed.payload_digest and ledger["accepted_count"]==len(parsed.records)
    assert sorted(r["accepted_count"] for r in ledgers.values())==[448]+[1000]*37
    assert all(r["status"]=="accepted" and not r["duplicate_count"] and not r["rejected_count"] for r in ledgers.values())
    assert all(ledgers[r["first_batch_id"]]["received_at"]<=r["ingested_at"]<=ledgers[r["first_batch_id"]]["completed_at"]<=before
               for r in parents.values())
    assert set(r["input_revision"] for r in parents.values())==set(range(20,58))
    groups=defaultdict(list)
    logical=[]
    for r in isolated(database,d,s.metric_observations):
        svc,key,rep=streams[r["metric_stream_id"]]
        groups[(svc,key,rep)].append(r)
        assert r["source_id"]==source[0]["id"]
        p=parents[r["event_id"]]
        assert r["observed_at"]==p["event_at"] and r["event_kind"]==p["kind"]
        logical.append([svc,key,rep,p["external_event_key"],v.utc_text(r["observed_at"]),
                        None if r["window_start"] is None else v.utc_text(r["window_start"]),
                        *[r[k] for k in ("scalar_value","numerator_count","denominator_count","total_value","sample_count")]])
    assert len(groups)==13
    for (svc,key,rep), rows in groups.items():
        rows.sort(key=lambda r:r["observed_at"])
        assert len(rows)==2880
        for n,r in enumerate(rows):
            end=E-timedelta(minutes=2879-n)
            assert r["observed_at"]==end
            if rep=="gauge":
                assert r["window_start"] is None
            else:
                assert r["window_start"]==end-timedelta(minutes=1)
            adverse=end>=E-timedelta(minutes=12)
            if svc=="order-service":
                if key=="cpu_usage":
                    assert r["scalar_value"]==(95 if adverse else 25)
                elif key=="db_connections":
                    assert r["scalar_value"]==(100 if adverse else 20)
                elif key=="error_rate":
                    assert (r["numerator_count"],r["denominator_count"])==(350 if adverse else 2,1000)
                else:
                    assert (r["total_value"],r["sample_count"])==(4500000 if adverse else 120000,1000)
            else:
                if key=="cpu_usage":
                    if svc=="web-service" and end>=E-timedelta(minutes=4):
                        assert r["scalar_value"]==85
                    else:
                        assert 0<=r["scalar_value"]<60
                elif key=="error_rate":
                    assert 0<=r["numerator_count"]<=3 and r["denominator_count"]==1000
                elif key=="response_time":
                    assert 0<=r["total_value"]<=200000 and r["sample_count"]==1000
    logs=isolated(database,d,s.log_events)
    order_logs=[r for r in logs if services[r["service_id"]]=="order-service"]
    assert len(order_logs)==3 and all(r["error_code"]=="DB_POOL_EXHAUSTED" and r["context"]["dependency"]=="orders-db"
                                     and r["level"]=="error" for r in order_logs)
    assert {parents[r["event_id"]]["event_at"] for r in order_logs}=={E-timedelta(minutes=n) for n in (12,6,1)}
    payment=[r for r in logs if services[r["service_id"]]=="payment-service"]
    assert len(payment)==3 and len({(r["error_code"],r["message"],v.canonical_json(r["context"])) for r in payment})==1
    assert payment[0]["error_code"]=="PAYMENT_RETRY_FAILED"
    assert {parents[r["event_id"]]["event_at"] for r in payment}=={E-timedelta(minutes=n) for n in (64,61,58)}
    deploy,=isolated(database,d,s.deployments)
    assert deploy["version"]=="v2.8.0" and parents[deploy["event_id"]]["event_at"]==E-timedelta(minutes=18)
    op,=isolated(database,d,s.operational_events)
    assert op["event_type"]=="dependency_warning" and op["context"]["dependency"]=="orders-db"
    for table in (s.log_events,s.deployments,s.operational_events):
        for r in isolated(database,d,table):
            p=parents[r["event_id"]]
            data={k:val for k,val in r.items() if k not in ("id","dataset_id","service_id","event_id","event_kind")}
            logical.append([services[r["service_id"]],p["kind"],p["external_event_key"],v.utc_text(p["event_at"]),data])
    for table in (s.analysis_runs,s.detected_signals,s.signal_evidence,s.incidents,s.incident_revisions,
                  s.incident_evidence,s.cause_hypotheses,s.recommendations,s.lifecycle_events):
        assert isolated(database,d,table)==[]
    with database.transaction() as session:
        audit_telemetry(session)
    return sha256(v.canonical_json(sorted(logical,key=lambda line: line[3] if len(line)>5 else line[2]))).hexdigest()


def test_full_demo_determinism_isolation_and_replay(db,tmp_path):
    first=Demo(db).create(BODY)
    assert not first.replayed and first.seed==42 and first.demo_version=="1"
    assert current(db,s.local_settings)[0]["active_dataset_id"] is None
    first_hash=assert_manifest(db,first)
    replay=Demo(db).create(dict(BODY, seed=42))
    assert replay.replayed and replay.dataset_id==first.dataset_id and replay.input_revision==57
    code("demo_scope_conflict",Demo(db).create,dict(BODY,seed=43))
    assert len(current(db,s.datasets))==1
    # Another independently migrated DB, deliberately offset surrogate IDs.
    path=tmp_path/"second"
    path.mkdir()
    target=DatabaseTarget.temporary(path)
    upgrade_head(target)
    with Database(target).open() as second:
        cat=Catalog(second)
        imported=cat.create_dataset(dict(dataset_key="imported",name="Imported")).row["id"]
        choose(cat,imported)
        cat.register_source(imported,dict(source_key="source",name="Import"))
        cat.register_service(imported,dict(service_key="order",display_name="Order"))
        send(second,imported,[event("log",dict(level="info",message="imported"))])
        existing=isolated(second,imported,s.telemetry_events)
        result=Demo(second).create(dict(BODY,dataset_key="another-key"))
        assert result.dataset_id!=first.dataset_id
        assert assert_manifest(second,result)==first_hash
        assert current(second,s.local_settings)[0]["active_dataset_id"]==imported
        assert isolated(second,imported,s.telemetry_events)==existing
        code("demo_scope_conflict",Demo(second).create,dict(BODY,dataset_key="imported"))
        choose(cat,result.dataset_id,1)
        code("forbidden_operation",send,second,result.dataset_id,[event("log",dict(level="error",message="injected"))],
             source=ds.SOURCE_KEY)
        code("forbidden_operation",cat.register_service,result.dataset_id,dict(service_key="other",display_name="Other"))


def test_exact_serialized_batches_and_seed_variants():
    def digest(seed):
        h=sha256()
        for r in ds.iter_records(seed):
            h.update(v.canonical_json(r))
        return h.hexdigest()
    assert digest(42)==digest(42)!=digest(43)
    batches=list(ds.iter_batches(12345))
    assert len(batches)==38 and sum(len(parse_json_batch(b,dataset_id=12345).records) for b in batches)==37448
    assert all(len(b)<=1024*1024 for b in batches)
    assert batches==list(ds.iter_batches(12345,42))
    assert all(len(parse_json_batch(b,dataset_id=12345).records)<=1000 for b in batches)


@pytest.mark.parametrize("seed",[-1,2**31,True,42.0,"42",None])
def test_invalid_seed_leaves_no_data(db,seed):
    code("invalid_input",Demo(db).create,dict(BODY,seed=seed))
    assert current(db,s.datasets)==[]


def test_failure_after_second_chunk_rolls_back_entire_demo(db,monkeypatch):
    original=impl._accept_bound
    calls=0
    def fail(*args,**kwargs):
        nonlocal calls
        result=original(*args,**kwargs)
        calls+=1
        if calls==2:
            # Independent read snapshot while the writer has 2,000 raw events
            # and catalog rows uncommitted: none should be user-visible.
            with db.transaction() as reader:
                for t in (s.datasets,s.services,s.import_batches,s.telemetry_events):
                    assert reader.scalar(select(func.count()).select_from(t))==0
            raise RuntimeError("injected mid-demo")
        return result
    monkeypatch.setattr(impl,"_accept_bound",fail)
    with pytest.raises(RuntimeError,match="injected"):
        Demo(db).create(BODY)
    assert calls==2
    for table in (s.datasets,s.telemetry_sources,s.services,s.metric_definitions,s.metric_streams,s.import_batches,
                  s.telemetry_events,s.metric_observations,s.log_events,s.deployments,s.operational_events):
        assert current(db,table)==[]
    assert current(db,s.local_settings)[0]["active_dataset_id"] is None

def test_distinct_demo_key_and_seed_in_same_database(db):
    a=Demo(db).create(BODY)
    b=Demo(db).create(dict(BODY,dataset_key="fresh-demo",seed=43))
    assert a.dataset_id!=b.dataset_id and b.seed==43 and b.event_count==37448
    assert len(current(db,s.datasets))==2 and current(db,s.local_settings)[0]["active_dataset_id"] is None
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(s.telemetry_events))==74896
        audit_telemetry(session)
    assert Demo(db).create(BODY).replayed
