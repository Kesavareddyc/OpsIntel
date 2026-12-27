"""Versioned HTTP adapters. Route definitions are explicit; no dynamic SQL."""
from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError
from app.application.catalog import Catalog
from app.application.demo import Demo
from app.application.ingestion import Ingestion
from app.application.lifecycle import Lifecycle
from app.application.local_settings import Local,meta
from app.application.read_models import Reads
from app.domain.ingestion import validation as v
from app.persistence import schema as s
from .contracts import body,query,path_ids,success,error_response,import_multipart

router=APIRouter(prefix="/api/v1")
D="/datasets/{dataset_id}"
PAGE=("limit","offset")
SERVICE=("service_id",)
RANGE=("from","to")
RECORD=("record_from","record_to")
LINKED=("incident_id","revision_id")
FILTER=SERVICE+RANGE+PAGE
def db(r): return r.app.state.database

def mutation_meta(r,d=None,*,analysis_coverage=False):
    # A post-commit metadata snapshot, explicitly separate from any response
    # action's original persisted timestamp/version (including replay).
    try:
        with db(r).transaction() as session:
            from app.application.catalog import _row
            dataset=_row(session,s.datasets,s.datasets.c.id==d) if d is not None else None
            # A subsequent confirmed demo reset may remove the bound dataset
            # after this operation committed. Never replace success by 404.
            result=meta(session,dataset)
            if d is not None and dataset is None:
                result.update(dataset_id=d,scope_no_longer_exists=True)
            if dataset is not None and analysis_coverage:
                from app.application.read_models import _Read
                from app.application.local_settings import _latest
                result["analysis_coverage"]=_Read(session,d,None,result["record_as_of"]).coverage()
                latest=_latest(session,d)
                if latest is not None: result["latest_run_id"]=latest["id"]
            result["snapshot_basis"]="post_commit"
            return result
    except (SQLAlchemyError,v.ContractError):
        # This optional read cannot change the outcome of the committed write.
        return {"snapshot_basis":"post_commit","metadata_unavailable":True,**({"dataset_id":d} if d is not None else {})}

def read_route(path,method,params=(),required=(),fixed=None):
    def endpoint(request:Request):
        ids=path_ids(request); q=query(request,params,required)
        read=Reads(db(request))
        data=getattr(read,method)(**ids,**q,**(fixed or {}))
        if method=="health":
            from dataclasses import fields
            snap=data["snapshot"]
            data={**data,"snapshot":{f.name:getattr(snap,f.name) for f in fields(snap) if f.name!="services"}}
        if method=="dashboard":
            from dataclasses import fields
            snap=data["health"]
            data={**data,"health":{**{f.name:getattr(snap,f.name) for f in fields(snap) if f.name!="services"},
                "services":snap.services[:10],"total":len(snap.services),"has_more":len(snap.services)>10}}
        m={**read.meta}
        if "start" in q:
            m["effective_range"]={"start":q["start"],"end":q["end"]}
            m["range_basis"]="record_opened" if method=="incidents" else "contained_observation" if method in ("observations","metric_definition_series","metrics_summary","dashboard","analytics") else "event_at"
        if "record_from" in q: m["record_range"]={"start":q["record_from"],"end":q["record_to"]}
        if method=="events": m["range_basis"]="event_at"
        return success(request,data,meta=m)
    endpoint.__name__="read_"+method+str(path.count("{"))+("_"+fixed["kind"] if fixed and "kind" in fixed else "")
    router.add_api_route(D+path,endpoint,methods=["GET"])

read_route("/dashboard","dashboard",SERVICE+RANGE)
read_route("/health","health",SERVICE+PAGE)
read_route("/events","events",FILTER+("kind","q")+LINKED,fixed={"point_time":True})
read_route("/events/{event_id}","event")
read_route("/events/{event_id}/associations","associations",PAGE)
read_route("/logs","logs",FILTER+("level","q")+LINKED)
read_route("/deployments","deployments",FILTER+("deployment_status","version")+LINKED)
read_route("/metrics/observations","observations",FILTER+("metric_definition_id",))
read_route("/metrics/series","metric_definition_series",SERVICE+("metric_definition_id",)+RANGE,("service_id","metric_definition_id"))
read_route("/metrics/summary","metrics_summary",SERVICE+RANGE)
read_route("/signals/{signal_id}","signal")
read_route("/signals/{signal_id}/evidence","signal_evidence",PAGE+("role",))
read_route("/analysis-runs","analysis_runs",SERVICE+PAGE+("status",))
read_route("/analysis-runs/{run_id}","analysis_run")
read_route("/incidents","incidents",FILTER+("status","severity","q"))
read_route("/incidents/{incident_id}","incident",("revision_id",))
read_route("/incidents/{incident_id}/revisions","revisions",PAGE)
REV="/incidents/{incident_id}/revisions/{revision_id}"
read_route(REV+"/evidence","evidence",PAGE+("relationship",))
read_route(REV+"/timeline","timeline",PAGE)
read_route(REV+"/hypotheses/{link_id}/evidence","linked_evidence",PAGE,fixed={"kind":"hypothesis"})
read_route(REV+"/recommendations/{link_id}/evidence","linked_evidence",PAGE,fixed={"kind":"recommendation"})
read_route("/incidents/{incident_id}/lifecycle","lifecycle",PAGE)
read_route("/analytics","analytics",SERVICE+RANGE+RECORD)
read_route("/analytics/incidents","analytics_incidents",SERVICE+PAGE+RECORD+("cohort",),RECORD+("cohort",))

@router.get("/settings")
def get_settings(request:Request):
    query(request); data,m=Local(db(request)).get_settings()
    return success(request,data,meta=m)

@router.patch("/settings")
def select_settings(request:Request):
    query(request); data,m=Local(db(request)).select_dataset(body(request))
    return success(request,data,meta=m)

@router.get("/datasets")
def datasets(request:Request):
    data,m=Local(db(request)).datasets(**query(request,PAGE+("kind",)))
    return success(request,data,meta=m)

@router.post("/datasets")
def create_dataset(request:Request):
    query(request); r=Catalog(db(request)).create_dataset(body(request))
    return success(request,{**r.row,"replayed":r.replayed},meta=mutation_meta(request,r.row["id"]),status=200 if r.replayed else 201)

@router.get(D)
def dataset(request:Request):
    query(request); data,m=Local(db(request)).dataset(**{"d":path_ids(request)["dataset_id"]})
    return success(request,data,meta=m)

def catalog_routes(kind,command=None,params=()):
    def reader(request:Request):
        d=path_ids(request)["dataset_id"]; q=query(request,PAGE+params)
        data,m=Local(db(request)).catalog(d,kind,**q)
        return success(request,data,meta=m)
    reader.__name__="list_"+kind.replace("-","_")
    router.add_api_route(D+"/"+kind,reader,methods=["GET"])
    if command:
        def writer(request:Request):
            query(request); d=path_ids(request)["dataset_id"]
            r=getattr(Catalog(db(request)),command)(d,body(request))
            return success(request,{**r.row,"replayed":r.replayed,"input_revision":r.input_revision},meta=mutation_meta(request,d),
                           status=200 if r.replayed else 201)
        writer.__name__=command
        router.add_api_route(D+"/"+kind,writer,methods=["POST"])

catalog_routes("sources","register_source")
catalog_routes("metric-definitions","register_definition")
catalog_routes("metric-streams","register_stream",("service_id","metric_definition_id"))
catalog_routes("import-batches",params=("source_id","status"))

@router.get(D+"/services")
def services(request:Request):
    data,m=Local(db(request)).services(path_ids(request)["dataset_id"],**query(request,PAGE+("q","health")))
    return success(request,data,meta=m)

@router.get(D+"/services/{service_id}")
def service(request:Request):
    query(request); ids=path_ids(request)
    data,m=Local(db(request)).services(ids["dataset_id"],service_id=ids["service_id"])
    return success(request,data,meta=m)

@router.post(D+"/services")
def register_service(request:Request):
    query(request); d=path_ids(request)["dataset_id"]
    r=Catalog(db(request)).register_service(d,body(request))
    return success(request,{**r.row,"replayed":r.replayed,"input_revision":r.input_revision},meta=mutation_meta(request,d),status=200 if r.replayed else 201)

@router.get(D+"/import-batches/{batch_id}")
def import_batch(request:Request):
    query(request); ids=path_ids(request)
    data,m=Local(db(request)).batch(ids["dataset_id"],ids["batch_id"])
    return success(request,data,meta=m)

@router.post(D+"/import-batches")
def import_records(request:Request):
    query(request); d=path_ids(request)["dataset_id"]
    ingest=Ingestion(db(request))
    if request.state.media==b"application/json":
        r=ingest.ingest_json(request.state.raw_body,dataset_id=d)
    else:
        fmt,raw,source,batch=import_multipart(request.state.raw_body,request.state.media_params)
        if fmt=="json":
            r=ingest.ingest_json(raw,dataset_id=d)
        else:
            r=ingest.ingest_csv(raw,dataset_id=d,source_key=source,batch_key=batch)
    if r.status=="rejected":
        e=r.error_summary
        return error_response(request.state.request_id,e["code"],e["message"],details=e["details"],
                              extra={"batch":r})
    return success(request,r,meta=mutation_meta(request,d,analysis_coverage=True),status=200 if r.replayed else 201)

@router.post("/demo-datasets")
def demo(request:Request):
    query(request); r=Demo(db(request)).create(body(request))
    return success(request,r,meta=mutation_meta(request,r.dataset_id),status=200 if r.replayed else 201)

@router.post(D+"/demo-reset")
def demo_reset(request:Request):
    query(request); d=path_ids(request)["dataset_id"]
    data=Local(db(request)).reset(d,body(request))
    return success(request,data,meta=mutation_meta(request))

@router.post(D+"/analysis-runs")
def start_run(request:Request):
    query(request); d=path_ids(request)["dataset_id"]
    b=body(request); v.fields(b,("expected_input_revision",),("service_id",))
    rev=v.decimal_id(b["expected_input_revision"],"expected_input_revision",allow_zero=True)
    service=None if b.get("service_id") is None else v.decimal_id(b["service_id"],"service_id")
    a=request.app.state.execution.admit(d,rev,service)
    location=f"/api/v1/datasets/{d}/analysis-runs/{a.run_id}"
    # Return admission state, even if the local worker has already completed.
    # Client polls the authoritative ledger at Location.
    data={"run_id":a.run_id,"status":a.status,"replayed":a.replayed,"dataset_id":d,"service_id":service,
          "input_revision":rev,"status_url":location}
    return success(request,data,meta=mutation_meta(request,d),status=200 if a.status=="succeeded" else 202,headers={"Location":location})

@router.post(D+"/incidents/{incident_id}/commands")
def command(request:Request):
    query(request); ids=path_ids(request)
    r=Lifecycle(db(request)).command(ids["dataset_id"],ids["incident_id"],body(request))
    return success(request,r,meta=mutation_meta(request,ids["dataset_id"]))
