"""G4.3 application integration: actual persisted input/publication and ledger."""
from datetime import datetime,timedelta,timezone
from fractions import Fraction
import pytest
from sqlalchemy import select, event as sa_event
from app.application.read_models import Reads
from app.application.lifecycle import Lifecycle
from app.application.analysis import Analysis
from app.domain.analytics.history import buckets, duration
from app.domain.telemetry.calculations import TimeRange
from app.persistence import schema as s
from test_resolution_g23 import setup
from test_catalog_g23 import code, current, stream_body
from test_publication_g34 import push, run, ratio, fault, cpu, record, E
from test_health_g42 import mean, err
from test_lifecycle_g41 import body, state, published

US=timedelta(microseconds=1)


def test_empty_selected_then_unanalyzed(db,setup):
    c,d,*_=setup
    x=Reads(db).dashboard(d)
    assert x["active_count"]==0 and x["focal"] is None and x["event_range"] is None
    assert x["metrics"]["error_rate"]["value"] is None
    assert {a["status"] for a in x["coverage"].values()}=={"not_analyzed"}
    from test_catalog_g23 import choose
    choose(c,None,1)
    empty=Reads(db).dashboard()
    assert empty["active_count"] is None and empty["reason"]=="no_dataset"


def test_weighted_series_boundaries_and_current_scope(db,setup):
    c,d,src,service,defs,_=setup
    second=c.register_service(d,{"service_key":"web","display_name":"Web"}).row["id"]
    for key,rep in (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean")):
        c.register_stream(d,stream_body(second,defs[key],src,rep))
    def web(r):
        return {**r,"service_key":"web","external_event_key":"web-"+r["external_event_key"]}
    push(db,d,[err(1,10,100),err(2,0,900),web(err(1,5,10)),cpu(0,10),cpu(1,30),web(cpu(0,80)),
               mean(1,100,100),mean(2,1000,1),web(mean(1,200,10))],"weights")
    reads=Reads(db)
    a=reads.metrics_summary(d,start=E,end=E+timedelta(minutes=2))["metrics"]
    assert a["error_rate"].current.exact_value==Fraction(100*15,1010)
    assert a["cpu_usage"].current.value==50
    assert a["response_time"].current.exact_value==Fraction(13000,111)
    points=reads.metrics_series(d,"error_rate",service_id=service,start=E+timedelta(minutes=1),end=E+timedelta(minutes=2))["series"][0]["points"]
    assert len(points)==1 and points[0]["event_at"]==E+timedelta(minutes=2) and points[0]["value"]==0
    assert points[0]["baseline_value"] is None
    # Event list uses same full-interval membership; point at end excluded.
    events=reads.events(d,service_id=service,kind="metric",start=E+timedelta(minutes=1),end=E+timedelta(minutes=2))
    assert events["total"]==3


def test_current_focal_exact_revision_and_read_only(db,published):
    d,i,life,snap=published
    reads=Reads(db)
    before=state(db)
    dash=reads.dashboard(d)
    assert dash["active_count"]==dash["active"]["total"]==1
    focal=dash["focal"]
    assert focal["incident"]["id"]==i and focal["viewed_revision"]["id"]==snap.latest_revision["id"]
    assert focal["hypotheses"][0]["rule_key"]=="H_DB_POOL"
    assert dash["health"].record_as_of==dash["record_as_of"]
    assert dash["health"].dataset_event_as_of==dash["dataset_event_as_of"]
    assert dash["active_comparison"]["delta"] is None
    r=focal["viewed_revision"]["id"]
    ev=reads.evidence(d,i,r)
    assert ev["total"] and any(x["signal_id"] for x in ev["items"])
    timeline=reads.timeline(d,i,r)["items"]
    ids=[x["event"]["event"]["id"] for x in timeline]
    assert len(ids)==len(set(ids))
    assert reads.events(d,incident_id=i,revision_id=r)["total"]==len(ids)
    for h in focal["hypotheses"]:
        assert reads.linked_evidence(d,i,r,"hypothesis",h["id"])["total"]==len(h["evidence_links"])
    for rec in focal["recommendations"]:
        assert reads.linked_evidence(d,i,r,"recommendation",rec["id"])["total"]==len(rec["evidence_links"])
    for event in ids:
        assert reads.associations(d,event)["total"]>0
    assert state(db)==before


def test_record_time_half_open_and_exact_observed_revisions(db,published):
    d,i,life,snap=published
    t=snap.incident["opened_at"]; r=snap.latest_revision["id"]
    clock=lambda:t+timedelta(minutes=2)
    life=Lifecycle(db,clock=clock)
    started=life.command(d,i,body(snap,"start","start"))
    at=t+timedelta(minutes=12)
    life=Lifecycle(db,clock=lambda:at)
    life.command(d,i,body(started.current_snapshot,"resolve","resolve","Done"))
    reads=Reads(db,clock=lambda:at+US)
    m=reads.analytics(d,record_from=t,record_to=at)["metrics"]
    assert (m["opened"],m["acknowledged"],m["resolved"],m["backlog_start"],m["backlog_end"])==(1,1,0,0,1)
    assert m["completion"]=={"numerator":0,"denominator":1,"percent":0}
    assert m["durations"]["acknowledgement"]["mean_us"]==120_000_000
    m=reads.analytics(d,record_from=at,record_to=at+US)["metrics"]
    assert (m["opened"],m["resolved"],m["backlog_start"],m["backlog_end"])==(0,1,1,0)
    assert m["durations"]["resolution"]=={"sample_count":1,"mean_us":720_000_000.0,"median_us":720_000_000.0}
    assert m["durations"]["in_progress"]["mean_us"]==600_000_000
    x=reads.analytics_incidents(d,"resolved",record_from=at,record_to=at+US)["items"][0]
    assert x["action_revision"]["id"]==r and x["incident"]["status"]=="resolved"
    past=reads.analytics_incidents(d,"active_before_end",record_from=t,record_to=at)["items"][0]
    assert past["incident"]["status"]=="in_progress" and past["incident"]["resolved_at"] is None
    assert reads.dashboard(d)["active_count"]==0


def test_direct_resolve_same_record_minute_zero_and_no_ack(db,published):
    d,i,_,snap=published
    at=snap.incident["opened_at"]
    Lifecycle(db,clock=lambda:at).command(d,i,body(snap,"resolve","resolution","Done"))
    reads=Reads(db)
    a=reads.analytics(d,record_from=at,record_to=at+US)
    m=a["metrics"]
    assert (m["opened"],m["resolved"],m["acknowledged"],m["backlog_end"])==(1,1,0,0)
    assert m["completion"]["percent"]==100 and m["durations"]["resolution"]["mean_us"]==0
    assert m["durations"]["acknowledgement"]["mean_us"] is None
    assert a["event_range"].end==E+timedelta(minutes=1)+US


def test_late_revision_freshness_and_historical_scope(db,published):
    d,i,_,snap=published
    t=snap.incident["opened_at"]; old=snap.latest_revision["id"]
    cutoff=current(db,s.analysis_runs)[0]["finished_at"]+US
    push(db,d,[fault(-2)],"late")
    assert Reads(db).incidents(d)["items"][0]["freshness"]["status"]=="needs_refresh"
    run(db,d)
    reads=Reads(db)
    x=reads.incident(d,i,revision_id=old)
    assert x["viewed_revision"]["id"]==old and x["revision"]["id"]!=old and x["valid_actions"]==()
    assert x["revision"]["started_at"]<x["viewed_revision"]["started_at"]
    past=reads.analytics_incidents(d,"opened",record_from=t,record_to=cutoff)["items"][0]
    assert past["revision"]["id"]==old and past["action_revision"]["id"]==old
    assert past["freshness"]["status"]=="unknown"
    assert reads.revisions(d,i)["total"]==2


def test_unassigned_signal_and_literal_search_pagination(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(0),record("literal","log",0,{"level":"info","message":"Straße 100%"}),record("other","log",0,{"level":"info","message":"STRASSE 1000"})],"one")
    run(db,d)
    reads=Reads(db)
    assert reads.incidents(d)["total"]==0
    sig=current(db,s.detected_signals)[0]
    a=reads.associations(d,sig["anchor_event_id"])
    assert any(x["kind"]=="signal" and not x["revision_links"] and x["unassigned_reason"] for x in a["items"])
    assert reads.events(d,kind="log",q="STRASSE 100%")["total"]==1
    assert reads.events(d,kind="log",q="strasse",limit=1,offset=1)["total"]==2
    assert reads.events(d,kind="log",limit=1,offset=5)["items"]==()
    code("invalid_input",reads.events,d,limit=101)
    code("invalid_input",reads.events,d,incident_id=1)


def test_scope_and_precreation_trend(db,published):
    d,i,_,snap=published
    from app.application.catalog import Catalog
    other=Catalog(db).create_dataset({"dataset_key":"other","name":"Other"}).row["id"]
    reads=Reads(db)
    code("not_found_in_scope",reads.incident,other,i)
    code("not_found_in_scope",reads.incident,d,i,service_id=999)
    code("not_found_in_scope",reads.evidence,d,i,999)
    created=current(db,s.datasets)[0]["created_at"]
    a=reads.analytics(d,record_from=created-timedelta(hours=2),record_to=created-US)
    assert not a["available"] and a["metrics"]["opened"] is None and all(x["opened"] is None for x in a["trend"])
    a=reads.analytics(d,record_from=created-timedelta(hours=2),record_to=snap.incident["opened_at"]+US)
    assert a["partial"] and a["metrics"]["opened"]==1 and a["metrics"]["backlog_start"] is None


def test_bucket_rules_exact_durations_and_limit():
    for days,grain in ((1,"hour"),(3,"day"),(40,"week")):
        w=TimeRange(E+US,E+timedelta(days=days))
        g,items=buckets(w)
        assert g==grain and items[0]["from"]==w.start and items[-1]["to"]==w.end
        assert all(a["to"]==b["from"] for a,b in zip(items,items[1:]))
    assert duration([12,28])=={"sample_count":2,"mean_us":20,"median_us":20}
    assert duration([])["median_us"] is None
    code("range_too_large",buckets,TimeRange(E,E+timedelta(days=3000)))


def test_one_coherent_snapshot_when_writer_commits_between_panels(db,published,monkeypatch):
    d,i,life,snap=published
    from app.application import read_models
    original=read_models.health.read_health
    def concurrent(*args,**kwargs):
        life.command(d,i,body(snap,"resolve","writer","Done"))
        return original(*args,**kwargs)
    monkeypatch.setattr(read_models.health,"read_health",concurrent)
    first=Reads(db).dashboard(d)
    assert first["active_count"]==1 and first["focal"]["incident"]["status"]=="open"
    assert first["health"].record_as_of==first["record_as_of"]
    monkeypatch.setattr(read_models.health,"read_health",original)
    assert Reads(db).dashboard(d)["active_count"]==0


def test_qualified_withdrawn_and_current_backlog_prior(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(0),cpu(2)],"cpu"); run(db,d)
    done=current(db,s.analysis_runs)[0]["finished_at"]
    now=done+timedelta(hours=2)
    # One-hour event period gives a real, comparable record-time prior.
    a=Reads(db,clock=lambda:now).dashboard(d,start=E,end=E+timedelta(hours=1))
    assert a["active_comparison"]["previous_count"]==1 and a["active_comparison"]["delta"]==0
    push(db,d,[cpu(1,10)],"late"); run(db,d)
    reads=Reads(db)
    out=reads.dashboard(d)
    assert out["active_count"]==1 and out["active_withdrawn"]==1
    assert out["focal"]["revision"]["qualification_state"]=="no_longer_qualifies"
    result=reads.analytics(d)["metrics"]
    assert result["active_severity"]["withdrawn"]==1 and sum(result["active_severity"]["counts"].values())==0
    assert sum(result["opened_severity"]["counts"].values())==1


def test_raw_typed_and_filters(db,setup):
    _,d,_,service,defs,_=setup
    push(db,d,[cpu(0,50),record("deploy","deployment",0,{"version":"Release_1","deployment_status":"succeeded"}),
               record("trace","log",0,{"level":"info","message":"okay","trace_id":"AbC"})],"typed")
    reads=Reads(db)
    assert reads.logs(d,q="ABC")["total"]==1
    assert reads.deployments(d,version="_1",deployment_status="succeeded")["total"]==1
    assert reads.deployments(d,version="%")["total"]==0
    a=reads.observations(d,metric_definition_id=defs["cpu_usage"])["items"][0]
    assert (a["value"],a["unit"])==(50,"percent")
    assert reads.observations(d,metric_definition_id=defs["response_time"])["total"]==0
    code("not_found_in_scope",reads.observations,d,metric_definition_id=999)
    r=run(db,d)
    assert reads.analysis_run(d,r.run_id)["status"]=="succeeded"
    assert reads.analysis_runs(d,service_id=service,status="succeeded")["total"]==1


def test_unequal_opened_resolved_cohort_actual_ledger(db,published):
    d,i,life,snap=published
    # Earlier open case and newly recorded second independent case.
    push(db,d,[fault(t) for t in (80,81,82)],"second")
    run(db,d)
    first,second=current(db,s.incidents)
    assert first["id"]==i and second["id"]!=i
    t=second["opened_at"]
    end=t+timedelta(minutes=20)
    close=Lifecycle(db,clock=lambda:end-US)
    close.command(d,i,body(close.get(d,i),"resolve","older","Done"))
    reads=Reads(db,clock=lambda:end)
    m=reads.analytics(d,record_from=t,record_to=end)["metrics"]
    assert (m["opened"],m["resolved"],m["backlog_start"],m["backlog_end"])==(1,1,1,1)
    assert m["completion"]["percent"]==0
    assert m["durations"]["resolution"]["sample_count"]==1 and m["durations"]["resolution"]["mean_us"]>1_000_000_000
    assert reads.analytics_incidents(d,"opened",record_from=t,record_to=end)["items"][0]["incident"]["id"]==second["id"]
    assert reads.analytics_incidents(d,"resolved",record_from=t,record_to=end)["items"][0]["incident"]["id"]==i


def test_conflict_current_and_historical_catalog_unknown(db,setup):
    _,d,*_=setup
    push(db,d,[fault(t) for t in (0,1,2,32,33,34)],"separate"); run(db,d)
    push(db,d,[fault(17),fault(18)],"bridge"); r=run(db,d)
    assert r.row["result_summary"]["reconciliation_conflict"]
    a=Reads(db).dashboard(d)
    assert a["active_count"]==2 and a["active_needs_review"]==2
    assert all(x["freshness"]["status"]=="needs_review" for x in a["active"]["items"])


def test_demo_actual_dashboard_analytics_and_marker_reads(db):
    from app.application.demo import Demo
    from app.application.catalog import Catalog
    from test_catalog_g23 import choose
    demo=Demo(db).create({"dataset_key":"g43-demo","scenario":"operations_incident_v1","seed":42})
    d=demo.dataset_id
    choose(Catalog(db),d)
    run(db,d)
    reads=Reads(db)
    a=reads.dashboard()
    assert a["active_count"]==3 and a["active"]["total"]==3
    assert [(x["service"]["service_key"],x["revision"]["severity"]) for x in a["active"]["items"]]==[
        ("order-service","critical"),("web-service","medium"),("payment-service","low")]
    assert a["focal"]["hypotheses"][0]["rule_key"]=="H_DB_POOL"
    assert len(a["series"])==3
    assert any(p["detector_markers"] for streams in a["series"].values() for st in streams for p in st["points"])
    assert {x.service_key:x.recorded.status for x in a["health"].services}=={
        "order-service":"unhealthy","web-service":"degraded","payment-service":"healthy","user-service":"healthy"}
    analytics=reads.analytics(d)
    assert analytics["metrics"]["opened"]==3 and analytics["metrics"]["backlog_end"]==3
    print("G43 demo",demo.event_count,"events",a["active_count"],"active",
          "focal",a["focal"]["viewed_revision"]["title"],"KPIs",[(k,v.current.value,v.delta) for k,v in a["metrics"].items()],
          "series",[(k,sum(x["total"] for x in v)) for k,v in a["series"].items()])


def test_series_actual_5001_limit_and_total_not_truncated(db,setup):
    _,d,*_=setup
    for start in range(0,5001,1000):
        push(db,d,[cpu(t,30) for t in range(start,min(start+1000,5001))],f"many-{start}")
    out=Reads(db).metrics_series(d,"cpu_usage",start=E,end=E+timedelta(minutes=5001))["series"][0]
    assert out["total"]==5001 and out["reason"]=="range_too_large" and not out["points"]
    assert Reads(db).observations(d,limit=1)["total"]==5001
    out=Reads(db).metrics_series(d,"cpu_usage",start=E,end=E+timedelta(minutes=5000))["series"][0]
    assert len(out["points"])==5000 and out["reason"] is None


def test_restart_scope_persisted_history(target):
    from app.persistence.database import Database
    from test_catalog_g23 import create_selected
    with Database(target).open() as db:
        c,d=create_selected(db)
        src=c.register_source(d,{"source_key":"source","name":"Source"}).row["id"]
        svc=c.register_service(d,{"service_key":"order","display_name":"Order"}).row["id"]
        key=next(x["id"] for x in current(db,s.metric_definitions) if x["metric_key"]=="cpu_usage")
        c.register_stream(d,stream_body(svc,key,src,"gauge"))
        push(db,d,[cpu(0),cpu(1)],"base"); run(db,d)
        before=Reads(db).incidents(d)
    with Database(target).open() as db:
        after=Reads(db).incidents(d)
        assert before==after


def test_reconstructed_preceding_baseline_and_source_context(db,setup):
    _,d,_,service,defs,_=setup
    push(db,d,[cpu(t,30) for t in range(15)] + [
        record("change","deployment",13,{"version":"v2","deployment_status":"succeeded"})],"baseline")
    reads=Reads(db)
    before=state(db)
    x=reads.metric_definition_series(d,service,defs["cpu_usage"],start=E+timedelta(minutes=13),end=E+timedelta(minutes=15))
    series=x["series"][0]
    assert len(series["points"])==2
    for p in series["points"]:
        assert p["baseline_value"]==30 and p["baseline_origin"]=="reconstructed" and p["baseline_eligible"]
        assert p["baseline_event_ids"] and not p["detector_markers"]
    assert series["associated_changes"]["total"]==1
    change=series["associated_changes"]["items"][0]
    assert change["data"]["version"]=="v2" and change["service"]["id"]==service and change["source"]["id"]
    assert reads.analysis_runs(d)["total"]==0 and state(db)==before


def test_baseline_signal_evidence_and_correlated_chronology(db,setup):
    _,d,_,service,defs,_=setup
    push(db,d,[cpu(t,30) for t in range(15)]+[cpu(15,90),cpu(16,90)],"markers"); run(db,d)
    reads=Reads(db)
    series=reads.metric_definition_series(d,service,defs["cpu_usage"])["series"][0]
    p=series["points"][-1]
    assert p["baseline_origin"]=="persisted" and p["baseline_value"]==30 and p["detector_markers"]
    sig=p["detector_markers"][0]["id"]
    base=reads.signal_evidence(d,sig,role="baseline")
    assert base["total"]>=12
    for e in base["items"]:
        assert any(x["kind"]=="signal" and x["role"]=="baseline" for x in reads.associations(d,e["event_id"])["items"])
    i=reads.incidents(d)["items"][0]
    events=reads.events(d,incident_id=i["incident"]["id"],revision_id=i["revision"]["id"])["items"]
    assert [x["event"]["event_at"] for x in events]==sorted(x["event"]["event_at"] for x in events)
    assert reads.health(d)["services"]["total"]==1


def test_real_demo_investigation_dashboard(db):
    from app.application.demo import Demo
    from app.domain.demo import scenario
    from app.application.catalog import Catalog
    from test_catalog_g23 import choose
    demo=Demo(db).create({"dataset_key":"read-demo","scenario":scenario.SCENARIO,"seed":42})
    d=demo.dataset_id
    choose(Catalog(db),d,0)
    run(db,d)
    reads=Reads(db)
    dash=reads.dashboard(d)
    assert dash["active_count"]>0
    assert dash["focal"]["incident"]["id"]==dash["active"]["items"][0]["incident"]["id"]
    assert all(dash["metrics"][key].current.value is not None for key in ("error_rate","response_time","cpu_usage"))
    assert dash["focal"]["hypotheses"] and dash["focal"]["recommendations"]
    assert dash["focal"]["evidence"]["total"]>0 and dash["focal"]["timeline"]["total"]>0
    a=reads.analytics(d)
    assert a["metrics"]["opened"]==dash["active_count"]
    assert a["event_onsets"]["basis"]=="reconstructed_event_onsets_as_of_record_snapshot"
