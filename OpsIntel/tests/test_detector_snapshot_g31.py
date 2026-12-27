"""G3.1 integration against real G2 accepted canonical raw facts; no writes."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from time import perf_counter

import pytest
from sqlalchemy import select,func

from app.application.demo import Demo
from app.application.catalog import Catalog
from app.application.detector_inputs import read_inputs
from app.application import detector_inputs
from app.domain.ingestion.validation import ContractError
from app.domain.detection.oie import evaluate_stream
from app.domain.detection.logs import classify_log
from app.domain.telemetry.calculations import TimeRange,summarize,compare
from app.persistence import schema as s

E=datetime(2026,1,15,12,tzinfo=timezone.utc)


def counts(db):
    with db.transaction() as session:
        return {t.name:session.scalar(select(func.count()).select_from(t)) for t in s.metadata.tables.values()}


def test_actual_canonical_demo_metric_math_signals_and_untouched_database(db):
    result=Demo(db).create(dict(dataset_key="g31-demo",scenario="operations_incident_v1"))
    before=counts(db)
    start=perf_counter()
    snapshot=read_inputs(db,result.dataset_id)
    assert (snapshot.event_count,len(snapshot.metrics),len(snapshot.logs),len(snapshot.context_refs),len(snapshot.streams),snapshot.input_revision)==(37448,37440,6,2,13,57)
    assert snapshot.event_from==E-timedelta(hours=48) and snapshot.latest_event_at==E
    assert snapshot.event_to==E+timedelta(microseconds=1)
    current=TimeRange.default(snapshot.latest_event_at)
    groups=defaultdict(list)
    for o in snapshot.metrics:
        groups[o.stream.id].append(o)
    evaluations=[]
    for st in snapshot.streams:
        evaluations.extend(evaluate_stream(st,groups[st.id],detected_at=datetime.now(timezone.utc)))
    signals=[r.signal for r in evaluations if r.signal is not None]
    log_signals=[classify_log(log,detected_at=datetime.now(timezone.utc)) for log in snapshot.logs]
    assert all(log_signals)
    print("G3.1 clean canonical detector load and evaluate seconds",round(perf_counter()-start,3))
    print("Metric signal types",dict(Counter(x.signal_type for x in signals)))
    print("Metric signal severity",dict(Counter(x.severity for x in signals)))
    print("Log signal types",dict(Counter(x.signal_type for x in log_signals)))
    services={st.service_id for st in snapshot.streams}
    with db.transaction() as session:
        by_name={name:id_ for id_,name in session.execute(select(s.services.c.id,s.services.c.service_key).where(s.services.c.dataset_id==result.dataset_id))}
    order=by_name["order-service"]; web=by_name["web-service"]
    by_key={(r.observation.stream.service_id,r.observation.stream.definition.metric_key,r.observation.ref.event_at):r for r in evaluations}
    for key,value in [("cpu_usage",95),("error_rate",35),("response_time",4500),("db_connections",100)]:
        r=by_key[(order,key,E-timedelta(minutes=12))]
        assert r.observed_value==value and r.signal is not None
        assert r.baseline_value=={"cpu_usage":25,"error_rate":0.2,"response_time":120,"db_connections":20}[key]
        second=by_key[(order,key,E-timedelta(minutes=11))]
        assert second.signal is not None
        if key=="db_connections":
            assert r.flags.pressure_qualified and second.flags.pressure_confirmed
        else:
            assert r.flags.absolute_candidate=="critical" and not r.flags.absolute_confirmed
            assert second.flags.absolute_confirmed=="critical"
    assert by_key[(web,"cpu_usage",E)].flags.absolute_confirmed=="warning"
    assert {l.flags.family for l in log_signals}=={"database","unclassified_error"}
    assert Counter(l.signal_type for l in log_signals)=={"classified_log":3,"unclassified_error":3}
    assert not any(x.anchor.service_id==by_name["user-service"] for x in signals+log_signals)
    for key in ("cpu_usage","error_rate","response_time"):
        streams=[st for st in snapshot.streams if st.definition.metric_key==key]
        rows=[o for st in streams for o in groups[st.id]]
        now=summarize(dataset_id=snapshot.dataset_id,service_ids=services,metric_key=key,streams=streams,observations=rows,window=current)
        prev=summarize(dataset_id=snapshot.dataset_id,service_ids=services,metric_key=key,streams=streams,observations=rows,window=current.previous())
        cmp=compare(now,prev)
        assert now.value is not None and cmp.reason is None and cmp.delta is not None
        if key=="error_rate":
            included=[o for o in rows if current.contains(o)]
            from fractions import Fraction
            assert now.exact_value==Fraction(100*sum(o.numerator_count for o in included),sum(o.denominator_count for o in included))
        if key=="response_time":
            from fractions import Fraction
            included=[o for o in rows if current.contains(o)]
            assert now.exact_value==sum((Fraction(o.total_value) for o in included),Fraction())/sum(o.sample_count for o in included)
        print(f"Current {key} {now.value:.8f}, prior {prev.value:.8f}, delta {cmp.delta:.8f}, coverage {min(c.ratio for c in now.coverage):.8f}")
    assert len({x.signal_fingerprint for x in signals+log_signals})==len(signals+log_signals)
    assert counts(db)==before and all(before[k]==0 for k in ("analysis_runs","detected_signals","incidents","recommendations"))
    order_inputs=read_inputs(db,result.dataset_id,service_id=order)
    assert order_inputs.event_count==11525 and len(order_inputs.streams)==4
    assert order_inputs.service_ids==(order,)
    with pytest.raises(ContractError,match="not_found_in_scope"):
        read_inputs(db,result.dataset_id,service_id=99999)
    # Cap admission checked before materializing data, without generating 50K extra rows.
    # monkeypatching only in a dedicated separate test below.


def test_empty_scope_and_limit_preflight(db,monkeypatch):
    d=Catalog(db).create_dataset(dict(dataset_key="empty",name="Empty")).row["id"]
    snapshot=read_inputs(db,d)
    assert snapshot.event_count==0 and snapshot.metrics==() and snapshot.event_to is None
    assert snapshot.streams==() and snapshot.logs==()
    with pytest.raises(ContractError,match="not_found_in_scope"):
        read_inputs(db,999)
    # Verify actual rejection on scoped raw count before materialization at an
    # injected small limit; full approved constants explicitly asserted.
    assert (detector_inputs.PER_SERVICE_LIMIT,detector_inputs.DATASET_LIMIT)==(20_000,50_000)
    from conftest import graph
    with db.transaction(write=True) as ss:
        g=graph(ss,"probe")
    monkeypatch.setattr(detector_inputs,"PER_SERVICE_LIMIT",3)
    with pytest.raises(ContractError,match="analysis_limit_exceeded"):
        read_inputs(db,g["dataset"])
