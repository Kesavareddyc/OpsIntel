"""IE-05–07, CR-03/09: robust eligibility, signal flags and provenance."""
from datetime import timedelta
from dataclasses import replace
import pytest

from app.domain.telemetry.metrics import Definition
from app.domain.telemetry.observations import LogObservation,EventRef
from app.domain.ingestion.validation import json_object
from app.domain.detection.oie import evaluate_stream
from app.domain.detection.logs import classify_log,RULES
from test_metric_math_g31 import F,T,stream,obs

DETECTED=T+timedelta(days=1)


def gauge_rows(st,values,minute=1):
    return [obs(st,i+1,F+timedelta(minutes=i*minute),scalar=v) for i,v in enumerate(values)]


def evaluate(st,values):
    return evaluate_stream(st,gauge_rows(st,values),detected_at=DETECTED)


@pytest.mark.parametrize("n,signal",[(9,False),(10,True),(30,True),(35,True)])
def test_ie05_minimum_history_and_cap(n,signal):
    st=stream()
    r=evaluate(st,[25]*n+[40])[-1]
    assert bool(r.signal)==signal
    assert r.flags.baseline_size==min(n,30)
    if signal:
        assert r.baseline_value==25 and r.flags.robust_scale==2
        assert len(r.signal.evidence)==1+min(n,30)
        assert r.baseline[0].event_id==max(1,n-29)
    else: assert r.flags.baseline_reason=="insufficient_baseline" and r.baseline_value is None


def test_ie05_flat_meaningful_and_tiny_change():
    st=stream()
    x=evaluate(st,[25]*10+[32])[-1]
    assert x.flags.robust_score==3.5 and x.signal is None  # effect 7 < 10
    x=evaluate(st,[25]*10+[35])[-1]
    assert x.flags.robust_score==5 and x.signal.severity=="medium"
    x=evaluate(st,[25]*10+[37])[-1]
    assert x.flags.robust_score==6 and x.signal.severity=="high"
    x=evaluate(st,[40]*10+[28])[-1]
    assert x.signal.severity=="medium" and x.signal.direction=="low"


def test_ie06_exact_statistical_and_effect_thresholds():
    # Error floor 0.2, material effect 2 means score 3.5 is suppressed.
    st=stream("error_rate")
    rows=[obs(st,i+1,F+timedelta(minutes=i+1),start=F+timedelta(minutes=i),numerator=2,denominator=1000) for i in range(10)]
    rows+=[obs(st,11,F+timedelta(minutes=11),start=F+timedelta(minutes=10),numerator=22,denominator=1000)]
    last=evaluate_stream(st,rows,detected_at=DETECTED)[-1]
    assert last.deviation==2 and last.flags.robust_score==10 and last.signal.severity=="high"
    # Custom nonzero MAD uses exact multiplier, constructing z = 3.5 and 6
    # with integer data (MAD=10,000 -> scale=14,826 exactly).
    st=stream(definition=Definition("custom","Custom","jobs","gauge",None))
    history=[-10000]*5+[10000]*5
    for v,level,severity in [(51890,None,None),(51891,"significant","low"),(88956,"high","medium")]:
        x=evaluate(st,history+[v])[-1]
        assert x.flags.statistical_level==level
        assert (x.signal.severity if x.signal else None)==severity


def test_ie07_single_vs_two_critical_cpu_and_mixed_levels():
    st=stream()
    x=evaluate(st,[25]*10+[95,95])
    assert x[-2].signal.signal_type=="metric_threshold_candidate"
    assert x[-2].flags.absolute_confirmed is None and x[-2].signal.severity=="high"  # high statistical, not critical confirmation
    assert x[-1].signal.signal_type=="metric_threshold_confirmed" and x[-1].signal.severity=="critical"
    assert x[-1].support.event_id==11
    x=evaluate(st,[80,90,90])
    assert [r.flags.absolute_candidate for r in x]==["warning","critical","critical"]
    assert [r.flags.absolute_confirmed for r in x]==[None,"warning","critical"]
    assert [r.signal.severity for r in x]==["medium","high","critical"]


@pytest.mark.parametrize("gap,confirmed",[(10,True),(11,False)])
def test_ie06_gauge_gap_and_equal_boundaries(gap,confirmed):
    st=stream()
    v=evaluate_stream(st,gauge_rows(st,[90,90],minute=gap),detected_at=DETECTED)
    assert bool(v[-1].flags.absolute_confirmed)==confirmed


def test_ie06_low_count_breaks_immediate_pair_zero_unavailable():
    st=stream("error_rate")
    rows=[obs(st,i+1,F+timedelta(minutes=i+1),start=F+timedelta(minutes=i),numerator=n,denominator=d)
          for i,(n,d) in enumerate([(4,20),(19,19),(4,20),(4,20),(0,0)])]
    r=evaluate_stream(st,rows,detected_at=DETECTED)
    assert r[0].flags.absolute_candidate=="critical"
    assert r[1].flags.eligibility_reason=="low_request_count" and r[1].signal is None
    assert r[2].flags.absolute_confirmed is None and r[3].flags.absolute_confirmed=="critical"
    assert r[4].observed_value is None and r[4].flags.eligibility_reason=="zero_denominator"
    st=stream("response_time")
    rows=[obs(st,1,T,start=F,total=20000,samples=10),obs(st,2,T+timedelta(minutes=10),start=T,total=20000,samples=10)]
    assert evaluate_stream(st,rows,detected_at=DETECTED)[-1].flags.absolute_confirmed=="critical"
    long=obs(st,3,T+timedelta(minutes=21),start=T+timedelta(minutes=10),total=20000,samples=10)
    assert evaluate_stream(st,rows+[long],detected_at=DETECTED)[-1].flags.absolute_candidate is None
    gap=obs(st,4,T+timedelta(minutes=2),start=T+timedelta(minutes=1),total=20000,samples=10)
    assert evaluate_stream(st,[rows[0],gap],detected_at=DETECTED)[-1].flags.absolute_confirmed is None
    low=obs(st,5,T,start=F,total=18000,samples=9)
    assert evaluate_stream(st,[low],detected_at=DETECTED)[-1].flags.eligibility_reason=="low_sample_count"


def test_baseline_time_duration_filter_and_late_order():
    st=stream("response_time")
    rows=[obs(st,i+1,F+timedelta(minutes=(i+1)*2),start=F+timedelta(minutes=i*2),total=1200,samples=10) for i in range(10)]
    # 2 min baseline vs 1 min candidate inclusive at factor 2.
    rows.append(obs(st,11,F+timedelta(minutes=21),start=F+timedelta(minutes=20),total=45000,samples=10))
    r=evaluate_stream(st,list(reversed(rows)),detected_at=DETECTED)[-1]
    assert r.flags.baseline_size==10 and r.baseline_value==120
    # Tighten candidate interval at same anchor -> no duration compatibility.
    changed=replace(rows[-1],window_start=rows[-1].ref.event_at-timedelta(seconds=59))
    assert evaluate_stream(st,rows[:-1]+[changed],detected_at=DETECTED)[-1].flags.baseline_size==0
    st=stream()
    rows=gauge_rows(st,[25]*10)
    at=rows[-1].ref.event_at+timedelta(hours=6)
    r=evaluate_stream(st,rows+[obs(st,11,at,scalar=40)],detected_at=DETECTED)[-1]
    assert r.flags.baseline_size==1


def test_db_relative_pressure_two_distinct_baselines():
    st=stream("db_connections")
    r=evaluate(st,[20]*10+[100,100])
    assert r[-2].flags.pressure_qualified and not r[-2].flags.pressure_confirmed
    assert r[-1].signal.signal_type=="metric_pressure_confirmed"
    assert r[-1].flags.pressure_confirmed and r[-1].signal.severity=="high"
    assert r[-1].flags.absolute_candidate is None
    r=evaluate(st,[100]*10+[112,112])
    assert not r[-1].flags.pressure_qualified and not r[-1].flags.pressure_confirmed


def test_reported_and_custom_restricted():
    st=stream("error_rate","reported_point")
    r=evaluate(st,[1]*10+[90,90])[-1]
    assert r.signal.signal_type=="metric_reported_trend" and r.signal.severity=="medium"
    assert r.flags.absolute_candidate is None and r.flags.absolute_confirmed is None
    st=stream(definition=Definition("queue","Queue","jobs","gauge",None))
    r=evaluate(st,[20]*10+[999])[-1]
    assert r.flags.baseline_reason=="no_metric_profile" and r.signal is None
    r=evaluate(st,[10,20]*5+[1000])[-1]
    assert r.signal.severity=="medium" and r.flags.absolute_candidate is None


def test_signal_fingerprint_replay_and_material_baseline_change():
    st=stream()
    rows=gauge_rows(st,[25]*10+[95,95])
    a=evaluate_stream(st,rows,detected_at=DETECTED)[-1].signal
    b=evaluate_stream(st,list(reversed(rows)),detected_at=DETECTED+timedelta(seconds=1))[-1].signal
    assert a.signal_fingerprint==b.signal_fingerprint and a.detected_at!=b.detected_at
    changed=[replace(rows[0],ref=replace(rows[0].ref,content_digest="f"*64))]+rows[1:]
    c=evaluate_stream(st,changed,detected_at=DETECTED)[-1].signal
    assert c.signal_fingerprint!=a.signal_fingerprint
    assert a.event_at==rows[-1].ref.event_at and a.detected_at==DETECTED
    assert {e.role for e in a.evidence}=={"anchor","baseline","support"}


def log(code=None,*,level="error",message="error text",context=None,trace=None,event_id=1):
    ref=EventRef(1,1,1,event_id,str(event_id),F,f"{event_id:064x}")
    return LogObservation(ref,level,message,code,trace,json_object(context,"context"))


@pytest.mark.parametrize("code",RULES)
def test_all_approved_exact_log_rules(code):
    r=classify_log(log(" "+code.lower()+" ",level="critical",context={"dependency":"Orders-DB","pool":"Pool","component":"API"}),detected_at=DETECTED)
    assert r.signal_type=="classified_log" and r.severity=="high"
    assert r.flags.normalized_code==code and r.flags.family==RULES[code][0]
    assert r.flags.impact_reported==(code=="SERVICE_UNAVAILABLE")
    assert r.observed_value is None and len(r.evidence)==1
    assert r.flags.target.value==("orders-db" if r.flags.family in ("database","upstream") else "api")


@pytest.mark.parametrize("code",["POOL_TIMEOUT","DB_POOL_EXHAUSTED extra","DB_POOL_EXHAUSTEＤ",None])
def test_unknown_never_promoted_by_free_text(code):
    s=classify_log(log(code,message="DB_POOL_EXHAUSTED database failure"),detected_at=DETECTED)
    assert s.signal_type=="unclassified_error" and s.severity=="medium" and s.flags.family=="unclassified_error"


def test_log_target_trace_signature_and_context_only():
    a=classify_log(log("POOL_TIMEOUT",context={"dependency":"DB","pool":"ignored"},trace="Trace-A"),detected_at=DETECTED)
    b=classify_log(log(" pool_timeout ",context={"dependency":"db"},trace="Trace-A",event_id=2),detected_at=DETECTED)
    assert a.flags.signature==b.flags.signature and a.signal_fingerprint!=b.signal_fingerprint
    assert a.flags.trace_id=="Trace-A"
    c=classify_log(log("POOL_TIMEOUT",context={"dependency":"other"}),detected_at=DETECTED)
    assert c.flags.signature!=a.flags.signature
    c=classify_log(log("DB_POOL_EXHAUSTED",context={"dependency":["db"],"pool":"valid-pool"},trace="\nbad"),detected_at=DETECTED)
    assert c.flags.target.value=="valid-pool" and c.flags.trace_id is None
    a=classify_log(log(message="  Failed  "),detected_at=DETECTED)
    b=classify_log(log(message="Failed"),detected_at=DETECTED)
    c=classify_log(log(message="failed"),detected_at=DETECTED)
    assert a.flags.signature==b.flags.signature!=c.flags.signature
    for level in ("warning","info","debug"):
        assert classify_log(log("DB_POOL_EXHAUSTED",level=level),detected_at=DETECTED) is None


def test_canonical_exact_nonzero_mad_z_boundary_and_effect():
    st=stream("db_connections")
    history=[0]*5+[20000]*5
    for x,level in [(61890,None),(61891,"significant"),(98956,"high")]:
        r=evaluate(st,history+[x])[-1]
        assert r.flags.robust_scale==14826 and r.baseline_value==10000
        assert r.flags.statistical_level==level
    assert evaluate(st,history+[61891])[-1].flags.robust_score==3.5
    assert evaluate(st,history+[98956])[-1].flags.robust_score==6


def test_no_statistical_signal_from_numeric_overflow_and_bad_code():
    import sys
    st=stream(definition=Definition("custom","Custom","u","gauge",None))
    max_=sys.float_info.max
    r=evaluate(st,[-max_]*5+[max_]*5+[max_])[-1]
    assert r.flags.baseline_reason=="numeric_limit" and r.signal is None
    assert classify_log(log("\nDB_POOL_EXHAUSTED"),detected_at=DETECTED).signal_type=="unclassified_error"


def test_low_counts_are_not_baseline_and_eligible_interval_duration_inclusive():
    st=stream("error_rate")
    rows=[obs(st,i+1,F+timedelta(minutes=i+1),start=F+timedelta(minutes=i),numerator=0,denominator=20)
          for i in range(9)]
    rows.append(obs(st,10,F+timedelta(minutes=10),start=F+timedelta(minutes=9),numerator=0,denominator=19))
    rows.append(obs(st,11,F+timedelta(minutes=11),start=F+timedelta(minutes=10),numerator=4,denominator=20))
    r=evaluate_stream(st,rows,detected_at=DETECTED)[-1]
    assert r.flags.baseline_size==9 and r.flags.baseline_reason=="insufficient_baseline"
    assert r.flags.absolute_candidate=="critical" and r.flags.absolute_confirmed is None
