"""G3.4 local run-ledger/admission and atomic full replay publication.

No HTTP, background worker, scheduler, human lifecycle command or health
classification. The later transport owns dispatch; run() is a synchronous
convenience for explicit local invocation and verification.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, or_

from app.application.catalog import require_dataset
from app.application import detector_inputs
from app.domain.correlation.engine import correlate
from app.domain.detection.oie import evaluate_stream, configuration, fingerprint, STRATEGY_VERSION
from app.domain.incidents.reconciliation import reconcile
from app.domain.ingestion import validation as v
from app.domain.telemetry.observations import instant
from app.persistence import schema as s, publication as p

ONE_US = timedelta(microseconds=1)
ACTIVE = ("queued", "running")
SUMMARY_ID_LIMIT = 100


def _now():
    return datetime.now(timezone.utc)


def _clock(clock, *previous):
    try:
        at = instant(clock())
    except (ValueError, TypeError, OverflowError):
        v.fail("clock", "Record clock is invalid.", "clock_order_conflict")
    if any(t is not None and at < t for t in previous):
        v.fail("clock", "Record clock moved backwards.", "clock_order_conflict")
    return at


def _end(at):
    try:
        return at + ONE_US
    except OverflowError:
        v.fail("range", "Full history cannot form a representable exclusive bound.", "analysis_limit_exceeded")


def _config():
    # All approved strategy versions and fixed windows, not tunable options.
    return {"detector": configuration(), "correlation": "OIE-1", "hypotheses": "OIE-1",
            "publication": "OIE-1", "core_gap_seconds": 900, "association_seconds": 600,
            "change_lookback_seconds": 1800, "max_actions": 6,
            "per_service_limit": detector_inputs.PER_SERVICE_LIMIT, "dataset_limit": detector_inputs.DATASET_LIMIT}


def _row(session, run_id):
    return session.execute(select(s.analysis_runs).where(s.analysis_runs.c.id == run_id)).mappings().one()


def _services(d, service):
    return [s.services.c.dataset_id == d] + ([] if service is None else [s.services.c.id == service])


def _scope_info(session, d, service):
    ev = s.telemetry_events
    names = tuple(session.execute(select(s.services.c.id).where(*_services(d, service)).order_by(s.services.c.id)).scalars())
    if service is not None and not names:
        v.fail("service_id", "Service not found in scope.", "not_found_in_scope")
    totals = session.execute(select(ev.c.service_id, func.count(), func.min(ev.c.event_at), func.max(ev.c.event_at))
                             .where(*p.scope(ev, d, service)).group_by(ev.c.service_id)).all()
    count = sum(r[1] for r in totals)
    if count > detector_inputs.DATASET_LIMIT or any(r[1] > detector_inputs.PER_SERVICE_LIMIT for r in totals):
        v.fail("dataset_id","Approved full-history analysis limit exceeded.","analysis_limit_exceeded")
    if not count:
        return names, count, None, None
    first = min(r[2] for r in totals)
    last = max(r[3] for r in totals)
    window = session.scalar(select(func.min(s.metric_observations.c.window_start)).where(
        *p.scope(s.metric_observations, d, service)))
    return names, count, min(first,window) if window is not None else first, _end(last)


def _applicable(d, service):
    t = s.analysis_runs
    return [t.c.dataset_id == d] + ([] if service is None else [or_(t.c.service_id == service, t.c.service_id.is_(None))])


def _guard_doc(guard):
    return fingerprint(guard)


@dataclass(frozen=True)
class Admission:
    run_id: int
    replayed: bool
    status: str
    # Internal captured preconditions. A transport must not deserialize or
    # accept these from a caller. Recovery never executes a stale lease.
    preconditions: tuple = ()
    service_ids: tuple = ()
    count: int = 0


@dataclass(frozen=True)
class RunResult:
    row: dict
    replayed: bool

    @property
    def status(self):
        return self.row["status"]

    @property
    def run_id(self):
        return self.row["id"]


class Analysis:
    def __init__(self, database, *, clock=_now):
        self.database = database
        self.clock = clock

    def admit(self, dataset_id, *, expected_input_revision, service_id=None):
        v.internal_id(dataset_id, "dataset_id")
        if service_id is not None:
            v.internal_id(service_id, "service_id")
        expected = v.count(expected_input_revision, "expected_input_revision")
        t = s.analysis_runs
        with self.database.transaction(write=True) as session:
            dataset = require_dataset(session, dataset_id)
            selected = session.scalar(select(s.local_settings.c.active_dataset_id).where(s.local_settings.c.id == 1))
            if selected != dataset_id:
                v.fail("dataset_id", "Select this dataset before requesting analysis.", "active_dataset_changed")
            if dataset["input_revision"] != expected:
                v.fail("expected_input_revision", "Dataset input revision changed; review current data.", "analysis_state_changed")
            services, count, start, end = _scope_info(session, dataset_id, service_id)
            config = _config()
            key = fingerprint({"dataset":dataset_id,"service":service_id,"services":services,
                               "input_revision":expected,"range":(start.isoformat(),end.isoformat()) if count else "empty",
                               "strategy":STRATEGY_VERSION,"configuration":config})
            active = session.execute(select(t).where(t.c.status.in_(ACTIVE)).order_by(t.c.id)).mappings().all()
            if active:
                if len(active) == 1 and active[0]["request_fingerprint"] == key:
                    return Admission(active[0]["id"], True, active[0]["status"])
                v.fail("analysis", "Another local analysis is already admitted.", "analysis_busy")
            pre = p.guard(session, dataset_id, service_id)
            last = session.execute(select(t).where(t.c.dataset_id == dataset_id,t.c.request_fingerprint == key)
                                   .order_by(t.c.attempt_no.desc()).limit(1)).mappings().one_or_none()
            if last is not None and last["status"] == "succeeded":
                later = session.scalar(select(t.c.id).where(*_applicable(dataset_id, service_id),
                    t.c.status == "succeeded",t.c.id > last["id"]).limit(1))
                if (not later and last["result_summary"] and
                        last["result_summary"].get("publication_guard") == _guard_doc(pre)):
                    return Admission(last["id"], True, "succeeded")
            prior_run = session.execute(select(t.c.requested_at,t.c.started_at,t.c.finished_at)
                                       .order_by(t.c.id.desc()).limit(1)).one_or_none()
            requested = _clock(self.clock,*(prior_run or ()))
            run_id = p.insert(session,t,dataset_id=dataset_id,service_id=service_id,input_revision=expected,
                              range_from=start if count else requested,range_to=end if count else _end(requested),
                              strategy_version=STRATEGY_VERSION,configuration_snapshot=config,request_fingerprint=key,
                              attempt_no=1 if last is None else last["attempt_no"]+1,status="queued",requested_at=requested)
            return Admission(run_id, False, "queued",pre, services,count)

    def _assert_guard(self, session, row, admission):
        d, service = row["dataset_id"], row["service_id"]
        revision = session.scalar(select(s.datasets.c.input_revision).where(s.datasets.c.id == d))
        if (revision != row["input_revision"] or p.guard(session,d,service) != admission.preconditions
                or row["configuration_snapshot"] != _config()):
            v.fail("analysis", "Input or investigation state changed. Retry after review.", "analysis_state_changed")
        actual = tuple(session.execute(select(s.services.c.id).where(*_services(d,service)).order_by(s.services.c.id)).scalars())
        if actual != admission.service_ids:
            v.fail("analysis","Registered service scope changed.","analysis_state_changed")

    def get(self, dataset_id, run_id):
        v.internal_id(dataset_id,"dataset_id")
        v.internal_id(run_id,"run_id")
        with self.database.transaction() as session:
            row = session.execute(select(s.analysis_runs).where(s.analysis_runs.c.id == run_id,
                s.analysis_runs.c.dataset_id == dataset_id)).mappings().one_or_none()
            if row is None:
                v.fail("run_id","Run not found in scope.","not_found_in_scope")
            return dict(row)

    def run(self, dataset_id, *, expected_input_revision, service_id=None):
        a = self.admit(dataset_id, expected_input_revision=expected_input_revision,service_id=service_id)
        if a.replayed:
            return RunResult(self.get(dataset_id,a.run_id),True)
        return self.execute(a)

    def execute(self, admission):
        """Only execute a newly returned local admission; duplicate callers poll."""
        if admission.replayed:
            raise ValueError("Admitted replay has no execution lease.")
        # Claim queued record once. Do not mark another executor failed.
        with self.database.transaction(write=True) as session:
            row = dict(_row(session,admission.run_id))
            if row["status"] != "queued":
                v.fail("analysis","Run is no longer queued.","analysis_busy")
            started = _clock(self.clock,row["requested_at"])
            session.execute(s.analysis_runs.update().where(s.analysis_runs.c.id == row["id"]).values(status="running",started_at=started))
        try:
            with self.database.transaction() as session:
                self._assert_guard(session,row,admission)
            snapshot = detector_inputs.read_inputs(self.database,row["dataset_id"],service_id=row["service_id"])
            if (snapshot.input_revision != row["input_revision"] or snapshot.service_ids != admission.service_ids
                    or snapshot.event_count != admission.count or (snapshot.event_count and
                    (snapshot.event_from,snapshot.event_to)!=(row["range_from"],row["range_to"]))):
                v.fail("analysis","Accepted snapshot changed.","analysis_state_changed")
            with self.database.transaction() as session:
                self._assert_guard(session,row,admission)
                histories = p.histories(session,snapshot,row["service_id"],started)
                ev = s.telemetry_events
                revisions = dict(session.execute(select(ev.c.id,ev.c.input_revision).where(*p.scope(ev,row["dataset_id"],row["service_id"]))).all())
            plan, signals, summary = self._compute(snapshot,histories,revisions,started)
            with self.database.transaction(write=True) as session:
                self._assert_guard(session,row,admission)
                current = _row(session,row["id"])
                if current["status"] != "running":
                    v.fail("analysis","Run no longer owns publication slot.","analysis_state_changed")
                clock = _clock(self.clock,started,*(h.latest_record_at for h in histories))
                ids, created = p.persist_signals(session,row,signals)
                changes = Counter()
                for case, existing, parent in plan.publish:
                    outcome, _ = p.publish_case(session,row,case,existing,parent,ids,clock)
                    changes[outcome] += 1
                for history in plan.withdraw:
                    outcome, _ = p.withdraw(session,row,history,clock)
                    changes[outcome] += 1
                summary.update(signals_emitted=len(signals),signals_created=created,signals_reused=len(signals)-created,
                               incidents_created=changes["created"],incidents_updated=changes["updated"],
                               incidents_unchanged=changes["unchanged"],reconciliation_conflict=bool(plan.conflicts),
                               conflict_incident_count=len(plan.conflicts),suppressed_candidates=plan.suppressed)
                if len(plan.conflicts) <= SUMMARY_ID_LIMIT:
                    summary["conflict_incident_ids"] = list(plan.conflicts)
                else:
                    summary["conflict_scope_needs_review"] = True
                summary["coverage_errors"] = ["reconciliation_conflict"] if plan.conflicts else []
                summary["publication_guard"] = _guard_doc(p.guard(session,row["dataset_id"],row["service_id"]))
                finished = _clock(self.clock,clock)
                session.execute(s.analysis_runs.update().where(s.analysis_runs.c.id==row["id"])
                                .values(status="succeeded",finished_at=finished,result_summary=summary))
        except Exception as exc:
            # Any exception escaping the guarded publish transaction has
            # rolled back ALL derived writes. Preserve a bounded typed error.
            code = exc.code if isinstance(exc,v.ContractError) else (
                "clock_order_conflict" if str(exc)=="clock_order" else "analysis_failed")
            return self.fail(row["id"],code)
        return RunResult(self.get(row["dataset_id"],row["id"]),False)

    def _compute(self,snapshot,histories,revisions,detected_at):
        groups = defaultdict(list)
        for o in snapshot.metrics:
            groups[o.stream.id].append(o)
        evaluations = [e for stream in snapshot.streams for e in evaluate_stream(stream,groups[stream.id],detected_at=detected_at)]
        names = {(snapshot.dataset_id,i):name for i,name in snapshot.service_names}
        correlation = correlate(evaluations,snapshot.logs,snapshot.context_events,service_names=names,detected_at=detected_at)
        signals = tuple(a.signal for c in correlation.candidates for a in c.signals) + tuple(u.signal for u in correlation.unassigned)
        # Recompute only streams with crossing confirming samples, using
        # original full history and exact cutoff(s). This yields the genuine
        # candidate-level signal without reusing an old confirming sample.
        # At most one extra evaluation per stream per run, even many cutoffs.
        cutoffs = defaultdict(list)
        for h in histories:
            if h.cutoff is not None:
                cutoffs[h.scope[1]].append(h.cutoff)
        from bisect import bisect_left
        for service in cutoffs:
            cutoffs[service] = sorted(set(cutoffs[service]))
        crossing = set()
        for e in evaluations:
            cuts = cutoffs.get(e.observation.ref.service_id,())
            if e.support is not None and cuts:
                k=bisect_left(cuts,e.support.event_at)
                if k<len(cuts) and cuts[k]<e.observation.ref.event_at:
                    crossing.add(e.observation.stream.id)
        fresh_evaluations = {e.observation.ref.event_id:e for stream in snapshot.streams if stream.id in crossing
                             for e in evaluate_stream(stream,groups[stream.id],detected_at=detected_at,
                                                      confirmation_cutoffs=cutoffs[stream.service_id])}
        plan = reconcile(correlation,histories,{e.observation.ref.event_id:e for e in evaluations},
                         {l.ref.event_id:l for l in snapshot.logs},names,revisions,detected_at=detected_at,
                         fresh_evaluations=fresh_evaluations)
        # Only one emitted signal per accepted raw anchor. Fresh-slice member
        # replaces the crossing full-history confirmation for publication;
        # previous immutable versions, if any, are kept in the ledger.
        by_anchor = {sig.anchor.event_id:sig for sig in signals}
        claimed = set()
        for case,_,_ in plan.publish:
            for assoc in case.candidate.signals:
                sig=assoc.signal
                if sig.anchor.event_id in claimed:
                    raise ValueError("Signal membership overlaps publication cases.")
                claimed.add(sig.anchor.event_id)
                by_anchor[sig.anchor.event_id]=sig
        signals=tuple(by_anchor.values())
        summary = {"no_data":snapshot.event_count==0,"raw_events":snapshot.event_count,
                   "metric_observations":len(evaluations),"valid_observations":len(evaluations),"evaluable_observations":sum(e.flags.eligible for e in evaluations),
                   "ineligible_observations":sum(not e.flags.eligible for e in evaluations),
                   "insufficient_baseline":sum(e.flags.baseline_reason=="insufficient_baseline" for e in evaluations),
                   "no_metric_profile":sum(e.flags.baseline_reason=="no_metric_profile" for e in evaluations),
                   "qualifying_candidates":len(correlation.qualified),"unqualified_candidates":len(correlation.candidates)-len(correlation.qualified),
                   "ambiguous_associations":len(correlation.ambiguities),"unassigned_signals":len(correlation.unassigned),
                   "event_from":snapshot.event_from.isoformat() if snapshot.event_from else None,
                   "event_to":snapshot.event_to.isoformat() if snapshot.event_to else None,
                   "service_count":len(snapshot.service_ids),"limitations":["Episode severity is not current service health; cause strength is not probability."]}
        return plan, signals, summary

    def fail(self, run_id, code="analysis_failed"):
        """Persist terminal failure after rollback/dispatch error, never raw trace."""
        allowed = {"analysis_failed","analysis_state_changed","analysis_limit_exceeded","clock_order_conflict",
                   "storage_unavailable","interrupted","dispatch_failed","not_found_in_scope"}
        if code not in allowed:
            code = "analysis_failed"
        with self.database.transaction(write=True) as session:
            row = _row(session,run_id)
            if row["status"] not in ACTIVE:
                v.fail("analysis","Run is already terminal.","analysis_busy")
            finished = _clock(self.clock,row["requested_at"],row["started_at"])
            session.execute(s.analysis_runs.update().where(s.analysis_runs.c.id==run_id).values(
                status="failed",finished_at=finished,error_summary={"code":code,"retryable":True}))
            d = row["dataset_id"]
        return RunResult(self.get(d,run_id),False)

    def recover_interrupted(self):
        """Startup only: caller holds sole process ownership, before dispatch.
        Do not invoke while an in-process execution is alive.
        """
        with self.database.transaction(write=True) as session:
            t = s.analysis_runs
            abandoned = list(session.execute(select(t).where(t.c.status.in_(ACTIVE)).order_by(t.c.id)).mappings())
            if not abandoned:
                return ()
            clock = _clock(self.clock,*(r[k] for r in abandoned for k in ("requested_at","started_at")))
            session.execute(t.update().where(t.c.status.in_(ACTIVE)).values(status="failed",finished_at=clock,
                              error_summary={"code":"interrupted","retryable":True}))
            return tuple(r["id"] for r in abandoned)
