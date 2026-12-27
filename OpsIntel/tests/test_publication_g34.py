"""G3.4 actual accepted telemetry -> immutable publication, no human command API."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace

import pytest
from sqlalchemy import select, func

from app.application.analysis import Analysis
from app.application import analysis as am
from app.application.catalog import Catalog
from app.application.demo import Demo
from app.domain.ingestion import validation as v
from app.persistence import schema as s, publication as p
from test_resolution_g23 import setup
from test_ingestion_g24 import send, rev, current
from test_catalog_g23 import choose, code

E = datetime(2026,1,15,12,tzinfo=timezone.utc)
DERIVED = (s.detected_signals,s.signal_evidence,s.incidents,s.incident_revisions,s.incident_evidence,
           s.cause_hypotheses,s.hypothesis_evidence,s.recommendations,s.recommendation_evidence,s.lifecycle_events)


def record(key,kind,t,data,service="order"):
    return {"external_event_key":key,"service_key":service,"kind":kind,
            "event_at":v.utc_text(E+timedelta(minutes=t)),"data":data}


def ratio(t,n=20,key=None):
    return record(key or f"error-{t}","metric",t,{"metric_key":"error_rate","representation":"count_ratio",
        "window_start":v.utc_text(E+timedelta(minutes=t-1)),"numerator_count":n,"denominator_count":100})


def cpu(t,n=90):
    return record(f"cpu-{t}","metric",t,{"metric_key":"cpu_usage","representation":"gauge","scalar_value":n})


def fault(t,code="DB_POOL_EXHAUSTED",target="db",key=None):
    return record(key or f"log-{t}-{code}","log",t,{"level":"error","message":"Source reports fault","error_code":code,
        "context":{"dependency":target}})


def push(db,d,records,key):
    r=send(db,d,records,key=key)
    assert r.status=="accepted",r
    return r


def run(db,d,**kwargs):
    r=Analysis(db).run(d,expected_input_revision=rev(db,d),**kwargs)
    assert r.status=="succeeded",r.row
    return r


def all_derived(db):
    return {t.name:current(db,t) for t in DERIVED}


def resolved_fixture(db,incident_id):
    # Lifecycle fixture uses exact observed revision and immutable cutoff;
    # human command implementation is deliberately not introduced at G3.4.
    from datetime import datetime, timezone
    with db.transaction(write=True) as session:
        i=session.execute(select(s.incidents).where(s.incidents.c.id==incident_id)).mappings().one()
        r=session.execute(select(s.incident_revisions).where(s.incident_revisions.c.incident_id==incident_id)
                          .order_by(s.incident_revisions.c.revision_no.desc()).limit(1)).mappings().one()
        now=datetime.now(timezone.utc)
        session.execute(s.incidents.update().where(s.incidents.c.id==incident_id).values(
            status="resolved",resolved_at=now,lifecycle_version=2))
        p.insert(session,s.lifecycle_events,dataset_id=i["dataset_id"],service_id=i["service_id"],incident_id=incident_id,
                 action="resolved",from_status="open",to_status="resolved",sequence_no=2,occurred_at=now,
                 note="Verified fixture resolution",command_key=f"resolve-{incident_id}",observed_revision_id=r["id"])
        return r


def test_ie13_publish_and_reuse(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base")
    result=run(db,d)
    assert result.row["result_summary"]["incidents_created"]==1
    before=all_derived(db)
    assert len(before["incidents"])==len(before["incident_revisions"])==len(before["lifecycle_events"])==1
    i=before["incidents"][0]; r=before["incident_revisions"][0]; l=before["lifecycle_events"][0]
    assert (l["observed_revision_id"],l["sequence_no"],l["occurred_at"])==(r["id"],1,i["opened_at"])
    assert r["started_at"]==E and r["first_detected_at"]==i["opened_at"] and i["opened_at"]>E
    assert before["cause_hypotheses"][0]["rule_key"]=="H_DB_POOL"
    assert run(db,d).replayed
    assert all_derived(db)==before
    assert len(current(db,s.analysis_runs))==1


def test_late_earlier_identity_and_material_revision(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base")
    run(db,d); before=current(db,s.incidents)[0]
    push(db,d,[fault(-2)],"late")
    result=run(db,d)
    assert result.row["result_summary"]["incidents_updated"]==1
    assert current(db,s.incidents)==[before]
    rr=current(db,s.incident_revisions)
    assert [r["revision_no"] for r in rr]==[1,2]
    assert rr[-1]["started_at"]==E-timedelta(minutes=2)
    assert rr[0]["first_detected_at"]==rr[1]["first_detected_at"]
    assert len(current(db,s.lifecycle_events))==1


def test_resolution_cutoff_and_continuing_recurrence(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base")
    run(db,d); old=current(db,s.incidents)[0]
    reviewed=resolved_fixture(db,old["id"])
    # Same input but changed lifecycle guard must perform fresh attempt.
    a=run(db,d)
    assert not a.replayed and a.row["attempt_no"]==2
    assert len(current(db,s.incidents))==1
    push(db,d,[fault(-1)],"old-late")
    run(db,d)
    assert len(current(db,s.incidents))==1
    assert current(db,s.incidents)[0]["status"]=="resolved"
    assert current(db,s.lifecycle_events)[-1]["observed_revision_id"]==reviewed["id"]
    # One new metric relying solely on pre-cutoff confirming sample cannot
    # independently qualify this continuing cluster.
    push(db,d,[ratio(2)],"single")
    run(db,d)
    assert len(current(db,s.incidents))==1
    push(db,d,[ratio(3),fault(3)],"fresh")
    run(db,d)
    cases=current(db,s.incidents)
    assert len(cases)==2 and cases[0]["status"]=="resolved" and cases[1]["status"]=="open"
    assert cases[0]["episode_key"]!=cases[1]["episode_key"]
    r=[r for r in current(db,s.incident_revisions) if r["incident_id"]==cases[1]["id"]][0]
    assert r["started_at"]>reviewed["last_evidence_at"]
    prior=all_derived(db)
    assert run(db,d).replayed and all_derived(db)==prior
    push(db,d,[fault(4),ratio(4)],"continued")
    run(db,d)
    assert len(current(db,s.incidents))==2
    assert len(current(db,s.lifecycle_events))==3


def test_stale_input_and_retry(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(0),cpu(1)],"base")
    run(db,d); before=all_derived(db)
    push(db,d,[cpu(2)],"next")
    engine=Analysis(db)
    a=engine.admit(d,expected_input_revision=rev(db,d))
    push(db,d,[cpu(3)],"concurrent")
    result=engine.execute(a)
    assert result.status=="failed" and result.row["error_summary"]["code"]=="analysis_state_changed"
    assert all_derived(db)==before
    run(db,d)
    assert len(current(db,s.incidents))==1


def test_atomic_failure_injection_and_same_fingerprint_retry(db,setup,monkeypatch):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base")
    before=all_derived(db)
    original=p.publish_case
    def failure(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError("injected after revision/lifecycle writes")
    monkeypatch.setattr(p,"publish_case",failure)
    r=Analysis(db).run(d,expected_input_revision=rev(db,d))
    assert r.status=="failed" and all_derived(db)==before
    assert r.row["error_summary"]=={"code":"analysis_failed","retryable":True}
    monkeypatch.setattr(p,"publish_case",original)
    retry=run(db,d)
    assert retry.row["request_fingerprint"]==r.row["request_fingerprint"] and retry.row["attempt_no"]==2
    assert len(current(db,s.lifecycle_events))==1


def test_admission_busy_recovery_no_data_and_limits(db,setup,monkeypatch):
    _,d,_,service,*_=setup
    engine=Analysis(db)
    a=engine.admit(d,expected_input_revision=rev(db,d))
    b=engine.admit(d,expected_input_revision=rev(db,d))
    assert b.replayed and b.run_id==a.run_id
    code("analysis_busy",engine.admit,d,service_id=service,expected_input_revision=rev(db,d))
    assert engine.recover_interrupted()==(a.run_id,)
    assert engine.get(d,a.run_id)["error_summary"]["code"]=="interrupted"
    empty=run(db,d)
    assert empty.row["attempt_no"]==2 and empty.row["result_summary"]["no_data"]
    assert empty.row["range_to"]-empty.row["range_from"]==timedelta(microseconds=1)
    assert not any(all_derived(db).values())
    push(db,d,[cpu(0),cpu(1)],"base")
    monkeypatch.setattr(am.detector_inputs,"PER_SERVICE_LIMIT",1)
    code("analysis_limit_exceeded",engine.admit,d,expected_input_revision=rev(db,d))
    assert len(current(db,s.analysis_runs))==2


def test_ie21_canonical_published_evidence(db):
    demo=Demo(db).create({"dataset_key":"g34-demo","scenario":"operations_incident_v1","seed":42})
    choose(Catalog(db),demo.dataset_id,0)
    result=run(db,demo.dataset_id)
    summary=result.row["result_summary"]
    assert summary["raw_events"]==37448 and summary["incidents_created"]==3
    rr=current(db,s.incident_revisions)
    assert {r["severity"] for r in rr}=={"critical","medium","low"}
    h,=current(db,s.cause_hypotheses)
    assert (h["rule_key"],h["evidence_strength"])==("H_DB_POOL","strong")
    evidence={r["id"]:r for r in current(db,s.incident_evidence)}
    hyp={r["id"]:r for r in current(db,s.cause_hypotheses)}
    rec={r["id"]:r for r in current(db,s.recommendations)}
    for table,parents,parent_key in ((s.hypothesis_evidence,hyp,"hypothesis_id"),(s.recommendation_evidence,rec,"recommendation_id")):
        linked=set()
        for l in current(db,table):
            a,b=parents[l[parent_key]],evidence[l["incident_evidence_id"]]
            assert a["incident_revision_id"]==b["incident_revision_id"]==l["incident_revision_id"]
            linked.add(a["id"])
        assert linked==set(parents)
    assert len(current(db,s.lifecycle_events))==3
    assert run(db,demo.dataset_id).replayed
    print("Canonical publication:",summary)


def test_ie14_late_intervening_cpu_withdraws_then_requalifies(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(0),cpu(2)],"base"); run(db,d)
    i=current(db,s.incidents)[0]
    prior=current(db,s.incident_revisions)[0]
    # A late, healthy intermediate gauge breaks consecutive confirmation.
    push(db,d,[cpu(1,10)],"late"); run(db,d)
    latest=current(db,s.incident_revisions)[-1]
    assert latest["qualification_state"]=="no_longer_qualifies"
    assert latest["investigation_state"]=="insufficient_evidence" and latest["severity"]==prior["severity"]
    assert current(db,s.incidents)==[i]
    links=[e for e in current(db,s.incident_evidence) if e["incident_revision_id"]==latest["id"]]
    assert links and all(e["signal_id"] is None and e["relationship"]=="context" for e in links)
    assert not [h for h in current(db,s.cause_hypotheses) if h["incident_revision_id"]==latest["id"]]
    assert run(db,d).replayed
    push(db,d,[cpu(3)],"requalified"); run(db,d)
    assert current(db,s.incident_revisions)[-1]["qualification_state"]=="qualified"
    assert len(current(db,s.incidents))==len(current(db,s.lifecycle_events))==1
    assert [r["revision_no"] for r in current(db,s.incident_revisions)]==[1,2,3]


def test_general_to_specific_promotion(db,setup):
    _,d,*_=setup
    push(db,d,[ratio(0),ratio(1)],"general"); run(db,d)
    before=current(db,s.incidents)[0]
    push(db,d,[fault(0)],"diagnostic"); run(db,d)
    assert current(db,s.incidents)==[before]
    rr=current(db,s.incident_revisions)
    assert len(rr)==2 and rr[0]["investigation_state"]=="insufficient_evidence" and rr[1]["investigation_state"]=="supported"
    assert len(current(db,s.lifecycle_events))==1


def test_ie16_late_bridge_merging_two_cases_conflicts(db,setup):
    _,d,*_=setup
    # Repeated recognized same-target episodes with no common primary anchors.
    push(db,d,[fault(t) for t in (0,1,2,32,33,34)],"separate"); run(db,d)
    assert len(current(db,s.incidents))==2
    before=all_derived(db)
    # 15-minute inclusive primary continuity joins formerly separate cores.
    push(db,d,[fault(17),fault(18)],"bridge")
    result=run(db,d)
    summary=result.row["result_summary"]
    assert summary["reconciliation_conflict"] and summary["conflict_incident_count"]==2
    assert summary["coverage_errors"]==["reconciliation_conflict"]
    assert summary["incidents_created"]==summary["incidents_updated"]==0
    after=all_derived(db)
    for table in DERIVED[2:]:
        assert before[table.name]==after[table.name]
    assert len(after["detected_signals"])>len(before["detected_signals"])


def test_unrelated_new_data_reuses_immutable_signals_and_revision(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base"); run(db,d)
    before=all_derived(db)
    push(db,d,[record("unrelated","log",100,{"level":"info","message":"unrelated"})],"irrelevant")
    r=run(db,d)
    assert r.row["result_summary"]["signals_reused"]==len(before["detected_signals"])
    assert r.row["result_summary"]["incidents_unchanged"]==1 and all_derived(db)==before


def test_scope_guard_and_lifecycle_change_during_compute(db,setup,monkeypatch):
    _,d,_,service,*_=setup
    push(db,d,[cpu(0),cpu(1)],"base"); run(db,d)
    old=current(db,s.incidents)[0]
    push(db,d,[cpu(2)],"new")
    engine=Analysis(db)
    original=engine._compute
    def compute(*args,**kwargs):
        plan=original(*args,**kwargs)
        resolved_fixture(db,old["id"])
        return plan
    monkeypatch.setattr(engine,"_compute",compute)
    before=current(db,s.incident_revisions)
    r=engine.run(d,expected_input_revision=rev(db,d),service_id=service)
    assert r.status=="failed" and r.row["error_summary"]["code"]=="analysis_state_changed"
    assert current(db,s.incident_revisions)==before
    assert current(db,s.incidents)[0]["status"]=="resolved"
    assert len(current(db,s.lifecycle_events))==2


def test_dispatch_failure_and_interrupted_running_recovery(db,setup):
    _,d,*_=setup
    engine=Analysis(db)
    a=engine.admit(d,expected_input_revision=rev(db,d))
    r=engine.fail(a.run_id,"dispatch_failed")
    assert r.status=="failed" and r.row["started_at"] is None
    b=engine.admit(d,expected_input_revision=rev(db,d))
    with db.transaction(write=True) as session:
        session.execute(s.analysis_runs.update().where(s.analysis_runs.c.id==b.run_id)
                        .values(status="running",started_at=datetime.now(timezone.utc)))
    assert engine.recover_interrupted()==(b.run_id,)
    assert engine.get(d,b.run_id)["error_summary"]["code"]=="interrupted"
    assert engine.recover_interrupted()==()
    assert run(db,d).row["attempt_no"]==3


def test_scoped_publication_no_other_service_mutation(db,setup):
    c,d,source,service,defs,_=setup
    from test_catalog_g23 import stream_body
    other=c.register_service(d,{"service_key":"other","display_name":"Other"}).row["id"]
    c.register_stream(d,stream_body(other,defs["cpu_usage"],source,"gauge"))
    push(db,d,[cpu(0),cpu(1),record("other-0","metric",0,{"metric_key":"cpu_usage","representation":"gauge","scalar_value":90},service="other"),
               record("other-1","metric",1,{"metric_key":"cpu_usage","representation":"gauge","scalar_value":90},service="other")],"both")
    one=run(db,d,service_id=service)
    assert one.row["result_summary"]["raw_events"]==2
    assert {i["service_id"] for i in current(db,s.incidents)}=={service}
    two=run(db,d)
    assert two.row["result_summary"]["incidents_created"]==1 and two.row["result_summary"]["incidents_unchanged"]==1
    assert {i["service_id"] for i in current(db,s.incidents)}=={service,other}
    # A later applicable dataset-wide success conservatively invalidates old
    # service-only reuse even if the underlying content stayed identical.
    three=run(db,d,service_id=service)
    assert not three.replayed and three.row["attempt_no"]==2
    assert len(current(db,s.incident_revisions))==2


def test_clocks_and_stale_expected_revision(db,setup):
    _,d,*_=setup
    engine=Analysis(db)
    code("analysis_state_changed",engine.admit,d,expected_input_revision=rev(db,d)-1)
    run(db,d)
    frozen=Analysis(db,clock=lambda:E)
    code("clock_order_conflict",frozen.admit,d,expected_input_revision=rev(db,d),service_id=setup[3])
    assert len(current(db,s.analysis_runs))==1


def test_fresh_cross_cutoff_confirmation_not_reused_for_hypothesis(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base")
    run(db,d); old=current(db,s.incidents)[0]; reviewed=resolved_fixture(db,old["id"])
    # Fresh specific report + independently eligible threshold candidate can
    # qualify Q4; pre-cutoff confirming sample cannot raise severity or strength.
    push(db,d,[ratio(2),fault(2)],"fresh")
    r=run(db,d); cases=current(db,s.incidents)
    assert len(cases)==2, r.row
    rr=[x for x in current(db,s.incident_revisions) if x["incident_id"]==cases[-1]["id"]]
    assert rr[0]["severity"]=="medium"
    h=[x for x in current(db,s.cause_hypotheses) if x["incident_revision_id"]==rr[0]["id"]]
    assert h[0]["evidence_strength"]=="weak"
    ids={x["signal_id"] for x in current(db,s.incident_evidence) if x["incident_revision_id"]==rr[0]["id"] and x["signal_id"]}
    sigs=[x for x in current(db,s.detected_signals) if x["id"] in ids]
    assert all(x["event_at"]>reviewed["last_evidence_at"] for x in sigs)
    assert any(x["signal_type"]=="metric_threshold_candidate" for x in sigs)
    assert not any(x["role"]=="support" for x in current(db,s.signal_evidence) if x["signal_id"] in ids)


def test_multiple_resolution_cutoffs_no_duplicate_recurrence(db,setup):
    _,d,*_=setup
    push(db,d,[fault(0),ratio(0),ratio(1)],"base"); run(db,d)
    i=current(db,s.incidents)[0]; first_cutoff=resolved_fixture(db,i["id"])
    push(db,d,[fault(2),ratio(2),ratio(3)],"recurrence"); run(db,d)
    two=current(db,s.incidents); assert len(two)==2
    second_cutoff=resolved_fixture(db,two[1]["id"])
    push(db,d,[fault(4),ratio(4),ratio(5)],"third"); run(db,d)
    three=current(db,s.incidents)
    assert len(three)==3 and [x["status"] for x in three]==["resolved","resolved","open"]
    rr=current(db,s.incident_revisions)
    sigs={x["id"]:x for x in current(db,s.detected_signals)}
    evidence=current(db,s.incident_evidence)
    latest=[max((r for r in rr if r["incident_id"]==i["id"]),key=lambda r:r["revision_no"]) for i in three]
    memberships=[{sigs[x["signal_id"]]["anchor_event_id"] for x in evidence
                    if x["incident_revision_id"]==r["id"] and x["relationship"]=="symptom" and x["signal_id"]} for r in latest]
    assert len(set.union(*memberships))==sum(map(len,memberships))
    assert latest[1]["started_at"]>first_cutoff["last_evidence_at"]
    assert latest[2]["started_at"]>second_cutoff["last_evidence_at"]
    push(db,d,[fault(6),ratio(6)],"more"); run(db,d)
    assert len(current(db,s.incidents))==3 and len(current(db,s.lifecycle_events))==5


def test_input_mutation_after_compute_rolls_back_publication(db,setup,monkeypatch):
    _,d,*_=setup
    push(db,d,[cpu(0),cpu(1)],"base"); run(db,d)
    before=all_derived(db)
    push(db,d,[cpu(2)],"requested")
    engine=Analysis(db)
    original=engine._compute
    def compute(*args,**kwargs):
        plan=original(*args,**kwargs)
        push(db,d,[cpu(3)],"concurrent")
        return plan
    monkeypatch.setattr(engine,"_compute",compute)
    r=engine.run(d,expected_input_revision=rev(db,d))
    assert r.status=="failed" and r.row["error_summary"]["code"]=="analysis_state_changed"
    assert all_derived(db)==before and len(current(db,s.telemetry_events))==4
    run(db,d)
    assert len(current(db,s.incidents))==1


def test_late_baseline_immutable_signal_version(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(t,20) for t in range(-20,0,2)]+[cpu(0),cpu(1)],"base")
    run(db,d)
    old_sig=current(db,s.detected_signals)
    old_inc=current(db,s.incidents)
    push(db,d,[cpu(-1,25)],"late")
    run(db,d)
    new_sig=current(db,s.detected_signals)
    assert new_sig[:len(old_sig)]==old_sig
    assert any(new["anchor_event_id"]==old["anchor_event_id"] and new["signal_fingerprint"]!=old["signal_fingerprint"]
               for new in new_sig[len(old_sig):] for old in old_sig)
    assert current(db,s.incidents)==old_inc and len(current(db,s.incident_revisions))==2


def test_disjoint_historical_and_separate_recurrence(db,setup):
    _,d,*_=setup
    push(db,d,[fault(t) for t in (0,1,2)],"base")
    run(db,d); old=current(db,s.incidents)[0]; reviewed=resolved_fixture(db,old["id"])
    push(db,d,[fault(t) for t in (-40,-39,-38,40,41,42)],"separate")
    run(db,d); cases=current(db,s.incidents)
    assert len(cases)==3 and cases[0]["status"]=="resolved"
    rr=current(db,s.incident_revisions)
    historical=next(r for r in rr if r["incident_id"]!=old["id"] and r["last_evidence_at"]<reviewed["last_evidence_at"])
    newer=next(r for r in rr if r["incident_id"]!=old["id"] and r["started_at"]>reviewed["last_evidence_at"])
    assert "Delayed detection" in historical["limitations"]
    assert "recurrent condition" in newer["limitations"]
    assert run(db,d).replayed
