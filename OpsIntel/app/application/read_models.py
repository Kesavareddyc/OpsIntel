"""G4.3 scoped read models. No transport, writes, implicit analysis or UI."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from collections import Counter, defaultdict
from sqlalchemy import select, func, or_, and_
from app.application import lifecycle as lc, health
from app.application.catalog import require_dataset
from app.application.detector_inputs import _ref
from app.domain.analytics import history as h
from app.domain.detection.oie import STRATEGY_VERSION, HISTORY_WINDOW, evaluate_stream, eligibility
from app.application.detector_inputs import PER_SERVICE_LIMIT
from app.domain.ingestion import validation as v
from app.domain.telemetry.calculations import TimeRange, summarize, compare
from app.domain.telemetry.observations import Observation, instant, micros
from app.persistence import schema as s

CORE = ("error_rate", "response_time", "cpu_usage")
TYPED = {"metric":s.metric_observations,"log":s.log_events,"deployment":s.deployments,"operational":s.operational_events}


def rows(session, table, *where, order=()):
    return [dict(x) for x in session.execute(select(table).where(*where).order_by(*order)).mappings()]


def missing(field):
    v.fail(field, "Requested object is not in scope.", "not_found_in_scope")


def integrity():
    v.fail("history", "Stored read-model facts are inconsistent.", "storage_conflict")


def page(items, limit=50, offset=0):
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=50000:
        v.fail("pagination","Limit 1–100; offset 0–50000.")
    return {"items":tuple(items[offset:offset+limit]),"total":len(items),"limit":limit,"offset":offset}


def search(q):
    if q is None:
        return None
    if not isinstance(q,str) or not q.strip() or len(q.strip())>128:
        v.fail("q","Search must contain 1–128 characters.")
    return q.strip().casefold()


def choice(value, allowed, field):
    if value is not None and value not in allowed:
        v.fail(field,"Invalid filter.")


def interval(start, end, field="range"):
    if start is None and end is None:
        return None
    try:
        return TimeRange(start,end)
    except (ValueError,TypeError,AttributeError,OverflowError):
        v.fail(field,"Provide both aware UTC-normalizable bounds in increasing order.")


class _Read:
    def __init__(self, session, d, service, record):
        self.session, self.record = session, record
        v.internal_id(d,"dataset_id")
        self.dataset = require_dataset(session,d)
        self.d = d
        self.all_services = rows(session,s.services,s.services.c.dataset_id==d,order=(s.services.c.id,))
        if service is not None:
            v.internal_id(service,"service_id")
        self.services = [x for x in self.all_services if service is None or x["id"]==service]
        if service is not None and not self.services:
            missing("service_id")
        self.service = service
        self.ids = tuple(x["id"] for x in self.services)
        e=s.telemetry_events
        self.e = session.scalar(select(func.max(e.c.event_at)).where(e.c.dataset_id==d))
        self.runs = rows(session,s.analysis_runs,s.analysis_runs.c.dataset_id==d)
        self._histories = None
        self._events = {}
        self._signals = {}
        self._services = {x["id"]:x for x in self.services}
        self._streams = {i:health._streams(session,d,i) for i in self.ids}
        self._sources = {x["id"]:x for x in rows(session,s.telemetry_sources,s.telemetry_sources.c.dataset_id==d)}
        self._historical_raw_revisions = {}

    def scope(self,t):
        return (t.c.dataset_id==self.d,t.c.service_id.in_(self.ids))

    def one(self,t,ident,field):
        v.internal_id(ident,field)
        r=lc._row(self.session,t,*self.scope(t),t.c.id==ident)
        if r is None:
            missing(field)
        return r

    def event_window(self,start,end):
        w=interval(start,end)
        if w is not None: return w
        try: return TimeRange.default(self.e)
        except ValueError: v.fail("event_range","Default event range is not representable.")

    def record_window(self,start,end):
        w=interval(start,end,"record_range") or TimeRange(self.record-timedelta(hours=24),self.record)
        if w.end>self.record:
            v.fail("record_to","Record range cannot extend past the read snapshot.")
        return w

    def freshness(self,service,at=None,*,inclusive=True,incident=None,revision=None):
        at=self.record if at is None else at
        current=at==self.record and inclusive
        before=lambda x:x is not None and (x<=at if inclusive else x<at)
        applicable=[r for r in self.runs if r["service_id"] in (None,service) and self._services[service]["created_at"]<=r["requested_at"] and before(r["requested_at"])]
        completed=[r for r in applicable if r["status"]=="succeeded" and before(r["finished_at"])]
        success=max(completed,key=lambda r:(r["finished_at"],r["id"]),default=None)
        attempt=max(applicable,key=lambda r:(r["requested_at"],r["id"]),default=None)
        # A run finishing after a historical boundary was only pending then.
        attempt_status=(attempt["status"] if before(attempt["finished_at"]) else
                         "running" if before(attempt["started_at"]) else "queued") if attempt else None
        reasons=[]
        status="not_analyzed"
        if success:
            status="current"
            if success["strategy_version"]!=STRATEGY_VERSION:
                reasons.append("strategy_changed"); status="needs_refresh"
            if current:
                if success["input_revision"]!=self.dataset["input_revision"]:
                    reasons.append("new_data_not_analyzed"); status="needs_refresh"
            else:
                key=(at,inclusive)
                if key not in self._historical_raw_revisions:
                    e,b=s.telemetry_events,s.import_batches
                    self._historical_raw_revisions[key]=self.session.scalar(select(func.max(e.c.input_revision))
                        .select_from(e.join(b,and_(e.c.first_batch_id==b.c.id,e.c.dataset_id==b.c.dataset_id,e.c.source_id==b.c.source_id)))
                        .where(e.c.dataset_id==self.d,b.c.status=="accepted",
                               b.c.completed_at<=at if inclusive else b.c.completed_at<at))
                latest=self._historical_raw_revisions[key]
                if latest is not None and latest>success["input_revision"]:
                    reasons.append("new_data_not_analyzed"); status="needs_refresh"
                elif success["input_revision"]!=self.dataset["input_revision"]:
                    reasons.append("historical_catalog_freshness_uncertain")
                    if status=="current": status="unknown"
            summary=success["result_summary"]
            if not isinstance(summary,dict):
                reasons.append("coverage_unavailable"); status="needs_review"
            elif summary.get("reconciliation_conflict") or summary.get("coverage_errors"):
                conflicts=summary.get("conflict_incident_ids")
                exact=(isinstance(conflicts,list) and conflicts and not summary.get("conflict_scope_needs_review")
                       and len(conflicts)==summary.get("conflict_incident_count")
                       and summary.get("coverage_errors",[]) in ([],["reconciliation_conflict"]))
                if incident is None or not exact or incident in conflicts:
                    reasons.append("reconciliation_conflict"); status="needs_review"
        if revision and revision["qualification_state"]=="no_longer_qualifies":
            reasons.append("qualification_withdrawn"); status="needs_review"
        if attempt_status=="failed": reasons.append("last_analysis_failed")
        if attempt_status in ("queued","running"): reasons.append("analysis_in_progress")
        # Do not expose future result/terminal metadata in historical models.
        def ref(run):
            if not run: return None
            return {k:run[k] for k in ("id","service_id","input_revision","strategy_version","range_from","range_to","requested_at","finished_at")}
        return {"status":status,"reasons":tuple(reasons),"success":ref(success),"last_attempt_id":attempt["id"] if attempt else None,
                "last_attempt_status":attempt_status,"current_input_revision":self.dataset["input_revision"] if current else None}

    def coverage(self,at=None,inclusive=True):
        return {i:self.freshness(i,at,inclusive=inclusive) for i in self.ids
                if at is None or any(sv["id"]==i and (sv["created_at"]<=at if inclusive else sv["created_at"]<at) for sv in self.services)}

    def histories(self):
        if self._histories is not None: return self._histories
        out=[]
        for i in rows(self.session,s.incidents,*self.scope(s.incidents)):
            rr=rows(self.session,s.incident_revisions,*lc._scope(s.incident_revisions,i),order=(s.incident_revisions.c.revision_no,))
            if not rr or any(r["revision_no"]!=n or r["first_detected_at"]!=i["opened_at"]
                            or (n>1 and r["generated_at"]<rr[n-2]["generated_at"]) for n,r in enumerate(rr,1)):
                integrity()
            for r in rr:
                origin=next((a for a in self.runs if a["id"]==r["analysis_run_id"] and a["status"]=="succeeded"
                             and a["service_id"] in (None,i["service_id"])),None)
                if origin is None or origin["finished_at"] is None or origin["finished_at"]>self.record or r["generated_at"]>self.record:
                    integrity()
            ledger=lc._history(self.session,i,rr[-1])
            if ledger[-1]["occurred_at"]>self.record: integrity()
            out.append((i,rr,ledger))
        self._histories=out
        return out

    def state(self,history,at=None,inclusive=True):
        at=self.record if at is None else at
        i,rr,ledger=history
        before=lambda t:t<=at if inclusive else t<at
        evs=[e for e in ledger if before(e["occurred_at"])]
        if not evs: return None
        revisions=[r for r in rr if before(r["generated_at"])]
        if not revisions: integrity()
        r=revisions[-1]
        ack=next((e for e in evs if e["action"] in ("acknowledged","started")),None)
        resolution=next((e for e in evs if e["action"]=="resolved"),None)
        state={**i,"status":evs[-1]["to_status"],"lifecycle_version":len(evs),
               "acknowledged_at":ack["occurred_at"] if ack else None,"resolved_at":resolution["occurred_at"] if resolution else None}
        return {"incident":state,"revision":r,"service":next(x for x in self.services if x["id"]==i["service_id"]),
                "freshness":self.freshness(i["service_id"],at,inclusive=inclusive,incident=i["id"],revision=r)}

    def states(self,at=None,inclusive=True):
        return [x for hist in self.histories() if (x:=self.state(hist,at,inclusive)) is not None]

    def parent(self,incident,revision=None):
        i=self.one(s.incidents,incident,"incident_id")
        history=next(x for x in self.histories() if x[0]["id"]==i["id"])
        rr=history[1]
        if revision is not None:
            v.internal_id(revision,"revision_id")
        r=rr[-1] if revision is None else next((x for x in rr if x["id"]==revision),None)
        if r is None: missing("revision_id")
        return history,r

    def revrows(self,t,r,order=()):
        return rows(self.session,t,*self.scope(t),t.c.service_id==r["service_id"],t.c.incident_revision_id==r["id"],order=order)

    def evidence_link(self,x):
        r=self.one(s.incident_revisions,x["incident_revision_id"],"revision_id")
        i=self.one(s.incidents,r["incident_id"],"incident_id")
        return {**x,"incident_id":i["id"],"revision_no":r["revision_no"],"current_workflow_status":i["status"]}

    def event(self,event_id):
        v.internal_id(event_id,"event_id")
        if event_id in self._events: return self._events[event_id]
        e=self.one(s.telemetry_events,event_id,"event_id")
        t=TYPED[e["kind"]]
        data=lc._row(self.session,t,*self.scope(t),t.c.event_id==event_id)
        if data is None: integrity()
        ev=s.telemetry_events
        invalid=self.session.scalar(select(health._invalid_parent(self.dataset,self.record)).select_from(health._parents())
                                    .where(ev.c.id==event_id,*self.scope(ev)))
        if invalid is not False: integrity()
        result={"event":e,"data":data,"source":self._sources[e["source_id"]],"service":self._services[e["service_id"]]}
        if e["kind"]=="metric":
            stream=next((st for st in self._streams[e["service_id"]] if st.id==data["metric_stream_id"]),None)
            if stream is None: integrity()
            try:
                o=Observation(_ref(e),stream,data["window_start"],data["scalar_value"],data["numerator_count"],
                              data["denominator_count"],data["total_value"],data["sample_count"])
            except ValueError: integrity()
            eligible,why=eligibility(o)
            result.update(observation=o,value=o.value,unit=stream.definition.unit,
                          detector_eligible=eligible,eligibility_reason=why,
                          value_reason="zero_denominator" if o.exact_value is None else "numeric_limit" if o.value is None else None)
        self._events[event_id]=result
        return result

    def signal(self,signal_id):
        v.internal_id(signal_id,"signal_id")
        if signal_id in self._signals: return self._signals[signal_id]
        sig=self.one(s.detected_signals,signal_id,"signal_id")
        evidence=rows(self.session,s.signal_evidence,*self.scope(s.signal_evidence),
            s.signal_evidence.c.signal_id==signal_id,order=(s.signal_evidence.c.id,))
        revision_links=rows(self.session,s.incident_evidence,*self.scope(s.incident_evidence),s.incident_evidence.c.signal_id==signal_id)
        run=next((a for a in self.runs if a["id"]==sig["first_run_id"]),None)
        if run is None or run["status"]!="succeeded": integrity()
        anchor=self.event(sig["anchor_event_id"])
        result={"signal":{**sig,"unit":anchor.get("unit")},"anchor":anchor,"evidence":tuple({**x,"event":self.event(x["event_id"])} for x in evidence),
                "revision_links":tuple(self.evidence_link(x) for x in revision_links),"unassigned_reason":None if revision_links else
                "origin_run_reported_reconciliation_conflict" if (run["result_summary"] or {}).get("reconciliation_conflict") else "not_linked_to_investigation"}
        self._signals[signal_id]=result
        return result

    def evidence(self,r):
        result=[]
        for x in self.revrows(s.incident_evidence,r,(s.incident_evidence.c.id,)):
            fact=self.event(x["event_id"]) if x["event_id"] is not None else self.signal(x["signal_id"])
            result.append({**x,"fact":fact})
        return result

    def timeline(self,r):
        merged={}
        def add(event,role,reason,evidence_id,signal_id=None):
            k=event["event"]["id"]
            if k not in merged: merged[k]={"event":event,"memberships":[]}
            merged[k]["memberships"].append({"role":role,"reason":reason,"evidence_id":evidence_id,"signal_id":signal_id})
        for x in self.evidence(r):
            if x["event_id"] is not None:
                add(x["fact"],x["relationship"],x["explanation"],x["id"])
            else:
                sig=x["fact"]
                add(sig["anchor"],"anchor",x["explanation"],x["id"],x["signal_id"])
                for y in sig["evidence"]:
                    if y["role"] not in ("baseline","anchor"):
                        add(y["event"],y["role"],y["reason"],x["id"],x["signal_id"])
        return sorted(merged.values(),key=lambda x:(x["event"]["event"]["event_at"],x["event"]["event"]["id"]))

    def detail(self,incident,revision=None):
        hist,r=self.parent(incident,revision)
        snap=self.state(hist)
        hypotheses=self.revrows(s.cause_hypotheses,r,(s.cause_hypotheses.c.rank,))
        recommendations=self.revrows(s.recommendations,r,(s.recommendations.c.priority,))
        hs=self.revrows(s.hypothesis_evidence,r); rs=self.revrows(s.recommendation_evidence,r)
        return {**snap,"viewed_revision":r,"historical_view":revision is not None,
                "valid_actions":lc.allowed(snap["incident"]["status"],snap["incident"]["acknowledged_at"]) if revision is None and lc._selected(self.session)==self.d else (),
                "hypotheses":tuple({**x,"evidence_links":tuple(y for y in hs if y["hypothesis_id"]==x["id"])} for x in hypotheses),
                "recommendations":tuple({**x,"evidence_links":tuple(y for y in rs if y["recommendation_id"]==x["id"])} for x in recommendations),
                "evidence":page(self.evidence(r),limit=5),"timeline":page(self.timeline(r),limit=5),"lifecycle":hist[2]}

    def associations(self,event_id):
        self.event(event_id)
        direct=rows(self.session,s.incident_evidence,*self.scope(s.incident_evidence),s.incident_evidence.c.event_id==event_id)
        result=[{"kind":"incident_evidence","evidence":self.evidence_link(x)} for x in direct]
        links=rows(self.session,s.signal_evidence,*self.scope(s.signal_evidence),s.signal_evidence.c.event_id==event_id)
        signals={x["signal_id"] for x in links}
        anchors=rows(self.session,s.detected_signals,*self.scope(s.detected_signals),s.detected_signals.c.anchor_event_id==event_id)
        signals.update(x["id"] for x in anchors)
        for ident in sorted(signals):
            sig=self.signal(ident)
            roles=[x for x in links if x["signal_id"]==ident]
            if not any(x["role"]=="anchor" for x in roles) and sig["signal"]["anchor_event_id"]==event_id:
                roles.append({"role":"anchor","reason":"Persisted signal anchor"})
            for role in roles:
                result.append({"kind":"signal","role":role["role"],"reason":role["reason"],"signal":sig["signal"],
                               "revision_links":sig["revision_links"],"unassigned_reason":sig["unassigned_reason"]})
        return result

    def raw_list(self,kind,start,end,q,incident,revision,level,limit,offset,*,deployment_status=None,version=None,metric_definition_id=None,point_time=False):
        choice(kind,s.EVENT_KIND,"kind")
        choice(level,("debug","info","warning","error","critical"),"level")
        if level is not None and kind!="log": v.fail("level","Level applies only to logs.")
        choice(deployment_status,("succeeded","failed","in_progress","unknown"),"deployment_status")
        version_term=search(version)
        if (deployment_status is not None or version_term is not None) and kind!="deployment": v.fail("kind","Deployment filters require deployment kind.")
        if metric_definition_id is not None:
            if kind!="metric": v.fail("kind","Metric definition filter requires metric kind.")
            self.definition(metric_definition_id)
        term=search(q); w=interval(start,end)
        if (incident is None)!=(revision is None): v.fail("revision_id","Incident and revision must be supplied together.")
        linked=None
        if incident is not None:
            _,r=self.parent(incident,revision)
            linked={x["event"]["event"]["id"]:x["memberships"] for x in self.timeline(r)}
        e=s.telemetry_events
        predicates=list(self.scope(e))
        if kind: predicates.append(e.c.kind==kind)
        if w and point_time:
            predicates.extend((e.c.event_at>=w.start,e.c.event_at<w.end))
        elif w:
            # Interval metric membership differs from point event membership.
            m=s.metric_observations
            contained=select(m.c.event_id).where(m.c.dataset_id==self.d,m.c.window_start>=w.start,m.c.observed_at<=w.end)
            points=select(m.c.event_id).where(m.c.dataset_id==self.d,m.c.window_start.is_(None))
            predicates.append(or_(and_(e.c.event_at>=w.start,e.c.event_at<w.end,
                 or_(e.c.kind!="metric",e.c.id.in_(points))),and_(e.c.kind=="metric",e.c.id.in_(contained))))
        if deployment_status:
            predicates.append(e.c.id.in_(select(s.deployments.c.event_id).where(*self.scope(s.deployments),
                              s.deployments.c.deployment_status==deployment_status)))
        if metric_definition_id is not None:
            m,st=s.metric_observations,s.metric_streams
            predicates.append(e.c.id.in_(select(m.c.event_id).join(st,m.c.metric_stream_id==st.c.id)
                              .where(*self.scope(m),st.c.metric_definition_id==metric_definition_id)))
        if level: predicates.append(e.c.id.in_(select(s.log_events.c.event_id).where(s.log_events.c.level==level,*self.scope(s.log_events))))
        page([],limit,offset)
        stmt=select(e).where(*predicates).order_by(*( (e.c.event_at,e.c.id) if linked is not None else (e.c.event_at.desc(),e.c.id.desc())))
        if term is None and version_term is None and linked is None:
            total=self.session.scalar(select(func.count()).select_from(e).where(*predicates))
            subset=self.session.execute(stmt.limit(limit).offset(offset)).mappings()
            return {"items":tuple(self.event(x["id"]) for x in subset),"total":total,"limit":limit,"offset":offset}
        total=0; out=[]
        # Unicode casefold is intentional, not SQL LIKE (wildcards are literal).
        # Scan only bounded text fields; load complete provenance for page rows.
        log,dep,op=s.log_events,s.deployments,s.operational_events
        search_stmt=stmt
        if term is not None or version_term is not None:
            typed=(log,dep,op) if kind is None else tuple(t for k,t in TYPED.items() if k==kind and k!="metric")
            for t in typed:
                search_stmt=search_stmt.outerjoin(t,and_(e.c.id==t.c.event_id,e.c.dataset_id==t.c.dataset_id,e.c.service_id==t.c.service_id))
                search_stmt=search_stmt.add_columns(*(t.c[k].label(t.name+"_"+k) for k in
                    ("message","error_code","trace_id","summary","event_type","version") if k in t.c))
        for x in self.session.execute(search_stmt.execution_options(yield_per=500)).mappings():
            if linked is not None and x["id"] not in linked: continue
            words=[z or "" for k,z in x.items() if k.startswith(("log_events_","deployments_","operational_events_"))]
            if kind!="log": words.extend((x["external_event_key"],x["kind"]))
            if term and not any(term in str(z).casefold() for z in words): continue
            if version_term and version_term not in (x.get("deployments_version") or "").casefold(): continue
            if offset<=total<offset+limit:
                out.append({**self.event(x["id"]),"memberships":linked[x["id"]] if linked is not None else ()})
            total+=1
        return {"items":tuple(out),"total":total,"limit":limit,"offset":offset}

    def definition(self,ident):
        v.internal_id(ident,"metric_definition_id")
        r=lc._row(self.session,s.metric_definitions,s.metric_definitions.c.dataset_id==self.d,s.metric_definitions.c.id==ident)
        if r is None: missing("metric_definition_id")
        return r

    def metric_streams(self,key,service=None):
        return tuple(st for i in self.ids if service is None or i==service for st in self._streams[i]
                     if st.definition.metric_key==key)

    def observations(self,stream,w,bound=None,*,detector_history=False):
        m,e=s.metric_observations,s.telemetry_events
        membership=(and_(m.c.observed_at>=w.start,m.c.observed_at<=w.end) if detector_history else
                    or_(and_(m.c.window_start.is_(None),m.c.observed_at>=w.start,m.c.observed_at<w.end),
                        and_(m.c.window_start>=w.start,m.c.observed_at<=w.end)))
        pred=(m.c.dataset_id==self.d,m.c.service_id==stream.service_id,m.c.metric_stream_id==stream.id,membership)
        if detector_history:
            pred=(*pred[:3],m.c.observed_at>=w.start,m.c.observed_at<=w.end)
        n=self.session.scalar(select(func.count()).select_from(m).where(*pred))
        if bound and n>bound: return None,n
        invalid=self.session.scalar(select(e.c.id).select_from(health._parents().join(m,and_(m.c.event_id==e.c.id,
                   m.c.dataset_id==e.c.dataset_id,m.c.service_id==e.c.service_id)))
                   .where(*pred,health._invalid_parent(self.dataset,self.record)).limit(1))
        if invalid is not None: integrity()
        stmt=select(m,e).join(e,and_(m.c.event_id==e.c.id,m.c.dataset_id==e.c.dataset_id,
                m.c.service_id==e.c.service_id)).where(*pred).order_by(m.c.observed_at,m.c.event_id)
        obs=[]
        for row in self.session.execute(stmt).mappings():
            ref=_ref({k:row[e.c[k]] for k in e.c.keys()})
            if row["representation"]!=stream.representation or row["observed_at"]!=ref.event_at: integrity()
            try:
                obs.append(Observation(ref,stream,row["window_start"],row["scalar_value"],row["numerator_count"],
                                       row["denominator_count"],row["total_value"],row["sample_count"]))
            except ValueError: integrity()
        if len(obs)!=n: integrity()
        return obs,n

    def metric(self,key,w):
        streams=self.metric_streams(key)
        if w is None: return {"metric_key":key,"value":None,"reason":"no_data","comparison":None}
        def calc(win):
            return summarize(dataset_id=self.d,service_ids=self.ids,metric_key=key,streams=streams,
                             observations=tuple(o for st in streams for o in self.observations(st,win)[0]),window=win)
        current=calc(w)
        try: prior=w.previous()
        except ValueError: v.fail("event_range","Prior metric period is not representable.")
        comparison=compare(current,calc(prior))
        return comparison

    def series(self,key,w,service=None):
        output=[]
        for stream in self.metric_streams(key,service):
            obs,n=self.observations(stream,w,5000) if w else ([],0)
            if obs is None:
                output.append({"stream":stream,"total":n,"reason":"range_too_large","points":()}); continue
            sig=s.detected_signals
            markers=defaultdict(list)
            if obs:
                for x in rows(self.session,sig,*self.scope(sig),sig.c.service_id==stream.service_id,
                              sig.c.metric_definition_id==stream.definition_id,sig.c.event_at>=w.start,sig.c.event_at<=w.end,
                              order=(sig.c.id,)):
                    markers[x["anchor_event_id"]].append(x)
            points=[]
            freshness=self.freshness(stream.service_id)
            # Include preceding eligible observations without mutating/publishing detector results.
            evaluations={}
            reconstruction_reason="no_data"
            if obs:
                try: lower=w.start-HISTORY_WINDOW
                except OverflowError: lower=w.start.replace(year=1,month=1,day=1,hour=0,minute=0,second=0,microsecond=0)
                raw=s.telemetry_events
                raw_count=self.session.scalar(select(func.count()).select_from(raw).where(*self.scope(raw),
                    raw.c.service_id==stream.service_id,raw.c.event_at>=lower,raw.c.event_at<=w.end))
                context=None if raw_count>PER_SERVICE_LIMIT else self.observations(stream,TimeRange(lower,w.end),PER_SERVICE_LIMIT,detector_history=True)[0]
                reconstruction_reason="history_limit_exceeded" if context is None else None
                if context is not None:
                    evaluations={x.observation.ref.event_id:x for x in evaluate_stream(stream,context,detected_at=self.record)}
            for o in obs:
                marks=tuple(markers[o.ref.event_id])
                baselines=tuple(dict.fromkeys(x["baseline_value"] for x in marks if x["baseline_value"] is not None))
                ev=evaluations.get(o.ref.event_id)
                reconstructed=ev.baseline_value if ev and ev.flags.baseline_reason is None else None
                baseline=baselines[0] if len(baselines)==1 else reconstructed if not baselines else None
                reason=None if len(baselines)==1 else "multiple_persisted_baselines" if baselines else ev.flags.baseline_reason if ev else reconstruction_reason
                points.append({"event_id":o.ref.event_id,"event_at":o.ref.event_at,"window_start":o.window_start,
                    "representation":stream.representation,"unit":stream.definition.unit,"value":o.value,"observation":o,
                    "detector_markers":marks,"baseline_value":baseline,
                    "baseline_eligible":baseline is not None and (bool(baselines) or (ev is not None and ev.flags.eligible and reason is None)),
                    "baseline_reason":reason,"baseline_origin":"persisted" if len(baselines)==1 else
                    "reconstructed" if not baselines and ev is not None and reconstructed is not None else None,
                    "baseline_event_ids":tuple(y.event_id for y in ev.baseline) if not baselines and ev else (),
                    "eligibility_reason":eligibility(o)[1],
                    "freshness":freshness})
            # Actual deployment/operational context, never a causal assertion.
            e=s.telemetry_events
            changes=[]; change_count=0
            if w:
                pred=(*self.scope(e),e.c.service_id==stream.service_id,
                      e.c.kind.in_(("deployment","operational")),e.c.event_at>=w.start,e.c.event_at<w.end)
                change_count=self.session.scalar(select(func.count()).select_from(e).where(*pred))
                changes=self.session.scalars(select(e.c.id).where(*pred).order_by(e.c.event_at,e.c.id).limit(100)).all()
            output.append({"stream":stream,"total":n,"reason":None if n else "no_data","points":tuple(points),
                "associated_changes":{"items":tuple(self.event(x) for x in changes),"total":change_count,"limit":100,"offset":0},
                "change_basis":"same_service_event_window_context_not_causality","freshness":freshness})
        return tuple(output)

    def analytics(self,w):
        grain, trend=h.buckets(w)
        histories=self.histories()
        begin={x["incident"]["id"]:x for x in self.states(w.start,False)}
        end={x["incident"]["id"]:x for x in self.states(w.end,False)}
        cohorts={k:[] for k in ("opened","resolved","acknowledged","active_before_start","active_before_end")}
        durations={"resolution":[],"acknowledgement":[],"in_progress":[]}
        for hist in histories:
            i,rr,ledger=hist
            ident=i["id"]
            by_id={r["id"]:r for r in rr}
            for name,states in (("active_before_start",begin),("active_before_end",end)):
                if ident in states and states[ident]["incident"]["status"] in h.ACTIVE:
                    cohorts[name].append(states[ident])
            first_ack=next((e for e in ledger if e["action"] in ("acknowledged","started")),None)
            started=next((e for e in ledger if e["action"]=="started"),None)
            for kind,act in (("opened",ledger[0]),("acknowledged",first_ack),
                             ("resolved",next((e for e in ledger if e["action"]=="resolved"),None))):
                if act is None or not w.start<=act["occurred_at"]<w.end: continue
                if ident not in end: integrity()
                cohorts[kind].append({**end[ident],"action":act,"action_revision":by_id[act["observed_revision_id"]]})
                delta=micros(act["occurred_at"]-ledger[0]["occurred_at"])
                if kind=="resolved":
                    durations["resolution"].append(delta)
                    if started: durations["in_progress"].append(micros(act["occurred_at"]-started["occurred_at"]))
                if kind=="acknowledged": durations["acknowledgement"].append(delta)
        opened,resolved,ack=(len(cohorts[k]) for k in ("opened","resolved","acknowledged"))
        b0,b1=(len(cohorts[k]) for k in ("active_before_start","active_before_end"))
        if b1!=b0+opened-resolved: integrity()
        creation=max(self.dataset["created_at"],self.services[0]["created_at"]) if self.service is not None else self.dataset["created_at"]
        available=w.end>creation
        start_available=w.start>creation
        cov=self.coverage(w.end,False)
        def severity(items,action=False):
            counts=dict.fromkeys(h.SEVERITIES,0); stale=counts.copy(); withdrawn=0
            for x in items:
                r=x["action_revision"] if action else x["revision"]
                if not action and r["qualification_state"]=="no_longer_qualifies": withdrawn+=1
                else:
                    counts[r["severity"]]+=1
                    if not action and x["freshness"]["status"]!="current": stale[r["severity"]]+=1
            return {"counts":counts,"stale_subset":stale,"withdrawn":withdrawn}
        ranking=Counter(x["incident"]["service_id"] for x in cohorts["opened"])
        services={x["id"]:x for x in self.services}
        service_ranking=tuple({"service":services[k],"count":n} for k,n in sorted(ranking.items(),
                                  key=lambda kv:(-kv[1],services[kv[0]]["display_name"].casefold(),services[kv[0]]["service_key"],kv[0])))
        qualified=[x for x in cohorts["opened"] if x["revision"]["qualification_state"]=="qualified"]
        completion=sum(x["incident"]["status"]=="resolved" for x in cohorts["opened"])
        for bucket in trend:
            lo,hi=bucket["from"],bucket["to"]
            exists=hi>creation
            bucket.update(available=exists,partial=bucket["partial"] or lo<creation<hi,
               opened=sum(lo<=x["action"]["occurred_at"]<hi for x in cohorts["opened"]) if exists else None,
               resolved=sum(lo<=x["action"]["occurred_at"]<hi for x in cohorts["resolved"]) if exists else None)
        for items in cohorts.values():
            items.sort(key=lambda x:(x.get("action",{}).get("occurred_at",x["incident"]["opened_at"]),x["incident"]["id"]))
        metrics={"opened":opened,"resolved":resolved,"acknowledged":ack,"backlog_start":b0 if start_available else None,
                 "backlog_end":b1,"status_at_end":{k:sum(x["incident"]["status"]==k for x in end.values()) for k in s.STATUS},
                 "active_severity":severity(cohorts["active_before_end"]),"opened_severity":severity(cohorts["opened"],True),
                 "resolution_severity":severity(cohorts["resolved"],True),"services_investigated":len(ranking),
                 "service_ranking":service_ranking,"services_qualifying":len({x["incident"]["service_id"] for x in qualified}),
                 "services_stale_qualified":len({x["incident"]["service_id"] for x in qualified if x["freshness"]["status"]!="current"}),
                 "services_withdrawn":len({x["incident"]["service_id"] for x in cohorts["opened"] if x["revision"]["qualification_state"]=="no_longer_qualifies"}),
                 "completion":{"numerator":completion,"denominator":opened,"percent":100*completion/opened if opened else None},
                 "durations":{k:h.duration(d) for k,d in durations.items()}}
        if not available: metrics={k:None for k in metrics}
        # A selected service that did not yet exist cannot supply history.
        if self.service is not None and not any(x["created_at"]<w.end for x in self.services):
            available=False; metrics={k:None for k in metrics}
            for b in trend: b.update(available=False,opened=None,resolved=None)
        return {"record_range":w,"record_as_of":self.record,"basis":"investigation_record_time_utc",
                "available":available,"partial":w.start<creation or any(x["created_at"]>=w.start for x in self.services),
                "history_start":creation,"service_ids_at_start":tuple(x["id"] for x in self.services if x["created_at"]<w.start),
                "service_ids_at_end":tuple(cov),"coverage":cov,"coverage_at_start":self.coverage(w.start,False),"metrics":metrics,"granularity":grain,"trend":tuple(trend),
                "cohorts":cohorts}

    def dashboard(self,w):
        active=sorted((x for x in self.states() if x["incident"]["status"] in h.ACTIVE),key=h.rank)
        cov=self.coverage()
        comparison={"previous_count":None,"delta":None,"previous_as_of":None,"reason":"no_event_range"}
        if w:
            try: prior=self.record-(w.end-w.start)
            except OverflowError: v.fail("range","Prior record snapshot not representable.")
            comparison["previous_as_of"]=prior
            previous_cov=self.coverage(prior)
            if prior<self.dataset["created_at"] or tuple(previous_cov)!=self.ids:
                comparison["reason"]="historical_scope_unavailable"
            elif not self.ids or any(x["status"]!="current" for x in (*cov.values(),*previous_cov.values())):
                comparison["reason"]="analysis_coverage_unavailable"
            else:
                prev=sum(x["incident"]["status"] in h.ACTIVE for x in self.states(prior))
                comparison.update(previous_count=prev,delta=len(active)-prev,reason=None)
        focal=self.detail(active[0]["incident"]["id"]) if active else None
        service=focal["incident"]["service_id"] if focal else self.service
        return {"dataset":self.dataset,"service_ids":self.ids,"record_as_of":self.record,"dataset_event_as_of":self.e,
                "event_range":w,"coverage":cov,"active_count":len(active),
                "active_needs_review":sum(x["freshness"]["status"]!="current" for x in active),
                "active_withdrawn":sum(x["revision"]["qualification_state"]=="no_longer_qualifies" for x in active),
                "active_not_current":sum(x["freshness"]["status"]!="current" and x["revision"]["qualification_state"]=="qualified" for x in active),
                "active_comparison":comparison,"active":page(active,5),"focal":focal,
                "metrics":{key:self.metric(key,w) for key in CORE},
                "chart_service_id":service,"series":{key:self.series(key,w,service) for key in CORE} if service is not None else {},
                "health":health.read_health(self.session,self.d,service_id=self.service,clock=lambda:self.record)}


class Reads:
    """Application entry points. Each opens exactly one committed read transaction."""
    def __init__(self,database,*,clock=lambda:datetime.now(timezone.utc)):
        self.database,self.clock=database,clock
        self.meta={}

    @contextmanager
    def _read(self,dataset_id,service_id=None):
        with lc._boundary(self.database) as session:
            # Anchor after establishing SQLite snapshot (SELECT); a concurrent
            # writer cannot change the subsequent panels.
            v.internal_id(dataset_id,"dataset_id")
            require_dataset(session,dataset_id)
            try: record=instant(self.clock())
            except (ValueError,TypeError,OverflowError): v.fail("record_time","Invalid read clock.","storage_unavailable")
            read=_Read(session,dataset_id,service_id,record)
            active=lc._selected(session)
            self.meta={"dataset_id":dataset_id,"service_id":service_id,"input_revision":read.dataset["input_revision"],
                       "dataset_kind":read.dataset["kind"],"record_as_of":record,"event_as_of":read.e,
                       "active_dataset_id":active,"selected_dataset":active==dataset_id}
            yield read

    def dashboard(self,dataset_id=None,*,service_id=None,start=None,end=None):
        if dataset_id is None:
            with lc._boundary(self.database) as session:
                selected=lc._selected(session)
                try: record=instant(self.clock())
                except (ValueError,TypeError,OverflowError): v.fail("record_time","Invalid read clock.","storage_unavailable")
                if selected is None:
                    return {"dataset":None,"record_as_of":record,"event_range":None,"active_count":None,"focal":None,
                            "active":page([],5),"metrics":{k:{"value":None,"reason":"no_dataset"} for k in CORE},
                            "series":{},"health":None,"reason":"no_dataset"}
                read=_Read(session,selected,service_id,record)
                return read.dashboard(read.event_window(start,end))
        with self._read(dataset_id,service_id) as read:
            return read.dashboard(read.event_window(start,end))

    def metrics_summary(self,dataset_id,*,service_id=None,metric_key=None,start=None,end=None):
        with self._read(dataset_id,service_id) as read:
            w=read.event_window(start,end)
            keys=CORE if metric_key is None else (metric_key,)
            if metric_key is not None: self._metric_key(read,metric_key)
            return {"event_range":w,"dataset_event_as_of":read.e,"record_as_of":read.record,
                    "metrics":{k:read.metric(k,w) for k in keys}}

    @staticmethod
    def _metric_key(read,key):
        t=s.metric_definitions
        if not isinstance(key,str) or not key.strip() or len(key)>64: v.fail("metric_key","Invalid metric key.")
        if key not in (*CORE,"db_connections") and not read.session.scalar(select(t.c.id).where(t.c.dataset_id==read.d,t.c.metric_key==key)):
            missing("metric_key")

    def metrics_series(self,dataset_id,metric_key,*,service_id=None,start=None,end=None):
        with self._read(dataset_id,service_id) as read:
            self._metric_key(read,metric_key)
            w=read.event_window(start,end)
            series=read.series(metric_key,w)
            return {"event_range":w,"record_as_of":read.record,"series":series,"reason":"no_configured_stream" if not series else None}

    def incidents(self,dataset_id,*,service_id=None,status=None,severity=None,q=None,start=None,end=None,limit=50,offset=0):
        choice(status,s.STATUS,"status"); choice(severity,s.SEVERITY,"severity")
        term=search(q); w=interval(start,end)
        with self._read(dataset_id,service_id) as read:
            selected=[x for x in read.states() if (status is None or x["incident"]["status"]==status)
                   and (severity is None or x["revision"]["severity"]==severity)
                   and (not w or w.start<=x["incident"]["opened_at"]<w.end)
                   and (not term or any(term in z.casefold() for z in (x["revision"]["title"],x["revision"]["summary"])))]
            return page(sorted(selected,key=h.rank),limit,offset)

    def incident(self,dataset_id,incident_id,*,service_id=None,revision_id=None):
        with self._read(dataset_id,service_id) as read: return read.detail(incident_id,revision_id)

    def revisions(self,dataset_id,incident_id,*,service_id=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            hist,_=read.parent(incident_id)
            return page(hist[1][::-1],limit,offset)

    def lifecycle(self,dataset_id,incident_id,*,service_id=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            hist,_=read.parent(incident_id)
            return page(hist[2],limit,offset)

    def evidence(self,dataset_id,incident_id,revision_id,*,service_id=None,relationship=None,limit=50,offset=0):
        choice(relationship,("symptom","context","candidate_change","conflicting"),"relationship")
        with self._read(dataset_id,service_id) as read:
            _,r=read.parent(incident_id,revision_id)
            return page([x for x in read.evidence(r) if relationship is None or x["relationship"]==relationship],limit,offset)

    def timeline(self,dataset_id,incident_id,revision_id,*,service_id=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            _,r=read.parent(incident_id,revision_id)
            return page(read.timeline(r),limit,offset)

    def linked_evidence(self,dataset_id,incident_id,revision_id,kind,link_id,*,service_id=None,limit=50,offset=0):
        choice(kind,("hypothesis","recommendation"),"kind")
        if kind is None: v.fail("kind","Evidence parent kind required.")
        with self._read(dataset_id,service_id) as read:
            _,r=read.parent(incident_id,revision_id)
            t,link=(s.cause_hypotheses,s.hypothesis_evidence) if kind=="hypothesis" else (s.recommendations,s.recommendation_evidence)
            v.internal_id(link_id,f"{kind}_id")
            if not any(x["id"]==link_id for x in read.revrows(t,r)): missing(f"{kind}_id")
            evidence={x["id"]:x for x in read.evidence(r)}
            return page([{**x,"evidence":evidence[x["incident_evidence_id"]]} for x in read.revrows(link,r,(link.c.id,))
                         if x[f"{kind}_id"]==link_id],limit,offset)

    def events(self,dataset_id,*,service_id=None,kind=None,start=None,end=None,q=None,incident_id=None,revision_id=None,level=None,limit=50,offset=0,point_time=False):
        with self._read(dataset_id,service_id) as read:
            return read.raw_list(kind,start,end,q,incident_id,revision_id,level,limit,offset,point_time=point_time)

    def event(self,dataset_id,event_id,*,service_id=None):
        with self._read(dataset_id,service_id) as read:
            return {**read.event(event_id),"associations":page(read.associations(event_id),5)}

    def associations(self,dataset_id,event_id,*,service_id=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            return page(read.associations(event_id),limit,offset)

    def logs(self,dataset_id,**kwargs):
        return self.events(dataset_id,kind="log",**kwargs)

    def deployments(self,dataset_id,*,service_id=None,start=None,end=None,incident_id=None,revision_id=None,
                    deployment_status=None,version=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            return read.raw_list("deployment",start,end,None,incident_id,revision_id,None,limit,offset,
                                 deployment_status=deployment_status,version=version)

    def observations(self,dataset_id,*,service_id=None,metric_definition_id=None,start=None,end=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            return read.raw_list("metric",start,end,None,None,None,None,limit,offset,metric_definition_id=metric_definition_id)

    def signal_evidence(self,dataset_id,signal_id,*,service_id=None,role=None,limit=50,offset=0):
        choice(role,("anchor","baseline","support","context"),"role")
        with self._read(dataset_id,service_id) as read:
            return page([x for x in read.signal(signal_id)["evidence"] if role is None or x["role"]==role],limit,offset)

    def analysis_runs(self,dataset_id,*,service_id=None,status=None,limit=50,offset=0):
        choice(status,("queued","running","succeeded","failed"),"status")
        with self._read(dataset_id,service_id) as read:
            return page(sorted((r for r in read.runs if (service_id is None or r["service_id"] in (None,service_id))
                                and (status is None or r["status"]==status)),key=lambda r:(r["requested_at"],r["id"]),reverse=True),limit,offset)

    def analysis_run(self,dataset_id,run_id,*,service_id=None):
        v.internal_id(run_id,"run_id")
        with self._read(dataset_id,service_id) as read:
            run=next((r for r in read.runs if r["id"]==run_id and (service_id is None or r["service_id"] in (None,service_id))),None)
            if run is None: missing("run_id")
            return run

    def health(self,dataset_id,*,service_id=None,event_as_of=None,limit=50,offset=0):
        with self._read(dataset_id,service_id) as read:
            snap=health.read_health(read.session,dataset_id,service_id=service_id,event_as_of=event_as_of,clock=lambda:read.record)
            return {"snapshot":snap,"services":page(snap.services,limit,offset)}

    def signal(self,dataset_id,signal_id,*,service_id=None):
        with self._read(dataset_id,service_id) as read: return read.signal(signal_id)

    def metric_definition_series(self,dataset_id,service_id,metric_definition_id,*,start=None,end=None):
        v.internal_id(service_id,"service_id")
        with self._read(dataset_id,service_id) as read:
            definition=read.definition(metric_definition_id)
            w=read.event_window(start,end)
            series=read.series(definition["metric_key"],w)
            if any(x["reason"]=="range_too_large" for x in series):
                v.fail("range","Series exceeds 5000 points; narrow the event range.","range_too_large")
            return {"event_range":w,"dataset_event_as_of":read.e,"record_as_of":read.record,
                    "definition":definition,"series":series,"reason":None if series else "no_registered_stream"}

    def analytics(self,dataset_id,*,service_id=None,record_from=None,record_to=None,start=None,end=None):
        with self._read(dataset_id,service_id) as read:
            a=read.analytics(read.record_window(record_from,record_to))
            del a["cohorts"]
            w=read.event_window(start,end)
            onsets=[x for x in read.states() if w is not None and w.start<=x["revision"]["started_at"]<w.end]
            return {**a,"event_range":w,"event_metrics":{k:read.metric(k,w) for k in (*CORE,"db_connections")},
                    "event_onsets":{"basis":"reconstructed_event_onsets_as_of_record_snapshot","as_of":read.record,
                       "qualified":sum(x["revision"]["qualification_state"]=="qualified" for x in onsets) if w else None,
                       "withdrawn":sum(x["revision"]["qualification_state"]=="no_longer_qualifies" for x in onsets) if w else None}}

    def analytics_incidents(self,dataset_id,cohort,*,record_from,record_to,service_id=None,limit=50,offset=0):
        choice(cohort,("opened","resolved","acknowledged","active_before_start","active_before_end"),"cohort")
        if cohort is None or record_from is None or record_to is None: v.fail("cohort","Cohort and record bounds required.")
        with self._read(dataset_id,service_id) as read:
            a=read.analytics(read.record_window(record_from,record_to))
            return {**page(a["cohorts"][cohort],limit,offset),"record_range":a["record_range"],"available":a["available"]}
