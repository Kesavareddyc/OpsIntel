"""IE-08/09/12/21: real accepted SQLite inputs through read-only G3.3."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import perf_counter

from sqlalchemy import select

from app.application.catalog import Catalog
from app.application.demo import Demo
from app.application.detector_inputs import read_inputs
from app.application.investigation import investigate_snapshot, preview_investigations
from app.application.ingestion import Ingestion
from app.domain.detection.oie import fingerprint
from app.domain.hypotheses.evidence import CandidateEvidence
from app.domain.hypotheses.engine import INSUFFICIENT
from app.domain.ingestion import validation as v
from app.persistence import schema as s
from test_detector_snapshot_g31 import counts
from test_resolution_g23 import setup
from test_catalog_g23 import stream_body
from test_normalization_g23 import envelope, raw

E=datetime(2026,1,15,12,tzinfo=timezone.utc)
CLOCK=E+timedelta(days=1)
DERIVED=("analysis_runs","detected_signals","signal_evidence","incidents","incident_revisions",
         "incident_evidence","cause_hypotheses","hypothesis_evidence","recommendations","recommendation_evidence","lifecycle_events")


def by_service(db,dataset_id,result):
    with db.transaction() as ss:
        names={i:k for i,k in ss.execute(select(s.services.c.id,s.services.c.service_key).where(s.services.c.dataset_id==dataset_id))}
    return {names[i.candidate.service_id]:i for i in result.investigations}


def audit(preview):
    for item in preview.investigations:
        c=item.candidate
        e=CandidateEvidence(c)
        assert c.qualified and c.dataset_id==preview.dataset_id
        assert e.identity==item.analysis.evidence_identity
        assert item.primary_actions==item.recommendations[:3]
        assert len(item.recommendations)<=6
        keys={h.rule_key for h in item.analysis.hypotheses}
        for h in item.analysis.hypotheses:
            assert h.supports
            for l in h.evidence:
                e.require(l.evidence)
        for ab in item.analysis.abstentions:
            for l in ab.evidence:
                e.require(l.evidence)
        for a in item.recommendations:
            assert a.hypothesis_rule_key is None or a.hypothesis_rule_key in keys
            assert a.evidence
            for l in a.evidence:
                e.require(l.evidence)


def untouched(db,before):
    assert counts(db)==before and all(before[x]==0 for x in DERIVED)


def test_actual_seed42_strong_pool_no_other_invented_cause_and_code_removed(db):
    demo=Demo(db).create({"dataset_key":"g33-demo","scenario":"operations_incident_v1","seed":42})
    before=counts(db)
    started=perf_counter()
    snapshot=read_inputs(db,demo.dataset_id)
    preview=investigate_snapshot(snapshot,detected_at=CLOCK)
    elapsed=perf_counter()-started
    assert (snapshot.event_count,snapshot.input_revision,len(preview.investigations))==(37448,57,3)
    assert preview.input_revision==snapshot.input_revision
    by_name=by_service(db,demo.dataset_id,preview)
    assert set(by_name)=={"order-service","web-service","payment-service"}
    order,web,payment=(by_name[k] for k in ("order-service","web-service","payment-service"))
    h,=order.analysis.hypotheses
    assert (order.candidate.severity,order.candidate.family,h.rule_key,h.evidence_strength)==("critical","database","H_DB_POOL","strong")
    assert order.analysis.investigation_state=="supported"
    e=CandidateEvidence(order.candidate)
    members=[e.require(l.evidence) for l in h.supports]
    assert {a.metric_key for a in members}=={None,"db_connections","error_rate","response_time"}
    assert {a.metric_key:a.signal.observed_value for a in members if a.metric_key}=={
        "db_connections":100.0,"error_rate":35.0,"response_time":4500.0}
    assert not h.conflicts and h.modalities==("structured_log","measured_metrics")
    change,=tuple(e.require(l.evidence) for l in h.evidence if l.role=="context")
    assert change.raw.version=="v2.8.0" and change.relationship=="candidate_change"
    assert [a.recommendation_key for a in order.recommendations]==[
        "verify_observed_symptom","inspect_pool_capacity","review_connection_lifecycle","review_preceding_change"]
    assert [a.recommendation_key for a in web.recommendations]==["verify_observed_symptom","collect_cpu_diagnostics"]
    assert [a.recommendation_key for a in payment.recommendations]==["verify_source_reports","collect_impact_evidence"]
    for case,severity in [(web,"medium"),(payment,"low")]:
        assert case.candidate.severity==severity and case.analysis.summary==INSUFFICIENT
        assert case.analysis.hypotheses==() and all(a.hypothesis_rule_key is None for a in case.recommendations)
    audit(preview)
    untouched(db,before)
    print(f"Canonical {snapshot.event_count} raw events; snapshot + intelligence preview {elapsed:.3f}s; {len(preview.investigations)} qualified")
    for name,case in by_name.items():
        print(name,case.candidate.severity,case.analysis.investigation_state,
              [(h.rule_key,h.evidence_strength,len(h.supports),len(h.conflicts)) for h in case.analysis.hypotheses],
              [(a.priority,a.recommendation_key,len(a.evidence)) for a in case.recommendations])
    print("Order support values:",[(a.metric_key,a.signal.observed_value,a.signal.baseline_value) for a in members])
    print("Order explanation:",h.explanation)
    print("Primary advisory actions:",[a.title for a in order.primary_actions])

    # True detector/correlator/hypothesis replay with classified code removed
    # from an immutable test-only snapshot copy; never edit original raw rows.
    variant=replace(snapshot,logs=tuple(
        replace(l,error_code=None,ref=replace(l.ref,content_digest=fingerprint({"variant":l.ref.document(),"code":None})))
        if l.error_code=="DB_POOL_EXHAUSTED" else l for l in snapshot.logs))
    alt=investigate_snapshot(variant,detected_at=CLOCK)
    other=by_service(db,demo.dataset_id,alt)
    case=other["order-service"]
    assert case.candidate.family=="request_impact" and case.candidate.severity=="critical"
    assert case.analysis.summary==INSUFFICIENT and not case.analysis.hypotheses
    assert len(alt.investigations)==3
    assert [a.recommendation_key for a in case.recommendations]==[
        "verify_observed_symptom","collect_pool_diagnostics","review_preceding_change"]
    assert all(a.hypothesis_rule_key is None for a in case.recommendations)
    audit(alt)
    untouched(db,before)
    print("Code-removed counterfactual:",case.candidate.family,case.candidate.severity,
          case.analysis.investigation_state,[a.recommendation_key for a in case.recommendations])
    scoped=preview_investigations(db,demo.dataset_id,detected_at=CLOCK,service_id=web.candidate.service_id)
    assert scoped.investigations==(web,) and scoped.input_revision==snapshot.input_revision
    untouched(db,before)
    print("No run/signal/incident/revision/hypothesis/recommendation/lifecycle persistence; all counts unchanged.")


def test_actual_imported_conflict_and_exact_config_change_links(db,setup):
    catalog,d,source,order,defs,streams=setup
    config=catalog.register_service(d,{"service_key":"config","display_name":"Config"}).row["id"]
    catalog.register_stream(d,stream_body(config,defs["error_rate"],source,"count_ratio"))
    records=[]
    def record(service,key,kind,minute,data):
        records.append({"service_key":service,"external_event_key":key,"kind":kind,
                        "event_at":v.utc_text(E+timedelta(minutes=minute)),"data":data})
    def ratio(service,key,t,n):
        record(service,key,"metric",t,{"metric_key":"error_rate","representation":"count_ratio",
                                     "window_start":v.utc_text(E+timedelta(minutes=t-1)),"numerator_count":n,"denominator_count":100})
    for t in range(-10,2):
        record("order",f"db-{t+10}","metric",t,{"metric_key":"db_connections","representation":"gauge","scalar_value":20 if t<0 else 100})
    ratio("order","err-0",0,20); ratio("order","err-1",1,20)
    record("order","db-fault","log",0,{"level":"error","message":"Pool report","error_code":"DB_POOL_EXHAUSTED","context":{"dependency":"orders-db"}})
    record("order","db-opposite","log",0,{"level":"info","message":"Opposite report","error_code":"DB_POOL_AVAILABLE","context":{"dependency":"orders-db"}})
    record("config","config-prior","deployment",-30,{"version":"release-1","change_ref":"build-ref","metadata":{"component":"api"}})
    record("config","config-log","log",0,{"level":"critical","message":"Config load report","error_code":"CONFIG_LOAD_FAILED","context":{"component":"api","change_ref":"build-ref"}})
    ratio("config","cfg-err-0",0,20); ratio("config","cfg-err-1",1,20)
    result=Ingestion(db).ingest_json(raw(envelope(records,dataset_id=str(d),batch_key="g33-import")),dataset_id=d)
    assert result.status=="accepted" and result.accepted_count==len(records)
    before=counts(db)
    preview=preview_investigations(db,d,detected_at=CLOCK)
    by_name=by_service(db,d,preview)
    assert set(by_name)=={"order","config"}
    order_case=by_name["order"]; config_case=by_name["config"]
    h,=order_case.analysis.hypotheses
    assert h.evidence_strength=="moderate" and h.rule_key=="H_DB_POOL" and order_case.candidate.severity=="critical"
    conflict,=h.conflicts
    assert conflict.evidence.anchor.external_event_key=="db-opposite"
    conf,=config_case.analysis.hypotheses
    assert conf.rule_key=="H_CONFIG_CHANGE" and conf.evidence_strength=="moderate"
    change,=tuple(l for l in conf.supports if l.evidence.kind=="raw")
    assert change.evidence.anchor.external_event_key=="config-prior" and "change_ref" in change.rationale
    audit(preview); untouched(db,before)
    print("Accepted imported variant:",len(records),"raw events; pool strong->",
          h.evidence_strength,"while episode",order_case.candidate.severity,
          "; exact config change ->",conf.evidence_strength)
    assert any(a.recommendation_key=="review_conflicting_reports" for a in order_case.recommendations)
    assert config_case.recommendations[-1].recommendation_key=="evaluate_approved_rollback"


def test_empty_snapshot_no_filler_or_writes(db):
    d=Catalog(db).create_dataset({"dataset_key":"g33-empty","name":"Empty"}).row["id"]
    before=counts(db)
    r=preview_investigations(db,d,detected_at=CLOCK)
    assert r.investigations==() and r.correlation.candidates==()
    untouched(db,before)
