"""G3.4 storage helpers. All publication writes use the caller's one UoW."""
from collections import defaultdict
from sqlalchemy import select, func

from app.domain.detection.oie import fingerprint
from app.domain.hypotheses.evidence import CandidateEvidence, signal_ref, raw_ref
from app.domain.incidents.reconciliation import History, identify_history, episode_key
from app.persistence import schema as s
from app.persistence.invariants import PersistenceInvariantError


def insert(session, table, **fields):
    return session.execute(table.insert().values(**fields)).inserted_primary_key[0]


def scope(table, dataset_id, service_id):
    predicates = [table.c.dataset_id == dataset_id]
    if service_id is not None:
        predicates.append(table.c.service_id == service_id)
    return predicates


def rows(session, table, *predicates):
    return tuple(dict(r) for r in session.execute(select(table).where(*predicates).order_by(table.c.id)).mappings())


def guard(session, dataset_id, service_id):
    """Capture all relevant identities, lifecycle versions and latest revisions."""
    inc, rev = s.incidents, s.incident_revisions
    latest = select(rev.c.id).where(rev.c.incident_id == inc.c.id).order_by(rev.c.revision_no.desc()).limit(1).correlate(inc).scalar_subquery()
    return tuple(tuple(r) for r in session.execute(select(inc.c.id, inc.c.lifecycle_version,
        inc.c.status, latest).where(*scope(inc, dataset_id, service_id)).order_by(inc.c.id)))


def histories(session, snapshot, service_id, detected_at):
    d = snapshot.dataset_id
    incidents = rows(session, s.incidents, *scope(s.incidents, d, service_id))
    if not incidents:
        return ()
    revisions = defaultdict(list)
    for r in rows(session, s.incident_revisions, *scope(s.incident_revisions, d, service_id)):
        revisions[r["incident_id"]].append(r)
    life = defaultdict(list)
    for r in rows(session, s.lifecycle_events, *scope(s.lifecycle_events, d, service_id)):
        life[r["incident_id"]].append(r)
    ev, sig = s.incident_evidence, s.detected_signals
    anchors = defaultdict(set)
    assignments = defaultdict(set)
    for revision_id, relationship, anchor in session.execute(select(ev.c.incident_revision_id, ev.c.relationship,
            sig.c.anchor_event_id).join(sig, sig.c.id == ev.c.signal_id).where(*scope(ev, d, service_id))):
        assignments[revision_id].add(anchor)
        if relationship == "symptom":
            anchors[revision_id].add(anchor)
    runs = {r["id"]: r for r in rows(session, s.analysis_runs, s.analysis_runs.c.dataset_id == d)}
    logs = {l.ref.event_id: l for l in snapshot.logs}
    obs = {o.ref.event_id: o for o in snapshot.metrics}
    result = []
    for i in incidents:
        rr = sorted(revisions[i["id"]], key=lambda r: r["revision_no"])
        ll = sorted(life[i["id"]], key=lambda r: r["sequence_no"])
        if not rr or not ll or ll[0]["action"] != "opened" or ll[0]["observed_revision_id"] != rr[0]["id"]:
            raise PersistenceInvariantError("Incomplete historical incident.")
        if [r["revision_no"] for r in rr] != list(range(1, len(rr)+1)) or [l["sequence_no"] for l in ll] != list(range(1, len(ll)+1)):
            raise PersistenceInvariantError("Noncontiguous incident history.")
        if ll[-1]["to_status"] != i["status"] or len(ll) != i["lifecycle_version"]:
            raise PersistenceInvariantError("Lifecycle state does not match persisted history.")
        q = next((r for r in reversed(rr) if r["qualification_state"] == "qualified"), None)
        if q is None or not anchors[q["id"]]:
            raise PersistenceInvariantError("Incident lacks historical qualifying primary evidence.")
        fam, target, signature = identify_history(anchors[q["id"]], logs, obs, detected_at)
        cutoff = input_revision = None
        if i["status"] == "resolved":
            if ll[-1]["action"] != "resolved":
                raise PersistenceInvariantError("Resolved incident lacks resolution event.")
            reviewed = next((r for r in rr if r["id"] == ll[-1]["observed_revision_id"]), None)
            if reviewed is None:
                raise PersistenceInvariantError("Invalid observed revision.")
            cutoff = reviewed["last_evidence_at"]
            input_revision = runs[reviewed["analysis_run_id"]]["input_revision"]
        result.append(History(i, rr[-1], q, frozenset().union(*(anchors[r["id"]] for r in rr)),
                              frozenset(anchors[q["id"]]), fam, target, signature, cutoff, input_revision,
                              max(rr[-1]["generated_at"], ll[-1]["occurred_at"]),
                              frozenset(assignments[q["id"]])))
    return tuple(result)


def persist_signals(session, run, signals):
    t = s.detected_signals
    existing = {r["signal_fingerprint"]: r for r in rows(session, t, *scope(t, run["dataset_id"], run["service_id"]))}
    ids = {}
    created = 0
    for signal in sorted(signals, key=lambda v: v.anchor.order):
        key = signal.signal_fingerprint
        ss = dict(dataset_id=signal.dataset_id, service_id=signal.service_id)
        values = dict(**ss, anchor_event_id=signal.anchor.event_id, detector_key=signal.detector_key,
                      detector_version=signal.detector_version, signal_fingerprint=key,
                      signal_type=signal.signal_type, event_at=signal.event_at, severity=signal.severity,
                      observed_value=signal.observed_value, baseline_value=signal.baseline_value,
                      deviation=signal.deviation, direction=signal.direction,
                      metric_definition_id=signal.metric_definition_id, explanation=signal.explanation)
        if ss["dataset_id"] != run["dataset_id"] or (run["service_id"] is not None and ss["service_id"] != run["service_id"]):
            raise PersistenceInvariantError("Signal outside run scope.")
        if sum(e.role == "anchor" and e.ref == signal.anchor for e in signal.evidence) != 1:
            raise PersistenceInvariantError("Signal has no exact anchor.")
        if key in ids:
            raise PersistenceInvariantError("Duplicate emitted fingerprint.")
        prior = existing.get(key)
        links = [dict(**ss, event_id=e.ref.event_id, role=e.role, reason=e.reason) for e in signal.evidence]
        if prior:
            if any(prior[k] != v for k, v in values.items()):
                raise PersistenceInvariantError("Fingerprint differs from immutable signal.")
            ident = prior["id"]
            recorded = [{k: r[k] for k in links[0]} for r in rows(session, s.signal_evidence, s.signal_evidence.c.signal_id == ident)]
            if sorted(recorded, key=lambda r: (r["event_id"], r["role"])) != sorted(links, key=lambda r: (r["event_id"], r["role"])):
                raise PersistenceInvariantError("Fingerprint differs from immutable evidence.")
        else:
            ident = insert(session, t, **values, first_run_id=run["id"], detected_at=signal.detected_at)
            session.execute(s.signal_evidence.insert(), [dict(l, signal_id=ident) for l in links])
            created += 1
        ids[key] = ident
    return ids, created


def _refdoc(ref):
    return (ref.kind, ref.anchor.document(), ref.signal_fingerprint)


def material(case):
    c, a = case.candidate, case.analysis
    return fingerprint({
        "contract": "OIE-1", "qualification_state": "qualified", "title": c.title, "severity": c.severity,
        "family": c.family, "target": None if c.target is None else c.target.__dict__,
        "signature": c.signature, "start": c.started_at.isoformat(), "last": c.last_evidence_at.isoformat(),
        "signals": [(_refdoc(signal_ref(v)), v.relationship, v.reason) for v in c.signals],
        "raw": [(_refdoc(raw_ref(v)), v.relationship, v.reason, [r.document() for r in v.related_anchors]) for v in c.raw_context],
        "gates": [(w.gate, [v.signal_fingerprint for v in w.signals]) for w in c.qualification.witnesses],
        "state": a.investigation_state, "summary": a.summary, "limitations": a.limitations,
        "hypotheses": [(h.rule_key, h.rule_version, h.rank, h.summary, h.explanation, h.evidence_strength,
                        h.limitations, h.modalities, [(_refdoc(l.evidence), l.role, l.rationale) for l in h.evidence])
                       for h in a.hypotheses],
        "abstentions": [(b.rule_key,b.reason,[(_refdoc(l.evidence),l.role,l.rationale) for l in b.evidence]) for b in a.abstentions],
        "recommendations": [(x.recommendation_key, x.priority, x.title, x.advice, x.rationale,
                             x.hypothesis_rule_key, [(_refdoc(l.evidence),l.rationale) for l in x.evidence])
                            for x in case.recommendations]})


def publish_case(session, run, case, history, parent, ids, clock):
    c, a = case.candidate, case.analysis
    member = CandidateEvidence(c)
    if not c.qualified or a.evidence_identity != member.identity or len(case.recommendations) > 6:
        raise PersistenceInvariantError("Invalid qualifying investigation.")
    content = material(case)
    if history and history.latest["content_fingerprint"] == content:
        return "unchanged", history.id
    if history and clock < history.latest_record_at:
        raise ValueError("clock_order")
    ss = dict(dataset_id=c.dataset_id, service_id=c.service_id)
    if history:
        incident_id = history.id
        revision_no = history.latest["revision_no"] + 1
        first = history.latest["first_detected_at"]
    else:
        incident_id = insert(session, s.incidents, **ss, episode_key=episode_key(c,parent),
                             status="open", opened_at=clock, lifecycle_version=1)
        revision_no, first = 1, clock
    summary = a.summary
    if parent:
        summary += " Continuing/recurrent condition after resolution."
    revision_id = insert(session, s.incident_revisions, **ss, incident_id=incident_id,
                         analysis_run_id=run["id"], revision_no=revision_no, content_fingerprint=content,
                         title=c.title, summary=summary, severity=c.severity, started_at=c.started_at,
                         last_evidence_at=c.last_evidence_at, first_detected_at=first, generated_at=clock,
                         investigation_state=a.investigation_state, limitations="\n".join(a.limitations) or None,
                         qualification_state="qualified")
    rs = dict(**ss, incident_revision_id=revision_id)
    evidence = {}
    for ref, assoc in sorted(member.members.items(), key=lambda item: item[0].order):
        evidence[ref] = insert(session, s.incident_evidence, **rs,
                               signal_id=ids[ref.signal_fingerprint] if ref.kind == "signal" else None,
                               event_id=ref.anchor.event_id if ref.kind == "raw" else None,
                               relationship=assoc.relationship, explanation=assoc.reason)
    hids = {}
    if tuple(h.rank for h in a.hypotheses) != tuple(range(1,len(a.hypotheses)+1)):
        raise PersistenceInvariantError("Invalid hypothesis rank.")
    for h in a.hypotheses:
        if not h.supports:
            raise PersistenceInvariantError("Hypothesis requires support.")
        hid = insert(session, s.cause_hypotheses, **rs, rule_key=h.rule_key, rank=h.rank,
                     summary=h.summary, explanation=h.explanation, evidence_strength=h.evidence_strength,
                     limitations="\n".join(h.limitations), rule_version=h.rule_version)
        hids[h.rule_key] = hid
        session.execute(s.hypothesis_evidence.insert(), [dict(**rs, hypothesis_id=hid,
            incident_evidence_id=evidence[l.evidence], role=l.role, rationale=l.rationale) for l in h.evidence])
    for priority, action in enumerate(case.recommendations, 1):
        if action.priority != priority or not action.evidence:
            raise PersistenceInvariantError("Invalid recommendation priority/evidence.")
        rid = insert(session, s.recommendations, **rs, hypothesis_id=hids[action.hypothesis_rule_key] if action.hypothesis_rule_key else None,
                     recommendation_key=action.recommendation_key, priority=priority, title=action.title,
                     advice=action.advice, rationale=action.rationale)
        session.execute(s.recommendation_evidence.insert(), [dict(**rs, recommendation_id=rid,
            incident_evidence_id=evidence[l.evidence], rationale=l.rationale) for l in action.evidence])
    if not history:
        insert(session, s.lifecycle_events, **ss, incident_id=incident_id, sequence_no=1, action="opened",
               from_status=None, to_status="open", occurred_at=clock, observed_revision_id=revision_id)
    return ("updated" if history else "created"), incident_id


def withdraw(session, run, h, clock):
    """Preserve prior anchored facts as raw historical context, not active signals."""
    if h.latest["qualification_state"] == "no_longer_qualifies":
        return "unchanged", h.id
    if clock < h.latest_record_at:
        raise ValueError("clock_order")
    ss = dict(dataset_id=h.scope[0], service_id=h.scope[1])
    previous = h.latest
    refs = sorted(h.anchors)
    summary = "Previous qualifying result is no longer supported by complete unambiguous replay. Last-known severity is historical."
    limit = "Qualification withdrawn; prior primary evidence retained as historical raw context. Human lifecycle status is unchanged."
    digest = fingerprint({"state":"no_longer_qualifies","title":previous["title"],"severity":previous["severity"],
                          "prior_anchors":refs,"started_at":previous["started_at"].isoformat(),
                          "last_evidence_at":previous["last_evidence_at"].isoformat()})
    revision_id = insert(session, s.incident_revisions, **ss, incident_id=h.id, analysis_run_id=run["id"],
                         revision_no=previous["revision_no"]+1, content_fingerprint=digest,
                         title=previous["title"], summary=summary, severity=previous["severity"],
                         started_at=previous["started_at"], last_evidence_at=previous["last_evidence_at"],
                         first_detected_at=previous["first_detected_at"], generated_at=clock,
                         qualification_state="no_longer_qualifies", investigation_state="insufficient_evidence",
                         limitations=limit)
    rs = dict(**ss, incident_revision_id=revision_id)
    evidence = [insert(session,s.incident_evidence,**rs,event_id=i,relationship="context",
                       explanation="Historical primary raw anchor; not a currently confirmed qualifying signal.") for i in refs]
    if evidence:
        rid = insert(session,s.recommendations,**rs,recommendation_key="review_withdrawn_qualification",
                     priority=1,title="Review historical evidence",
                     advice="Review the retained historical observations and newly accepted measurements before deciding disposition.",
                     rationale="The complete replay no longer supports the prior qualification.")
        session.execute(s.recommendation_evidence.insert(),[dict(**rs,recommendation_id=rid,incident_evidence_id=e,
                            rationale="Historical raw anchor retained for review.") for e in evidence])
    return "updated", h.id
