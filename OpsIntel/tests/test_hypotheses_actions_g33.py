"""G1.3 §§7–8, IE-08/09/12/21: actual detector/correlator evidence."""
from dataclasses import replace

import pytest

from app.domain.hypotheses.evidence import CandidateEvidence, HypothesisLink, signal_ref, raw_ref
from app.domain.hypotheses.engine import INSUFFICIENT, RULE_VERSION, evaluate_hypotheses
from app.domain.recommendations.engine import MAX_ACTIONS, recommend
from test_correlation_g32 import Fixture, NOW


def logs(f):
    return {l.ref.event_id:l for l in f.logs}


def evaluate(f, family=None, reverse=False, detected_at=NOW):
    r=f.run(reverse=reverse,detected_at=detected_at)
    c,=(c for c in r.qualified if family is None or c.family==family)
    analysis=evaluate_hypotheses(c,logs(f))
    actions=recommend(c,analysis)
    index=CandidateEvidence(c)
    assert analysis.evidence_identity==index.identity
    assert analysis.investigation_state==("supported" if analysis.hypotheses else "insufficient_evidence")
    assert [h.rank for h in analysis.hypotheses]==list(range(1,len(analysis.hypotheses)+1))
    assert len({h.rule_key for h in analysis.hypotheses})==len(analysis.hypotheses)
    for h in analysis.hypotheses:
        assert h.rule_version==RULE_VERSION and h.supports
        assert len({l.evidence for l in h.evidence})==len(h.evidence)
        for l in h.evidence:
            assert index.require(l.evidence)
            assert l.rationale
    for ab in analysis.abstentions:
        assert ab.reason
        assert all(index.require(l.evidence) and l.rationale for l in ab.evidence)
    assert len(actions)<=MAX_ACTIONS
    assert [a.priority for a in actions]==list(range(1,len(actions)+1))
    assert len({a.recommendation_key for a in actions})==len(actions)
    for a in actions:
        assert a.title and a.advice and a.rationale and a.evidence
        assert a.hypothesis_rule_key is None or a.hypothesis_rule_key in {h.rule_key for h in analysis.hypotheses}
        assert len({l.evidence for l in a.evidence})==len(a.evidence)
        for link in a.evidence:
            assert index.require(link.evidence) and link.rationale
    return c,analysis,actions


def repeated(f,code,ctx=None,*,trace=None):
    for t in (0,1,2):
        f.log(code,t,ctx=ctx,trace=trace)


def pressure(f,t=0,**kw):
    f.metric("db_connections",[(t+i,20) for i in range(-10,0)]+[(t,100),(t+1,100)],**kw)


def impact(f,t=0,**kw):
    f.metric("error_rate",[(t,(20,100)),(t+1,(20,100))],**kw)


def cpu(f,t=0,**kw):
    f.metric("cpu_usage",[(t,90),(t+1,90)],**kw)


def one_hypothesis(f,key,level,family=None):
    c,a,actions=evaluate(f,family)
    h,=a.hypotheses
    assert (h.rule_key,h.evidence_strength)==(key,level)
    assert h.modalities[0]=="structured_log"
    assert h.limitations and "not a probability" in h.explanation
    assert any(x.hypothesis_rule_key==key for x in actions)
    return c,h,actions


@pytest.mark.parametrize("code,key",[
    ("DB_POOL_EXHAUSTED","H_DB_POOL"),("DB_CONNECTION_TIMEOUT","H_DB_CONNECTIVITY"),
    ("DB_CONNECTION_REFUSED","H_DB_CONNECTIVITY"),("UPSTREAM_TIMEOUT","H_UPSTREAM"),
    ("UPSTREAM_UNAVAILABLE","H_UPSTREAM"),("CPU_THROTTLED","H_CPU"),("OUT_OF_MEMORY","H_MEMORY"),
])
def test_every_nonchange_rule_weak_from_repeated_direct_only(code,key):
    f=Fixture(); repeated(f,code)
    c,h,actions=one_hypothesis(f,key,"weak")
    assert h.modalities==("structured_log",)
    assert len(h.supports)==1 # repetition does not add modalities
    assert actions[0].recommendation_key=="verify_source_reports"


@pytest.mark.parametrize("code,key",[
    ("DB_POOL_EXHAUSTED","H_DB_POOL"),("DB_CONNECTION_TIMEOUT","H_DB_CONNECTIVITY"),
    ("DB_CONNECTION_REFUSED","H_DB_CONNECTIVITY"),
])
@pytest.mark.parametrize("with_pressure,with_impact,level",[
    (True,False,"moderate"),(False,True,"moderate"),(True,True,"strong"),
])
def test_db_pressure_impact_and_both(code,key,with_pressure,with_impact,level):
    f=Fixture(); f.log(code,0,ctx={"dependency":"db"})
    if with_pressure: pressure(f)
    if with_impact: impact(f)
    c,h,actions=one_hypothesis(f,key,level)
    assert h.modalities==("structured_log","measured_metrics")
    support=[CandidateEvidence(c).require(l.evidence) for l in h.supports]
    assert {a.metric_key for a in support if a.metric_key}==(
        ({"db_connections"} if with_pressure else set())|({"error_rate"} if with_impact else set()))
    if with_pressure: assert "100" in h.explanation and "20" in h.explanation and "capacity unknown" in h.explanation


@pytest.mark.parametrize("code,key",[
    ("UPSTREAM_TIMEOUT","H_UPSTREAM"),("UPSTREAM_UNAVAILABLE","H_UPSTREAM"),("OUT_OF_MEMORY","H_MEMORY"),
])
def test_upstream_and_memory_cap_at_moderate_without_reviewed_direct_telemetry(code,key):
    f=Fixture(); f.log(code,0); impact(f)
    f.metric("response_time",[(0,(20000,10)),(1,(20000,10))])
    c,h,actions=one_hypothesis(f,key,"moderate")
    assert h.modalities==("structured_log","measured_metrics")
    assert len(h.supports)==3 # two independent measured types count once as a modality


@pytest.mark.parametrize("confirmed,with_impact,level",[(False,False,"weak"),(False,True,"weak"),(True,False,"moderate"),(True,True,"strong")])
def test_cpu_strong_only_with_confirmed_cpu_and_impact(confirmed,with_impact,level):
    f=Fixture(); f.log("CPU_THROTTLED",0)
    if confirmed: cpu(f)
    else: f.metric("cpu_usage",[(0,95)])
    if with_impact: impact(f)
    c,h,actions=one_hypothesis(f,"H_CPU",level)
    assert ("measured_metrics" in h.modalities)==confirmed
    assert ("CPU utilization" in h.explanation)==confirmed


def test_db_context_cpu_does_not_support_pool_hypothesis():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED",{"dependency":"db"}); cpu(f)
    c,h,_=one_hypothesis(f,"H_DB_POOL","weak")
    assert h.modalities==("structured_log",)


@pytest.mark.parametrize("code",["CONFIG_LOAD_FAILED","DEPLOYMENT_FAILED"])
@pytest.mark.parametrize("change_kind,match_field",[
    ("deployment","version"),("deployment","change_ref"),("operational","version"),("operational","change_ref"),
])
@pytest.mark.parametrize("measured",[False,True])
def test_configuration_exact_preceding_match_required_and_moderate_cap(code,change_kind,match_field,measured):
    f=Fixture()
    ctx={"component":"api",match_field:"Build-A"}
    if change_kind=="deployment":
        change=f.context(-30,ctx={"component":"api"},version="Build-A" if match_field=="version" else "other",
                         change_ref="Build-A" if match_field=="change_ref" else None)
    else:
        change=f.context(-30,kind="operational",event_type="config_change",ctx=ctx)
    repeated(f,code,ctx)
    if measured: impact(f)
    c,h,actions=one_hypothesis(f,"H_CONFIG_CHANGE","moderate" if measured else "weak")
    assert "matched_change" in h.modalities
    raw,=tuple(l for l in h.supports if l.evidence.kind=="raw")
    assert raw.evidence.anchor==change.ref and match_field in raw.rationale
    conditional,=tuple(a for a in actions if a.recommendation_key=="evaluate_approved_rollback")
    assert "only if" in conditional.advice and "authorized operator" in conditional.advice
    assert conditional.hypothesis_rule_key==h.rule_key
    assert not any(a.recommendation_key=="review_preceding_change" for a in actions)


@pytest.mark.parametrize("at,version,log_version,change_target,kind",[
    (-30.001,"v1","v1","api","deployment"),(0,"v1","v1","api","deployment"),
    (1,"v1","v1","api","deployment"),(-1,"v1","V1","api","deployment"),
    (-1,"v1",None,"api","deployment"),(-1,"v1","v1","other","deployment"),
    (-1,"v1","v1","api","operational"),
])
def test_config_no_exact_eligible_change_abstains_even_with_critical_request(at,version,log_version,change_target,kind):
    f=Fixture(); ctx={"component":"api"}
    if log_version is not None: ctx["version"]=log_version
    f.log("CONFIG_LOAD_FAILED",0,ctx=ctx)
    if kind=="deployment": f.context(at,ctx={"component":change_target},version=version)
    else: f.context(at,kind="operational",ctx={"component":change_target,"version":version},event_type="restart")
    impact(f)
    c,a,actions=evaluate(f,"deployment_config")
    assert c.severity=="critical" and a.summary==INSUFFICIENT and not a.hypotheses
    ab,=a.abstentions
    assert ab.rule_key=="H_CONFIG_CHANGE" and "No exact" in ab.reason
    assert any(x.recommendation_key=="collect_exact_change_reference" for x in actions)
    assert all(x.hypothesis_rule_key is None for x in actions)
    assert not any("rollback" in x.recommendation_key for x in actions)


def test_config_deployment_top_level_identifiers_not_metadata_lookalikes():
    f=Fixture(); repeated(f,"CONFIG_LOAD_FAILED",{"component":"api","version":"v1"})
    f.context(-1,ctx={"component":"api","version":"v1"},version="v2")
    _,a,actions=evaluate(f)
    assert not a.hypotheses
    assert any(x.recommendation_key=="review_preceding_change" for x in actions)


def test_config_multiple_exact_matches_not_unique_cause():
    f=Fixture(); repeated(f,"DEPLOYMENT_FAILED",{"component":"api","change_ref":"abc"})
    a=f.context(-20,ctx={"component":"api"},change_ref="abc")
    b=f.context(-10,ctx={"component":"api"},change_ref="abc")
    c,h,_=one_hypothesis(f,"H_CONFIG_CHANGE","weak")
    assert {l.evidence.anchor for l in h.supports if l.evidence.kind=="raw"}=={a.ref,b.ref}
    assert any("Multiple" in text for text in h.limitations)


@pytest.mark.parametrize("before,after",[("strong","moderate"),("moderate","weak"),("weak",None)])
def test_conflicting_reports_demote_once_or_abstain_and_keep_links(before,after):
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED",{"dependency":"db"})
    if before in ("strong","moderate"): impact(f)
    if before=="strong": pressure(f)
    opposite=f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},level="info")
    opposite2=f.log("DB_POOL_AVAILABLE",1,ctx={"dependency":"db"},level="info")
    c,a,actions=evaluate(f)
    if after:
        h,=a.hypotheses
        assert h.evidence_strength==after and "reduces strength" in h.explanation
        assert {l.evidence.anchor for l in h.conflicts}=={opposite.ref,opposite2.ref}
    else:
        assert not a.hypotheses and a.summary==INSUFFICIENT
        ab,=a.abstentions
        assert {l.evidence.anchor for l in ab.evidence if l.role=="conflicts"}=={opposite.ref,opposite2.ref}
    collect,=tuple(x for x in actions if x.recommendation_key=="review_conflicting_reports")
    assert {opposite.ref,opposite2.ref}<={l.evidence.anchor for l in collect.evidence}
    assert collect.hypothesis_rule_key is None


@pytest.mark.parametrize("direct,opposite,key",[
    ("DB_CONNECTION_REFUSED","DB_CONNECTIVITY_OK","H_DB_CONNECTIVITY"),
    ("DB_CONNECTION_TIMEOUT","DB_CONNECTIVITY_OK","H_DB_CONNECTIVITY"),
    ("UPSTREAM_TIMEOUT","UPSTREAM_OK","H_UPSTREAM"),
    ("UPSTREAM_UNAVAILABLE","UPSTREAM_OK","H_UPSTREAM"),
    ("CPU_THROTTLED","CPU_NOT_THROTTLED","H_CPU"),
    ("CONFIG_LOAD_FAILED","CONFIG_LOAD_OK","H_CONFIG_CHANGE"),
])
def test_all_approved_conflict_pairs_demote_weak(direct,opposite,key):
    f=Fixture()
    ctx={"component":"api","version":"V"}
    repeated(f,direct,ctx)
    if key=="H_CONFIG_CHANGE": f.context(-1,ctx={"component":"api"},version="V")
    op=f.log(opposite,0,ctx=ctx,level="info")
    c,a,actions=evaluate(f)
    assert not a.hypotheses and a.abstentions[0].rule_key==key
    assert any(l.evidence.anchor==op.ref for l in a.abstentions[0].evidence if l.role=="conflicts")


def test_later_recovery_different_target_or_scope_not_contradiction():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"},trace="trace"); impact(f); pressure(f)
    f.log("DB_POOL_AVAILABLE",1,ctx={"dependency":"db"},trace="trace",level="info")
    f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"other"},trace="trace",level="info")
    f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},trace="trace",level="info",s=2)
    f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},trace="trace",level="info",d=2)
    _,h,actions=one_hypothesis(f,"H_DB_POOL","strong")
    assert not h.conflicts and all(a.recommendation_key!="review_conflicting_reports" for a in actions)


def test_unknown_target_exact_nonconflicting_trace_conflict():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED",trace="ExactTrace")
    bad=f.log("DB_POOL_AVAILABLE",0,trace="exacttrace",level="info")
    good=f.log("DB_POOL_AVAILABLE",0,trace="ExactTrace",level="info")
    _,a,_=evaluate(f)
    ab,=a.abstentions
    assert {l.evidence.anchor for l in ab.evidence if l.role=="conflicts"}=={good.ref}


def test_configuration_opposite_with_wrong_version_not_conflict():
    f=Fixture(); repeated(f,"CONFIG_LOAD_FAILED",{"component":"api","version":"V"})
    f.context(-1,version="V")
    f.log("CONFIG_LOAD_OK",0,ctx={"component":"api","version":"v"},level="info")
    _,h,_=one_hypothesis(f,"H_CONFIG_CHANGE","weak")
    assert not h.conflicts


def test_linked_atom_exact_radius_and_no_pooled_distant_direct_anchors():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0)
    f.metric("error_rate",[(9,(20,100)),(10,(20,100))])
    _,h,_=one_hypothesis(f,"H_DB_POOL","moderate")
    assert "Error rate" in h.explanation
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0)
    f.metric("error_rate",[(9.01,(20,100)),(10.01,(20,100))])
    _,h,_=one_hypothesis(f,"H_DB_POOL","weak","database")
    assert "Error rate" not in h.explanation
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0); f.log("DB_POOL_EXHAUSTED",15)
    pressure(f,-9); impact(f,23)
    _,h,_=one_hypothesis(f,"H_DB_POOL","moderate","database")
    assert h.modalities==("structured_log","measured_metrics")


def test_no_support_from_low_count_reported_or_other_scope():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED")
    f.metric("error_rate",[(0,(19,19)),(1,(19,19))])
    f.metric("response_time",[(i,100) for i in range(-10,0)]+[(0,4500),(1,4500)],rep="reported_point")
    impact(f,s=2); pressure(f,d=2)
    _,h,_=one_hypothesis(f,"H_DB_POOL","weak","database")
    assert h.modalities==("structured_log",)


def test_ambiguous_metric_assignment_never_supports_competing_hypotheses():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED",{"dependency":"db"}); repeated(f,"UPSTREAM_TIMEOUT",{"dependency":"up"})
    impact(f)
    r=f.run()
    assert r.ambiguities and r.unassigned
    for c in r.qualified:
        a=evaluate_hypotheses(c,logs(f))
        assert a.hypotheses[0].evidence_strength=="weak"


@pytest.mark.parametrize("kind",["request","CPU","DB","unclassified","availability","lookalike"])
def test_insufficient_cause_keeps_qualification_and_diagnostic_actions(kind):
    f=Fixture()
    if kind=="request": impact(f)
    elif kind=="CPU": cpu(f)
    elif kind=="DB": pressure(f)
    elif kind=="unclassified": repeated(f,"APP_ERROR")
    elif kind=="availability": f.log("SERVICE_UNAVAILABLE",0)
    else:
        for t in (0,1,2): f.log("POOL_TIMEOUT",t,message="DB_POOL_EXHAUSTED (not structured code)")
    c,a,actions=evaluate(f)
    assert c.qualified and a.summary==INSUFFICIENT and not a.hypotheses
    assert actions and all(x.hypothesis_rule_key is None for x in actions)
    assert not any(x.recommendation_key=="evaluate_approved_rollback" for x in actions)


def test_unqualified_direct_log_and_release_only_have_no_actions():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0); f.context(-1)
    c,=f.run().candidates
    a=evaluate_hypotheses(c,logs(f))
    assert not c.qualified and not a.hypotheses and recommend(c,a)==()
    f=Fixture(); f.context(-1); assert f.run().candidates==()


def test_alternative_rule_ranking_and_bounded_stable_action_priority():
    f=Fixture()
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.log("DB_CONNECTION_REFUSED",0,ctx={"dependency":"db"})
    f.log("DB_CONNECTIVITY_OK",0,ctx={"dependency":"db"},level="info")
    pressure(f); impact(f)
    f.metric("response_time",[(0,(20000,10)),(1,(20000,10))])
    f.context(-1)
    c,a,actions=evaluate(f)
    assert [(h.rule_key,h.evidence_strength) for h in a.hypotheses]==[("H_DB_POOL","strong"),("H_DB_CONNECTIVITY","moderate")]
    assert all(h.modalities==("structured_log","measured_metrics") for h in a.hypotheses)
    assert [x.recommendation_key for x in actions]==[
        "verify_observed_symptom","inspect_pool_capacity","review_connection_lifecycle",
        "review_conflicting_reports","verify_database_connectivity","review_database_endpoint"]
    # Reordered input and different detection clock preserve all material output.
    from datetime import timedelta
    c2,a2,actions2=evaluate(f,reverse=True,detected_at=NOW+timedelta(seconds=1))
    assert a2==a and actions2==actions


def test_alphabetical_tie_break_independent_of_log_repetition_and_metric_count():
    f=Fixture()
    for t in (0,1,2): f.log("DB_POOL_EXHAUSTED",t)
    f.log("DB_CONNECTION_TIMEOUT",0)
    pressure(f); impact(f)
    c,a,actions=evaluate(f)
    assert [h.rule_key for h in a.hypotheses]==["H_DB_CONNECTIVITY","H_DB_POOL"]
    assert all(h.evidence_strength=="strong" for h in a.hypotheses)
    assert actions[1].hypothesis_rule_key=="H_DB_CONNECTIVITY"
    assert len(actions)<=6


def test_unmatched_preceding_change_context_only_not_strength():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED"); ch=f.context(-1,version="v3")
    c,h,actions=one_hypothesis(f,"H_DB_POOL","weak")
    assert h.modalities==("structured_log",)
    l,=tuple(l for l in h.evidence if l.role=="context")
    assert l.evidence.anchor==ch.ref
    act,=tuple(a for a in actions if a.recommendation_key=="review_preceding_change")
    assert act.hypothesis_rule_key is None and act.evidence[0].evidence.anchor==ch.ref
    assert "context only" in act.advice


def test_cross_candidate_or_stale_analysis_rejected():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED"); c,a,actions=evaluate(f)
    # Replay with additional associated context does not change first anchor
    # core key; old analysis cannot be reused for a different evidence set.
    f.context(-1); c2,=f.run().qualified
    assert c2.core_key==c.core_key
    with pytest.raises(ValueError,match="evidence set"):
        recommend(c2,a)
    f2=Fixture(); cpu(f2,s=2); other,=f2.run().qualified
    with pytest.raises(ValueError,match="scope"):
        recommend(other,a)
    foreign=HypothesisLink(signal_ref(other.signals[0]),"supports","Foreign evidence")
    h=replace(a.hypotheses[0],evidence=(foreign,))
    corrupt=replace(a,hypotheses=(h,))
    with pytest.raises(ValueError,match="outside candidate"):
        recommend(c,corrupt)


def test_invalidated_direct_raw_snapshot_rejected_and_proper_replay_omits():
    f=Fixture(); f.log("DB_POOL_EXHAUSTED",0); impact(f)
    c,a,_=evaluate(f)
    f.logs[0]=replace(f.logs[0],error_code=None)
    with pytest.raises(ValueError,match="does not match"):
        evaluate_hypotheses(c,logs(f))
    c,a,actions=evaluate(f,"request_impact")
    assert not a.hypotheses and c.severity=="critical"


def test_duplicate_evidence_not_counted_or_accepted():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED"); c,=f.run().qualified
    corrupt=replace(c,signals=c.signals+(c.signals[0],))
    with pytest.raises(ValueError,match="membership"):
        evaluate_hypotheses(corrupt,logs(f))


def test_independent_modalities_break_equal_strength_before_alphabetical_key():
    # Same-target opposite report demotes the pool rule. Connectivity has
    # direct evidence only, outside the measured impact radius.
    f=Fixture()
    f.log("DB_POOL_EXHAUSTED",0,ctx={"dependency":"db"})
    f.log("DB_CONNECTION_TIMEOUT",15,ctx={"dependency":"db"})
    f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},level="info")
    impact(f)
    c,a,_=evaluate(f)
    assert [(h.rule_key,h.evidence_strength,h.modalities) for h in a.hypotheses]==[
        ("H_DB_POOL","weak",("structured_log","measured_metrics")),
        ("H_DB_CONNECTIVITY","weak",("structured_log",))]
    assert "Remaining support is limited" in a.hypotheses[0].explanation


def test_actual_context_log_must_match_input_snapshot():
    f=Fixture(); repeated(f,"DB_POOL_EXHAUSTED",{"dependency":"db"})
    f.log("DB_POOL_AVAILABLE",0,ctx={"dependency":"db"},level="info")
    c,=f.run().qualified
    data=logs(f)
    opposite=f.logs[-1]
    data[opposite.ref.event_id]=replace(opposite,error_code="OTHER")
    with pytest.raises(ValueError,match="Raw log context"):
        evaluate_hypotheses(c,data)


def test_exact_change_ref_does_not_copy_untrusted_text_into_advice():
    f=Fixture(); literal="<script>untrusted literal</script>"
    repeated(f,"DEPLOYMENT_FAILED",{"component":"api","change_ref":literal})
    raw=f.context(-1,ctx={"component":"api"},change_ref=literal)
    c,h,actions=one_hypothesis(f,"H_CONFIG_CHANGE","weak")
    assert any(l.evidence.anchor==raw.ref for l in h.supports)
    assert literal not in h.explanation
    assert all(literal not in a.advice and literal not in a.title for a in actions)
