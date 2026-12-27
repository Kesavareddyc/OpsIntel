"""Actual seed-42 imported facts, not fixture incidents: G3.2 integration."""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from time import perf_counter

from sqlalchemy import select

from app.application.correlation import correlate_snapshot, preview_correlation
from app.application.detector_inputs import read_inputs
from app.application.demo import Demo
from app.application.catalog import Catalog
from app.persistence import schema as s
from test_detector_snapshot_g31 import counts

E=datetime(2026,1,15,12,tzinfo=timezone.utc)
CLOCK=E+timedelta(days=1)


def test_ie08_ie09_actual_raw_demo_and_no_pool_code_variant(db):
    demo=Demo(db).create({"dataset_key":"g32-demo","scenario":"operations_incident_v1","seed":42})
    before=counts(db)
    tick=perf_counter()
    snap=read_inputs(db,demo.dataset_id)
    result=correlate_snapshot(snap,detected_at=CLOCK)
    elapsed=perf_counter()-tick
    with db.transaction() as ss:
        by_id={id_:key for id_,key in ss.execute(select(s.services.c.id,s.services.c.service_key).where(s.services.c.dataset_id==demo.dataset_id))}
    assert (snap.event_count,len(snap.metrics),len(snap.logs),len(snap.context_events),snap.input_revision)==(37448,37440,6,2,57)
    assert {c.ref for c in snap.context_events}==set(snap.context_refs)
    assert len(result.candidates)==len(result.qualified)==3
    by_name={by_id[c.service_id]:c for c in result.qualified}
    assert set(by_name)=={"order-service","web-service","payment-service"}
    order=by_name["order-service"]; web=by_name["web-service"]; payment=by_name["payment-service"]
    assert (order.family,order.severity,order.qualification.gates)==("database","critical",("Q1","Q3","Q4","Q5"))
    assert (web.family,web.severity,web.qualification.gates)==("cpu_pressure","medium",("Q1",))
    assert (payment.family,payment.severity,payment.qualification.gates)==("unclassified_error","low",("Q6",))
    assert (len(order.signals),len(web.signals),len(payment.signals))==(55,5,3)
    assert set(a.metric_key for a in order.signals)=={None,"cpu_usage","error_rate","response_time","db_connections"}
    assert len(order.primary_anchors)==3 and order.target.value=="orders-db"
    assert order.started_at==E-timedelta(minutes=12) and order.last_primary_at==E-timedelta(minutes=1) and order.last_evidence_at==E
    assert len(order.raw_context)==2
    change,operational=order.raw_context
    assert change.relationship=="candidate_change" and change.raw.version=="v2.8.0" and change.raw.ref.event_at==E-timedelta(minutes=18)
    assert operational.relationship=="context" and operational.raw.event_type=="dependency_warning"
    assert not result.unassigned and not result.ambiguities
    assert not web.raw_context and not payment.raw_context
    assert all(before[x]==0 for x in ("analysis_runs","detected_signals","signal_evidence","incidents","incident_revisions","incident_evidence","cause_hypotheses","recommendations","lifecycle_events"))
    assert counts(db)==before
    print(f"Canonical raw events: {snap.event_count}; snapshot+detector+correlation seconds: {elapsed:.3f}")
    for c in result.qualified:
        print(by_id[c.service_id],c.family,c.severity,c.qualification.gates,
              "signals",len(c.signals),"primary",len(c.primary_anchors),"raw",[(a.raw.ref.external_event_key,a.relationship) for a in c.raw_context],
              "start",c.started_at.isoformat(),"last",c.last_evidence_at.isoformat())

    # IE-09: pure replay of the actual snapshot with the classified pool
    # codes removed. This is a test-only counterfactual, never an input edit.
    # A source-code removal changes content identity in the variant.
    from app.domain.detection.oie import fingerprint
    mutated=tuple(replace(l,error_code=None,ref=replace(l.ref,content_digest=fingerprint({"variant":l.ref.document(),"error_code":None})))
                  if l.error_code=="DB_POOL_EXHAUSTED" else l for l in snap.logs)
    variant=correlate_snapshot(replace(snap,logs=mutated),detected_at=CLOCK)
    order_cases=[c for c in variant.qualified if c.service_id==order.service_id]
    generic,=order_cases
    assert generic.family=="request_impact" and generic.severity=="critical"
    assert set(generic.qualification.gates)=={"Q1","Q3","Q5"} # DB-pressure evidence, not a DB fault diagnosis
    assert not any(c.family=="database" for c in variant.candidates)
    assert all(a.metric_key is not None for a in generic.signals)
    assert any(a.relationship=="candidate_change" for a in generic.raw_context)
    assert all(c.family!="database" for c in variant.qualified)
    assert counts(db)==before
    print("Code-removed counterfactual:",[(by_id[c.service_id],c.family,c.severity,c.qualification.gates) for c in variant.qualified])
    print("Database counts unchanged; all derived/run/lifecycle rows zero.")

    # Same database, explicitly scoped service preview: no cross-scope result.
    scoped=preview_correlation(db,demo.dataset_id,service_id=web.service_id,detected_at=CLOCK)
    assert scoped.qualified==(web,) and counts(db)==before


def test_empty_snapshot_preview_read_only(db):
    dataset=Catalog(db).create_dataset({"dataset_key":"g32-empty","name":"Empty"}).row["id"]
    before=counts(db)
    r=preview_correlation(db,dataset,detected_at=CLOCK)
    assert r.candidates==r.qualified==r.unassigned==r.ambiguities==()
    assert counts(db)==before
