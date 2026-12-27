"""IE-01–04: exact canonical values, coverage and comparison contract."""
from datetime import datetime,timedelta,timezone
from fractions import Fraction
from dataclasses import replace
import sys

import pytest

from app.domain.telemetry.metrics import CANONICAL_BY_KEY, Definition
from app.domain.telemetry.observations import EventRef, Stream, Observation
from app.domain.telemetry.calculations import TimeRange, stream_coverage, summarize, compare

F=datetime(2026,1,1,12,tzinfo=timezone.utc)
T=F+timedelta(minutes=10)
W=TimeRange(F,T)


def stream(metric="cpu_usage",rep=None,service=1,id=None,definition=None,dataset=1):
    definition=definition or CANONICAL_BY_KEY[metric]
    rep=rep or {"gauge":"gauge","count_ratio":"count_ratio","mean_duration":"sample_mean"}[definition.semantic_kind]
    return Stream(dataset,service,1,id or service,1,definition,rep)


def obs(st,event_id,end,*,start=None,scalar=None,numerator=None,denominator=None,total=None,samples=None):
    ref=EventRef(st.dataset_id,st.service_id,st.source_id,event_id,str(event_id),end,f"{event_id:064x}")
    return Observation(ref,st,start,scalar,numerator,denominator,total,samples)


def summary(sts,rows,window=W,services=None):
    return summarize(dataset_id=1,service_ids=services if services is not None else [s.service_id for s in sts],
                     metric_key=sts[0].definition.metric_key,streams=sts,observations=rows,window=window)


def test_ie01_request_weighted_and_large_integer_counts():
    a,b=stream("error_rate"),stream("error_rate",service=2)
    rows=[obs(a,1,T,start=F,numerator=2,denominator=1000),obs(b,2,T,start=F,numerator=7,denominator=20)]
    s=summary([a,b],rows)
    assert s.exact_value==Fraction(900,1020)
    assert s.numerator_count==9 and s.denominator_count==1020
    assert s.value==pytest.approx(0.8823529411764706)
    m=2**63-1
    big=summary([a,b],[obs(a,1,T,start=F,numerator=m-1,denominator=m),
                       obs(b,2,T,start=F,numerator=m-2,denominator=m)])
    assert big.denominator_count==2*m and big.numerator_count==2*m-3
    assert big.exact_value==Fraction(100*(2*m-3),2*m)


def test_ie01_weighted_duration_and_nonfinite_accumulation_guard():
    a,b=stream("response_time"),stream("response_time",service=2)
    s=summary([a,b],[obs(a,1,T,start=F,total=120000,samples=1000),obs(b,2,T,start=F,total=90000,samples=20)])
    assert s.exact_value==Fraction(210000,1020) and s.sample_count==1020 and s.total_value==210000
    # Even if binary64 SUM would overflow, the exact rational mean is valid.
    huge=sys.float_info.max
    s=summary([a,b],[obs(a,1,T,start=F,total=huge,samples=1),obs(b,2,T,start=F,total=huge,samples=1)])
    assert s.value==huge and s.sample_count==2 and s.total_value is None and s.total_reason=="numeric_limit"
    assert sum(c.exact_total for c in s.coverage)>Fraction(huge)


def test_cpu_equal_service_weighted_and_partial():
    a,b=stream(),stream(service=2)
    rows=[obs(a,1,F,scalar=10),obs(a,2,F+timedelta(minutes=5),scalar=30),obs(b,3,F,scalar=80)]
    s=summary([a,b],rows,services=[1,2,3])
    assert s.value==50 and s.reporting_service_ids==(1,2) and s.contributing_service_ids==(1,2)
    assert s.partial and [x.fraction for x in s.coverage]==[1,Fraction(1,2)]


def test_ie02_zero_missing_reported_point_truthful():
    a,b,c=stream("error_rate"),stream("error_rate",service=2),stream("error_rate","reported_point",service=3)
    s=summary([a,b,c],[obs(a,1,T,start=F,numerator=0,denominator=20),
                       obs(b,2,T,start=F,numerator=0,denominator=0),obs(c,3,F,scalar=80)])
    assert s.value==0 and s.contributing_stream_ids==(1,)
    assert [x.reason for x in s.coverage]==[None,"zero_denominator","unavailable_weights"]
    assert s.coverage[1].fraction==1 and s.partial
    assert summary([b],[obs(b,2,T,start=F,numerator=0,denominator=0)]).reason=="zero_denominator"
    assert summary([c],[obs(c,3,F,scalar=80)]).value is None
    assert summary([a],[]).reason=="no_data"


def test_ie02_incompatible_metrics_never_merged():
    a=stream(definition=Definition("queue","Queue","count","gauge",None))
    b=stream(service=2,definition=Definition("queue","Queue","jobs","gauge",None))
    assert summary([a,b],[obs(a,1,F,scalar=1),obs(b,2,F,scalar=2)]).reason=="incompatible_definition"
    b=replace(b,definition=replace(a.definition,definition_version=2))
    assert summary([a,b],[obs(a,1,F,scalar=1),obs(b,2,F,scalar=2)]).reason=="incompatible_definition"
    with pytest.raises(ValueError,match="scope"):
        summary([a],[obs(b,2,F,scalar=2)])


def test_ie03_exact_interval_and_point_boundaries():
    st=stream("error_rate")
    before=obs(st,1,F+timedelta(minutes=1),start=F-timedelta(minutes=1),numerator=10,denominator=10)
    within=obs(st,2,T,start=F+timedelta(minutes=1),numerator=1,denominator=100)
    after=obs(st,3,T+timedelta(minutes=1),start=T,numerator=1,denominator=1)
    p=stream_coverage(st,[after,within,before],W)
    assert p.observation_count==1 and p.fraction==Fraction(9,10) and p.exact_value==1
    st=stream()
    point=stream_coverage(st,[obs(st,1,F,scalar=25),obs(st,2,T,scalar=100)],W)
    assert point.observation_count==1 and point.value==25 and point.fraction==Fraction(1,2)
    assert TimeRange.default(T).end==T+timedelta(microseconds=1)
    assert TimeRange.default(None) is None
    assert W.previous()==TimeRange(F-timedelta(minutes=10),F)


def test_sampling_bins_last_partial_and_empty():
    st=stream()
    window=TimeRange(F,F+timedelta(minutes=11))
    rows=[obs(st,1,F,scalar=0),obs(st,2,F+timedelta(seconds=1),scalar=50),obs(st,3,F+timedelta(minutes=10),scalar=20)]
    c=stream_coverage(st,rows,window)
    assert (c.covered,c.expected,c.observation_count,c.fraction)==(2,3,3,Fraction(2,3))


def test_db_count_latest_not_capacity_or_sample_mean():
    st=stream("db_connections")
    c=summary([st],[obs(st,1,F,scalar=20),obs(st,2,T-timedelta(microseconds=1),scalar=100)])
    assert c.value==100 and c.aggregation=="latest_count"


def test_ie04_exact_coverage_guard_and_delta_vs_zero():
    a=stream("error_rate")
    def item(w,n,start,id):
        return obs(a,id,w.end,start=w.start+timedelta(minutes=start),numerator=n,denominator=100)
    prior=W.previous()
    prev=summary([a],[item(prior,0,2,1)],prior)
    curr=summary([a],[item(W,35,2,2)])
    cmp=compare(curr,prev)
    assert cmp.delta==35 and cmp.reason is None and cmp.unit=="pp" and cmp.partial
    insufficient=summary([a],[item(W,35,3,3)])
    assert compare(insufficient,prev).reason=="insufficient_coverage"


def test_ie04_changed_contributors_and_scope():
    a,b=stream("error_rate"),stream("error_rate",service=2)
    prior=W.previous()
    prev=summary([a,b],[obs(a,1,prior.end,start=prior.start,numerator=1,denominator=100),
                        obs(b,2,prior.end,start=prior.start,numerator=0,denominator=0)],prior)
    curr=summary([a,b],[obs(a,3,T,start=F,numerator=2,denominator=100),
                        obs(b,4,T,start=F,numerator=1,denominator=100)])
    assert compare(curr,prev).reason=="different_contributors"
    assert compare(curr,replace(prev,dataset_id=2)).reason=="incompatible_scope"
    assert compare(curr,None).delta is None


def test_delta_numeric_limit_and_exact_signed_mean():
    defn=Definition("custom","Custom","units","gauge",None)
    a=stream(definition=defn)
    prior=W.previous()
    x=sys.float_info.max
    def rows(w,n,start_id): return [obs(a,start_id,w.start,scalar=n),obs(a,start_id+1,w.start+timedelta(minutes=5),scalar=n)]
    p=summary([a],rows(prior,-x,1),prior)
    c=summary([a],rows(W,x,3))
    assert c.value==x and p.value==-x
    assert compare(c,p).reason=="numeric_limit" and compare(c,p).delta is None


def test_corrupt_duplicate_overlap_rejected():
    a=stream("error_rate")
    o=obs(a,1,T,start=F,numerator=1,denominator=20)
    with pytest.raises(ValueError): stream_coverage(a,[o,o],W)
    with pytest.raises(ValueError,match="Overlapping"): stream_coverage(a,[o,obs(a,2,T+timedelta(minutes=1),start=F,numerator=1,denominator=20)],W)


def test_invalid_default_range_is_explicit():
    with pytest.raises(ValueError,match="not representable"):
        TimeRange.default(datetime.max.replace(tzinfo=timezone.utc))
    lo=datetime.min.replace(tzinfo=timezone.utc)
    with pytest.raises(ValueError,match="not representable"):
        TimeRange(lo,lo+timedelta(hours=1)).previous()


def test_db_multi_service_returns_individual_latest_not_synthetic_fleet():
    a,b=stream("db_connections"),stream("db_connections",service=2)
    result=summary([a,b],[obs(a,1,F,scalar=20),obs(b,2,F,scalar=100)])
    assert result.value is None and result.reason=="unsupported_aggregation"
    assert [c.value for c in result.coverage]==[20,100]
