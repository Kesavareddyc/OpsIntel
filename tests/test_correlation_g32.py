"""G1.3 section 6, IE-08–11: real detector outputs -> exclusive candidate evidence."""
from dataclasses import replace
from datetime import timedelta
from itertools import count

import pytest

from app.domain.correlation.context import ContextEvent
from app.domain.correlation.engine import correlate
from app.domain.detection.oie import evaluate_stream
from app.domain.ingestion.validation import json_object
from app.domain.telemetry.metrics import Definition
from app.domain.telemetry.observations import EventRef, LogObservation, Observation
from test_metric_math_g31 import F, stream

NOW=F+timedelta(days=1)


class Fixture:
    def __init__(self):
        self.ids=count(1)
        self.evaluations=[]
        self.logs=[]
        self.contexts=[]
        self.names={}

    def name(self,d,s):
        self.names[d,s]=f"Service {s}"

    def ref(self,at,*,d=1,s=1,source=1,key=None):
        self.name(d,s)
        n=next(self.ids)
        return EventRef(d,s,source,n,key or f"raw-{n:05d}", F+timedelta(minutes=at),f"{n:064x}")

    def log(self,code,at,*,ctx=None,trace=None,level="error",d=1,s=1,message="Reported fault",source=1):
        l=LogObservation(self.ref(at,d=d,s=s,source=source),level,message,code,trace,json_object(ctx,"context"))
        self.logs.append(l)
        return l

    def context(self,at,*,kind="deployment",ctx=None,event_type=None,version="v1",d=1,s=1,change_ref=None):
        c=ContextEvent(self.ref(at,d=d,s=s),kind,json_object(ctx,"context"),version if kind=="deployment" else None,
                       change_ref,event_type)
        self.contexts.append(c)
        return c

    def metric(self,key,points,*,rep=None,d=1,s=1,definition=None):
        self.name(d,s)
        i=next(self.ids)
        st=replace(stream(key,rep,service=s,id=i,definition=definition,dataset=d),definition_id=i)
        rows=[]
        for at,value in points:
            r=self.ref(at,d=d,s=s)
            if st.representation=="count_ratio":
                n,den=value
                fields=dict(window_start=r.event_at-timedelta(minutes=1),numerator_count=n,denominator_count=den)
            elif st.representation=="sample_mean":
                total,n=value
                fields=dict(window_start=r.event_at-timedelta(minutes=1),total_value=total,sample_count=n)
            else:
                fields=dict(scalar_value=value)
            rows.append(Observation(r,st,**fields))
        evaluations=evaluate_stream(st,rows,detected_at=NOW)
        self.evaluations.extend(evaluations)
        return evaluations

    def run(self,*,reverse=False,detected_at=NOW):
        seq=lambda rows: list(reversed(rows)) if reverse else rows
        r=correlate(seq(self.evaluations),seq(self.logs),seq(self.contexts),
                    service_names=self.names,detected_at=detected_at)
        members=[a.signal.anchor.event_id for c in r.candidates for a in c.signals]
        remaining=[u.signal.anchor.event_id for u in r.unassigned]
        assert len(members+remaining)==len(set(members+remaining))
        expected={e.signal.anchor.event_id for e in self.evaluations if e.signal}
        expected|={l.ref.event_id for l in self.logs if l.level in ("error","critical")}
        assert set(members+remaining)==expected
        for c in r.candidates:
            assert c.primary_anchors and all((a.signal.dataset_id,a.signal.service_id)==(c.dataset_id,c.service_id) for a in c.signals)
            assert all((a.raw.ref.dataset_id,a.raw.ref.service_id)==(c.dataset_id,c.service_id) for a in c.raw_context)
            ids={a.signal.signal_fingerprint for a in c.signals}
            assert all(s.signal_fingerprint in ids for w in c.qualification.witnesses for s in w.signals)
            assert len({a.raw.ref.event_id for a in c.raw_context})==len(c.raw_context)
        return r


@pytest.mark.parametrize("metric,values,severity",[
    ("cpu_usage",[(0,80),(1,80)],"medium"),
    ("cpu_usage",[(0,90),(1,90)],"high"),
    ("error_rate",[(0,(5,100)),(1,(5,100))],"high"),
    ("error_rate",[(0,(20,100)),(1,(20,100))],"critical"),
    ("response_time",[(0,(5000,10)),(1,(5000,10))],"high"),
    ("response_time",[(0,(20000,10)),(1,(20000,10))],"critical"),
])
def test_q1_cpu_not_critical_outage_and_measured_request_severity(metric,values,severity):
    f=Fixture(); f.metric(metric,values)
    c,=f.run().qualified
    assert c.qualification.gates==("Q1",) and c.severity==severity
    assert len(c.primary_anchors)==2


def test_isolated_threshold_deployment_and_unclassified_do_not_qualify():
    f=Fixture(); f.metric("cpu_usage",[(0,95)])
    f.log("POOL_TIMEOUT",0,ctx={"dependency":"db"})
    f.context(-1)
    r=f.run()
    assert not r.qualified and {c.family for c in r.candidates}=={"cpu_pressure","unclassified_error"}
    f=Fixture(); f.context(0); assert f.run().candidates==()


@pytest.mark.parametrize("with_request,severity",[(False,"high"),(True,"critical")])
def test_q2_service_unavailability_source_report(with_request,severity):
    f=Fixture(); f.log("SERVICE_UNAVAILABLE",0)
    if with_request: f.metric("error_rate",[(0,(5,100)),(1,(5,100))])
    c,=f.run().qualified
    assert "Q2" in c.qualification.gates and c.severity==severity
    assert any("source-reported" in x for x in c.limitations)


@pytest.mark.parametrize("gap,qualifies",[(10,True),(10+1/60,False)])
def test_q3_independent_types_exact_radius(gap,qualifies):
    f=Fixture(); f.metric("error_rate",[(0,(20,100))]); f.metric("cpu_usage",[(gap,95)])
    r=f.run()
    assert bool(r.qualified)==qualifies
    if qualifies:
        c,=r.qualified
        assert c.qualification.gates==("Q3",) and c.severity=="medium"
        assert len({a.metric_key for a in c.signals})==2


def test_q3_not_two_same_type_or_low_count_or_reported_only():
    f=Fixture(); f.metric("error_rate",[(0,(20,100)),(2,(20,100))]) # gap in weighted intervals
    f.metric("response_time",[(0,(50000,9))])
    f.metric("response_time",[(i,120) for i in range(-10,0)]+[(0,4000)],rep="reported_point")
    assert not f.run().qualified
    f=Fixture(); f.metric("error_rate",[(0,(5,100))]); f.metric("cpu_usage",[(1,95)])
    assert f.run().qualified


@pytest.mark.parametrize("code,metric,ctx,qualifies",[
    ("DB_POOL_EXHAUSTED","cpu_usage",{"dependency":"db"},False),
    ("DB_POOL_EXHAUSTED","error_rate",{"dependency":"db"},True),
    ("UPSTREAM_TIMEOUT","cpu_usage",{"dependency":"upstream"},False),
    ("UPSTREAM_TIMEOUT","error_rate",{"dependency":"upstream"},True),
    ("CPU_THROTTLED","cpu_usage",{"component":"worker"},True),
    ("CONFIG_LOAD_FAILED","error_rate",{"component":"api"},True),
])
def test_q4_diagnostic_compatibility_and_context_cpu_exclusion(code,metric,ctx,qualifies):
    f=Fixture(); f.log(code,0,ctx=ctx)
    f.metric(metric,[(10,95 if metric=="cpu_usage" else (20,100))])
    r=f.run()
    assert bool(r.qualified)==qualifies
    if qualifies:
        c,=r.qualified
        assert c.qualification.gates==("Q4",) and c.severity=="medium"


def test_q4_repeated_recognized_exact_family_target_code_and_window():
    f=Fixture()
    for at in (0,5,10): f.log("DB_POOL_EXHAUSTED",at,ctx={"dependency":"db"})
    c,=f.run().qualified
    assert c.qualification.gates==("Q4",) and len(c.qualification.witnesses[0].signals)==3
    f=Fixture()
    for at,code in zip((0,5,10),("DB_POOL_EXHAUSTED","DB_CONNECTION_TIMEOUT","DB_POOL_EXHAUSTED")):
        f.log(code,at,ctx={"dependency":"db"})
    assert not f.run().qualified
    f=Fixture()
    for at in (0,5,10.01): f.log("DB_POOL_EXHAUSTED",at)
    assert not f.run().qualified


def test_q5_exact_pressure_confirmation_and_no_capacity_assumption():
    f=Fixture(); f.metric("db_connections",[(i,20) for i in range(-10,0)]+[(0,100)])
    assert not f.run().qualified
    f=Fixture(); f.metric("db_connections",[(i,20) for i in range(-10,0)]+[(0,100),(1,100)])
    c,=f.run().qualified
    assert c.family=="database_pressure" and c.qualification.gates==("Q5",) and c.severity=="medium"
    assert "capacity" in c.limitations[0]


@pytest.mark.parametrize("last,third_code,third_target,qualifies",[
    (10,"API_ERROR","api",True),(10.01,"API_ERROR","api",False),
    (10,"OTHER","api",False),(10,"API_ERROR","other",False),
])
def test_q6_signature_target_distinct_accepted_logs(last,third_code,third_target,qualifies):
    f=Fixture()
    f.log("API_ERROR",0,ctx={"component":"API"}); f.log(" api_error ",5,ctx={"component":"api"})
    f.log(third_code,last,ctx={"component":third_target})
    r=f.run(); assert bool(r.qualified)==qualifies
    if qualifies:
        c,=r.qualified
        assert c.family=="unclassified_error" and c.severity=="low" and c.qualification.gates==("Q6",)
        assert "impact unknown" in c.title


def test_generic_message_signature_case_and_duplicate_raw_rejected():
    f=Fixture(); f.log(None,0,message="Failed"); f.log(None,1,message=" Failed "); a=f.log(None,2,message="failed")
    assert not f.run().qualified
    f.logs[-1]=replace(a,message="Failed")
    assert f.run().qualified
    f.logs.append(f.logs[0])
    with pytest.raises(ValueError,match="Duplicate raw"):
        f.run()


def test_specific_scope_family_target_time_and_core_continuity_only():
    f=Fixture()
    for at in (0,15,30.001): f.log("DB_POOL_EXHAUSTED",at,ctx={"dependency":"db"},trace="Trace")
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"other"},trace="Trace")
    f.log("DB_CONNECTION_TIMEOUT",0,trace="Trace") # unknown never merged with known
    f.log("UPSTREAM_TIMEOUT",0,ctx={"dependency":"db"},trace="Trace")
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"},trace="Trace",s=2)
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"},trace="Trace",d=2)
    f.context(22,kind="operational",event_type="dependency_warning",ctx={"dependency":"db"})
    r=f.run()
    assert len(r.candidates)==7 and not r.qualified
    known=[c for c in r.candidates if (c.dataset_id,c.service_id,c.family)==(1,1,"database") and c.target and c.target.value=="db"]
    assert sorted(len(c.primary_anchors) for c in known)==[1,2]
    assert all(c.last_primary_at-c.started_at<=timedelta(minutes=15) for c in known)


def test_unique_trace_attachment_and_conflicting_targets_never_merge():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"},trace="X")
    good=f.log("ERR",10,ctx={"dependency":"DB"},trace="X")
    wrong=f.log("ERR",1,ctx={"dependency":"other"},trace="X")
    case=f.log("ERR",1,ctx={"dependency":"db"},trace="x")
    different_scope=f.log("ERR",1,ctx={"dependency":"db"},trace="X",s=2)
    same_target_no_trace=f.log("ERR",1,ctx={"dependency":"db"})
    r=f.run()
    c=next(c for c in r.candidates if c.family=="database")
    assert [a.signal.anchor for a in c.signals if a.relationship=="context"]==[good.ref]
    assert all(a.signal.anchor not in (wrong.ref,case.ref,different_scope.ref,same_target_no_trace.ref) for a in c.signals)
    assert not c.qualified


def test_competing_trace_does_not_merge_cores():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0,trace="X"); f.log("UPSTREAM_TIMEOUT",0,trace="X")
    generic=f.log("ERR",0,trace="X")
    r=f.run()
    assert len(r.candidates)==3 and len(r.ambiguities)==1 and r.ambiguities[0].signal.anchor==generic.ref
    assert r.ambiguities[0].stage=="trace" and not r.qualified


def competing(f):
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.log("UPSTREAM_TIMEOUT",1,ctx={"dependency":"upstream"})


def test_ie11_ambiguous_request_independently_qualified_fallback():
    f=Fixture(); competing(f); f.metric("error_rate",[(0,(20,100)),(1,(20,100))])
    r=f.run(); c,=r.qualified
    assert c.family=="request_impact" and c.severity=="critical"
    assert len(r.ambiguities)==2 and all(a.assigned_core_key==c.core_key for a in r.ambiguities)
    assert any("ambiguous" in x for x in c.limitations)
    assert all(len(x.signals)==1 for x in r.candidates if x.family in ("database","upstream"))


def test_ie11_no_third_case_if_competing_core_independently_qualifies():
    f=Fixture(); competing(f)
    f.log("DB_POOL_EXHAUSTED",2,ctx={"dependency":"DB"})
    f.log("DB_POOL_EXHAUSTED",3,ctx={"dependency":"db"})
    f.metric("error_rate",[(0,(20,100)),(1,(20,100))])
    r=f.run(); c,=r.qualified
    assert c.family=="database" and c.qualification.gates==("Q4",) and c.severity=="medium"
    assert len(r.ambiguities)==len(r.unassigned)==2
    assert all(a.assigned_core_key is None for a in r.ambiguities)
    assert all(u.reason=="ambiguous_association" for u in r.unassigned)


def test_ie11_ambiguous_single_candidate_and_resource_not_duplicated():
    f=Fixture(); competing(f)
    f.metric("error_rate",[(0,(20,100))]); f.log("CPU_THROTTLED",0,ctx={"component":"worker"})
    f.metric("cpu_usage",[(0,90),(1,90)])
    r=f.run()
    assert not r.qualified and len(r.candidates)==3 and len(r.unassigned)==3


def test_multiple_general_cores_do_not_share_cpu_or_bridge():
    f=Fixture()
    f.metric("error_rate",[(0,(5,100)),(20,(5,100))])
    f.metric("cpu_usage",[(10,95)])
    r=f.run()
    assert len(r.candidates)==2 and not r.qualified
    assert len(r.unassigned)==1 and r.ambiguities[0].stage=="request_resource"


def test_context_change_boundaries_unrelated_future_and_raw_cannot_extend():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.metric("error_rate",[(9,(20,100)),(10,(20,100))])
    prior=f.context(-30); f.context(-30.01)
    same_target=f.context(-1,ctx={"dependency":"DB"}); f.context(-1,ctx={"dependency":"other"})
    at_onset=f.context(0); during=f.context(10); f.context(10.01)
    f.context(0,s=2); f.context(0,d=2)
    restart=f.context(10,kind="operational",event_type="restart",ctx={"dependency":"db"})
    f.context(11,kind="operational",event_type="restart",ctx={"dependency":"db"})
    f.context(9,kind="operational",event_type="dependency_warning",ctx={"dependency":"other"})
    config=f.context(-20,kind="operational",event_type="config_change",ctx={"dependency":"db"})
    good_log=f.log("NOTICE",10,ctx={"dependency":"db"},level="info")
    f.log("NOTICE",9,ctx={"dependency":"unrelated"},level="info")
    f.log("ERR",1,ctx={"dependency":"unrelated"})
    c,=f.run().qualified
    roles={a.raw.ref.event_id:a.relationship for a in c.raw_context}
    assert roles=={x.ref.event_id:"candidate_change" for x in (prior,same_target,config)} | {x.ref.event_id:"context" for x in (at_onset,during,restart,good_log)}
    assert c.started_at==F and c.last_primary_at==F and c.last_evidence_at==F+timedelta(minutes=10)


@pytest.mark.parametrize("direct,opposite,ctx",[
    ("DB_POOL_EXHAUSTED","DB_POOL_AVAILABLE",{"dependency":"db"}),
    ("DB_CONNECTION_TIMEOUT","DB_CONNECTIVITY_OK",{"dependency":"db"}),
    ("DB_CONNECTION_REFUSED","DB_CONNECTIVITY_OK",{"dependency":"db"}),
    ("UPSTREAM_TIMEOUT","UPSTREAM_OK",{"dependency":"up"}),
    ("UPSTREAM_UNAVAILABLE","UPSTREAM_OK",{"dependency":"up"}),
    ("CPU_THROTTLED","CPU_NOT_THROTTLED",{"component":"worker"}),
    ("CONFIG_LOAD_FAILED","CONFIG_LOAD_OK",{"component":"api","version":"v1"}),
])
def test_exact_conflicts_same_timestamp_known_target(direct,opposite,ctx):
    f=Fixture(); a=f.log(direct,0,ctx=ctx)
    good=f.log(opposite,0,ctx=ctx,level="info")
    later=f.log(opposite,1,ctx=ctx,level="info")
    f.log(opposite,0,ctx={**ctx,("component" if "component" in ctx else "dependency"):"other"},level="info")
    f.log(opposite,0,ctx=ctx,level="info",s=2)
    if direct=="CONFIG_LOAD_FAILED":
        mismatch=f.log(opposite,0,ctx={**ctx,"version":"v2"},level="info")
    c,=f.run().candidates
    roles={a.raw.ref.event_id:a for a in c.raw_context}
    assert roles[good.ref.event_id].relationship=="conflicting"
    assert roles[good.ref.event_id].related_anchors==(a.ref,)
    assert roles[later.ref.event_id].relationship=="context"
    if direct=="CONFIG_LOAD_FAILED": assert roles[mismatch.ref.event_id].relationship=="context"
    assert not c.qualified


def test_conflict_exact_trace_unknown_target_only_no_contrary_target():
    f=Fixture(); a=f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"},trace="X")
    good=f.log("DB_POOL_AVAILABLE",0,trace="X",level="info")
    bad=f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"other"},trace="X",level="info")
    f.log("DB_POOL_AVAILABLE",0,level="info")
    c,=f.run().candidates
    assert [(x.raw.ref,x.relationship) for x in c.raw_context]==[(good.ref,"conflicting")]


def test_reported_and_negative_context_custom_never_qualify():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.metric("error_rate",[(i,1) for i in range(-10,0)]+[(0,90)],rep="reported_point")
    f.metric("cpu_usage",[(i,40) for i in range(-10,0)]+[(0,20)])
    f.metric("queue",[(i,10+i%2*10) for i in range(-10,0)]+[(0,1000)],definition=Definition("queue","Queue","jobs","gauge",None))
    r=f.run(); c,=r.candidates
    assert not c.qualified and len(c.signals)==3 and len(r.unassigned)==1


def test_replay_reordered_input_same_material_result_and_scope_guard():
    f=Fixture(); competing(f); f.metric("error_rate",[(0,(20,100)),(1,(20,100))])
    f.context(-10); f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},level="info")
    a=f.run(); b=f.run(reverse=True)
    assert a==b
    # Detection clock must not influence candidate identifiers, assignment or
    # material fingerprints (log signals recomputed at different record time).
    b=f.run(reverse=True,detected_at=NOW+timedelta(seconds=1))
    material=lambda r:[(c.core_key,c.qualification.gates,[(x.signal.signal_fingerprint,x.relationship) for x in c.signals]) for c in r.candidates]
    assert material(a)==material(b)
    f.names.clear()
    with pytest.raises(ValueError,match="scope"):
        correlate(f.evaluations,f.logs,f.contexts,service_names=f.names,detected_at=NOW)


def test_q3_ambiguous_request_pair_can_fallback_but_single_cannot():
    f=Fixture(); competing(f)
    f.metric("error_rate",[(0,(5,100))])
    f.metric("response_time",[(0,(5000,10))])
    r=f.run(); c,=r.qualified
    assert c.family=="request_impact" and c.qualification.gates==("Q3",)
    assert c.severity=="medium" and len(r.ambiguities)==2
    f=Fixture(); competing(f)
    f.metric("error_rate",[(0,(5,100))])
    r=f.run()
    assert len(r.candidates)==2 and len(r.ambiguities)==len(r.unassigned)==1 and not r.qualified


def test_q4_recognized_log_and_db_relative_pressure_but_not_db_count_alone():
    f=Fixture(); f.log("DB_CONNECTION_REFUSED",0,ctx={"dependency":"db"})
    f.metric("db_connections",[(i,20) for i in range(-10,0)]+[(0,100)])
    c,=f.run().qualified
    assert c.qualification.gates==("Q4",) and c.severity=="medium"
    f=Fixture(); f.log("DB_CONNECTION_REFUSED",0,ctx={"dependency":"db"})
    f.metric("db_connections",[(i,100) for i in range(-10,0)]+[(0,115)])
    # Statistical direction is positive but relative-pressure effect guard
    # is not met; no diagnostic Q4 on count alone.
    assert not f.run().qualified


def test_full_scope_exact_source_key_duplicate_rejected():
    f=Fixture()
    a=f.log("DB_POOL_EXHAUSTED",0)
    b=f.log("DB_POOL_EXHAUSTED",1)
    f.logs[-1]=replace(b,ref=replace(b.ref,external_event_key=a.ref.external_event_key))
    with pytest.raises(ValueError,match="Duplicate raw"):
        f.run()


def test_context_does_not_bridge_core_gaps_and_repeated_changes_do_not_qualify():
    f=Fixture()
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.log("DB_POOL_EXHAUSTED",16,ctx={"dependency":"db"})
    for at in (1,5,8,12,15):
        f.context(at,kind="operational",event_type="restart",ctx={"dependency":"db"})
    r=f.run()
    assert len(r.candidates)==2 and not r.qualified
    assert {c.last_primary_at for c in r.candidates}=={F,F+timedelta(minutes=16)}
    assert all(len(c.primary_anchors)==1 and c.last_evidence_at==c.started_at for c in r.candidates)


def test_boundary_utc_max_does_not_overflow_neighbourhood():
    from datetime import datetime,timezone
    f=Fixture()
    l=f.log("SERVICE_UNAVAILABLE",0)
    t=datetime.max.replace(tzinfo=timezone.utc)-timedelta(seconds=1)
    f.logs[-1]=replace(l,ref=replace(l.ref,event_at=t))
    c,=f.run().qualified
    assert c.started_at==t and c.severity=="high"
