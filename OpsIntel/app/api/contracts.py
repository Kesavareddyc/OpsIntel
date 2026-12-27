"""G4.4 explicit transport parsing, wire adaptation, and safe envelopes."""
from dataclasses import fields, is_dataclass
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from collections.abc import Mapping
import math
import re
from starlette.responses import JSONResponse
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from app.domain.ingestion import validation as v

# The public read-model vocabulary contains domain objects and projections,
# never live ORM/session objects. Internal digest/guard bookkeeping omitted.
_PRIVATE = {"payload_digest","content_digest","content_fingerprint","signal_fingerprint","episode_key","publication_guard"}
_BOUNDED = {"limit","offset","rank","priority","schema_version","seed","demo_seed","body_bytes","payload_bytes",
            "records","analysis_service_events","analysis_dataset_events","series_points","trend_buckets","page_limit","page_offset"}
_NUMERIC = {"value","scalar_value","total_value","baseline_value","observed_value","deviation","percent",
            "mean_us","median_us","fraction","coverage_ratio","event_age_seconds","arrival_age_seconds","confidence"}

# Explicit current public row vocabulary. A future persistence-only column
# must be reviewed before it becomes part of a browser-facing DTO.
_ROW_FIELDS=(
 (("id","dataset_key","kind"),"id dataset_key name kind created_at input_revision demo_scenario demo_seed demo_version replayed event_from event_to event_count service_count latest_run analysis_coverage"),
 (("id","active_dataset_id","updated_at"),"id active_dataset_id updated_at revision active_dataset mode strategy_version limits demo"),
 (("id","source_key","kind"),"id dataset_id source_key name kind created_at replayed input_revision"),
 (("id","service_key","display_name"),"id dataset_id service_key display_name description metadata created_at health health_status replayed input_revision"),
 (("id","metric_key","semantic_kind"),"id dataset_id metric_key display_name unit semantic_kind definition_version description replayed input_revision"),
 (("id","metric_definition_id","representation"),"id dataset_id service_id metric_definition_id source_id representation definition canonical_weights detector_context minimum_weight replayed input_revision"),
 (("id","batch_key","received_at"),"id batch_id dataset_id source_id batch_key status received_at completed_at accepted_count duplicate_count rejected_count submitted_count error_summary replayed current_input_revision"),
 (("id","request_fingerprint","attempt_no"),"id dataset_id service_id range_from range_to input_revision strategy_version configuration_snapshot request_fingerprint attempt_no status requested_at started_at finished_at result_summary error_summary"),
 (("id","external_event_key","kind"),"id dataset_id service_id source_id first_batch_id external_event_key kind event_at ingested_at input_revision"),
 (("id","signal_type","detector_key"),"id dataset_id service_id first_run_id anchor_event_id detector_key detector_version signal_type event_at detected_at severity observed_value baseline_value deviation direction metric_definition_id explanation unit"),
 (("id","opened_at","lifecycle_version"),"id dataset_id service_id status opened_at acknowledged_at resolved_at lifecycle_version"),
 (("id","incident_id","revision_no"),"id dataset_id service_id incident_id analysis_run_id revision_no title summary severity started_at last_evidence_at first_detected_at generated_at investigation_state limitations qualification_state"),
 (("id","sequence_no","action"),"id dataset_id service_id incident_id sequence_no action from_status to_status occurred_at note command_key observed_revision_id"),
 (("id","relationship","incident_revision_id"),"id dataset_id service_id incident_revision_id event_id signal_id relationship explanation fact incident_id revision_no current_workflow_status"),
 (("id","rule_key","rank"),"id dataset_id service_id incident_revision_id rule_key rank summary explanation evidence_strength limitations rule_version evidence_links"),
 (("id","recommendation_key","priority"),"id dataset_id service_id incident_revision_id hypothesis_id recommendation_key priority title advice rationale evidence_links"),
 (("id","signal_id","role"),"id dataset_id service_id signal_id event_id role reason event"),
 (("id","incident_evidence_id","hypothesis_id"),"id dataset_id service_id incident_revision_id hypothesis_id incident_evidence_id role rationale evidence"),
 (("id","incident_evidence_id","recommendation_id"),"id dataset_id service_id incident_revision_id recommendation_id incident_evidence_id rationale evidence"),
 (("event_kind","event_id"),"event_id dataset_id service_id event_kind source_id observed_at metric_stream_id representation window_start scalar_value numerator_count denominator_count total_value sample_count level message error_code trace_id context version deployment_status previous_version change_ref summary metadata event_type severity"),
)
def _fields(value):
    for signature,allowed in _ROW_FIELDS:
        if set(signature)<=value.keys(): return set(allowed.split())
    return value.keys()

def _links(value,out):
    if "dataset_id" in value and isinstance(value["dataset_id"],int):
        base=f'/api/v1/datasets/{value["dataset_id"]}'
        ident=value.get("id")
        if isinstance(ident,int):
            if "external_event_key" in value: out["url"]=f"{base}/events/{ident}"
            elif "signal_type" in value:
                out.update(url=f"{base}/signals/{ident}",evidence_url=f"{base}/signals/{ident}/evidence")
            elif "lifecycle_version" in value: out["url"]=f"{base}/incidents/{ident}"
            elif "service_key" in value:
                out.update(url=f"{base}/services/{ident}",links={k:f"{base}/{k}?service_id={ident}" for k in ("incidents","logs","deployments","health","metrics/summary")})
            elif "revision_no" in value and "incident_id" in value and "generated_at" in value:
                root=f'{base}/incidents/{value["incident_id"]}'
                out.update(url=f"{root}?revision_id={ident}",evidence_url=f"{root}/revisions/{ident}/evidence",
                           timeline_url=f"{root}/revisions/{ident}/timeline")
            elif "request_fingerprint" in value: out["url"]=f"{base}/analysis-runs/{ident}"
            elif "batch_key" in value: out["url"]=f"{base}/import-batches/{ident}"
        if "event_id" in value and isinstance(value["event_id"],int):
            out["event_url"]=f'{base}/events/{value["event_id"]}'
        if "signal_id" in value and isinstance(value["signal_id"],int):
            out["signal_url"]=f'{base}/signals/{value["signal_id"]}'
        if isinstance(value.get("incident_id"),int) and isinstance(value.get("incident_revision_id"),int):
            out["revision_url"]=f'{base}/incidents/{value["incident_id"]}?revision_id={value["incident_revision_id"]}'
    if {"incident","viewed_revision","hypotheses","recommendations"}<=value.keys():
        incident=value["incident"]; revision=value["viewed_revision"]
        base=f'/api/v1/datasets/{incident["dataset_id"]}/incidents/{incident["id"]}/revisions/{revision["id"]}'
        for group in ("hypotheses","recommendations"):
            for row in out[group]: row["evidence_url"]=f'{base}/{group}/{row["id"]}/evidence'


def wire(value,key=None,opaque=False):
    if value is None or type(value) in (str,bool): return value
    if type(value) is int:
        return value if key in _BOUNDED or key in _NUMERIC or (opaque and abs(value)<=2**53-1) else str(value)
    if isinstance(value,datetime): return v.utc_text(value)
    if isinstance(value,Fraction): return {"numerator":str(value.numerator),"denominator":str(value.denominator)}
    if isinstance(value,(float,Decimal)):
        f=float(value)
        if not math.isfinite(f): raise ValueError("nonfinite response")
        return f
    if is_dataclass(value):
        data={f.name:getattr(value,f.name) for f in fields(value)}
        # These are approved computed, pure properties, not arbitrary getattr.
        from app.domain.health.engine import Recorded,Condition
        from app.domain.telemetry.calculations import StreamCoverage
        if isinstance(value,Recorded): data.update(complete_core_coverage=value.complete_core_coverage,complete_normal_coverage=value.complete_normal_coverage)
        if isinstance(value,Condition): data["active"]=value.active
        if isinstance(value,StreamCoverage): data["coverage_ratio"]=value.ratio
        return wire(data,key,opaque)
    if isinstance(value,Mapping):
        allowed=value.keys() if opaque else _fields(value)
        out={str(k):wire(x,str(k),opaque or str(k) in ("metadata","context","configuration_snapshot")) for k,x in value.items()
             if k in allowed and (opaque or k not in _PRIVATE)}
        if not opaque: _links(value,out)
        if not opaque and {"items","total","offset","limit"}<=value.keys():
            out["has_more"]=value["offset"]+len(value["items"])<value["total"]
        return out
    if isinstance(value,(list,tuple)): return [wire(x,key,opaque) for x in value]
    raise TypeError("unrecognized response type")

_BAD={"malformed_json","malformed_csv","malformed_multipart","unsupported_schema_version","invalid_encoding","malformed_request","host_not_allowed"}
_FORBIDDEN={"origin_not_allowed","csrf_invalid","forbidden_operation"}
_CONFLICT={"active_dataset_changed","settings_conflict","catalog_key_conflict","batch_key_conflict","event_key_conflict",
           "metric_slot_conflict","interval_overlap","command_key_conflict","stale_lifecycle","stale_investigation_revision",
           "invalid_transition","already_acknowledged","clock_order_conflict","analysis_busy","analysis_state_changed","demo_scope_conflict"}
_LARGE={"body_too_large","upload_too_large","record_limit_exceeded"}
_MEDIA={"unsupported_media_type","unsupported_content_encoding"}
_STORAGE={"storage_busy","storage_unavailable","storage_conflict"}
def status_code(code):
    if code in _BAD: return 400
    if code in _FORBIDDEN: return 403
    if code=="not_found_in_scope": return 404
    if code in _CONFLICT: return 409
    if code in _LARGE: return 413
    if code in _MEDIA: return 415
    if code in _STORAGE: return 503
    if code=="internal_error": return 500
    return 422

def error_response(request_id,code,message,*,field=None,details=None,extra=None,status=None):
    retry=code in ("storage_busy","storage_unavailable","analysis_busy","analysis_state_changed","active_dataset_changed","settings_conflict")
    error={"code":code,"message":message,"details":list(details or ([{"field":field,"code":code,"message":message}] if field else []))[:20],"retryable":retry}
    if extra: error.update(extra)
    response_headers={"X-OpsIntel-Error-Code":code}
    if code=="storage_busy": response_headers["Retry-After"]="2"
    return JSONResponse(wire({"error":error,"meta":{"request_id":request_id}}),
                        status_code=status or status_code(code),headers=response_headers)

def success(request,data,*,meta=None,status=200,headers=None):
    m={"request_id":request.state.request_id,**(meta or {})}
    if isinstance(data,dict):
        if "event_range" in data: m["effective_range"]=data["event_range"]
        if "record_range" in data: m["record_range"]=data["record_range"]
        if "coverage" in data: m["coverage"]=data["coverage"]
        if "analysis_coverage" in data: m["analysis_coverage"]=data["analysis_coverage"]
        if {"items","total","offset","limit"}<=data.keys():
            m["page"]={k:data[k] for k in ("total","offset","limit")}
            m["page"]["has_more"]=data["offset"]+len(data["items"])<data["total"]
    return JSONResponse(wire({"data":data,"meta":m}),status_code=status,headers=headers)

def query(request,allowed=(),required=()):
    items=request.query_params.multi_items()
    values={}
    for k,x in items:
        if k not in allowed or k in values: v.fail("query","Unsupported or duplicate query parameter.")
        if len(x)>2000 or v.has_control(x) or "\ufffd" in x: v.fail("query","Invalid query value.")
        if k.endswith("_id"): x=v.decimal_id(x,k)
        elif k in ("limit","offset"):
            x=v.decimal_id(x,k,allow_zero=k=="offset")
            if x>(100 if k=="limit" else 50000): v.fail(k,"Pagination bound exceeded.")
        elif k in ("from","to","record_from","record_to","event_as_of"): x=v.timestamp(x,k)
        values[k]=x
    if any(k not in values for k in required): v.fail("query","Required query parameter missing.")
    for left,right in (("from","to"),("record_from","record_to")):
        if (left in values)!=(right in values) or (left in values and values[left]>=values[right]):
            v.fail("range","Provide both increasing range endpoints.")
    if "from" in values: values["start"]=values.pop("from"); values["end"]=values.pop("to")
    return values

def path_ids(request):
    return {k:v.decimal_id(x,k) for k,x in request.path_params.items()}

def body(request):
    if request.state.media!=b"application/json": v.fail("body","JSON body required.","unsupported_media_type")
    return v.strict_json(request.state.raw_body)

_PARAM = re.compile(rb""";[ \t]*([!#$%&'*+.^_`|~0-9A-Za-z-]+)[ \t]*=[ \t]*("(?:[^"\\\r\n]|\\[^\r\n])*"|[^; \t"\r\n]+)[ \t]*""")
def strict_options(raw,code="malformed_request"):
    """Reject duplicate/ambiguous MIME parameters before interpreting them."""
    if not isinstance(raw,bytes) or b"\r" in raw or b"\n" in raw:
        v.fail("headers","Malformed content header.",code)
    head,sep,tail=raw.strip().partition(b";")
    media=head.strip().lower()
    if not media or b" " in media or b"\t" in media: v.fail("headers","Malformed content header.",code)
    rest=sep+tail; params={}; pos=0
    while pos<len(rest):
        match=_PARAM.match(rest,pos)
        if match is None: v.fail("headers","Malformed content header parameter.",code)
        key,val=match.groups(); key=key.lower()
        if key in params: v.fail("headers","Duplicate content header parameter.",code)
        if val.startswith(b'"'):
            val=re.sub(rb"\\(.)",rb"\1",val[1:-1])
        params[key]=val; pos=match.end()
    return media,params


def import_multipart(raw,params):
    """Parse either approved upload shape; file bytes remain untouched.

    Order is irrelevant: select the exact shape and file media only after
    all bounded parts have been parsed. Filenames are never used as paths.
    """
    boundary=params.get(b"boundary")
    if not boundary or len(boundary)>70 or not re.fullmatch(rb"[0-9A-Za-z'()+_,./:=? -]+",boundary) or boundary.endswith(b" "):
        v.fail("body","Invalid multipart boundary.","malformed_multipart")
    marker=b"--"+boundary
    if not raw.startswith(marker+b"\r\n") or not (raw.endswith(marker+b"--") or raw.endswith(marker+b"--\r\n")):
        v.fail("body","Multipart framing is incomplete or has unexpected trailing data.","malformed_multipart")
    # The parser stops at the first closing boundary. Do not accept a
    # second closing boundary after ignored epilogue or appended parts.
    closing=b"\r\n"+marker+b"--"
    trailer=2 if raw.endswith(b"\r\n") else 0
    if raw.find(closing)!=len(raw)-len(closing)-trailer:
        v.fail("body","Unexpected data after multipart closing boundary.","malformed_multipart")
    parts={}; headers={}; namebuf=bytearray(); valuebuf=bytearray(); payload=bytearray()
    name=None; ended=False; begun=0; file_media=None; file_params=None
    def bad(): v.fail("body","Malformed or unexpected multipart part.","malformed_multipart")
    def begin():
        nonlocal name,begun
        begun+=1
        if begun>4: bad()
        headers.clear(); namebuf.clear(); valuebuf.clear(); payload.clear(); name=None
    def header_field(data,start,end):
        namebuf.extend(data[start:end])
        if len(namebuf)>128: bad()
    def header_value(data,start,end):
        valuebuf.extend(data[start:end])
        if len(valuebuf)>4096: bad()
    def header_end():
        k=bytes(namebuf).lower()
        if k not in (b"content-disposition",b"content-type") or k in headers: bad()
        headers[k]=bytes(valuebuf); namebuf.clear(); valuebuf.clear()
    def headers_finished():
        nonlocal name,file_media,file_params
        disposition,opts=strict_options(headers.get(b"content-disposition"),"malformed_multipart")
        if disposition!=b"form-data" or opts.keys()-{b"name",b"filename"}: bad()
        name=opts.get(b"name")
        if name not in (b"format",b"source_key",b"batch_key",b"file") or name in parts: bad()
        if (name==b"file")!=(b"filename" in opts): bad()
        if name==b"file":
            file_media,file_params=strict_options(headers.get(b"content-type",b"application/octet-stream"),"malformed_multipart")
    def part_data(data,start,end):
        cap=v.MAX_PAYLOAD_BYTES if name==b"file" else 512
        if len(payload)+end-start>cap: v.fail("file","Multipart part exceeds its limit.","upload_too_large")
        payload.extend(data[start:end])
    def part_end():
        if name is None: bad()
        parts[name]=bytes(payload)
    def end():
        nonlocal ended
        ended=True
    callbacks={"on_part_begin":begin,"on_header_field":header_field,"on_header_value":header_value,"on_header_end":header_end,
               "on_headers_finished":headers_finished,"on_part_data":part_data,"on_part_end":part_end,"on_end":end}
    try:
        parser=MultipartParser(boundary,callbacks,max_size=v.MAX_BODY_BYTES)
        parser.write(raw); parser.finalize()
    except (MultipartParseError,ValueError,TypeError) as exc:
        if isinstance(exc,v.ContractError): raise
        bad()
    if not ended or b"format" not in parts: bad()
    try:
        fmt=parts[b"format"].decode("utf-8","strict")
        if fmt=="json":
            if set(parts)!={b"format",b"file"}: bad()
            allowed=(b"application/json",b"application/octet-stream",b"text/plain")
            source=batch=None
        elif fmt=="csv":
            if set(parts)!={b"format",b"source_key",b"batch_key",b"file"}: bad()
            allowed=(b"text/csv",b"text/plain",b"application/octet-stream",b"application/vnd.ms-excel")
            source,batch=(parts[k].decode("utf-8","strict") for k in (b"source_key",b"batch_key"))
        else: bad()
    except UnicodeError: v.fail("body","UTF-8 form fields required.","invalid_encoding")
    if file_media not in allowed:
        v.fail("file","File content type does not match the requested import format.","unsupported_media_type")
    if file_params.keys()-{b"charset"} or file_params.get(b"charset",b"utf-8").lower()!=b"utf-8":
        v.fail("file","UTF-8 upload required.","invalid_encoding")
    return fmt,parts[b"file"],source,batch
