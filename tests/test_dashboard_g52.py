"""G5.2 dashboard HTML/API comparison using migrated temporary stores."""
import json
from datetime import timedelta
from urllib.parse import urlsplit,parse_qs
from html import escape, unescape
from test_shell_g51 import Page
from test_transport_g44 import (api, imported, create, get, post, headers, select_dataset,
                                push, wait_run, cpu, ratio, fault, record, E, v, B)

def chart(page):
    return json.loads(page.one("dashboard-chart")["data-chart"])

def kpis(page):
    return [a["data-value"] for _,a in page.tags if "data-value" in a]

def analyze(c,p):
    r=c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":get(c,p)["input_revision"]})
    assert r.status_code==202
    assert wait_run(c,r.headers["Location"])["status"]=="succeeded"

def populated(c,d,p):
    push(c,d,"fault",[fault(0),ratio(0),ratio(1),cpu(0),cpu(1),
        record("release","deployment",-1,{"version":"v2.8.0","deployment_status":"succeeded"}),
        record("latency","metric",1,{"metric_key":"response_time","representation":"sample_mean","window_start":v.utc_text(E),
               "total_value":450000.0,"sample_count":100})])
    analyze(c,p)
    return get(c,p+"/dashboard")

def test_selected_empty_and_unanalyzed(imported):
    c,d,p,_,service,_=imported
    r=c.get(f"/d/{d}/dashboard")
    page=Page(r)
    assert kpis(page)==["0","","",""]
    assert "No recorded active incidents" in r.text and "Not analyzed" in r.text
    assert "No focal incident is selected" in r.text
    assert "G5.2" not in r.text
    push(c,d,"metric",[cpu(0,0),cpu(1,25)])
    r=c.get(f"/d/{d}/dashboard?service_id={service}")
    page=Page(r)
    assert kpis(page)[-1]=="12.5"
    assert chart(page)["series"][0]["points"][0]["y"]==0
    assert "Partial coverage" in r.text
    assert "No recorded active incidents" in r.text and "Not analyzed" in r.text
    assert get(c,p+"/analysis-runs")["total"]=="0"

def test_actual_snapshot_values_links_and_command(imported):
    c,d,p,_,service,_=imported
    snap=populated(c,d,p)
    before=get(c,p+"/analysis-runs")
    r=c.get(f"/d/{d}/dashboard")
    page=Page(r)
    focal=snap["focal"]; iid=focal["incident"]["id"]; rid=focal["viewed_revision"]["id"]
    assert page.one("focal-incident")["data-incident"]==iid
    assert page.one("focal-incident")["data-revision"]==rid
    assert float(kpis(page)[0])==int(snap["active_count"])==int(snap["active"]["total"])
    for key,value in zip(("error_rate","response_time","cpu_usage"),kpis(page)[1:]):
        assert float(value)==snap["metrics"][key]["current"]["value"]
    data=chart(page)
    expected={pt["event_id"]:(pt["event_at"],pt["value"]) for series in snap["series"].values() for stream in series for pt in stream["points"]}
    actual={pt["id"]:(pt["at"],pt["y"]) for s in data["series"] for pt in s["points"]}
    assert actual==expected
    assert {s["unit"] for s in data["series"]}=={"%","ms"}
    assert r.text.count('id="dashboard-start"')==1
    command=page.one("dashboard-start")
    assert command["data-revision"]==rid and command["data-version"]==focal["incident"]["lifecycle_version"]
    assert "Intelligence Analysis" in r.text and "Recommended Actions" in r.text
    assert "Correlated Events" in r.text and "Service Health" in r.text
    assert "82%" not in r.text and "AI Generated" not in r.text
    for name in ("dashboard.css","dashboard.js"):
        url="/static/"+("css/" if name.endswith("css") else "js/")+name
        asset=c.get(url); assert asset.status_code==200 and asset.headers["cache-control"]=="no-store"
    for _,a in page.tags:
        if "href" in a and a["href"].startswith(f"/d/{d}/"):
            assert c.get(a["href"]).status_code==200,a["href"]
    assert get(c,p+"/analysis-runs")==before
    body={"action":"start","command_key":"g52-start","expected_lifecycle_version":command["data-version"],"observed_revision_id":rid,"note":None}
    resp=c.post(f"{p}/incidents/{iid}/commands",headers=headers(c),json=body)
    assert resp.status_code==200,resp.text
    assert get(c,p+"/dashboard")["focal"]["incident"]["status"]=="in_progress"
    assert 'id="dashboard-start"' not in c.get(f"/d/{d}/dashboard").text
    assert c.post(f"{p}/incidents/{iid}/commands",headers=headers(c),json={**body,"command_key":"stale"}).status_code==409

def test_scope_range_stale_and_inactive(imported):
    c,d,p,_,service,_=imported
    snap=populated(c,d,p)
    push(c,d,"late",[cpu(2,30)])
    bounds={"service_id":service,"from":v.utc_text(E),"to":v.utc_text(E+timedelta(minutes=1))}
    r=c.get(f"/d/{d}/dashboard",params=bounds)
    page=Page(r)
    assert "New input / needs analysis" in r.text
    assert [a["data-to"] for a in page.matching("option") if "selected" in a and a.get("data-to")]==[bounds["to"]]
    metrics=next(a["href"] for a in page.matching("a") if a["href"].startswith(f"/d/{d}/metrics?"))
    assert parse_qs(urlsplit(metrics).query)=={k:[x] for k,x in bounds.items()}
    assert chart(page)["duration"]==60
    other=create(c,"other")["id"]; select_dataset(c,other)
    r=c.get(f"/d/{d}/dashboard")
    Page(r)
    assert "Read-only view" in r.text and 'id="dashboard-start"' not in r.text and 'id="analyze"' not in r.text
    assert get(c,p+"/dashboard")["focal"]["incident"]["status"]=="open"
    assert c.get(f"/d/{d}/dashboard?service_id=99999").status_code==404

def test_untrusted_evidence_and_health(imported):
    c,d,p,_,service,_=imported
    hostile='<img src=x onerror="alert(1)">'
    push(c,d,"fault",[fault(0),ratio(0),ratio(1),cpu(0),cpu(1),
        record("release","deployment",-1,{"version":hostile,"deployment_status":"succeeded"})])
    analyze(c,p)
    r=c.get(f"/d/{d}/dashboard")
    Page(r)
    assert hostile not in r.text
    assert "&lt;img" in r.text
    snap=get(c,p+"/dashboard")
    assert all(item["recorded"]["status"].capitalize() in r.text for item in snap["health"]["services"])

def test_valid_metric_delta_and_unavailable_comparison(imported):
    c,d,p,_,service,_=imported
    push(c,d,"comparison",[cpu(0,20),cpu(1,40),cpu(2,80)])
    params={"service_id":service,"from":v.utc_text(E+timedelta(minutes=1)),"to":v.utc_text(E+timedelta(minutes=2))}
    snap=get(c,p+"/dashboard",params=params)
    assert snap["metrics"]["cpu_usage"]["delta"]==20
    r=c.get(f"/d/{d}/dashboard",params=params)
    page=Page(r)
    assert kpis(page)[-1]=="40.0"
    assert "+20 pp" in r.text and "vs previous event period" in r.text
    assert "Comparison unavailable" in r.text


def test_compact_dashboard_keeps_full_persisted_action_and_time_details(imported):
    c,d,p,_,service,_=imported
    snap=populated(c,d,p)
    r=c.get(f"/d/{d}/dashboard")
    page=Page(r)
    focal=snap["focal"]; recs=focal["recommendations"][:3]
    details=[a for a in page.matching("details") if a.get("class")=="action-detail"]
    assert len(details)==len(recs)>0
    assert all("open" not in a for a in details)
    for rec in recs:
        assert escape(rec["title"], quote=False) in unescape(r.text) or rec["title"] in unescape(r.text)
        assert rec["advice"] in unescape(r.text)
        assert rec["rationale"] in unescape(r.text)
    exact=[a["datetime"] for a in page.matching("time") if "datetime" in a]
    assert focal["viewed_revision"]["started_at"] in exact
    assert focal["viewed_revision"]["first_detected_at"] in exact
    assert "Exact times" in r.text
