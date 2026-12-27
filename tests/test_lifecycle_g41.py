"""LC-01–11 and LC-API application contract, on actual G3 publications.

HTTP/UI integration remains G4.4/G5. No synthetic derived incident fixtures
except deliberate integrity/failure-injection tests.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event

import pytest
from sqlalchemy import select, text, event as sa_event
from sqlalchemy.exc import IntegrityError

from app.application.analysis import Analysis
from app.application.catalog import Catalog
from app.application.lifecycle import Lifecycle, LifecycleConflict
from app.domain.ingestion.validation import ContractError, MAX_I64
from app.persistence import schema as s, publication as p
from test_catalog_g23 import choose, stream_body
from test_ingestion_g24 import rev, current
from test_publication_g34 import push, run, ratio, fault, cpu, record, all_derived
from test_resolution_g23 import setup


def body(snapshot, action, key="intent", note=None):
    return {"action": action, "command_key": key,
            "expected_lifecycle_version": str(snapshot.incident["lifecycle_version"]),
            "observed_revision_id": str(snapshot.latest_revision["id"]), "note": note}


def warning_codes(snapshot):
    return {w.code for w in snapshot.freshness.warnings}


def state(db):
    tables = (s.incidents, s.incident_revisions, s.lifecycle_events, s.analysis_runs,
              s.datasets, s.local_settings, s.telemetry_events, s.detected_signals,
              s.signal_evidence, s.incident_evidence, s.cause_hypotheses, s.hypothesis_evidence,
              s.recommendations, s.recommendation_evidence)
    return {t.name: current(db, t) for t in tables}


def rejects(db, code, fn, *args, **kwargs):
    before = state(db)
    with pytest.raises(ContractError) as e:
        fn(*args, **kwargs)
    assert e.value.code == code
    assert state(db) == before
    return e.value


@pytest.fixture
def published(db, setup):
    _, d, *_ = setup
    push(db, d, [fault(0), ratio(0), ratio(1)], "base")
    run(db, d)
    lifecycle = Lifecycle(db)
    i, = current(db, s.incidents)
    snapshot = lifecycle.get(d, i["id"])
    return d, i["id"], lifecycle, snapshot


def test_lc01_lc02_lc03_explicit_ack_start_resolve_and_original_replay(db, published):
    d, i, life, snap = published
    at = snap.incident["opened_at"]
    opened, = life.history(d, i)
    assert opened["action"] == "opened" and opened["observed_revision_id"] == snap.latest_revision["id"]
    assert snap.incident["lifecycle_version"] == opened["sequence_no"] == 1
    assert snap.valid_actions == ("acknowledge", "start", "resolve")
    assert snap.freshness.status == "current"
    raw_and_derived = state(db)
    ticks = iter([at + timedelta(seconds=n) for n in (1, 2, 3)])
    life = Lifecycle(db, clock=lambda: next(ticks))
    ack_body = body(snap, "acknowledge", "Ack", "  operator reviewed \n")
    ack = life.command(d, i, ack_body)
    assert not ack.replayed and ack.event["note"] == "operator reviewed"
    assert ack.event["action"] == "acknowledged" and ack.event["from_status"] == ack.event["to_status"] == "open"
    assert ack.current_snapshot.incident["acknowledged_at"] == ack.event["occurred_at"] == at + timedelta(seconds=1)
    assert ack.current_snapshot.valid_actions == ("start", "resolve")
    start_body = body(ack.current_snapshot, "start", "Start")
    started = life.command(d, i, start_body)
    assert started.event["action"] == "started" and started.current_snapshot.incident["status"] == "in_progress"
    assert started.current_snapshot.incident["acknowledged_at"] == ack.event["occurred_at"]
    assert started.current_snapshot.valid_actions == ("resolve",)
    resolution = life.command(d, i, body(started.current_snapshot, "resolve", "Resolve", "  Reviewed, closing.  "))
    final = resolution.current_snapshot
    assert final.incident["status"] == "resolved" and final.incident["resolved_at"] == at + timedelta(seconds=3)
    assert final.valid_actions == () and final.incident["lifecycle_version"] == 4
    assert resolution.event["note"] == "Reviewed, closing."
    assert [e["sequence_no"] for e in life.history(d, i)] == [1,2,3,4]
    # Exact normalized retries after terminal status, with no remaining clock ticks.
    before = state(db)
    replay = life.command(d, i, ack_body | {"note": "operator reviewed"})
    assert replay.replayed and replay.event == ack.event and replay.current_snapshot == final
    replay = life.command(d, i, start_body | {"note": " \n "})
    assert replay.replayed and replay.event == started.event and replay.current_snapshot == final
    assert state(db) == before
    for t in raw_and_derived:
        if t not in ("incidents", "lifecycle_events"):
            assert raw_and_derived[t] == before[t], t
    print("LC-01/02/03/05 actual event IDs, sequences, actions:",
          [(e["id"], e["sequence_no"], e["action"], e["observed_revision_id"]) for e in life.history(d,i)])


@pytest.mark.parametrize("action,status,has_ack", [("start","in_progress",True),("resolve","resolved",False)])
def test_lc02_lc03_direct_start_or_resolve_does_not_invent_actions(db,published,action,status,has_ack):
    d,i,life,snap = published
    r = life.command(d,i,body(snap,action,note="review" if action=="resolve" else None))
    updated = r.current_snapshot.incident
    assert updated["status"] == status and updated["lifecycle_version"] == 2
    assert len(life.history(d,i)) == 2 and (updated["acknowledged_at"] is not None) == has_ack
    assert updated["acknowledged_at"] == (r.event["occurred_at"] if has_ack else None)
    assert updated["resolved_at"] == (r.event["occurred_at"] if action=="resolve" else None)
    if action == "start":
        r2 = life.command(d,i,body(r.current_snapshot,"resolve","end","reviewed"))
        assert r2.current_snapshot.incident["acknowledged_at"] == r.event["occurred_at"]


@pytest.mark.parametrize("patch", [
    {"action":"opened"}, {"action":"reopen"}, {"action":"resolved"}, {"action":True},
    {"expected_lifecycle_version":"0"}, {"expected_lifecycle_version":"01"},
    {"expected_lifecycle_version":1}, {"expected_lifecycle_version":True},
    {"expected_lifecycle_version":str(MAX_I64+1)}, {"observed_revision_id":"0"},
    {"observed_revision_id":"01"}, {"observed_revision_id":1},
    {"observed_revision_id":"-1"}, {"observed_revision_id":str(MAX_I64+1)},
    {"command_key":""}, {"command_key":" key"}, {"command_key":"key "}, {"command_key":"x"*129},
    {"command_key":"bad\x00key"}, {"command_key":1}, {"command_key":"\ud800"},
    {"note":"x"*2001}, {"note":42}, {"note":"bad\x00note"},
    {"action":"resolve","note":None}, {"action":"resolve","note":" \n "},
    {"service_id":"1"}, {"status":"resolved"}, {"occurred_at":"2026-01-01T00:00:00Z"},
])
def test_lc04_reject_invalid_shape_notes_keys_versions(db,published,patch):
    d,i,life,snap = published
    rejects(db,"invalid_input",life.command,d,i,body(snap,"acknowledge") | patch)


@pytest.mark.parametrize("field", ["action","expected_lifecycle_version","observed_revision_id","command_key"])
def test_lc04_missing_required_field(db,published,field):
    d,i,life,snap=published
    payload=body(snap,"acknowledge")
    del payload[field]
    rejects(db,"invalid_input",life.command,d,i,payload)


def test_lc04_boundaries_and_case_sensitive_keys(db,published):
    d,i,life,snap=published
    key="a"*128
    note="é"*2000
    a=life.command(d,i,body(snap,"acknowledge",key," "+note+" "))
    assert a.event["note"]==note and a.event["command_key"]==key
    b=life.command(d,i,body(a.current_snapshot,"start",key.upper(),None))
    assert b.event["command_key"]==key.upper()
    assert len(life.history(d,i))==3


def test_lc04_redundant_and_terminal_transitions(db,published):
    d,i,life,snap=published
    a=life.command(d,i,body(snap,"acknowledge"))
    rejects(db,"already_acknowledged",life.command,d,i,body(a.current_snapshot,"acknowledge","new"))
    b=life.command(d,i,body(a.current_snapshot,"start","new"))
    rejects(db,"already_acknowledged",life.command,d,i,body(b.current_snapshot,"acknowledge","newer"))
    rejects(db,"invalid_transition",life.command,d,i,body(b.current_snapshot,"start","newer"))
    c=life.command(d,i,body(b.current_snapshot,"resolve","resolve","done"))
    for action in ("acknowledge","start","resolve"):
        rejects(db,"invalid_transition",life.command,d,i,body(c.current_snapshot,action,"forbidden","review"))


def test_lc06_lc07_replay_conflict_checks_before_current_state(db,published):
    d,i,life,snap=published
    cmd=body(snap,"acknowledge","key","note")
    ack=life.command(d,i,cmd)
    push(db,d,[fault(-2)],"late"); run(db,d)
    latest=life.get(d,i)
    assert latest.latest_revision["id"]!=snap.latest_revision["id"]
    for patch in ({"action":"start"},{"note":"changed"},{"expected_lifecycle_version":"2"},
                  {"observed_revision_id":str(latest.latest_revision["id"])}):
        result=rejects(db,"command_key_conflict",life.command,d,i,cmd|patch)
        assert isinstance(result,LifecycleConflict) and result.current_snapshot==latest
    original=life.command(d,i,cmd)
    assert original.replayed and original.event==ack.event and original.current_snapshot==latest


def test_lc07_stale_lifecycle_and_stale_revision_independent(db,published):
    d,i,life,snap=published
    ack=life.command(d,i,body(snap,"acknowledge"))
    err=rejects(db,"stale_lifecycle",life.command,d,i,body(snap,"resolve","stale","done"))
    assert err.current_snapshot==ack.current_snapshot
    stale=ack.current_snapshot
    push(db,d,[fault(-2)],"late"); run(db,d)
    latest=life.get(d,i)
    assert latest.incident["lifecycle_version"]==stale.incident["lifecycle_version"]
    err=rejects(db,"stale_investigation_revision",life.command,d,i,body(stale,"resolve","stale","done"))
    assert err.current_snapshot==latest
    historical=life.get(d,i,revision_id=stale.latest_revision["id"])
    assert historical.historical_view and historical.valid_actions==()
    assert historical.viewed_revision==stale.latest_revision and historical.latest_revision==latest.latest_revision
    assert historical.incident==latest.incident
    accepted=life.command(d,i,body(latest,"resolve","fresh","reviewed latest"))
    assert accepted.event["observed_revision_id"]==latest.latest_revision["id"]


def test_lc07_scope_guard_before_replay_and_nonactive_read(db,published):
    d,i,life,snap=published
    cmd=body(snap,"acknowledge","same")
    a=life.command(d,i,cmd)
    c=Catalog(db)
    d2=c.create_dataset({"dataset_key":"another","name":"Another"}).row["id"]
    choose(c,d2,1)
    view=life.get(d,i)
    assert not view.selected_dataset and view.valid_actions==() and life.history(d,i)[-1]==a.event
    rejects(db,"active_dataset_changed",life.command,d,i,cmd)
    err=rejects(db,"not_found_in_scope",life.command,d2,i,cmd)
    assert not hasattr(err,"current_snapshot")
    rejects(db,"not_found_in_scope",life.get,d2,i)
    rejects(db,"not_found_in_scope",life.history,d2,i)
    rejects(db,"not_found_in_scope",life.command,MAX_I64,i,cmd)
    choose(c,d,2)
    assert life.command(d,i,cmd).replayed
    rejects(db,"not_found_in_scope",life.command,d,MAX_I64,cmd)
    rejects(db,"not_found_in_scope",life.command,d,i,cmd|{"observed_revision_id":str(MAX_I64)})


def test_lc07_foreign_revision_in_same_dataset_not_disclosed(db,published):
    d,i,life,snap=published
    push(db,d,[fault(t,code="UPSTREAM_TIMEOUT",target="remote") for t in (60,61,62)],"other")
    run(db,d)
    other,=[x for x in current(db,s.incidents) if x["id"]!=i]
    other_snapshot=life.get(d,other["id"])
    cmd=body(life.get(d,i),"acknowledge","same")
    life.command(d,i,cmd)
    err=rejects(db,"not_found_in_scope",life.command,d,i,cmd|{"observed_revision_id":str(other_snapshot.latest_revision["id"])})
    assert not hasattr(err,"current_snapshot")
    rejects(db,"not_found_in_scope",life.get,d,i,revision_id=other_snapshot.latest_revision["id"])
    # User-intent key is scoped by incident, not globally unique.
    second=life.command(d,other["id"],body(other_snapshot,"acknowledge","same"))
    assert not second.replayed and second.event["incident_id"]==other["id"]


@pytest.mark.parametrize("same_key", [False,True])
def test_lc08_concurrent_commands_single_commit(db,published,same_key):
    d,i,life,snap=published
    barrier=Barrier(2)
    payloads=[body(snap,"start","key"),body(snap,"start" if same_key else "resolve",
              "key" if same_key else "other", None if same_key else "done")]
    def worker(payload):
        barrier.wait(timeout=5)
        try:
            return life.command(d,i,payload)
        except ContractError as err:
            return err
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers=list(pool.map(worker,payloads))
    assert len(life.history(d,i))==2 and life.get(d,i).incident["lifecycle_version"]==2
    if same_key:
        assert sorted(a.replayed for a in answers)==[False,True]
        assert answers[0].event==answers[1].event
    else:
        success,=[e for e in answers if not isinstance(e,ContractError)]
        stale,=[e for e in answers if isinstance(e,ContractError)]
        assert not success.replayed and stale.code=="stale_lifecycle"
        assert stale.current_snapshot.incident["status"]==success.current_snapshot.incident["status"]


@pytest.mark.parametrize("after_insert",[False,True])
def test_lc08_atomic_rollback_between_cas_and_ledger_insert(db,published,monkeypatch,after_insert):
    d,i,life,snap=published
    original=p.insert
    cmd=body(snap,"resolve","atomic","review")
    def broken(session,table,**values):
        if table is s.lifecycle_events:
            # The guarded update is actually visible within this transaction.
            row=session.execute(select(s.incidents).where(s.incidents.c.id==i)).mappings().one()
            assert row["status"]=="resolved" and row["lifecycle_version"]==2
            if after_insert:
                original(session,table,**values)
            raise IntegrityError("injected",{},RuntimeError("injected"))
        return original(session,table,**values)
    monkeypatch.setattr(p,"insert",broken)
    rejects(db,"storage_conflict",life.command,d,i,cmd)
    monkeypatch.setattr(p,"insert",original)
    r=life.command(d,i,cmd)
    assert not r.replayed and len(life.history(d,i))==2


def test_lc08_analysis_computation_loses_to_real_concurrent_command(db,published,monkeypatch):
    d,i,life,snap=published
    push(db,d,[fault(-2)],"late")
    engine=Analysis(db); ready=Event(); proceed=Event()
    original=engine._compute
    def pause(*args,**kwargs):
        plan=original(*args,**kwargs)
        ready.set()
        assert proceed.wait(timeout=10)
        return plan
    monkeypatch.setattr(engine,"_compute",pause)
    prior=all_derived(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(engine.run,d,expected_input_revision=rev(db,d))
        try:
            assert ready.wait(timeout=10)
            result=life.command(d,i,body(snap,"resolve","during","reviewed current evidence"))
            assert {"new_data_not_analyzed","analysis_in_progress"}<=warning_codes(result.current_snapshot)
        finally:
            proceed.set()
        failed=future.result(timeout=15)
    assert failed.status=="failed" and failed.row["error_summary"]["code"]=="analysis_state_changed"
    after=all_derived(db)
    assert after["incidents"][0]["status"]=="resolved"
    for table in prior:
        if table not in ("incidents","lifecycle_events"):
            assert prior[table]==after[table],table
    assert len(after["lifecycle_events"])==2
    retry=run(db,d)
    assert retry.row["attempt_no"]==2
    assert life.get(d,i).incident["status"]=="resolved"


def test_lc08_analysis_publication_wins_rejected_stale_command(db,published):
    d,i,life,snap=published
    push(db,d,[fault(-2)],"late")
    # Real analysis has committed a new revision, without incrementing lifecycle.
    run(db,d)
    current_snapshot=life.get(d,i)
    assert current_snapshot.incident["lifecycle_version"]==snap.incident["lifecycle_version"]
    err=rejects(db,"stale_investigation_revision",life.command,d,i,body(snap,"start"))
    assert err.current_snapshot==current_snapshot


def test_lc09_actual_resolution_exact_cutoff_late_revision_and_recurrence(db,published):
    d,i,life,snap=published
    resolved=life.command(d,i,body(snap,"resolve","end","reviewed actual evidence"))
    cutoff=snap.latest_revision
    assert resolved.event["observed_revision_id"]==cutoff["id"]
    push(db,d,[fault(-1)],"late"); run(db,d)
    latest=life.get(d,i)
    assert latest.latest_revision["id"]!=cutoff["id"]
    assert latest.incident["status"]=="resolved" and latest.incident["resolved_at"]==resolved.event["occurred_at"]
    assert life.history(d,i)[-1]==resolved.event
    push(db,d,[ratio(2)],"single"); run(db,d)
    assert len(current(db,s.incidents))==1
    push(db,d,[ratio(3),fault(3)],"recurrence"); run(db,d)
    old,new=current(db,s.incidents)
    assert old["id"]==i and new["episode_key"]!=old["episode_key"]
    assert new["status"]=="open" and old["status"]=="resolved"
    recurrence=life.get(d,new["id"])
    assert recurrence.latest_revision["started_at"]>cutoff["last_evidence_at"]
    assert life.history(d,new["id"])[0]["action"]=="opened"
    assert life.command(d,i,body(snap,"resolve","end","reviewed actual evidence")).event==resolved.event
    print("LC-09 resolved incident/reviewed revision/later historical revision/recurrence:",
          i,cutoff["id"],latest.latest_revision["id"],new["id"])


@pytest.mark.parametrize("clock_value", ["regress","naive","invalid"])
def test_lc10_clock_rejection_no_mutation(db,published,clock_value):
    d,i,life,snap=published
    at=snap.latest_revision["generated_at"]
    clock={"regress":at-timedelta(microseconds=1),"naive":at.replace(tzinfo=None),"invalid":"not a datetime"}[clock_value]
    rejects(db,"clock_order_conflict",Lifecycle(db,clock=lambda:clock).command,d,i,body(snap,"acknowledge"))


def test_lc10_equal_clock_and_revision_tie_uses_sequence(db,published):
    d,i,_,snap=published
    at=snap.latest_revision["generated_at"]
    life=Lifecycle(db,clock=lambda:at)
    a=life.command(d,i,body(snap,"acknowledge","a"))
    b=life.command(d,i,body(a.current_snapshot,"start","b"))
    c=life.command(d,i,body(b.current_snapshot,"resolve","c","done"))
    hist=life.history(d,i)
    assert {e["occurred_at"] for e in hist}=={at}
    assert [e["sequence_no"] for e in hist]==[1,2,3,4]
    assert c.current_snapshot.incident["opened_at"]==c.current_snapshot.incident["resolved_at"]


def test_lc10_clock_after_later_analysis_revision_not_only_opened(db,published):
    d,i,life,snap=published
    push(db,d,[fault(-2)],"late"); run(db,d)
    latest=life.get(d,i)
    assert latest.latest_revision["generated_at"]>snap.latest_revision["generated_at"]
    rejects(db,"clock_order_conflict",Lifecycle(db,clock=lambda:snap.incident["opened_at"]).command,
            d,i,body(latest,"acknowledge"))


def test_lc11_qualification_withdrawal_is_not_auto_resolution(db,setup):
    _,d,*_=setup
    push(db,d,[cpu(0),cpu(2)],"cpu"); run(db,d)
    i=current(db,s.incidents)[0]["id"]; life=Lifecycle(db)
    snap=life.get(d,i)
    assert snap.latest_revision["qualification_state"]=="qualified"
    assert snap.latest_revision["investigation_state"]=="insufficient_evidence"
    assert snap.freshness.status=="current" and "cause_insufficient" in warning_codes(snap)
    push(db,d,[cpu(1,10)],"late"); run(db,d)
    latest=life.get(d,i)
    assert latest.incident==snap.incident and latest.latest_revision["severity"]==snap.latest_revision["severity"]
    assert latest.latest_revision["qualification_state"]=="no_longer_qualifies"
    assert latest.freshness.status=="needs_review" and "qualification_withdrawn" in warning_codes(latest)
    assert latest.valid_actions==("acknowledge","start","resolve")
    rejects(db,"stale_investigation_revision",life.command,d,i,body(snap,"resolve","old","done"))
    result=life.command(d,i,body(latest,"resolve","new","Disposition after review of withdrawn qualification"))
    assert result.current_snapshot.incident["status"]=="resolved"
    assert result.event["observed_revision_id"]==latest.latest_revision["id"]


def test_lc11_critical_insufficient_cause_and_new_data_warning(db,setup):
    _,d,*_=setup
    push(db,d,[ratio(0),ratio(1)],"general"); run(db,d)
    life=Lifecycle(db); i=current(db,s.incidents)[0]["id"]
    snap=life.get(d,i)
    assert snap.latest_revision["severity"]=="critical"
    assert snap.latest_revision["qualification_state"]=="qualified"
    assert snap.latest_revision["investigation_state"]=="insufficient_evidence"
    assert snap.freshness.status=="current"
    push(db,d,[record("other","log",100,{"level":"info","message":"no effect"})],"new")
    stale=life.get(d,i)
    assert stale.freshness.status=="needs_refresh" and "new_data_not_analyzed" in warning_codes(stale)
    assert stale.latest_revision==snap.latest_revision
    result=life.command(d,i,body(stale,"resolve","done","Resolving based on reviewed revision"))
    assert result.current_snapshot.freshness.status=="needs_refresh"
    assert result.event["observed_revision_id"]==snap.latest_revision["id"]


def test_lc11_current_coverage_even_if_material_revision_unchanged(db,published):
    d,i,life,snap=published
    push(db,d,[record("other","log",100,{"level":"info","message":"no effect"})],"new")
    assert life.get(d,i).freshness.status=="needs_refresh"
    result=run(db,d)
    latest=life.get(d,i)
    assert latest.latest_revision==snap.latest_revision
    assert latest.freshness.status=="current" and latest.freshness.latest_success_run_id==result.run_id
    assert latest.freshness.analyzed_input_revision==rev(db,d)
    # Changing lifecycle guard permits a new run at identical input revision.
    life.command(d,i,body(latest,"acknowledge"))
    engine=Analysis(db)
    admitted=engine.admit(d,expected_input_revision=rev(db,d))
    engine.fail(admitted.run_id,"dispatch_failed")
    view=life.get(d,i)
    assert view.freshness.status=="current" and "last_analysis_failed" in warning_codes(view)
    assert view.freshness.latest_success_run_id==result.run_id


def test_lc11_reconciliation_conflict_visible_and_disposition_allowed(db,setup):
    _,d,*_=setup
    push(db,d,[fault(t) for t in (0,1,2,32,33,34)],"separate"); run(db,d)
    ids=[i["id"] for i in current(db,s.incidents)]
    life=Lifecycle(db)
    push(db,d,[fault(17),fault(18)],"bridge"); r=run(db,d)
    assert r.row["result_summary"]["reconciliation_conflict"]
    for i in ids:
        snap=life.get(d,i)
        assert snap.freshness.status=="needs_review" and "reconciliation_conflict" in warning_codes(snap)
        assert snap.valid_actions==("acknowledge","start","resolve")
    done=life.command(d,ids[0],body(life.get(d,ids[0]),"resolve","review","Manual disposition of disputed identity"))
    assert done.current_snapshot.freshness.status=="needs_review"
    assert life.get(d,ids[1]).incident["status"]=="open"


def test_read_only_and_preserve_storage_integrity(db,published):
    d,i,life,snap=published
    before=state(db)
    statements=[]
    def capture(conn,cursor,statement,params,context,executemany):
        statements.append(statement.lstrip().upper())
    sa_event.listen(db._engine,"before_cursor_execute",capture)
    try:
        assert life.get(d,i)==snap
        assert life.history(d,i)[0]["action"]=="opened"
        life.get(d,i,revision_id=snap.latest_revision["id"])
    finally:
        sa_event.remove(db._engine,"before_cursor_execute",capture)
    assert not any(stmt.startswith(("INSERT","UPDATE","DELETE","REPLACE")) for stmt in statements)
    assert state(db)==before
    with db.transaction() as session:
        assert session.execute(text("PRAGMA integrity_check")).scalar_one()=="ok"
        assert session.execute(text("PRAGMA foreign_key_check")).all()==[]


def test_lc08_same_key_concurrent_different_payload_conflicts(db,published):
    d,i,life,snap=published
    barrier=Barrier(2)
    def worker(note):
        barrier.wait(timeout=5)
        try:
            return life.command(d,i,body(snap,"resolve","one-key",note))
        except ContractError as error:
            return error
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(worker,("first note","second note")))
    result,=[x for x in outcomes if not isinstance(x,ContractError)]
    conflict,=[x for x in outcomes if isinstance(x,ContractError)]
    assert conflict.code=="command_key_conflict" and not result.replayed
    assert life.history(d,i)[-1]==result.event
    assert life.get(d,i).incident["lifecycle_version"]==2


def test_lc08_concurrent_analysis_holds_write_guard_then_command_reads_new_revision(db,published,monkeypatch):
    from threading import current_thread
    d,i,life,snap=published
    push(db,d,[fault(-2)],"late")
    publication_inside=Event(); attempted_write=Event(); release_publication=Event()
    original=p.publish_case
    def publish(*args,**kwargs):
        result=original(*args,**kwargs)
        publication_inside.set()
        assert release_publication.wait(timeout=8)
        return result
    monkeypatch.setattr(p,"publish_case",publish)
    def observe(conn,cursor,statement,params,context,executemany):
        if current_thread().name.startswith("g41-command") and statement.strip()=="BEGIN IMMEDIATE":
            attempted_write.set()
    sa_event.listen(db._engine,"before_cursor_execute",observe)
    try:
        with ThreadPoolExecutor(max_workers=1,thread_name_prefix="g41-analysis") as analysis_pool, \
                ThreadPoolExecutor(max_workers=1,thread_name_prefix="g41-command") as command_pool:
            analysis=analysis_pool.submit(Analysis(db).run,d,expected_input_revision=rev(db,d))
            try:
                assert publication_inside.wait(timeout=8)
                command=command_pool.submit(life.command,d,i,body(snap,"resolve","stale","done"))
                assert attempted_write.wait(timeout=5)
            finally:
                release_publication.set()
            assert analysis.result(timeout=10).status=="succeeded"
            with pytest.raises(LifecycleConflict) as e:
                command.result(timeout=10)
            assert e.value.code=="stale_investigation_revision"
            assert e.value.current_snapshot.latest_revision["id"]!=snap.latest_revision["id"]
            assert e.value.current_snapshot.incident["status"]=="open"
    finally:
        sa_event.remove(db._engine,"before_cursor_execute",observe)
    assert len(life.history(d,i))==1 and life.get(d,i).incident["lifecycle_version"]==1


def test_lc07_actual_other_dataset_revision_is_scoped_before_replay(db,published):
    d,i,life,snap=published
    command=body(snap,"acknowledge","same-key")
    life.command(d,i,command)
    c=Catalog(db)
    other=c.create_dataset({"dataset_key":"other-dataset","name":"Other dataset"}).row["id"]
    choose(c,other,1)
    source=c.register_source(other,{"source_key":"source","name":"Source"}).row["id"]
    service=c.register_service(other,{"service_key":"order","display_name":"Order"}).row["id"]
    definition=next(r["id"] for r in current(db,s.metric_definitions) if r["dataset_id"]==other and r["metric_key"]=="error_rate")
    c.register_stream(other,stream_body(service,definition,source,"count_ratio"))
    push(db,other,[ratio(0),ratio(1)],"base"); run(db,other)
    other_id=next(x["id"] for x in current(db,s.incidents) if x["dataset_id"]==other)
    wrong=life.get(other,other_id).latest_revision["id"]
    choose(c,d,2)
    err=rejects(db,"not_found_in_scope",life.command,d,i,command|{"observed_revision_id":str(wrong)})
    assert not hasattr(err,"current_snapshot")
    rejects(db,"not_found_in_scope",life.get,d,i,revision_id=wrong)


def test_lc01_lc03_demo_normal_publication_allows_human_lifecycle_only(db):
    from app.application.demo import Demo
    demo=Demo(db).create({"dataset_key":"g41-demo","scenario":"operations_incident_v1","seed":42})
    d=demo.dataset_id
    choose(Catalog(db),d)
    result=run(db,d)
    assert result.row["result_summary"]["raw_events"]==37448
    services={x["id"]:x["service_key"] for x in current(db,s.services)}
    cases={services[x["service_id"]]:x["id"] for x in current(db,s.incidents)}
    life=Lifecycle(db)
    snap=life.get(d,cases["order-service"])
    assert snap.latest_revision["severity"]=="critical"
    counts={t.name: current(db,t) for t in
            (s.datasets,s.telemetry_events,s.metric_observations,s.log_events,s.deployments,
             s.operational_events,s.analysis_runs,s.detected_signals,s.incident_revisions,s.incident_evidence,
             s.cause_hypotheses,s.recommendations)}
    resolved=life.command(d,cases["order-service"],body(snap,"resolve","demo-review","Operator disposition, not a recovery claim"))
    assert resolved.current_snapshot.incident["status"]=="resolved"
    assert resolved.current_snapshot.latest_revision==snap.latest_revision
    assert resolved.current_snapshot.incident["acknowledged_at"] is None
    web=life.get(d,cases["web-service"])
    started=life.command(d,cases["web-service"],body(web,"start","demo-start"))
    assert started.current_snapshot.incident["status"]=="in_progress"
    assert life.get(d,cases["payment-service"]).incident["status"]=="open"
    assert "user-service" not in cases
    for name,old in counts.items():
        assert old==current(db,s.metadata.tables[name])
    print("LC demo actual run",result.run_id,"cases",[(name,life.get(d,i).incident["status"]) for name,i in sorted(cases.items())])
