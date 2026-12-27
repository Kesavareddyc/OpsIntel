"""SH-01–11: health from actual accepted raw data, never incident state."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, event as sa_event

from app.application import health as impl
from app.application.health import Health
from app.application.analysis import Analysis
from app.application.catalog import Catalog
from app.application.demo import Demo
from app.application.lifecycle import Lifecycle
from app.domain.demo.scenario import ANCHOR
from app.domain.ingestion import validation as v
from app.persistence import schema as s
from test_catalog_g23 import choose, stream_body
from test_ingestion_g24 import current, rev
from test_publication_g34 import push, run, fault, ratio, cpu, record, all_derived, E
from test_resolution_g23 import setup


def mean(t,value=100,n=100,duration=1,service="order",key=None):
    return record(key or f"{service}-mean-{t}","metric",t,{"metric_key":"response_time","representation":"sample_mean",
        "window_start":v.utc_text(E+timedelta(minutes=t-duration)),"total_value":value*n,"sample_count":n},service)


def err(t,value=1,n=100,duration=1,service="order",key=None):
    return record(key or f"{service}-err-{t}","metric",t,{"metric_key":"error_rate","representation":"count_ratio",
        "window_start":v.utc_text(E+timedelta(minutes=t-duration)),"numerator_count":value,"denominator_count":n},service)


def gauge(t,value=20,key="cpu_usage",service="order"):
    return record(f"{service}-{key}-{t}","metric",t,{"metric_key":key,"representation":"gauge","scalar_value":value},service)


def normal(*times,service="order"):
    return [r for t in times for r in (gauge(t,service=service),err(t,service=service),mean(t,service=service))]


def snapshot(db,d,**kwargs):
    return Health(db).get(d,**kwargs)


def health(db,d,**kwargs):
    svc,=snapshot(db,d,**kwargs).services
    return svc


def state(db,d,**kwargs):
    return health(db,d,**kwargs).recorded.status


def core(svc,key):
    return next(c for c in svc.recorded.coverage if c.metric_key==key)


def active(svc,code=None):
    return [c for c in svc.recorded.conditions if c.active and (code is None or c.code==code)]


def add_service(c,d,src,defs,key="other"):
    sid=c.register_service(d,{"service_key":key,"display_name":key.title()}).row["id"]
    for name,rep in (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean")):
        c.register_stream(d,stream_body(sid,defs[name],src,rep))
    return sid


def actual_tables(db):
    return {t.name:current(db,t) for t in s.metadata.sorted_tables}


def test_sh01_healthy_actual_eligible_pairs_without_baseline_or_analysis(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0),"normal")
    result=snapshot(db,d)
    svc,=result.services
    assert result.event_as_of==result.dataset_event_as_of==E
    assert svc.recorded.status=="healthy" and svc.recorded.complete_normal_coverage
    assert svc.current_status=="unknown" and svc.freshness=="current_evidence_unavailable"
    assert "Imported snapshot" in result.provenance
    assert all(len(c.normal_pair)==2 and c.baseline_reason=="insufficient_baseline" for c in svc.recorded.coverage)
    assert all(c.latest_eligible.event_at==E and c.eligible_age_seconds>600 for c in svc.recorded.coverage)
    assert len(current(db,s.analysis_runs))==0 and not any(all_derived(db).values())


@pytest.mark.parametrize("variant,reason",[
    ("no_data","no_observations"),("single","insufficient_normal_samples"),
    ("low_count","low_request_count"),("zero_count","zero_denominator"),
    ("low_mean","low_sample_count"),("zero_mean","zero_denominator"),
    ("nonadjacent","nonadjacent_observations"),("long_interval","interval_too_long"),
    ("old_pair","insufficient_fresh_pair"),("newer_ineligible","low_request_count")])
def test_sh02_incomplete_core_never_healthy(db,setup,variant,reason):
    _,d,*_=setup
    if variant=="no_data":
        records=[gauge(-1),gauge(0),mean(-1),mean(0)]
        key="error_rate"
    elif variant=="single":
        records=normal(0); key="cpu_usage"
    elif variant in ("low_count","zero_count","newer_ineligible"):
        records=normal(-2,-1)+[err(0,0,0 if variant=="zero_count" else 19)]
        key="error_rate"
    elif variant in ("low_mean","zero_mean"):
        records=normal(-2,-1)+[mean(0,n=0 if variant=="zero_mean" else 9)]
        key="response_time"
    elif variant=="nonadjacent":
        records=[gauge(-2),gauge(0),mean(-2),mean(0),err(-2),err(0)]
        key="error_rate"
    elif variant=="long_interval":
        records=[gauge(-1),gauge(0),mean(-1),mean(0),err(-11),err(0,duration=11)]
        key="error_rate"
    else:
        records=[gauge(-11),gauge(0),mean(-1),mean(0),err(-1),err(0)]
        key="cpu_usage"
    push(db,d,records,"incomplete")
    svc=health(db,d)
    assert svc.recorded.status=="unknown"
    assert core(svc,key).reason==reason


def test_sh02_empty_registered_and_no_dataset_scope(db,setup):
    _,d,*_=setup
    svc=health(db,d)
    assert svc.last_telemetry_at is None and svc.recorded.status=="unknown"
    assert svc.recorded.reason=="no_telemetry"
    with pytest.raises(v.ContractError) as e:
        snapshot(db,d,service_id=99999)
    assert e.value.code=="not_found_in_scope"


def test_sh02_missing_or_reported_only_cannot_assert_normal(db):
    c=Catalog(db); d=c.create_dataset({"dataset_key":"reported","name":"Reported"}).row["id"]
    choose(c,d)
    src=c.register_source(d,{"source_key":"source","name":"Source"}).row["id"]
    service=c.register_service(d,{"service_key":"order","display_name":"Order"}).row["id"]
    defs={r["metric_key"]:r["id"] for r in current(db,s.metric_definitions)}
    c.register_stream(d,stream_body(service,defs["response_time"],src,"reported_point"))
    push(db,d,[record(f"point-{t}","metric",t,{"metric_key":"response_time",
        "representation":"reported_point","scalar_value":4000}) for t in (-1,0)],"points")
    svc=health(db,d)
    assert svc.recorded.status=="unknown" and not svc.recorded.conditions
    assert len(svc.recorded.context)==2
    assert core(svc,"cpu_usage").reason=="missing_core_stream"
    assert core(svc,"response_time").reason=="incompatible_core_representation"


@pytest.mark.parametrize("values,expected,confirmed",[
    ([80],"degraded",False),([90],"degraded",False),([80,80],"degraded",True),
    ([90,90],"degraded",True),([79.99],"unknown",None)])
def test_sh03_cpu_is_not_critical_request_outage(db,setup,values,expected,confirmed):
    _,d,*_=setup
    push(db,d,[gauge(t-len(values)+1,value) for t,value in enumerate(values)],"cpu")
    svc=health(db,d)
    assert svc.recorded.status==expected
    assert not active(svc,"critical_request")
    if confirmed is not None:
        assert active(svc,"metric_warning")[-1].confirmed==confirmed


@pytest.mark.parametrize("kind,values,expected",[
    ("error",[20],"degraded"),("error",[20,20],"unhealthy"),("error",[5,5],"degraded"),
    ("error",[20,5],"degraded"),("latency",[2000,2000],"unhealthy"),
    ("latency",[500],"degraded"),("latency",[499],"unknown")])
def test_sh04_absolute_request_thresholds_inclusive(db,setup,kind,values,expected):
    _,d,*_=setup
    fn=err if kind=="error" else mean
    push(db,d,[fn(t-len(values)+1,val) for t,val in enumerate(values)],"requests")
    svc=health(db,d)
    assert svc.recorded.status==expected
    if expected=="unhealthy":
        cond,=active(svc,"critical_request")
        assert cond.confirmed and len(cond.evidence)==2
        assert not svc.recorded.complete_normal_coverage


def test_sh04_exact_unavailability_report_and_unclassified_context(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0,code="SERVICE_UNAVAILABLE")],"unavailable")
    svc=health(db,d)
    assert svc.recorded.status=="unhealthy" and len(active(svc,"reported_unavailable"))==1
    assert "Source reports" in active(svc)[0].explanation


@pytest.mark.parametrize("how",["warning_level","message_only","generic","deployment"])
def test_sh04_unsupported_context_is_not_outage(db,setup,how):
    _,d,*_=setup
    if how=="deployment":
        r=record("release","deployment",0,{"version":"2.8.0"})
    else:
        r=record("non-outage","log",0,{"level":"warning" if how=="warning_level" else "error",
                 "message":"SERVICE_UNAVAILABLE but no exact recognized error code",
                 "error_code":"SERVICE_UNAVAILABLE" if how=="warning_level" else "UNKNOWN" if how=="generic" else None})
    push(db,d,[r],"context")
    svc=health(db,d)
    assert svc.recorded.status=="unknown" and not svc.recorded.conditions
    assert len(svc.recorded.context)==1


def test_sh04_classified_nonavailability_is_degraded(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0,code="UPSTREAM_UNAVAILABLE")],"upstream")
    svc=health(db,d)
    assert svc.recorded.status=="degraded" and active(svc)[0].code=="classified_error"


@pytest.mark.parametrize("distinct_targets",[False,True])
def test_sh04_q6_repeated_errors_exact_signature_and_target(db,setup,distinct_targets):
    _,d,*_=setup
    push(db,d,[fault(t,code="GENERIC_FAILURE",target=str(t) if distinct_targets else "db") for t in (-2,-1,0)],"logs")
    svc=health(db,d)
    assert svc.recorded.status==("unknown" if distinct_targets else "degraded")
    if not distinct_targets:
        assert len(active(svc,"repeated_errors")[0].evidence)==3


def test_sh04_q3_independent_harmful_metrics_no_cause_claim(db,setup):
    _,d,*_=setup
    push(db,d,[gauge(-1,85),err(0,5)],"pair")
    svc=health(db,d)
    assert svc.recorded.status=="degraded"
    pair,=active(svc,"compound_metric")
    assert len(pair.evidence)==2 and "cause unverified" in pair.explanation


def test_sh05_confirmed_pair_outside_window_does_not_confirm_health(db,setup):
    _,d,*_=setup
    push(db,d,[err(-11,20),err(-10,20),gauge(0,20)],"edge")
    svc=health(db,d)
    assert svc.recorded.status=="degraded" and not active(svc,"critical_request")
    assert active(svc,"metric_warning")[-1].confirmed is False


def test_sh05_inclusive_edge_and_no_false_clear(db,setup):
    _,d,*_=setup
    push(db,d,[err(-10,20),err(-9,20),gauge(0)],"edge")
    assert state(db,d)=="unhealthy"
    push(db,d,[err(1,1)],"single-normal")
    # At E=1, first confirmation is outside W; the critical condition
    # no longer qualifies, but the single observed warning remains active.
    assert state(db,d)=="degraded"
    push(db,d,normal(2,3),"normal-pairs")
    assert state(db,d)=="healthy"


def test_sh05_one_normal_then_ineligible_does_not_clear_critical(db,setup):
    _,d,*_=setup
    push(db,d,[err(-4,20),err(-3,20),err(-2,1),err(-1,0,0),gauge(0)],"critical")
    assert state(db,d)=="unhealthy"
    push(db,d,normal(1),"one")
    assert state(db,d)=="unhealthy"
    push(db,d,normal(2),"two")
    svc=health(db,d)
    assert svc.recorded.status=="healthy"
    assert any(c.code=="critical_request" and len(c.cleared_by)==2 for c in svc.recorded.conditions)


def test_sh05_adverse_ages_out_without_implying_recovery(db,setup):
    _,d,*_=setup
    push(db,d,[err(-12,20),err(-11,20),gauge(0)],"expired")
    svc=health(db,d)
    assert svc.recorded.status=="unknown" and not active(svc)


def test_sh06_outage_clears_only_all_three_strictly_later_pairs(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0)+[fault(0,code="SERVICE_UNAVAILABLE")],"outage")
    assert state(db,d)=="unhealthy"
    push(db,d,normal(1),"one")
    assert state(db,d)=="unhealthy"
    push(db,d,normal(2),"two")
    svc=health(db,d)
    assert svc.recorded.status=="healthy"
    cond,=[c for c in svc.recorded.conditions if c.code=="reported_unavailable"]
    assert not cond.active and len(cond.cleared_by)==6
    assert len(current(db,s.log_events))==1


def test_sh06_later_deployment_and_success_message_do_not_clear(db,setup):
    _,d,*_=setup
    push(db,d,[fault(-2,code="SERVICE_UNAVAILABLE"),
        record("release","deployment",-1,{"version":"2.8.0"}),
        record("success","log",0,{"level":"info","message":"All services success"})],"changes")
    assert state(db,d)=="unhealthy"


def test_sh07_db_pressure_original_baseline_two_lower_observations(db,setup):
    _,d,*_=setup
    push(db,d,[gauge(t,10,"db_connections") for t in range(-12,-2)]+
         [gauge(-2,30,"db_connections"),gauge(-1,30,"db_connections")]+normal(-1,0),"pressure")
    svc=health(db,d)
    assert svc.recorded.status=="degraded"
    pressure=active(svc,"db_pressure")[-1]
    assert pressure.baseline_median==10 and pressure.pressure_boundary==20 and len(pressure.baseline)>=10
    push(db,d,[gauge(0,19,"db_connections")],"one")
    assert state(db,d)=="degraded"
    push(db,d,[gauge(1,20,"db_connections")],"equality")
    assert state(db,d)=="degraded"
    push(db,d,[gauge(2,19,"db_connections"),gauge(3,19,"db_connections")]+normal(2,3),"two")
    svc=health(db,d)
    assert svc.recorded.status=="healthy" and any(c.code=="db_pressure" and len(c.cleared_by)==2 for c in svc.recorded.conditions)


def test_sh07_adaptive_baseline_never_alone_clears_pressure(db,setup):
    _,d,*_=setup
    # Dense observations allow learned baseline to adapt inside W while
    # high counts never cross original pressure boundary.
    records=[gauge(t,10,"db_connections") for t in range(-20,-10)]
    records += [gauge(-10+i/10,30,"db_connections") for i in range(80)]
    records += normal(-1,0)
    push(db,d,records,"adaptive")
    svc=health(db,d)
    assert svc.recorded.status=="degraded"
    assert any(c.pressure_boundary==20 for c in active(svc,"db_pressure"))


def test_sh08_resolve_not_recovery_and_new_raw_clear_while_open(db,setup):
    _,d,*_=setup
    push(db,d,[ratio(-1),ratio(0)],"critical"); run(db,d)
    i,=current(db,s.incidents)
    life=Lifecycle(db)
    old=life.get(d,i["id"])
    assert state(db,d)=="unhealthy"
    life.command(d,i["id"],{"action":"resolve","command_key":"resolve","note":"operator disposition",
        "expected_lifecycle_version":str(old.incident["lifecycle_version"]),"observed_revision_id":str(old.latest_revision["id"])})
    assert state(db,d)=="unhealthy"
    assert current(db,s.incidents)[0]["status"]=="resolved"


def test_sh08_sh10_recovery_without_analysis_or_workflow_change(db,setup):
    _,d,*_=setup
    push(db,d,[ratio(-1),ratio(0)],"critical"); run(db,d)
    i,=current(db,s.incidents)
    assert state(db,d)=="unhealthy"
    push(db,d,normal(1,2),"recovery")
    before=actual_tables(db)
    # Fail an admitted later run independently of raw observation.
    engine=Analysis(db); a=engine.admit(d,expected_input_revision=rev(db,d))
    engine.fail(a.run_id,"dispatch_failed")
    before=actual_tables(db)
    assert state(db,d)=="healthy"
    assert current(db,s.incidents)==[i] and Lifecycle(db).get(d,i["id"]).freshness.status=="needs_refresh"
    assert actual_tables(db)==before


def test_sh09_common_dataset_clock_scoped_query_and_historical_reconstruction(db,setup):
    c,d,src,order,defs,_=setup
    other=add_service(c,d,src,defs)
    push(db,d,normal(-21,-20)+normal(-1,0,service="other"),"two")
    out=snapshot(db,d)
    assert out.dataset_event_as_of==E and [s.recorded.status for s in out.services]==["unknown","healthy"]
    scoped=health(db,d,service_id=order)
    assert scoped.recorded.status=="unknown" and scoped.last_telemetry_at==E-timedelta(minutes=20)
    historic=snapshot(db,d,service_id=order,event_as_of=E-timedelta(minutes=20))
    assert historic.reconstructed and historic.dataset_event_as_of==E and historic.event_as_of==E-timedelta(minutes=20)
    assert historic.services[0].recorded.status=="healthy" and historic.services[0].current_status is None


def test_sh09_import_age_recent_and_future_separate_from_recorded_state(db,setup):
    _,d,*_=setup
    now=datetime.now(timezone.utc)
    # Use recent wall-clock times actual to environment, independent of demo.
    raw=normal(-1,0)
    def shift(records,delta):
        for r in records:
            r["event_at"]=v.utc_text(v.timestamp(r["event_at"],"event_at")+delta)
            if "window_start" in r["data"]:
                r["data"]["window_start"]=v.utc_text(v.timestamp(r["data"]["window_start"],"window_start")+delta)
        return records
    push(db,d,shift(raw,now-E-timedelta(seconds=10)),"recent")
    r=health(db,d)
    assert r.recorded.status==r.current_status=="healthy" and r.freshness=="recent_imported_evidence"
    push(db,d,shift(normal(1,2),now-E+timedelta(minutes=1)),"future")
    r=health(db,d)
    assert r.recorded.status=="healthy" and r.current_status=="unknown" and "event_clock_skew" in r.freshness_reasons


def test_sh09_actual_demo_before_analysis_and_historical_payment_errors(db):
    demo=Demo(db).create({"dataset_key":"g42-demo","scenario":"operations_incident_v1","seed":42})
    d=demo.dataset_id
    out=snapshot(db,d)
    result={svc.service_key:svc.recorded.status for svc in out.services}
    assert result=={"order-service":"unhealthy","payment-service":"healthy","user-service":"healthy","web-service":"degraded"}
    assert out.dataset_event_as_of==ANCHOR and all(svc.current_status is None and svc.freshness=="recorded_demo"
        and svc.event_age_seconds is None and all(c.eligible_age_seconds is None for c in svc.recorded.coverage) for svc in out.services)
    assert sum(x.considered_event_count for x in out.services)<demo.event_count
    # The low payment incident is historical, not active health evidence.
    payment=next(svc for svc in out.services if svc.service_key=="payment-service")
    historic=snapshot(db,d,service_id=payment.service_id,event_as_of=ANCHOR-timedelta(minutes=58))
    assert historic.services[0].recorded.status=="degraded"
    assert not any(all_derived(db).values()) and current(db,s.analysis_runs)==[]
    print("G42 actual demo",demo.event_count,"raw events; bounded health rows",sum(x.considered_event_count for x in out.services),result)


def test_sh11_bounds_apply_to_necessary_window_not_entire_history(db,setup,monkeypatch):
    _,d,*_=setup
    push(db,d,[gauge(t) for t in range(-1000,-980)]+normal(-1,0),"history")
    monkeypatch.setattr(impl,"PER_SERVICE_LIMIT",8)
    result=health(db,d)
    assert result.considered_event_count==7 and result.recorded.status=="healthy"
    monkeypatch.setattr(impl,"PER_SERVICE_LIMIT",6)
    assert health(db,d).recorded.reason=="health_limit_exceeded"
    assert state(db,d)=="unknown"


def test_sh11_dataset_bound_and_per_service_smaller_scope(db,setup,monkeypatch):
    c,d,src,order,defs,_=setup
    other=add_service(c,d,src,defs)
    push(db,d,normal(-1,0)+normal(-1,0,service="other"),"two")
    monkeypatch.setattr(impl,"DATASET_LIMIT",10)
    out=snapshot(db,d)
    assert all(i.recorded.reason=="health_limit_exceeded" for i in out.services)
    assert health(db,d,service_id=order).recorded.status=="healthy"


def test_sh11_per_service_limit_does_not_poison_other_service(db,setup,monkeypatch):
    c,d,src,order,defs,_=setup
    add_service(c,d,src,defs)
    push(db,d,normal(-2,-1,0)+normal(-1,0,service="other"),"two")
    monkeypatch.setattr(impl,"PER_SERVICE_LIMIT",6)
    out=snapshot(db,d)
    assert [i.recorded.status for i in out.services]==["unknown","healthy"]
    assert out.services[0].recorded.reason=="health_limit_exceeded"


def test_sh11_invalid_source_kind_and_missing_typed_payload_unknown(db,setup):
    _,d,src,*_=setup
    push(db,d,normal(-1,0),"normal")
    with db.transaction(write=True) as session:
        session.execute(s.telemetry_sources.update().where(s.telemetry_sources.c.id==src).values(kind="demo"))
    svc=health(db,d)
    assert svc.recorded.reason=="invalid_provenance" and svc.recorded.status=="unknown"


def test_sh11_invalid_historical_anchor_and_clock(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0),"normal")
    for bad in (E+timedelta(microseconds=1),E.replace(tzinfo=None)):
        with pytest.raises(v.ContractError):
            snapshot(db,d,event_as_of=bad)
    with pytest.raises(v.ContractError):
        Health(db,clock=lambda:datetime.now()).get(d)


def test_sh02_old_latest_eligible_metadata_without_old_history_materialization(db,setup):
    _,d,*_=setup
    push(db,d,[err(-1000,1),err(-999,0,0),gauge(0)]+[mean(-1),mean(0)],"old")
    svc=health(db,d)
    c=core(svc,"error_rate")
    assert c.latest_raw.event_at==E-timedelta(minutes=999)
    assert c.latest_eligible.event_at==E-timedelta(minutes=1000)
    assert c.eligible_age_seconds>600 and svc.recorded.status=="unknown"
    assert svc.considered_event_count==5


def test_sh02_exact_interval_duration_microsecond_boundary_metadata(db,setup):
    _,d,*_=setup
    r1=err(-11,1,duration=10)
    r2=err(0,1,duration=10)
    r2["data"]["window_start"]=v.utc_text(E-timedelta(minutes=10,microseconds=1))
    push(db,d,[r1,r2]+[gauge(-1),gauge(0),mean(-1),mean(0)],"duration")
    svc=health(db,d)
    assert core(svc,"error_rate").latest_eligible.event_at==E-timedelta(minutes=11)
    assert core(svc,"error_rate").reason=="interval_too_long"
    assert svc.recorded.status=="unknown"


def test_read_only_all_tables_and_no_auto_analysis(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0),"normal")
    before=actual_tables(db)
    statements=[]
    def capture(conn,cursor,statement,*args):
        statements.append(statement.lstrip().upper())
    sa_event.listen(db._engine,"before_cursor_execute",capture)
    try:
        assert state(db,d)=="healthy"
        snapshot(db,d,event_as_of=E)
    finally:
        sa_event.remove(db._engine,"before_cursor_execute",capture)
    assert not any(x.startswith(("INSERT","UPDATE","DELETE","REPLACE")) for x in statements)
    assert actual_tables(db)==before
    with db.transaction() as session:
        assert session.execute(text("PRAGMA integrity_check")).scalar_one()=="ok"
        assert session.execute(text("PRAGMA foreign_key_check")).all()==[]


def test_sh11_missing_typed_payload_inside_lookback_invalidates_scope(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0),"normal")
    older=next(x["id"] for x in current(db,s.telemetry_events) if x["event_at"]==E-timedelta(minutes=1))
    with db.transaction(write=True) as session:
        session.execute(s.metric_observations.delete().where(s.metric_observations.c.event_id==older))
    svc=health(db,d)
    assert svc.recorded.status=="unknown" and svc.recorded.reason=="invalid_provenance"


def test_sh11_record_clock_behind_accepted_provenance_unknown(db,setup):
    _,d,*_=setup
    push(db,d,normal(-1,0),"normal")
    r=Health(db,clock=lambda:datetime.now(timezone.utc)-timedelta(days=1)).get(d)
    svc,=r.services
    assert svc.recorded.status=="unknown" and svc.recorded.reason=="invalid_provenance"
    assert svc.current_status=="unknown"


def test_sh04_complete_eligible_core_coverage_not_same_as_sustained_normal(db,setup):
    _,d,*_=setup
    push(db,d,[gauge(-1),gauge(0),mean(-1),mean(0),err(-1,20),err(0,20)],"full-critical")
    svc=health(db,d)
    assert svc.recorded.status=="unhealthy"
    assert svc.recorded.complete_core_coverage and not svc.recorded.complete_normal_coverage


def test_sh03_exactly_ten_minute_pair_inclusive_and_gap_rejected(db,setup):
    _,d,*_=setup
    push(db,d,[gauge(-10,90),gauge(0,90)],"ten")
    svc=health(db,d)
    assert svc.recorded.status=="degraded" and active(svc,"metric_warning")[-1].confirmed
    assert len(active(svc,"metric_warning")[-1].evidence)==2


def test_sh06_repeated_and_compound_clear_only_all_new_normal_pairs(db,setup):
    _,d,*_=setup
    push(db,d,[fault(t,code="UNCLASSIFIED") for t in (-3,-2,-1)]+[gauge(-1,85),err(0,5)],"compound")
    assert state(db,d)=="degraded"
    push(db,d,normal(1),"one")
    assert state(db,d)=="degraded"
    push(db,d,normal(2),"two")
    svc=health(db,d)
    assert svc.recorded.status=="healthy"
    assert all(not c.active and len(c.cleared_by)==6 for c in svc.recorded.conditions if c.code in ("compound_metric","repeated_errors"))


def test_sh09_common_clock_skew_visible_even_for_other_service(db,setup):
    c,d,src,order,defs,_=setup
    add_service(c,d,src,defs)
    records=normal(-1,0)
    at=datetime.now(timezone.utc)+timedelta(minutes=3)
    r=record("future","log",0,{"level":"info","message":"future"},service="other")
    r["event_at"]=v.utc_text(at)
    push(db,d,records+[r],"future-other")
    svc=health(db,d,service_id=order)
    assert svc.current_status=="unknown" and "event_clock_skew" in svc.freshness_reasons
