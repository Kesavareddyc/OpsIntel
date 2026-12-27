"""G4.2 read-only raw service health, coherent record/event clocks.

No incident/read-model/analytics materialization, transport or UI. The
session-level function is available for later coherent composite reads.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlalchemy import BigInteger, and_, cast, func, or_, select

from app.application.catalog import require_dataset
from app.application.detector_inputs import PER_SERVICE_LIMIT, DATASET_LIMIT, _ref
from app.domain.detection.oie import HISTORY_WINDOW, PAIR_US, RATIO_MIN, MEAN_MIN
from app.domain.health import engine as h
from app.domain.ingestion import validation as v
from app.domain.telemetry.metrics import Definition
from app.domain.telemetry.observations import Observation, LogObservation, Stream, instant
from app.persistence import schema as s


@dataclass(frozen=True)
class ServiceHealth:
    service_id: int
    service_key: str
    display_name: str
    last_telemetry_at: datetime | None
    last_ingested_at: datetime | None
    event_age_seconds: float | None
    arrival_age_seconds: float | None
    considered_event_count: int
    recorded: h.Recorded
    current_status: str | None
    freshness: str
    freshness_reasons: tuple[str,...]


@dataclass(frozen=True)
class HealthSnapshot:
    dataset_id: int
    dataset_kind: str
    input_revision: int
    record_as_of: datetime
    dataset_event_as_of: datetime | None
    event_as_of: datetime | None
    reconstructed: bool
    provenance: str
    services: tuple[ServiceHealth,...]


def _now():
    return datetime.now(timezone.utc)


def _chunks(ids):
    ids = sorted(set(ids))
    for i in range(0,len(ids),500):
        yield ids[i:i+500]


def _parents():
    ev,b,src = s.telemetry_events,s.import_batches,s.telemetry_sources
    return ev.outerjoin(b,and_(b.c.id==ev.c.first_batch_id,b.c.dataset_id==ev.c.dataset_id,b.c.source_id==ev.c.source_id)).outerjoin(
        src,and_(src.c.id==ev.c.source_id,src.c.dataset_id==ev.c.dataset_id))


def _invalid_parent(dataset, record):
    ev,b,src = s.telemetry_events,s.import_batches,s.telemetry_sources
    return or_(b.c.id.is_(None),src.c.id.is_(None),b.c.status!="accepted",b.c.completed_at.is_(None),
        src.c.kind!=("demo" if dataset["kind"]=="demo" else "import"),
        ev.c.input_revision>dataset["input_revision"],ev.c.ingested_at<b.c.received_at,
        ev.c.ingested_at>b.c.completed_at,b.c.completed_at>record)


def _typed_missing():
    ev = s.telemetry_events
    return or_(*(and_(ev.c.kind==kind,~select(t.c.event_id).where(t.c.event_id==ev.c.id,
                    t.c.dataset_id==ev.c.dataset_id,t.c.service_id==ev.c.service_id).exists())
                 for kind,t in (("metric",s.metric_observations),("log",s.log_events),("deployment",s.deployments),
                                ("operational",s.operational_events))))


def _streams(session,d,service):
    st,df=s.metric_streams,s.metric_definitions
    query=select(st,df.c.metric_key,df.c.display_name,df.c.unit,df.c.semantic_kind,df.c.definition_version,
                 df.c.description).join(df,and_(df.c.id==st.c.metric_definition_id,df.c.dataset_id==st.c.dataset_id))
    result=[]
    for r in session.execute(query.where(st.c.dataset_id==d,st.c.service_id==service).order_by(st.c.id)).mappings():
        definition=Definition(r["metric_key"],r["display_name"],r["unit"],r["semantic_kind"],r["description"],r["definition_version"])
        result.append(Stream(d,service,r["source_id"],r["id"],r["metric_definition_id"],definition,r["representation"]))
    return tuple(result)


def _utc_microseconds(column):
    # Approved SQLite UTCDateTime persists YYYY-MM-DD HH:MM:SS.ffffff.
    # Split whole seconds and fractional microseconds: julianday/strftime
    # with fractions would round at the exact 10-minute boundary.
    return cast(func.strftime("%s",func.substr(column,1,19)),BigInteger)*1_000_000 + cast(func.substr(column,21,6),BigInteger)


def _eligibility_selector(session, stream, end):
    """One older/latest eligible metadata row, without materializing old history.

    SQL preselection uses shared detector sample minima and health duration;
    pure domain eligibility rechecks the selected typed observation.
    """
    m=s.metric_observations
    predicates=[m.c.metric_stream_id==stream.id,m.c.dataset_id==stream.dataset_id,
                m.c.service_id==stream.service_id,m.c.observed_at<=end]
    if stream.representation in ("count_ratio","sample_mean"):
        predicates.append(m.c.denominator_count>=RATIO_MIN if stream.representation=="count_ratio" else m.c.sample_count>=MEAN_MIN)
        if session.get_bind().dialect.name=="sqlite":
            span=_utc_microseconds(m.c.observed_at)-_utc_microseconds(m.c.window_start)
        else:
            span=func.extract("epoch",m.c.observed_at-m.c.window_start)*1_000_000
        predicates.extend((span>0,span<=PAIR_US))
    return session.scalar(select(m.c.event_id).where(*predicates).order_by(m.c.observed_at.desc()).limit(1))


def _plan(session,d,service,end,lower):
    streams=_streams(session,d,service)
    m=s.metric_observations
    extra=set()
    eligible_ids={}
    for stream in streams:
        key=stream.definition.metric_key
        if not stream.canonical or key not in h.HEALTH_STREAMS:
            continue
        # Immediate predecessor even if otherwise outside bounded baseline.
        older=session.scalar(select(m.c.event_id).where(m.c.dataset_id==d,m.c.service_id==service,
                     m.c.metric_stream_id==stream.id,m.c.observed_at<lower).order_by(m.c.observed_at.desc()).limit(1))
        if older is not None:
            extra.add(older)
        if key in h.CORE and stream.representation==h.CORE[key]:
            ident=_eligibility_selector(session,stream,end)
            if ident is not None:
                eligible_ids[key]=ident
    # Count any metadata-only rows outside the main window exactly once.
    ev=s.telemetry_events
    outside=set(extra)
    for key,ident in eligible_ids.items():
        at=session.scalar(select(ev.c.event_at).where(ev.c.id==ident,ev.c.dataset_id==d,ev.c.service_id==service))
        if at is None or at>end:
            raise ValueError("Missing eligible raw parent.")
        if at<lower:
            outside.add(ident)
    return streams,extra,eligible_ids,outside


def _load(session,dataset,service,record,end,lower,count,plan):
    ev=s.telemetry_events
    streams,extra,eligible_ids,outside=plan
    indexed={stream.id:stream for stream in streams}
    scope=(ev.c.dataset_id==dataset["id"],ev.c.service_id==service)
    invalid=_invalid_parent(dataset,record)
    query=select(ev,invalid.label("invalid")).select_from(_parents()).where(*scope)
    parents={}
    for row in session.execute(query.where(ev.c.event_at>=lower,ev.c.event_at<=end)).mappings():
        if row["invalid"]:
            raise ValueError("Invalid raw provenance.")
        parents[row["id"]]=(row["kind"],_ref(row))
    if len(parents)!=count:
        raise ValueError("Incomplete raw snapshot.")
    for chunk in _chunks(outside):
        for row in session.execute(query.where(ev.c.id.in_(chunk))).mappings():
            if row["invalid"] or row["event_at"]>=lower:
                raise ValueError("Invalid predecessor or eligible provenance.")
            parents[row["id"]]=(row["kind"],_ref(row))
    if len(parents)!=count+len(outside):
        raise ValueError("Missing older raw reference.")
    observations,logs,context,seen=[],[],[],set()
    metadata={}
    for kind,table in (("metric",s.metric_observations),("log",s.log_events),("deployment",s.deployments),
                       ("operational",s.operational_events)):
        for chunk in _chunks(parents):
            for row in session.execute(select(table).where(table.c.event_id.in_(chunk))).mappings():
                ident=row["event_id"]
                stored_kind,ref=parents[ident]
                if (stored_kind!=kind or (row["dataset_id"],row["service_id"])!=(dataset["id"],service) or ident in seen):
                    raise ValueError("Invalid typed payload scope.")
                seen.add(ident)
                if kind=="metric":
                    stream=indexed.get(row["metric_stream_id"])
                    if stream is None or row["observed_at"]!=ref.event_at or row["representation"]!=stream.representation or row["source_id"]!=ref.source_id:
                        raise ValueError("Invalid metric provenance.")
                    o=Observation(ref,stream,row["window_start"],row["scalar_value"],row["numerator_count"],
                                  row["denominator_count"],row["total_value"],row["sample_count"])
                    if ident in eligible_ids.values():
                        metadata[stream.definition.metric_key]=o
                    # Metadata-only old eligible rows aren't detector history.
                    if ref.event_at>=lower or ident in extra:
                        observations.append(o)
                elif kind=="log":
                    logs.append(LogObservation(ref,row["level"],row["message"],row["error_code"],row["trace_id"],
                                               v.json_object(row["context"],"context")))
                else:
                    context.append(ref)
    if seen!=set(parents) or set(metadata)!=set(eligible_ids):
        raise ValueError("Missing typed payload.")
    return h.evaluate(streams=streams,observations=tuple(observations),logs=tuple(logs),context=tuple(context),
                     latest_eligible=metadata,event_as_of=end,record_as_of=record)


def _response(service,last,arrival,n,recorded,dataset,record,end,history,common_future):
    if dataset["kind"]=="demo":
        recorded=replace(recorded,coverage=tuple(replace(c,eligible_age_seconds=None) for c in recorded.coverage))
    if history:
        current,freshness,reasons=None,"reconstructed",("historical_event_time_not_current",)
    elif dataset["kind"]=="demo":
        current,freshness,reasons=None,"recorded_demo",("synthetic_event_clock_not_live",)
    else:
        reasons=[]
        if common_future or (last is not None and last>record):
            reasons.append("event_clock_skew")
        if not last:
            reasons.append("no_telemetry")
        for c in recorded.coverage:
            if c.latest_eligible is None:
                reasons.append(f"{c.metric_key}:missing_eligible_core")
            elif not record-h.WINDOW<=c.latest_eligible.event_at<=record:
                reasons.append(f"{c.metric_key}:stale_or_future_core")
        if recorded.reason in ("health_limit_exceeded","invalid_provenance","invalid_record_time"):
            reasons.append(recorded.reason)
        freshness="recent_imported_evidence" if not reasons else "current_evidence_unavailable"
        current=recorded.status if not reasons else "unknown"
    return ServiceHealth(service["id"],service["service_key"],service["display_name"],last,arrival,
        (record-last).total_seconds() if last is not None and dataset["kind"]=="imported" else None,
        (record-arrival).total_seconds() if arrival is not None else None,n,recorded,current,freshness,tuple(reasons))


def read_health(session,dataset_id,*,service_id=None,event_as_of=None,clock=_now):
    """One committed read snapshot; no derived state or writes."""
    v.internal_id(dataset_id,"dataset_id")
    if service_id is not None:
        v.internal_id(service_id,"service_id")
    dataset=require_dataset(session,dataset_id)
    try:
        record=instant(clock())
        _=record-h.WINDOW
    except (ValueError,TypeError,OverflowError):
        v.fail("record_time","Invalid local record clock.","storage_unavailable")
    sv=s.services
    stmt=select(sv).where(sv.c.dataset_id==dataset_id)
    if service_id is not None:
        stmt=stmt.where(sv.c.id==service_id)
    services=tuple(dict(r) for r in session.execute(stmt.order_by(sv.c.id)).mappings())
    if service_id is not None and not services:
        v.fail("service_id","Service not found in scope.","not_found_in_scope")
    ev=s.telemetry_events
    common=session.scalar(select(func.max(ev.c.event_at)).where(ev.c.dataset_id==dataset_id))
    history=event_as_of is not None
    end=common
    if history:
        try:
            end=instant(event_as_of)
            _=end-h.WINDOW-HISTORY_WINDOW
        except (ValueError,TypeError,OverflowError):
            v.fail("event_as_of","Invalid historical event-time anchor.")
        if common is None or end>common:
            v.fail("event_as_of","Historical anchor exceeds recorded dataset event time.")
    provenance=("Synthetic demo — recorded evidence, not live monitoring" if dataset["kind"]=="demo"
                else "Imported snapshot — not live monitoring")
    if end is None:
        return HealthSnapshot(dataset_id,dataset["kind"],dataset["input_revision"],record,common,end,history,provenance,
            tuple(_response(x,None,None,0,h.unavailable("no_telemetry"),dataset,record,end,history,False) for x in services))
    try:
        lower=end-h.WINDOW-HISTORY_WINDOW
    except OverflowError:
        v.fail("event_as_of","Unrepresentable health lookback.","storage_unavailable")
    # Common dataset E must be grounded; corrupted anchor provenance cannot
    # silently shift all services to a fictitiously fresh event clock.
    invalid_anchor=session.scalar(select(ev.c.id).select_from(_parents()).where(ev.c.dataset_id==dataset_id,
        ev.c.event_at==common,or_(_invalid_parent(dataset,record),_typed_missing())).limit(1)) is not None
    scope=[ev.c.dataset_id==dataset_id]
    if service_id is not None:
        scope.append(ev.c.service_id==service_id)
    times={i:(last,arrival) for i,last,arrival in session.execute(select(ev.c.service_id,func.max(ev.c.event_at),
        func.max(ev.c.ingested_at)).where(*scope,ev.c.event_at<=end).group_by(ev.c.service_id))}
    counts=dict(session.execute(select(ev.c.service_id,func.count()).where(*scope,ev.c.event_at>=lower,
                     ev.c.event_at<=end).group_by(ev.c.service_id)).all())
    plans,errors={},{}
    if invalid_anchor:
        errors={x["id"]:"invalid_provenance" for x in services}
    elif sum(counts.values())>DATASET_LIMIT:
        errors={x["id"]:"health_limit_exceeded" for x in services}
    else:
        for service in services:
            i=service["id"]
            if counts.get(i,0)>PER_SERVICE_LIMIT:
                errors[i]="health_limit_exceeded"
                continue
            try:
                plans[i]=_plan(session,dataset_id,i,end,lower)
                if counts.get(i,0)+len(plans[i][3])>PER_SERVICE_LIMIT:
                    errors[i]="health_limit_exceeded"
            except (ValueError,v.ContractError,OverflowError):
                errors[i]="invalid_provenance"
        if sum(counts.values())+sum(len(p[3]) for p in plans.values())>DATASET_LIMIT:
            errors={x["id"]:"health_limit_exceeded" for x in services}
    out=[]
    for service in services:
        i=service["id"]
        last,arrival=times.get(i,(None,None))
        n=counts.get(i,0)+(len(plans[i][3]) if i in plans else 0)
        if i in errors:
            computed=h.unavailable(errors[i])
        else:
            try:
                computed=_load(session,dataset,i,record,end,lower,counts.get(i,0),plans[i])
            except (ValueError,v.ContractError,OverflowError):
                computed=h.unavailable("invalid_provenance")
        out.append(_response(service,last,arrival,n,computed,dataset,record,end,history,common>record))
    return HealthSnapshot(dataset_id,dataset["kind"],dataset["input_revision"],record,common,end,history,provenance,tuple(out))


class Health:
    def __init__(self,database,*,clock=_now):
        self.database=database
        self.clock=clock

    def get(self,dataset_id,*,service_id=None,event_as_of=None):
        with self.database.transaction() as session:
            return read_health(session,dataset_id,service_id=service_id,event_as_of=event_as_of,clock=self.clock)
