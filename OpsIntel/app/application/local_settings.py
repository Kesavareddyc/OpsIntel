"""G4.4 local management reads and guarded demo-only reset."""
from datetime import datetime, timezone
from sqlalchemy import select, func
from app.application import lifecycle as lc
from app.application.catalog import Catalog, require_dataset, _row, _scoped
from app.application.health import read_health
from app.application.read_models import page, choice, search, _Read
from app.domain.ingestion import validation as v
from app.domain.detection.oie import STRATEGY_VERSION, PROFILES, RATIO_MIN, MEAN_MIN
from app.domain.telemetry.metrics import CANONICAL_BY_KEY
from app.domain.demo import scenario
from app.persistence import schema as s

LIMITS = {"body_bytes":v.MAX_BODY_BYTES,"payload_bytes":v.MAX_PAYLOAD_BYTES,
          "records":v.MAX_RECORDS,"analysis_service_events":20000,"analysis_dataset_events":50000,
          "series_points":5000,"trend_buckets":366,"page_limit":100,"page_offset":50000}

def now(): return datetime.now(timezone.utc)

def settings(session):
    row=_row(session,s.local_settings,s.local_settings.c.id==1)
    if row is None: v.fail("settings","Local settings unavailable.","storage_unavailable")
    active=require_dataset(session,row["active_dataset_id"]) if row["active_dataset_id"] is not None else None
    return {**row,"active_dataset":active,"mode":"local_single_operator","strategy_version":STRATEGY_VERSION,
            "limits":LIMITS,"demo":{"scenario":scenario.SCENARIO,"version":scenario.VERSION,"default_seed":scenario.DEFAULT_SEED}}

def meta(session, dataset=None):
    record=now()
    selected=settings(session)["active_dataset_id"]
    result={"record_as_of":record,"active_dataset_id":selected}
    if dataset:
        e=s.telemetry_events
        result.update(dataset_id=dataset["id"],input_revision=dataset["input_revision"],dataset_kind=dataset["kind"],
                      selected_dataset=selected==dataset["id"],event_as_of=session.scalar(select(func.max(e.c.event_at)).where(e.c.dataset_id==dataset["id"])))
    return result

def _paged(session,t,where,order,limit,offset):
    page([],limit,offset)
    items=tuple(dict(r) for r in session.execute(select(t).where(*where).order_by(*order).limit(limit).offset(offset)).mappings())
    total=session.scalar(select(func.count()).select_from(t).where(*where))
    return {"items":items,"total":total,"limit":limit,"offset":offset}

def _latest(session,dataset_id):
    t=s.analysis_runs
    return next((dict(x) for x in session.execute(select(t).where(t.c.dataset_id==dataset_id).order_by(t.c.requested_at.desc(),t.c.id.desc()).limit(1)).mappings()),None)

def _batch(row,revision):
    if row["status"]=="received": v.fail("batch","Incomplete batch requires recovery.","storage_conflict")
    return {**row,"batch_id":row["id"],"submitted_count":row["accepted_count"]+row["duplicate_count"]+row["rejected_count"],
            "current_input_revision":revision}

class Local:
    def __init__(self,database): self.db=database

    def get_settings(self):
        with lc._boundary(self.db) as session:
            data=settings(session)
            return data,meta(session)

    def select_dataset(self,body):
        # Return the exact committed selection, never another tab's subsequent
        # revision. Projection happens inside the same CAS transaction.
        return Catalog(self.db).select_dataset(body,projection=lambda session:(settings(session),meta(session)))

    def datasets(self,kind=None,limit=50,offset=0):
        choice(kind,("imported","demo"),"kind")
        with lc._boundary(self.db) as session:
            t=s.datasets
            p=_paged(session,t,() if kind is None else (t.c.kind==kind,), (t.c.created_at.desc(),t.c.id.desc()),limit,offset)
            p["items"]=tuple({**r,"latest_run":_latest(session,r["id"])} for r in p["items"])
            return p,meta(session)

    def dataset(self,d):
        with lc._boundary(self.db) as session:
            row=require_dataset(session,d); e=s.telemetry_events
            lo,hi,n=session.execute(select(func.min(e.c.event_at),func.max(e.c.event_at),func.count()).where(e.c.dataset_id==d)).one()
            services=session.scalar(select(func.count()).select_from(s.services).where(s.services.c.dataset_id==d))
            m=meta(session,row)
            coverage=_Read(session,d,None,m["record_as_of"]).coverage()
            return {**row,"event_from":lo,"event_to":hi,"event_count":n,"service_count":services,
                    "latest_run":_latest(session,d),"analysis_coverage":coverage},m

    def catalog(self,d,kind,*,service_id=None,metric_definition_id=None,source_id=None,status=None,limit=50,offset=0):
        tables={"sources":s.telemetry_sources,"metric-definitions":s.metric_definitions,"metric-streams":s.metric_streams,"import-batches":s.import_batches}
        t=tables[kind]
        with lc._boundary(self.db) as session:
            ds=require_dataset(session,d); where=[t.c.dataset_id==d]
            for value,field,parent in ((service_id,"service_id",s.services),(metric_definition_id,"metric_definition_id",s.metric_definitions),(source_id,"source_id",s.telemetry_sources)):
                if value is not None:
                    _scoped(session,parent,d,value,field); where.append(t.c[field]==value)
            if status is not None:
                choice(status,("received","accepted","rejected"),"status"); where.append(t.c.status==status)
            order=(t.c.received_at.desc(),t.c.id.desc()) if kind=="import-batches" else (t.c.id,)
            p=_paged(session,t,where,order,limit,offset)
            if kind=="import-batches": p["items"]=tuple(_batch(r,ds["input_revision"]) for r in p["items"])
            if kind=="metric-streams":
                models=[]
                for r in p["items"]:
                    definition=_scoped(session,s.metric_definitions,d,r["metric_definition_id"],"metric_definition_id")
                    canonical=CANONICAL_BY_KEY.get(definition["metric_key"])
                    profiled=bool(canonical and definition["metric_key"] in PROFILES and r["representation"]!="reported_point" and
                        all(definition[k]==getattr(canonical,k) for k in ("unit","semantic_kind","definition_version")))
                    models.append({**r,"definition":definition,"canonical_weights":r["representation"]!="reported_point",
                        "detector_context":"canonical_profile" if profiled else "reported_trend_only" if r["representation"]=="reported_point" else "statistical_only",
                        "minimum_weight":RATIO_MIN if r["representation"]=="count_ratio" else MEAN_MIN if r["representation"]=="sample_mean" else None})
                p["items"]=tuple(models)
            return p,meta(session,ds)

    def batch(self,d,batch_id):
        with lc._boundary(self.db) as session:
            ds=require_dataset(session,d)
            m=meta(session,ds)
            m["analysis_coverage"]=_Read(session,d,None,m["record_as_of"]).coverage()
            latest=_latest(session,d)
            if latest is not None: m["latest_run_id"]=latest["id"]
            return _batch(_scoped(session,s.import_batches,d,batch_id,"batch_id"),ds["input_revision"]),m

    def services(self,d,*,service_id=None,q=None,health=None,limit=50,offset=0):
        choice(health,("healthy","degraded","unhealthy","unknown"),"health"); term=search(q)
        with lc._boundary(self.db) as session:
            ds=require_dataset(session,d)
            m=meta(session,ds)
            if service_id is not None:
                _scoped(session,s.services,d,service_id,"service_id")
                m["service_id"]=service_id
            snap=read_health(session,d,service_id=service_id,clock=lambda:m["record_as_of"])
            catalog={r["id"]:dict(r) for r in session.execute(select(s.services).where(s.services.c.dataset_id==d)).mappings()}
            result=[]
            for item in snap.services:
                row=catalog[item.service_id]
                if health and item.recorded.status!=health: continue
                if term and not any(term in (row[k] or "").casefold() for k in ("service_key","display_name","description")): continue
                result.append({**row,"health":item,"health_status":item.recorded.status})
            result.sort(key=lambda x:(x["display_name"].casefold(),x["id"]))
            return (result[0] if service_id is not None else page(result,limit,offset)),m

    def reset(self,d,body):
        v.fields(body,("confirm_dataset_key","expected_settings_revision","expected_input_revision"))
        confirmation=v.opaque_key(body["confirm_dataset_key"],"confirm_dataset_key")
        expect=v.decimal_id(body["expected_settings_revision"],"expected_settings_revision",allow_zero=True)
        revision=v.decimal_id(body["expected_input_revision"],"expected_input_revision",allow_zero=True)
        with lc._boundary(self.db,write=True) as session:
            ds=require_dataset(session,d); current=settings(session)
            if ds["kind"]!="demo": v.fail("dataset_id","Only demo datasets may be reset.","forbidden_operation")
            if current["active_dataset_id"]!=d: v.fail("dataset_id","Active dataset changed.","active_dataset_changed")
            if current["revision"]!=expect: v.fail("expected_settings_revision","Selection revision changed.","settings_conflict")
            if ds["input_revision"]!=revision or confirmation!=ds["dataset_key"]: v.fail("confirmation","Demo confirmation or revision differs.","demo_scope_conflict")
            if session.scalar(select(s.analysis_runs.c.id).where(s.analysis_runs.c.dataset_id==d,s.analysis_runs.c.status.in_(("queued","running"))).limit(1)) is not None:
                v.fail("analysis","Analysis is still active for this demo.","analysis_busy")
            if expect>=v.MAX_I64: v.fail("revision","Settings revision limit reached.","storage_unavailable")
            session.execute(s.local_settings.update().where(s.local_settings.c.id==1).values(active_dataset_id=None,revision=expect+1,updated_at=now()))
            # All child tables from the frozen schema in reverse dependency order.
            for table in reversed(s.metadata.sorted_tables):
                if table is s.datasets or table is s.local_settings: continue
                if "dataset_id" in table.c: session.execute(table.delete().where(table.c.dataset_id==d))
            session.execute(s.datasets.delete().where(s.datasets.c.id==d))
            return {"removed_dataset":ds,"settings":settings(session)}
