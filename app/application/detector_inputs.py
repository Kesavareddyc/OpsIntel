"""Read-only accepted raw snapshot adapter for G3.1 calculations.

No run admission, signal persistence, incident processing or lifecycle effects.
Later orchestration can reuse the typed input and captured revision.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from sqlalchemy import select, func

from app.domain.ingestion.validation import fail, json_object, internal_id
from app.domain.telemetry.metrics import Definition
from app.domain.telemetry.observations import EventRef, LogObservation, Observation, Stream
from app.persistence import schema as s
from app.domain.correlation.context import ContextEvent

PER_SERVICE_LIMIT=20_000
DATASET_LIMIT=50_000


@dataclass(frozen=True)
class DetectorInputs:
    dataset_id: int
    service_ids: tuple[int,...]
    input_revision: int
    streams: tuple[Stream,...]
    metrics: tuple[Observation,...]
    logs: tuple[LogObservation,...]
    event_count: int
    event_from: datetime | None
    event_to: datetime | None  # exclusive full-history bound
    latest_event_at: datetime | None
    # Context raw references only: no positive signal from deployments/changes.
    context_refs: tuple[EventRef,...]
    context_events: tuple[ContextEvent,...]
    service_names: tuple[tuple[int,str],...]


def _ref(row):
    return EventRef(row["dataset_id"],row["service_id"],row["source_id"],row["id"],
                    row["external_event_key"],row["event_at"],row["content_digest"])


def read_inputs(database, dataset_id: int, *, service_id: int | None=None):
    """One consistent read snapshot; enforce approved raw count limits first."""
    internal_id(dataset_id,"dataset_id")
    if service_id is not None:
        internal_id(service_id,"service_id")
    with database.transaction() as session:
        ds=session.execute(select(s.datasets.c.input_revision).where(s.datasets.c.id==dataset_id)).scalar_one_or_none()
        if ds is None:
            fail("dataset_id","Dataset not found in scope.","not_found_in_scope")
        services_stmt=select(s.services.c.id,s.services.c.display_name).where(s.services.c.dataset_id==dataset_id)
        if service_id is not None:
            services_stmt=services_stmt.where(s.services.c.id==service_id)
        service_names=tuple((i,name) for i,name in session.execute(services_stmt.order_by(s.services.c.id)))
        services=tuple(i for i,_ in service_names)
        if service_id is not None and not services:
            fail("service_id","Service not found in scope.","not_found_in_scope")
        ev=s.telemetry_events
        scope=[ev.c.dataset_id==dataset_id]
        if service_id is not None:
            scope.append(ev.c.service_id==service_id)
        counts=session.execute(select(ev.c.service_id,func.count()).where(*scope).group_by(ev.c.service_id)).all()
        count=sum(n for _,n in counts)
        if count>DATASET_LIMIT or any(n>PER_SERVICE_LIMIT for _,n in counts):
            fail("dataset_id","Approved full-history analysis limit exceeded.","analysis_limit_exceeded")
        # This is read-only and does not assume all callers selected the dataset.
        # Raw FK/typed existence audit is enforced at ingestion; also verify joins.
        st=s.metric_streams
        df=s.metric_definitions
        query=select(st,df.c.metric_key,df.c.display_name,df.c.unit,df.c.semantic_kind,df.c.definition_version,
                     df.c.description).join(df,df.c.id==st.c.metric_definition_id).where(st.c.dataset_id==dataset_id)
        if service_id is not None:
            query=query.where(st.c.service_id==service_id)
        streams={}
        for r in session.execute(query.order_by(st.c.id)).mappings():
            definition=Definition(r["metric_key"],r["display_name"],r["unit"],r["semantic_kind"],
                                  r["description"],r["definition_version"])
            stream=Stream(r["dataset_id"],r["service_id"],r["source_id"],r["id"],r["metric_definition_id"],definition,r["representation"])
            streams[stream.id]=stream
        batches=s.import_batches
        parents={}
        for r in session.execute(select(ev,batches.c.status.label("batch_status")).join(batches,batches.c.id==ev.c.first_batch_id)
                                 .where(*scope)).mappings():
            if r["batch_status"]!="accepted" or r["input_revision"]>ds:
                fail("telemetry","Raw event has no valid accepted provenance.","storage_unavailable")
            parents[r["id"]]=(r["kind"],_ref(r))
        if len(parents)!=count:
            fail("telemetry","Incomplete raw snapshot.","storage_unavailable")
        metrics=[]
        logs=[]
        context=[]
        seen=set()
        for kind,table in (("metric",s.metric_observations),("log",s.log_events),
                           ("deployment",s.deployments),("operational",s.operational_events)):
            predicates=[table.c.dataset_id==dataset_id]
            if service_id is not None: predicates.append(table.c.service_id==service_id)
            for r in session.execute(select(table).where(*predicates)).mappings():
                pair=parents.get(r["event_id"])
                if pair is None or pair[0]!=kind or pair[1].service_id!=r["service_id"] or r["event_id"] in seen:
                    fail("telemetry","Typed raw event snapshot mismatch.","storage_unavailable")
                seen.add(r["event_id"])
                ref=pair[1]
                if kind=="metric":
                    stream=streams.get(r["metric_stream_id"])
                    if stream is None or r["observed_at"]!=ref.event_at or r["representation"]!=stream.representation:
                        fail("telemetry","Metric stream snapshot mismatch.","storage_unavailable")
                    metrics.append(Observation(ref,stream,r["window_start"],r["scalar_value"],r["numerator_count"],
                                               r["denominator_count"],r["total_value"],r["sample_count"]))
                elif kind=="log":
                    logs.append(LogObservation(ref,r["level"],r["message"],r["error_code"],r["trace_id"],
                                               json_object(r["context"],"context")))
                elif kind=="deployment":
                    context.append(ContextEvent(ref,kind,json_object(r["metadata"],"metadata"),
                                                r["version"],r["change_ref"]))
                else:
                    context.append(ContextEvent(ref,kind,json_object(r["context"],"context"),
                                                event_type=r["event_type"]))
        if len(seen)!=count:
            fail("telemetry","Accepted event missing typed payload.","storage_unavailable")
        event_from=min((ref.event_at for _,ref in parents.values()),default=None)
        for o in metrics:
            if o.window_start is not None and o.window_start<event_from:
                event_from=o.window_start
        latest=max((ref.event_at for _,ref in parents.values()),default=None)
        return DetectorInputs(dataset_id,services,ds,tuple(streams.values()),
                              tuple(sorted(metrics,key=lambda o:o.ref.order)),tuple(sorted(logs,key=lambda o:o.ref.order)),
                              count,event_from,None if latest is None else latest+timedelta(microseconds=1),latest,
                              tuple(c.ref for c in sorted(context,key=lambda c:c.ref.order)),
                              tuple(sorted(context,key=lambda c:c.ref.order)),service_names)
