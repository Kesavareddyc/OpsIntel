"""G5.5 management shell + genuine transport and scoped persisted outcomes."""
import json
from test_shell_g51 import Page
from test_transport_g44 import (api, imported, B, base, create, get, post, headers,
    select_dataset, unwrap, wait_run, error, records, ratio, cpu, push)

def has(p, ident):
    return any(a.get("id")==ident for _,a in p.tags)

def test_empty_management_and_local_assets(api):
    p=Page(api.get("/settings"))
    assert has(p,"create-dataset") and has(p,"create-demo")
    assert not has(p,"reset-demo") and not has(p,"import-form")
    assert not has(p,"analyze")
    for path in ("/static/css/management.css","/static/js/management.js"):
        assert api.get(path).status_code==200
        assert api.get(path).headers["cache-control"]=="no-store"
        assert api.get(path+"?q=1").status_code==422
    assert get(api,B+"/datasets")["total"]=="0"

def test_imported_affordances_only_active_nonhistorical(imported):
    c,d,p,*_=imported
    view=Page(c.get("/settings"))
    for ident in ("import-form","register-source","register-definition","register-service","register-stream","batches-list","runs-list"):
        assert has(view,ident)
    assert not has(view,"reset-demo")
    assert has(Page(c.get(f"/d/{d}/services")),"register-service")
    assert has(Page(c.get(f"/d/{d}/metrics")),"register-stream")
    push(c,d,"historical",[cpu(0,30)])
    historical=Page(c.get(f"/d/{d}/services?event_as_of="+cpu(0)["event_at"]))
    assert not has(historical,"register-service")
    other=create(c,"elsewhere")["id"]
    select_dataset(c,other)
    for screen in ("services","metrics"):
        assert not has(Page(c.get(f"/d/{d}/{screen}")),"management")
    error(c.post(p+"/sources",headers=headers(c),json={"source_key":"stale","name":"Stale"}),409,"active_dataset_changed")

def test_exact_json_and_duplicate_rejection(imported):
    c,d,p,*_=imported
    item=ratio(0,1)
    item["data"]["denominator_count"]=9007199254740993
    item["data"]["numerator_count"]=9007199254740991
    raw=json.dumps(records(d,"exact",[item])).encode()
    h={**headers(c),"Content-Type":"application/json"}
    first=unwrap(c.post(p+"/import-batches",headers=h,content=raw),201)
    assert first["status"]=="accepted" and first["accepted_count"]=="1"
    assert unwrap(c.post(p+"/import-batches",headers=h,content=raw))["replayed"]
    obs=get(c,p+"/metrics/observations")["items"][0]
    # API exposes exact count strings, never a JS Number round trip.
    assert "9007199254740993" in json.dumps(obs)
    second=ratio(0,2,key="different")
    r=c.post(p+"/import-batches",headers=headers(c),json=records(d,"reject",[second]))
    assert r.status_code==409 and r.json()["error"]["batch"]["status"]=="rejected"
    assert get(c,p+"/events")["total"]=="1"
    batches=get(c,p+"/import-batches")["items"]
    assert {x["status"] for x in batches}=={"accepted","rejected"}

def test_import_file_adapters_and_explicit_analysis(imported):
    c,d,p,*_=imported
    raw=json.dumps(records(d,"file-json",[cpu(0,15)])).encode()
    result=unwrap(c.post(p+"/import-batches",headers=headers(c),data={"format":"json"},files={"file":("test.json",raw,"application/json")}),201)
    assert result["accepted_count"]=="1"
    csv=("service_key,metric_key,representation,event_at,window_start,scalar_value,numerator_count,denominator_count,total_value,sample_count,external_event_key\n"
         "order,cpu_usage,gauge,2026-01-15T12:01:00Z,,20,,,,,csv-001\n")
    batch=unwrap(c.post(p+"/import-batches",headers=headers(c),data={"format":"csv","source_key":"source","batch_key":"csv-stable"},files={"file":("test.csv",csv,"text/csv")}),201)
    assert batch["accepted_count"]=="1"
    assert get(c,p+"/analysis-runs")["total"]=="0"
    run=post(c,p+"/analysis-runs",{"expected_input_revision":batch["current_input_revision"]},202)
    assert wait_run(c,run["status_url"])["status"]=="succeeded"
    assert get(c,p+"/events")["total"]=="2"
    error(c.post(p+"/demo-reset",headers=headers(c),json={"confirm_dataset_key":"test","expected_settings_revision":"1","expected_input_revision":batch["current_input_revision"]}),403,"forbidden_operation")

def test_stale_selection_preserves_created_dataset(api):
    c=api
    original=get(c,B+"/settings")["revision"]
    one=create(c,"one")["id"]
    select_dataset(c,one)
    two=create(c,"two")["id"]
    error(c.patch(B+"/settings",headers=headers(c),json={"active_dataset_id":two,"expected_revision":original}),409,"settings_conflict")
    assert get(c,B+"/settings")["active_dataset_id"]==one
    assert get(c,B+"/datasets")["total"]=="2"
