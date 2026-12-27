"""G5.4 actual persisted HTTP data, strict scopes and rendered chart parity."""
import json
from datetime import timedelta, datetime, timezone
from urllib.parse import urlsplit, parse_qs
import pytest
from test_shell_g51 import Page
from test_dashboard_g52 import populated
from test_transport_g44 import api, imported, create, get, post, headers, select_dataset, push, record, cpu, E, v
from test_investigation_g53 import ids

@pytest.fixture
def actual(imported):
    c,d,p,_,service,defs=imported
    snap=populated(c,d,p)
    return c,d,p,service,defs,snap

def links(response):
    return [x["href"] for x in Page(response).matching("a") if x.get("href","").startswith("/d/")]

def test_operational_empty_and_no_writes(imported):
    c,d,p,_,service,defs=imported
    before=get(c,p)
    for screen,phrase in [("logs","No recorded logs"),("deployments","No recorded deployments"),
        ("metrics","No observations"),("services","Unknown"),("analytics","Opened-cohort completion")]:
        r=c.get(f"/d/{d}/{screen}")
        Page(r)
        assert phrase in r.text
        assert "Current development boundary" not in r.text
        assert r.headers["cache-control"]=="no-store"
    assert get(c,p)["input_revision"]==before["input_revision"]
    assert get(c,p+"/analysis-runs")["total"]=="0"
    for suffix in ("css/operational.css","js/operational.js"):
        assert c.get("/static/"+suffix).status_code==200

@pytest.mark.parametrize("screen",["logs","deployments"])
def test_raw_filters_and_focus(actual,screen):
    c,d,p,service,defs,snap=actual
    root=f"/d/{d}/{screen}"
    f=snap["focal"]; i=f["incident"]["id"]; rev=f["viewed_revision"]["id"]
    fields=[{},{"service_id":service},{"limit":1,"offset":1},
        {"from":v.utc_text(E-timedelta(minutes=2)),"to":v.utc_text(E+timedelta(minutes=2))},
        {"incident_id":i,"revision_id":rev},
        {"level":"error"} if screen=="logs" else {"deployment_status":"failed"},
        {"q":"not found"} if screen=="logs" else {"version":"v2.8"}]
    for params in fields:
        expected=get(c,p+"/"+screen,params={**params,"limit":params.get("limit",25)})["items"]
        response=c.get(root,params=params)
        assert ids(response,"data-event-id")==[x["event"]["id"] for x in expected]
    raw=get(c,p+"/"+screen)["items"][0]
    event=raw["event"]["id"]
    focus=c.get(root,params={"event_id":event})
    assert ids(focus,"data-selected-event")==[event]
    assert raw["event"]["ingested_at"] in focus.text and raw["source"]["name"] in focus.text
    assert "Persisted associations" in focus.text
    other_event=get(c,p+"/metrics/observations")["items"][0]["event"]["id"]
    assert c.get(root,params={"event_id":other_event}).status_code==404
    for href in links(focus):
        if "events?" in href or "incidents/" in href: assert c.get(href).status_code==200,href
    for params in [{"service_id":999999},{"incident_id":i},{"panel":"bad"},{"limit":101}]:
        assert c.get(root,params=params).status_code in (404,422)

def test_exact_metric_links_and_chart_parity(actual):
    c,d,p,service,defs,snap=actual
    root=f"/d/{d}/metrics"
    bounds={"from":v.utc_text(E-timedelta(minutes=2)),"to":v.utc_text(E+timedelta(minutes=2))}
    for key in ("error_rate","response_time","cpu_usage","db_connections"):
        params={**bounds,"service_id":service,"metric_definition_id":defs[key]}
        expected=get(c,p+"/metrics/series",params=params)
        r=c.get(root,params=params)
        actual_charts=[json.loads(x) for x in ids(r,"data-op-metric")]
        actual_points={x["id"]:(x["utc"],x["value"],x["baseline"],x["markers"]) for chart in actual_charts for x in chart["points"]}
        expected_points={x["event_id"]:(x["event_at"],x["value"],x["baseline_value"],[m["id"] for m in x["detector_markers"]]) for st in expected["series"] for x in st["points"]}
        assert actual_points==expected_points
        assert ids(r,"data-event-id")==[x["event"]["id"] for x in get(c,p+"/metrics/observations",params={**params,"limit":25})["items"]]
        assert expected["definition"]["unit"] in r.text
    f=snap["focal"]; i=f["incident"]["id"]; rev=f["viewed_revision"]["id"]
    metric=next(x for x in get(c,p+f"/incidents/{i}/revisions/{rev}/timeline")["items"] if x["event"]["event"]["kind"]=="metric")
    event=metric["event"]["event"]["id"]
    response=c.get(f"/d/{d}/events",params={"event_id":event,"incident_id":i,"revision_id":rev})
    href=next(x for x in links(response) if "/metrics?" in x)
    result=c.get(href)
    assert ids(result,"data-selected-event")==[event]
    assert 'id="analyze"' not in result.text
    assert c.get(root,params={"metric_definition_id":999999}).status_code==404
    assert c.get(root,params={"event_id":get(c,p+"/logs")["items"][0]["event"]["id"]}).status_code==404

def test_service_health_inventory_history_and_links(actual):
    c,d,p,service,defs,snap=actual
    root=f"/d/{d}/services"
    for term in ("Order","absent"):
        r=c.get(root,params={"q":term})
        assert ids(r,"data-service-id")==[x["id"] for x in get(c,p+"/services",params={"q":term})["items"]]
    expected=get(c,p+"/services/"+service)
    response=c.get(root,params={"service_id":service})
    Page(response)
    assert expected["health_status"].capitalize() in response.text
    assert expected["health"]["last_telemetry_at"] in response.text
    assert "Core metric evidence" in response.text
    at=v.utc_text(E)
    history=c.get(root,params={"service_id":service,"event_as_of":at})
    Page(history)
    assert "Historical event-time reconstruction" in history.text and 'id="analyze"' not in history.text
    for href in links(history):
        if "event_id=" in href: assert c.get(href).status_code==200
    assert c.get(root,params={"event_as_of":v.utc_text(E+timedelta(days=1))}).status_code==422
    assert c.get(root,params={"health_status":"fake"}).status_code==422

def test_analytics_independent_ranges_and_cohorts(actual):
    c,d,p,service,defs,snap=actual
    root=f"/d/{d}/analytics"; f=snap["focal"]
    opened=v.timestamp(f["incident"]["opened_at"],"opened")
    params={"record_from":v.utc_text(opened-timedelta(seconds=1)),
        "record_to":v.utc_text(datetime.now(timezone.utc)),
        "from":v.utc_text(E-timedelta(minutes=2)), "to":v.utc_text(E+timedelta(minutes=2))}
    expected=get(c,p+"/analytics",params=params)
    r=c.get(root,params=params)
    data=json.loads(ids(r,"data-op-trend")[0])
    assert [(x["label"],x["opened"],x["resolved"]) for x in data]==[(x["from"],int(x["opened"]) if x["opened"] is not None else None,int(x["resolved"]) if x["resolved"] is not None else None) for x in expected["trend"]]
    for key in ("opened","resolved","acknowledged","active_before_start","active_before_end"):
        response=c.get(root,params={**params,"cohort":key})
        actual_ids=ids(response,"data-incident-id")
        items=get(c,p+"/analytics/incidents",params={k:x for k,x in {**params,"cohort":key}.items() if k not in ("from","to")})["items"]
        assert actual_ids==[x["incident"]["id"] for x in items]
        assert ids(response,"data-revision-id")==[x["revision"]["id"] for x in items]
        for x in items:
            if "action_revision" in x:
                assert any("revision_id="+x["action_revision"]["id"] in a for a in links(response))
    assert c.get(root,params={"cohort":"opened"}).status_code==422
    assert c.get(root,params={"record_from":params["record_from"]}).status_code==422
    assert c.get(root,params={**params,"record_to":v.utc_text(datetime.now(timezone.utc)+timedelta(days=1))}).status_code==422

def test_escaped_log_and_inactive_guard(actual):
    c,d,p,service,defs,snap=actual
    hostile='<img src=x onerror="alert(1)">'
    push(c,d,"hostile",[record("hostile","log",120,{"level":"info","message":hostile,"context":{"a":hostile}})])
    row=get(c,p+"/logs",params={"q":"onerror"})["items"][0]
    r=c.get(f"/d/{d}/logs",params={"event_id":row["event"]["id"]})
    Page(r)
    assert hostile not in r.text and "&lt;img" in r.text
    select_dataset(c,create(c,"other")["id"])
    for screen in ("logs","metrics","deployments","services","analytics"):
        r=c.get(f"/d/{d}/{screen}");Page(r)
        assert 'id="analyze"' not in r.text
    assert c.get("/d/999999/metrics").status_code==404

def test_metric_null_values_and_exact_signal_focus(actual):
    c,d,p,service,defs,snap=actual
    root=f"/d/{d}/metrics"
    push(c,d,"zero-denominator",[record("zero-denominator","metric",2,{
        "metric_key":"error_rate","representation":"count_ratio",
        "window_start":v.utc_text(E+timedelta(minutes=1)),"numerator_count":0,"denominator_count":0})])
    raw=get(c,p+"/metrics/observations",params={"metric_definition_id":defs["error_rate"]})["items"][0]
    assert raw["value"] is None
    response=c.get(root,params={"service_id":service,"metric_definition_id":defs["error_rate"]})
    plotted=[p for j in ids(response,"data-op-metric") for p in json.loads(j)["points"] if p["id"]==raw["event"]["id"]]
    assert len(plotted)==1 and plotted[0]["value"] is None and plotted[0]["denominator"]=="0"
    f=snap["focal"];i=f["incident"]["id"];rev=f["viewed_revision"]["id"]
    ev=get(c,p+f"/incidents/{i}/revisions/{rev}/evidence",params={"limit":100})["items"]
    sig=next(x["signal_id"] for x in ev if x["signal_id"] and x["fact"]["signal"]["metric_definition_id"])
    view=c.get(f"/d/{d}/events",params={"signal_id":sig,"incident_id":i,"revision_id":rev})
    link=next(x for x in links(view) if "/metrics?" in x)
    focus=c.get(link)
    assert ids(focus,"data-selected-signal")==[sig] and 'id="analyze"' not in focus.text
    anchor=get(c,p+"/signals/"+sig)["anchor"]["event"]["id"]
    assert ids(focus,"data-selected-event")==[anchor]
    assert c.get(root,params={"signal_id":sig,"event_id":anchor}).status_code==422

def test_resolved_cohort_preserves_action_revision_and_boundary(actual):
    c,d,p,service,defs,snap=actual
    f=snap["focal"];i=f["incident"]["id"]
    for action in ("acknowledge","start","resolve"):
        state=get(c,p+"/incidents/"+i)
        post(c,p+"/incidents/"+i+"/commands",{"action":action,
            "expected_lifecycle_version":state["incident"]["lifecycle_version"],
            "observed_revision_id":state["revision"]["id"],"command_key":"g54-"+action,
            "note":"Operator decision" if action=="resolve" else None},200)
    state=get(c,p+"/incidents/"+i)
    end=v.timestamp(state["incident"]["resolved_at"],"resolved")
    start=v.timestamp(state["incident"]["opened_at"],"opened")-timedelta(microseconds=1)
    params={"record_from":v.utc_text(start),"record_to":v.utc_text(end+timedelta(microseconds=1)),"cohort":"resolved"}
    response=c.get(f"/d/{d}/analytics",params=params)
    assert ids(response,"data-incident-id")==[i]
    assert 'id="analyze"' not in response.text
    assert state["incident"]["resolved_at"] in response.text and "Observed revision" in response.text
    assert "Operator decision" not in response.text  # note remains in exact incident history
    prior=c.get(f"/d/{d}/analytics",params={**params,"record_to":v.utc_text(end)})
    assert ids(prior,"data-incident-id")==[]

@pytest.mark.parametrize("value,places,signed,display", [
    (0.2779186935371786,3,False,"0.278"),
    (127.45656706045865,2,False,"127.46"),
    (25.957986111111111,2,False,"25.96"),
    (100.0,2,False,"100"),
    (33.333333333333336,2,False,"33.33"),
    (0.07908269631688673,3,True,"+0.079"),
    (-0.07908269631688673,3,True,"−0.079"),
    (0.000000045,3,False,"4.5e-08"),
    (-0.000000045,3,True,"−4.5e-08"),
    (1e12,2,False,"1e+12"),
    (0.0,2,True,"0"),
    (None,2,False,"—"),
])
def test_b01_summary_display_preserves_magnitude(value,places,signed,display):
    from app.web.operational import summary_number
    assert summary_number(value,places,signed)==display


def test_b01_summary_exact_http_values_and_disclosure(actual):
    c,d,p,service,defs,snap=actual
    bounds={"from":v.utc_text(E-timedelta(minutes=2)),"to":v.utc_text(E+timedelta(minutes=2))}
    def fields(response):
        return [(a["data-summary-field"],float(a["data-exact-value"])) for _,a in Page(response).tags
                if "data-summary-field" in a]
    def expected(summary):
        if "current" not in summary: return []
        m=summary["current"]
        values=[("current",m["value"]),("total",m["total_value"]),
                ("previous",summary["previous"]["value"] if summary["previous"] else None),
                ("delta",summary["delta"])]
        return [(k,x) for k,x in values if x is not None]
    opened=v.timestamp(snap["focal"]["incident"]["opened_at"],"opened")
    record_bounds={"record_from":v.utc_text(opened-timedelta(seconds=1)),
                   "record_to":v.utc_text(datetime.now(timezone.utc))}
    for metric in ("error_rate","response_time","cpu_usage","db_connections"):
        params={**bounds,"service_id":service}
        s=get(c,p+"/analytics",params={**params,**record_bounds})["event_metrics"][metric]
        r=c.get(f"/d/{d}/metrics",params={**params,"metric_definition_id":defs[metric]})
        assert fields(r)==expected(s)
        if s["current"]["value"] is not None:
            assert "Exact summary values" in r.text
            assert f'<dd>{s["current"]["value"]}</dd>' in r.text
        if s["delta"] is not None and s["unit"]=="pp":
            assert "percentage points" in r.text
    params={**bounds,**record_bounds}
    a=get(c,p+"/analytics",params=params)
    r=c.get(f"/d/{d}/analytics",params=params)
    completion=a["metrics"]["completion"]["percent"]
    exp=([("completion",completion)] if completion is not None else [])
    # HTML order is the approved CORE sequence, not assumed API dict order.
    for key in ids(r,"data-summary-metric"):
        exp+=expected(a["event_metrics"][key])
    assert fields(r)==exp
    assert get(c,p+"/analytics",params=params)["event_metrics"]==a["event_metrics"]


def test_b02_log_identifiers_remain_complete_and_escaped(actual):
    c,d,p,service,defs,snap=actual
    code="DB_POOL_EXHAUSTED_"+"X"*100
    trace='TRACE_<tag>_'+"Y"*100
    push(c,d,"long-identifiers",[record("long-identifiers","log",120,{"level":"info","message":"long identifiers","error_code":code,"trace_id":trace})])
    r=c.get(f"/d/{d}/logs",params={"q":"long identifiers"})
    assert f'<div class="op-identifier">{code}</div>' in r.text
    assert f'<div class="op-identifier">{trace.replace("<","&lt;").replace(">","&gt;")}</div>' in r.text
    assert trace not in r.text
    css=c.get("/static/css/operational.css").text
    assert ".operational .op-identifier { white-space:nowrap; overflow-wrap:normal; word-break:normal; }" in css


def test_b03_metric_filter_retains_full_labels_and_fields(actual):
    c,d,p,service,defs,snap=actual
    r=c.get(f"/d/{d}/metrics",params={"metric_definition_id":defs["error_rate"]})
    assert '<label class="op-wide">Service<select name="service_id">' in r.text
    assert '<label class="op-wide">Metric definition<select name="metric_definition_id">' in r.text
    assert "Error Rate (percent)" in r.text
    assert 'name="from"' in r.text and 'name="to"' in r.text
    assert "Apply filters" in r.text and "Clear filters" in r.text
