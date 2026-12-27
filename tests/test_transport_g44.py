"""G4.4 real HTTP contracts against migrated isolated SQLite databases."""
from datetime import timedelta
from pathlib import Path
import asyncio
import json
import re
import threading
import time
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from app.main import create_app
from app.api.security import Perimeter
from app.application.analysis import Analysis
from app.application.catalog import Catalog
from app.application.demo import Demo
from app.config import DatabaseTarget
from app.persistence.database import Database,DatabaseInUse
from app.persistence import schema as s
from app.domain.ingestion import validation as v
from test_publication_g34 import cpu,fault,ratio,record,E
from test_catalog_g23 import current

ORIGIN="http://127.0.0.1:8000"
B="/api/v1"
def client(target):
    return TestClient(create_app(target),base_url=ORIGIN,client=("127.0.0.1",55000),raise_server_exceptions=False)
def headers(c):
    return {"Origin":ORIGIN,"X-OpsIntel-CSRF":re.search(r'name="opsintel-csrf" content="([^"]+)"',c.get("/").text)[1]}
def unwrap(r,status=200):
    assert r.status_code==status,(r.status_code,r.text[:1500])
    j=r.json(); assert j["meta"]["request_id"]==r.headers["x-request-id"]
    return j["data"]
def error(r,status,code):
    assert r.status_code==status,(r.status_code,r.text[:1000])
    j=r.json(); assert j["error"]["code"]==code,j
    assert j["meta"]["request_id"]==r.headers["x-request-id"]
    assert len(j["error"]["details"])<=20
    assert "Traceback" not in r.text and "Traceback" not in j["error"]["message"]
    return j["error"]
def create(c,key="test"):
    return unwrap(c.post(B+"/datasets",headers=headers(c),json={"dataset_key":key,"name":key}),201)
def select_dataset(c,d):
    old=unwrap(c.get(B+"/settings"))
    return unwrap(c.patch(B+"/settings",headers=headers(c),json={"active_dataset_id":d,"expected_revision":old["revision"]}))
def post(c,path,data,status=201): return unwrap(c.post(path,headers=headers(c),json=data),status)
def get(c,path,**kw): return unwrap(c.get(path,**kw))
def base(d): return B+"/datasets/"+d
def listed(c,path): return get(c,path)["items"]
def records(d,key,recs): return {"schema_version":1,"dataset_id":d,"source_key":"source","batch_key":key,"records":recs}
def push(c,d,key,recs,status=201): return post(c,base(d)+"/import-batches",records(d,key,recs),status)
def wait_run(c,loc,timeout=90):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        r=get(c,loc)
        if r["status"] in ("succeeded","failed"): return r
        time.sleep(.03)
    pytest.fail("run failed to reach terminal state")

@pytest.fixture
def api(target):
    with client(target) as c: yield c

@pytest.fixture
def imported(api):
    d=create(api)["id"]; select_dataset(api,d); p=base(d)
    source=post(api,p+"/sources",{"source_key":"source","name":"Source"})["id"]
    serv=post(api,p+"/services",{"service_key":"order","display_name":"Order"})["id"]
    defs={x["metric_key"]:x["id"] for x in listed(api,p+"/metric-definitions")}
    for key,rep in (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean"),("db_connections","gauge")):
        post(api,p+"/metric-streams",{"service_id":serv,"metric_definition_id":defs[key],"source_id":source,"representation":rep})
    return api,d,p,source,serv,defs

def test_settings_catalog_and_scope(imported):
    c,d,p,source,service,defs=imported
    assert get(c,p)["input_revision"]=="7"
    assert get(c,p+"/services/"+service)["health_status"]=="unknown"
    assert get(c,p+"/services?health=healthy")["total"]=="0"
    assert get(c,p+"/services?q=ORDER")["total"]=="1"
    err=error(c.patch(B+"/settings",headers=headers(c),json={"active_dataset_id":d,"expected_revision":"0"}),409,"settings_conflict")
    assert err["current_settings"]["active_dataset_id"]==d
    replay=post(c,p+"/sources",{"source_key":"source","name":"Source"},200)
    assert replay["replayed"] and replay["input_revision"]=="7"
    custom=post(c,p+"/metric-definitions",{"metric_key":"queue_depth","display_name":"Queue depth","unit":"count","semantic_kind":"gauge"})
    assert custom["definition_version"]=="1"
    other=create(c,"other")["id"]
    select_dataset(c,other)
    assert c.get(p+"/dashboard").json()["meta"]["selected_dataset"] is False
    error(c.post(p+"/services",headers=headers(c),json={"service_key":"wrong","display_name":"Wrong"}),409,"active_dataset_changed")
    error(c.get(base(other)+"/services/"+service),404,"not_found_in_scope")
    error(c.post(base(other)+"/metric-streams",headers=headers(c),json={"service_id":service,"metric_definition_id":defs["cpu_usage"],"source_id":source,"representation":"gauge"}),404,"not_found_in_scope")
    error(c.post(base(other)+"/demo-reset",headers=headers(c),json={"confirm_dataset_key":"other","expected_settings_revision":"2","expected_input_revision":"1"}),403,"forbidden_operation")

@pytest.mark.parametrize("suffix,status,code",[
    ("/01",422,"invalid_input"),("/0",422,"invalid_input"),("/9223372036854775808",422,"invalid_input"),("/999",404,"not_found_in_scope"),
    ("/1/events?limit=101",422,"invalid_input"),("/1/events?limit=1&limit=2",422,"invalid_input"),
    ("/1/events?kind=bogus",422,"invalid_input"),("/1/events?unknown=1",422,"invalid_input"),
    ("/1/events?from=2026-01-01T00:00:00Z",422,"invalid_input"),("/1/events?offset=-1",422,"invalid_input"),
    ("/1/metrics/series?service_id=1",422,"invalid_input"),("/1/incidents?status=bogus",422,"invalid_input"),
    ("/1/analytics/incidents?cohort=opened",422,"invalid_input"),("/1/events?incident_id=1",422,"invalid_input"),
])
def test_query_contract(api,suffix,status,code):
    create(api)
    error(api.get(B+"/datasets"+suffix),status,code)

def test_strict_json_media_and_security(api):
    c=api; p=B+"/datasets"; h=headers(c)
    assert c.get("/health").json()=={"status":"ok"}
    assert "frame-ancestors 'none'" in c.get("/").headers["content-security-policy"]
    assert c.get("/").headers["cache-control"]=="no-store"
    assert c.get("/static/vendor/chart.umd.min.js").status_code==200
    assert c.get("/docs").status_code==404 and c.get("/openapi.json").status_code==404
    assert not any(k.startswith("access-control-allow") for k in c.get("/health").headers)
    error(c.get("/health",headers={"Host":"localhost:8000"}),400,"host_not_allowed")
    error(c.get("/health",headers=[("host","127.0.0.1:8000"),("host","evil.test")]),400,"host_not_allowed")
    assert c.get("/health",headers={"X-Forwarded-Host":"evil","X-Forwarded-Proto":"https"}).status_code==200
    error(c.post(p,json={"dataset_key":"x","name":"x"}),403,"origin_not_allowed")
    error(c.post(p,headers={"Origin":ORIGIN},json={}),403,"csrf_invalid")
    error(c.post(p,headers={**h,"Origin":"null"},json={}),403,"origin_not_allowed")
    error(c.post(p,headers={**h,"Sec-Fetch-Site":"cross-site"},json={}),403,"origin_not_allowed")
    error(c.post(p,headers={**h,"Content-Type":"text/plain"},content="{}"),415,"unsupported_media_type")
    error(c.post(p,headers={**h,"Content-Encoding":"gzip","Content-Type":"application/json"},content=b"{}"),415,"unsupported_content_encoding")
    error(c.post(p,headers={**h,"Content-Type":"application/json"},content=b'{"dataset_key":"a","dataset_key":"b","name":"x"}'),400,"malformed_json")
    error(c.post(p,headers={**h,"Content-Type":"application/json"},content=b'{"name":NaN}'),400,"malformed_json")
    error(c.post(p,headers={**h,"Content-Type":"application/json"},content=b'\xff'),400,"invalid_encoding")
    error(c.post(p,headers={**h,"Content-Type":"application/json"},content=b" "* (v.MAX_PAYLOAD_BYTES+1)),413,"upload_too_large")
    error(c.post(p,headers={**h,"Content-Type":"application/json"},content=b" "*(v.MAX_BODY_BYTES+1)),413,"body_too_large")
    error(c.post(p,headers={**h,"Content-Type":"application/json","Content-Length":"1"},content=b"{}"),400,"malformed_request")
    assert get(c,p)["total"]=="0"
    for path in ("/static/../data/opsintel.sqlite3","/static/%2e%2e/requirements.txt","/static/vendor/../../app/main.py","/static/vendor/CHARTJS-LICENSE.txt"):
        assert c.get(path).status_code in (400,404)

def test_asgi_chunked_missing_or_dishonest_lengths():
    async def invoke(chunks,length=None):
        responses=[]; called=False
        async def next_layer(scope,receive,send):
            nonlocal called
            called=True
        guard=Perimeter(next_layer,token="tok")
        h=[(b"host",b"127.0.0.1:8000"),(b"origin",ORIGIN.encode()),(b"x-opsintel-csrf",b"tok"),(b"content-type",b"application/json")]
        if length is not None: h.append((b"content-length",str(length).encode()))
        scope={"type":"http","method":"POST","path":"/api/v1/datasets","raw_path":b"/api/v1/datasets","headers":h,"client":("127.0.0.1",12345),"query_string":b""}
        i=iter(chunks)
        async def recv():
            data,more=next(i); return {"type":"http.request","body":data,"more_body":more}
        async def send(m): responses.append(m)
        await guard(scope,recv,send)
        assert not called
        return responses[0]["status"],json.loads(responses[1]["body"])["error"]["code"]
    chunks=[(b"x"*1048576,True),(b"x"*1048576,True),(b"x",False)]
    assert asyncio.run(invoke(chunks))==(413,"body_too_large")
    assert asyncio.run(invoke(chunks,1))==(413,"body_too_large")
    assert asyncio.run(invoke([(b"x",False)],2))==(400,"malformed_request")

def test_atomic_json_csv_replay_and_precision(imported):
    c,d,p,source,service,defs=imported
    event=cpu(0,30)
    data=push(c,d,"batch",[event,record("literal","log",0,{"level":"error","message":"Straße <script>alert(1)</script>","error_code":"E1"}),
        record("deploy","deployment",0,{"version":"v_1","deployment_status":"succeeded"}),record("op","operational",0,{"event_type":"restart","summary":"Recorded restart"})])
    assert data["accepted_count"]=="4"
    assert "payload_digest" not in data
    a=push(c,d,"batch",[event,record("literal","log",0,{"level":"error","message":"Straße <script>alert(1)</script>","error_code":"E1"}),
        record("deploy","deployment",0,{"version":"v_1","deployment_status":"succeeded"}),record("op","operational",0,{"event_type":"restart","summary":"Recorded restart"})],200)
    assert a["replayed"] and a["batch_id"]==data["batch_id"]
    rejected=error(c.post(p+"/import-batches",headers=headers(c),json=records(d,"conflict",[cpu(0,98)])),409,"event_key_conflict")
    again=error(c.post(p+"/import-batches",headers=headers(c),json=records(d,"conflict",[cpu(0,98)])),409,"event_key_conflict")
    assert rejected["batch"]["batch_id"]==again["batch"]["batch_id"] and again["batch"]["replayed"]
    hdr="service_key,metric_key,representation,event_at,window_start,scalar_value,numerator_count,denominator_count,total_value,sample_count,external_event_key\n"
    csv=hdr+"order,cpu_usage,gauge,2026-01-15T12:01:00Z,,55,,,,,csv-1\n"
    r=c.post(p+"/import-batches",headers=headers(c),data={"format":"csv","source_key":"source","batch_key":"csv"},files={"file":("../../bad.csv",csv,"text/csv")})
    assert unwrap(r,201)["accepted_count"]=="1"
    # Count above JS safe integer remains exact across JSON parser and wire.
    r=record("large-ratio","metric",2,{"metric_key":"error_rate","representation":"count_ratio",
         "window_start":v.utc_text(E+timedelta(minutes=1)),"numerator_count":"1","denominator_count":"9007199254740993"})
    push(c,d,"precision",[r])
    observation=get(c,p+"/metrics/observations",params={"metric_definition_id":defs["error_rate"]})["items"][0]
    assert observation["data"]["denominator_count"]=="9007199254740993" and isinstance(observation["value"],float)
    assert get(c,p+"/logs?q=STRASSE")["total"]=="1"
    assert get(c,p+"/deployments?version=_1")["total"]=="1"
    assert get(c,p+"/events?limit=1")["has_more"]
    assert get(c,p+"/import-batches/"+data["batch_id"])["accepted_count"]=="4"
    assert get(c,p+"/analysis-runs")["total"]=="0"

def test_multipart_rejects_duplicates_truncation_and_extra_part(imported):
    c,d,p,*_=imported
    path=p+"/import-batches"
    for files in [
        [("format",(None,"csv")),("source_key",(None,"source")),("batch_key",(None,"b")),("file",("f.csv","bad","text/csv")),("extra",(None,"x"))],
        [("format",(None,"csv")),("source_key",(None,"source")),("batch_key",(None,"b")),("batch_key",(None,"c")),("file",("f.csv","bad","text/csv"))],
    ]:
        error(c.post(path,headers=headers(c),files=files),400,"malformed_multipart")
    error(c.post(path,headers={**headers(c),"Content-Type":"multipart/form-data; boundary=z"},content=b"--z\r\nContent-Disposition: form-data; name=\"format\"\r\n\r\ncsv"),400,"malformed_multipart")
    assert get(c,p+"/import-batches")["total"]=="0"

def test_actual_investigation_and_all_read_routes(imported):
    c,d,p,source,service,defs=imported
    # Real ingestion + detector + publication, not injected incident fixtures.
    recs=[fault(0),ratio(0),ratio(1),cpu(0),cpu(1),record("release","deployment",-1,{"version":"v2.8.0","deployment_status":"succeeded"})]
    push(c,d,"fault",recs)
    rev=get(c,p)["input_revision"]
    r=c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":rev})
    loc=r.headers["Location"]; a=unwrap(r,202); assert a["status"]=="queued"
    run=wait_run(c,loc); assert run["status"]=="succeeded",run
    dash=get(c,p+"/dashboard"); assert dash["active_count"]=="1"
    f=dash["focal"]; i=f["incident"]["id"]; rid=f["viewed_revision"]["id"]
    assert f["hypotheses"][0]["rule_key"]=="H_DB_POOL"
    assert f["hypotheses"][0]["evidence_url"].startswith(p+"/incidents/")
    assert all(isinstance(x["id"],str) for x in f["hypotheses"])
    root=p+"/incidents/"+i; rv=root+"/revisions/"+rid
    assert get(c,root)["viewed_revision"]["id"]==rid
    assert get(c,root+"?revision_id="+rid)["valid_actions"]==[]
    assert get(c,root+"/revisions")["total"]=="1"
    ev=get(c,rv+"/evidence")["items"]
    timeline=get(c,rv+"/timeline")["items"]
    assert ev and timeline
    for typ,entries in (("hypotheses",f["hypotheses"]),("recommendations",f["recommendations"])):
        for x in entries: assert get(c,rv+"/"+typ+"/"+x["id"]+"/evidence")["total"]!="0"
    sig=next(x["signal_id"] for x in ev if x["signal_id"])
    assert get(c,p+"/signals/"+sig)["signal"]["id"]==sig
    assert get(c,p+"/signals/"+sig+"/evidence")["total"]!="0"
    event=timeline[0]["event"]["event"]["id"]
    assert get(c,p+"/events/"+event)["event"]["id"]==event
    assert get(c,p+"/events/"+event+"/associations")["total"]!="0"
    series=get(c,p+"/metrics/series",params={"service_id":service,"metric_definition_id":defs["cpu_usage"]})
    assert series["series"][0]["points"]
    assert get(c,p+"/health")["services"]["total"]=="1"
    assert get(c,p+"/analytics")["metrics"]["opened"]=="1"
    assert get(c,p+"/events",params={"incident_id":i,"revision_id":rid})["total"]==str(len(timeline))
    error(c.get(p+"/incidents/"+i+"?revision_id=999"),404,"not_found_in_scope")
    r=c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":rev})
    assert unwrap(r,200)["replayed"]
    cmd={"action":"start","expected_lifecycle_version":"1","observed_revision_id":rid,"command_key":"start","note":None}
    started=post(c,root+"/commands",cmd,200)
    assert started["current_snapshot"]["incident"]["status"]=="in_progress"
    assert post(c,root+"/commands",cmd,200)["replayed"]
    err=error(c.post(root+"/commands",headers=headers(c),json={**cmd,"command_key":"stale"}),409,"stale_lifecycle")
    assert err["current_snapshot"]["incident"]["lifecycle_version"]=="2"
    close={"action":"resolve","expected_lifecycle_version":"2","observed_revision_id":rid,"command_key":"close","note":"Investigated; follow up."}
    post(c,root+"/commands",close,200)
    assert get(c,root+"/lifecycle")["total"]=="3"
    assert get(c,p+"/dashboard")["active_count"]=="0"
    assert get(c,p+"/analytics")["metrics"]["resolved"]=="1"

def test_admission_replay_busy_and_startup_recovery(target,monkeypatch):
    entered,release=threading.Event(),threading.Event()
    original=Analysis.execute
    def paused(self,admission):
        entered.set(); assert release.wait(10)
        return original(self,admission)
    monkeypatch.setattr(Analysis,"execute",paused)
    with client(target) as c:
        d=create(c)["id"]; select_dataset(c,d); p=base(d)
        r=c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":"1"}); a=unwrap(r,202)
        try:
            assert entered.wait(5)
            b=post(c,p+"/analysis-runs",{"expected_input_revision":"1"},202)
            assert b["replayed"] and b["run_id"]==a["run_id"]
            other=create(c,"other")["id"]; select_dataset(c,other)
            error(c.post(base(other)+"/analysis-runs",headers=headers(c),json={"expected_input_revision":"1"}),409,"analysis_busy")
        finally: release.set()
        assert wait_run(c,r.headers["Location"])["status"]=="succeeded"
        old_token=headers(c)
    monkeypatch.setattr(Analysis,"execute",original)
    # Simulated interruption: committed queued record, no worker running.
    with Database(target).open() as db:
        a=Analysis(db).admit(int(other),expected_input_revision=1)
        assert a.status=="queued"
    with client(target) as c:
        r=get(c,base(other)+"/analysis-runs/"+str(a.run_id))
        assert r["status"]=="failed" and r["error_summary"]["code"]=="interrupted"
        error(c.post(B+"/datasets",headers=old_token,json={"dataset_key":"x","name":"x"}),403,"csrf_invalid")
        retry=post(c,base(other)+"/analysis-runs",{"expected_input_revision":"1"},202)
        assert wait_run(c,retry["status_url"])["attempt_no"]=="2"

def test_demo_reset_preserves_imported_and_nonreused_ids(api,monkeypatch):
    from sqlalchemy import event as sa_event
    c=api
    imported=create(c,"imported")["id"]; select_dataset(c,imported)
    imp=base(imported)
    post(c,imp+"/sources",{"source_key":"source","name":"Source"})
    post(c,imp+"/services",{"service_key":"order","display_name":"Order"})
    push(c,imported,"original",[record("saved","log",0,{"level":"info","message":"Imported record must survive"})])
    original_events=get(c,imp+"/events")["items"]
    d=post(c,B+"/demo-datasets",{"dataset_key":"demo","scenario":"operations_incident_v1","seed":42})
    ident=d["dataset_id"]; p=base(ident)
    assert d["event_count"]=="37448"
    assert post(c,B+"/demo-datasets",{"dataset_key":"demo","scenario":"operations_incident_v1","seed":42},200)["replayed"]
    selected=select_dataset(c,ident)
    req={"confirm_dataset_key":"demo","expected_settings_revision":selected["revision"],"expected_input_revision":d["input_revision"]}
    error(c.post(p+"/demo-reset",headers=headers(c),json={**req,"confirm_dataset_key":"wrong"}),409,"demo_scope_conflict")
    # Publish the real canonical demo, then reset the complete dependent graph.
    original_execute=Analysis.execute
    entered,release=threading.Event(),threading.Event()
    def pause(self,admission):
        entered.set(); assert release.wait(10)
        return original_execute(self,admission)
    monkeypatch.setattr(Analysis,"execute",pause)
    a=post(c,p+"/analysis-runs",{"expected_input_revision":d["input_revision"]},202)
    try:
        assert entered.wait(5)
        error(c.post(p+"/demo-reset",headers=headers(c),json=req),409,"analysis_busy")
    finally: release.set()
    assert wait_run(c,a["status_url"])["status"]=="succeeded"
    dash=get(c,p+"/dashboard")
    assert dash["active_count"]=="3" and dash["focal"]["hypotheses"][0]["rule_key"]=="H_DB_POOL"
    print("G44 demo 37448 events; 3 active; focal",dash["focal"]["viewed_revision"]["title"])
    # Failure between clearing selection and deleting all rows rolls everything back.
    engine=c.app.state.database._engine
    def interrupt(conn,cursor,statement,parameters,context,executemany):
        if statement.lstrip().upper().startswith("DELETE FROM TELEMETRY_EVENTS"):
            raise RuntimeError("injected deletion failure")
    sa_event.listen(engine,"before_cursor_execute",interrupt)
    try: error(c.post(p+"/demo-reset",headers=headers(c),json=req),500,"internal_error")
    finally: sa_event.remove(engine,"before_cursor_execute",interrupt)
    assert get(c,B+"/settings")["active_dataset_id"]==ident
    assert get(c,p)["event_count"]=="37448"
    result=post(c,p+"/demo-reset",req,200)
    assert result["settings"]["active_dataset_id"] is None
    error(c.get(p),404,"not_found_in_scope")
    assert get(c,base(imported))["kind"]=="imported"
    assert get(c,imp+"/events")["items"]==original_events
    newer=create(c,"new")["id"]
    assert int(newer)>int(ident)

def test_startup_refuses_missing_and_locked_database(target,tmp_path):
    with Database(target).open():
        with pytest.raises(DatabaseInUse):
            with client(target): pass
    child=tmp_path/"missing"; child.mkdir()
    with pytest.raises(RuntimeError,match="not initialized"):
        with client(DatabaseTarget.temporary(child)): pass


def test_envelope_limits_and_exact_range_contract(imported):
    c,d,p,_,service,defs=imported
    h=headers(c); path=p+"/import-batches"
    for payload,code,status in [
        ({**records(d,"bad",[{}]*5001)},"record_limit_exceeded",413),
        ({**records(d,"bad",[cpu(0)]),"schema_version":2},"unsupported_schema_version",400),
        ({**records(d,"bad",[cpu(0)]),"arbitrary_path":"/etc/passwd"},"invalid_input",422),
    ]: error(c.post(path,headers=h,json=payload),status,code)
    bad=record("bad","metric",1,{"metric_key":"error_rate","representation":"count_ratio","window_start":v.utc_text(E),
          "numerator_count":True,"denominator_count":100})
    error(c.post(path,headers=h,json=records(d,"bad",[bad])),422,"invalid_input")
    error(c.post(path,headers=h,json=records(d,"bad",[{**bad,"data":{**bad["data"],"numerator_count":"9223372036854775808"}}])),422,"invalid_input")
    unknown=record("unknown","log",0,{"level":"info","message":"test"},service="unknown")
    error(c.post(path,headers=h,json=records(d,"unknown",[unknown])),422,"unknown_service")
    # Weighted observation ends at T: included in metrics but excluded from the
    # raw event_at feed. Prior interval ending at F is the opposite.
    push(c,d,"ranges",[ratio(0),ratio(1)])
    q={"from":v.utc_text(E),"to":v.utc_text(E+timedelta(minutes=1))}
    raw=get(c,p+"/events",params=q)["items"]
    obs=get(c,p+"/metrics/observations",params={**q,"metric_definition_id":defs["error_rate"]})["items"]
    assert raw[0]["event"]["event_at"]==q["from"] and obs[0]["event"]["event_at"]==q["to"]
    error(c.post(path,headers={**h,"Content-Type":"application/json; charset=utf-8; charset=utf-8"},content=b"{}"),400,"malformed_request")
    error(c.post(path,headers={**h,"Content-Type":"application/json"},content=b"["*17+b"]"*17),400,"malformed_json")
    error(c.post(path,headers=h,data={"format":"csv","source_key":"source","batch_key":"oversize"},files={"file":("x.csv",b"x"*(v.MAX_PAYLOAD_BYTES+1),"text/csv")}),413,"upload_too_large")


def test_dispatch_failure_and_revision_guard(imported,monkeypatch):
    c,d,p,*_=imported
    execslot=c.app.state.execution
    original_submit=execslot.pool.submit
    def broken(*args,**kwargs): raise RuntimeError("injected dispatch failure")
    monkeypatch.setattr(execslot.pool,"submit",broken)
    rev=get(c,p)["input_revision"]
    error(c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":rev}),503,"storage_unavailable")
    failed=get(c,p+"/analysis-runs")["items"][0]
    assert failed["status"]=="failed" and failed["error_summary"]["code"]=="dispatch_failed"
    monkeypatch.setattr(execslot.pool,"submit",original_submit)
    entered,release=threading.Event(),threading.Event()
    original=Analysis.execute
    def pause(self,admission):
        entered.set(); assert release.wait(10)
        return original(self,admission)
    monkeypatch.setattr(Analysis,"execute",pause)
    a=post(c,p+"/analysis-runs",{"expected_input_revision":rev},202)
    try:
        assert entered.wait(5)
        batch=push(c,d,"new",[cpu(0)])
    finally: release.set()
    r=wait_run(c,a["status_url"])
    assert r["status"]=="failed" and r["error_summary"]["code"]=="analysis_state_changed" and r["attempt_no"]=="2"
    assert get(c,p+"/events")["total"]=="1" and get(c,p+"/incidents")["total"]=="0"
    error(c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":rev}),409,"analysis_state_changed")
    monkeypatch.setattr(Analysis,"execute",original)
    a=post(c,p+"/analysis-runs",{"expected_input_revision":batch["current_input_revision"]},202)
    assert wait_run(c,a["status_url"])["status"]=="succeeded"


def test_gets_never_execute_dml(imported):
    from sqlalchemy import event as sa_event
    c,d,p,*_=imported
    push(c,d,"raw",[cpu(0)])
    statements=[]
    engine=c.app.state.database._engine
    def capture(conn,cursor,statement,parameters,context,executemany):
        statements.append(statement.lstrip().split(maxsplit=1)[0].upper())
    sa_event.listen(engine,"before_cursor_execute",capture)
    try:
        for suffix in ("","/dashboard","/analytics","/services","/events","/health","/logs","/deployments","/incidents","/metric-streams","/import-batches","/analysis-runs"):
            get(c,p+suffix)
        get(c,B+"/settings")
        get(c,B+"/datasets")
    finally: sa_event.remove(engine,"before_cursor_execute",capture)
    assert statements and not set(statements)&{"INSERT","UPDATE","DELETE","CREATE","ALTER","DROP","REPLACE"}
    assert get(c,p+"/analysis-runs")["total"]=="0"


def test_fixed_listener_configuration(monkeypatch):
    import app.__main__ as launcher
    calls=[]
    monkeypatch.setattr(launcher.sys,"argv",["app"])
    monkeypatch.setattr(launcher.uvicorn,"run",lambda app,**kwargs:calls.append(kwargs))
    launcher.main()
    assert calls==[{"host":"127.0.0.1","port":8000,"workers":1,"reload":False,"proxy_headers":False,"forwarded_allow_ips":"","access_log":False,"server_header":False}]
    monkeypatch.setattr(launcher.sys,"argv",["app","--host","0.0.0.0"])
    with pytest.raises(SystemExit): launcher.main()
