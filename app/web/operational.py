"""G5.4 read-only presentation over the approved scoped read models."""
from datetime import timedelta
from app.application import health
from app.domain.detection.oie import eligibility
from app.domain.health.engine import WINDOW as HEALTH_WINDOW
from app.application.read_models import CORE, choice, missing, page, rows, search
from app.domain.ingestion import validation as v
from app.persistence import schema as s
from app.web.investigation import LIMIT, event_destination, filters, pagination, url

OP_PAGES = {"logs", "metrics", "deployments", "services", "analytics"}
COHORTS = {"opened": "Opened in range", "resolved": "Resolved in range",
           "acknowledged": "Acknowledged in range", "active_before_start": "Active before start",
           "active_before_end": "Active before end"}
LEVELS = ("debug", "info", "warning", "error", "critical")
DEPLOYMENT_STATUS = ("succeeded", "failed", "in_progress", "unknown")
HEALTH_STATUS = ("healthy", "degraded", "unhealthy", "unknown")

def summary_number(value, places=2, signed=False):
    """Display only: preserve nonzero magnitudes and keep exact source values separate."""
    if value is None:
        return "—"
    if value == 0:
        return "0"
    magnitude = abs(value)
    rounded = f"{magnitude:,.{places}f}"
    # Do not turn a tiny nonzero measurement into zero; bound very large displays.
    if magnitude >= 1e9 or float(rounded.replace(",", "")) == 0:
        formatted = f"{magnitude:.3g}"
    else:
        formatted = rounded.rstrip("0").rstrip(".") if places else rounded
    return ("−" if value < 0 else "+" if signed else "") + formatted


def _bounds(w):
    return {"from": w.start, "to": w.end} if w else {}

def _params(q, *omit):
    return {k: x for k, x in filters(q).items() if k not in omit}

def _selection(r,q,kind):
    i, rev = q.get("incident_id"), q.get("revision_id")
    if (i is None) != (rev is None):
        v.fail("revision_id", "Incident and revision must be supplied together.")
    revision = r.parent(i,rev)[1] if i is not None else None
    focus = r.event(q["event_id"]) if q.get("event_id") else None
    if focus and (focus["event"]["kind"] != kind or (revision and
            not any(x["event"]["event"]["id"] == focus["event"]["id"] for x in r.timeline(revision)))):
        missing("event_id")
    return revision, focus

def _raw(r,d,screen,q):
    kind = "log" if screen == "logs" else "deployment"
    revision, focus = _selection(r,q,kind)
    panel = q.get("panel","records")
    choice(panel,("records","associations"),"panel")
    if panel == "associations" and not focus: v.fail("panel","Select a record.")
    limit,offset = q.get("limit",LIMIT),q.get("offset",0)
    listing = r.raw_list(kind,q.get("start"),q.get("end"),q.get("q"),
        q.get("incident_id"),q.get("revision_id"),q.get("level"),
        limit if panel=="records" else LIMIT,offset if panel=="records" else 0,
        deployment_status=q.get("deployment_status"),version=q.get("version"),point_time=True)
    base = _params(q,"event_id","panel","limit","offset")
    assoc = page(r.associations(focus["event"]["id"]),limit if panel=="associations" else LIMIT,
                 offset if panel=="associations" else 0) if focus else None
    return dict(listing=listing, paging=pagination(d,screen,listing,base),
        base=base, revision=revision, focus=focus, association=assoc,
        association_paging=pagination(d,screen,assoc,{**base,"event_id":q.get("event_id"),
            "panel":"associations"},"#selected-record") if assoc is not None else None,
        read_only=revision is not None)

def _metric(r,d,q):
    revision,focus = _selection(r,q,"metric")
    signal=None
    if q.get("signal_id"):
        if focus: v.fail("signal_id","Select one observation or signal.")
        signal=r.signal(q["signal_id"])
        focus=signal["anchor"]
        if focus["event"]["kind"]!="metric" or (revision and not any(
            x["signal_id"]==signal["signal"]["id"] for x in r.evidence(revision))):
            missing("signal_id")
    definitions=rows(r.session,s.metric_definitions,s.metric_definitions.c.dataset_id==d,order=(s.metric_definitions.c.id,))
    if q.get("metric_definition_id"):
        definition=r.definition(q["metric_definition_id"])
    elif focus:
        definition=r.definition(focus["observation"].stream.definition_id)
    else:
        definition=next((x for x in definitions if x["metric_key"]=="error_rate"),definitions[0] if definitions else None)
    if focus and focus["observation"].stream.definition_id!=definition["id"]: missing("event_id")
    w=r.event_window(q.get("start"),q.get("end"))
    base={**_params(q,"event_id","signal_id","panel","limit","offset"),**_bounds(w)}
    if definition: base["metric_definition_id"]=definition["id"]
    listing=page([],q.get("limit",LIMIT),q.get("offset",0))
    series=()
    summary=None
    points={}
    charts=[]
    if definition:
        key=definition["metric_key"]
        # Revision pin applies to selected observation; series is explicitly contextual.
        series=r.series(key,w)
        summary=r.metric(key,w)
        if w:
            listing=r.raw_list("metric",w.start,w.end,None,None,None,None,q.get("limit",LIMIT),
                q.get("offset",0),metric_definition_id=definition["id"])
        for item in series:
            st=item["stream"]
            for p in item["points"]: points[p["event_id"]]=p
            if item["points"]:
                chart=[]
                for p in item["points"]:
                    chart.append({"x":(p["event_at"]-w.start).total_seconds(),
                        "utc":v.utc_text(p["event_at"]), "id":str(p["event_id"]),
                        "value":p["value"],"baseline":p["baseline_value"],
                        "markers":[str(m["id"]) for m in p["detector_markers"]],
                        "reason":p["baseline_reason"],
                        "baseline_origin":p["baseline_origin"],
                        "window_start":v.utc_text(p["window_start"]) if p["window_start"] else None,
                        "representation":p["representation"],
                        "eligible":eligibility(p["observation"])[0],
                        "eligibility_reason":p["eligibility_reason"],
                        "numerator":str(p["observation"].numerator_count) if p["observation"].numerator_count is not None else None,
                        "denominator":str(p["observation"].denominator_count) if p["observation"].denominator_count is not None else None,
                        "sample_count":str(p["observation"].sample_count) if p["observation"].sample_count is not None else None,
                        "total_value":p["observation"].total_value})
                charts.append({"stream_id":st.id,"points":chart,"unit":st.definition.unit,
                               "span":(w.end-w.start).total_seconds()})
    # Focus is independent of chart/table bounds, like the investigation views.
    return dict(definitions=definitions,definition=definition,window=w,summary=summary,
        series=series,points=points,charts={x["stream_id"]:x for x in charts},listing=listing,
        paging=pagination(d,"metrics",listing,base),base=base,revision=revision,focus=focus,signal=signal,
        read_only=revision is not None,service_names={x["id"]:x["display_name"] for x in r.all_services},
        source_names={x["id"]:x["name"] for x in r._sources.values()})

def _services(r,d,q):
    term=search(q.get("q"))
    choice(q.get("health_status"),HEALTH_STATUS,"health_status")
    # service_id is a detail selection, so the caller opens the unscoped read.
    chosen=q.get("service_id")
    if chosen is not None and not any(x["id"]==chosen for x in r.all_services): missing("service_id")
    snap=health.read_health(r.session,d,event_as_of=q.get("event_as_of"),clock=lambda:r.record)
    contextual={}
    if snap.event_as_of is not None:
        try:
            contextual={"from":snap.event_as_of-HEALTH_WINDOW,
                        "to":snap.event_as_of+timedelta(microseconds=1)}
        except OverflowError:
            pass
    by_id={x.service_id:x for x in snap.services}
    matches=[{"service":x,"health":by_id[x["id"]]} for x in r.all_services
        if (term is None or any(term in (x[k] or "").casefold() for k in ("display_name","service_key","description")))
        and (not q.get("health_status") or by_id[x["id"]].recorded.status==q["health_status"])]
    matches.sort(key=lambda x:(x["service"]["display_name"].casefold(),x["service"]["id"]))
    listing=page(matches,q.get("limit",LIMIT),q.get("offset",0))
    base=_params(q,"limit","offset","service_id")
    return dict(snapshot=snap,listing=listing,paging=pagination(d,"services",listing,base),
        base=base,focus=by_id.get(chosen),chosen=next((x for x in r.all_services if x["id"]==chosen),None),
        read_only=q.get("event_as_of") is not None,health_statuses=HEALTH_STATUS,contextual=contextual)

def _analytics(r,d,q):
    cohort=q.get("cohort")
    choice(cohort,COHORTS,"cohort")
    if cohort and "record_from" not in q: v.fail("cohort","Explicit record bounds are required for a cohort.")
    w=r.record_window(q.get("record_from"),q.get("record_to"))
    a=r.analytics(w)
    ew=r.event_window(q.get("start"),q.get("end"))
    onsets=[x for x in r.states() if ew and ew.start<=x["revision"]["started_at"]<ew.end]
    base={**_params(q,"cohort","limit","offset"),**_bounds(ew),"record_from":w.start,"record_to":w.end}
    cohort_available=a["available"] and not (cohort=="active_before_start" and a["metrics"]["backlog_start"] is None)
    listing=page(a["cohorts"][cohort] if cohort and cohort_available else [],q.get("limit",LIMIT),q.get("offset",0))
    trend=[{"label":v.utc_text(b["from"]),"end":v.utc_text(b["to"]),
            "opened":b["opened"],"resolved":b["resolved"],"partial":b["partial"]} for b in a["trend"]]
    return dict(record=a,event_range=ew,event_metrics={k:r.metric(k,ew) for k in (*CORE,"db_connections")},
        onsets={"qualified":sum(x["revision"]["qualification_state"]=="qualified" for x in onsets) if ew else None,
                "withdrawn":sum(x["revision"]["qualification_state"]=="no_longer_qualifies" for x in onsets) if ew else None},
        trend=trend,cohorts=COHORTS,cohort=cohort,cohort_available=cohort_available,listing=listing,
        paging=pagination(d,"analytics",listing,{**base,"cohort":cohort},"#cohort"),base=base,read_only=cohort is not None,
        service_names={x["id"]:x["display_name"] for x in r.all_services})

def operational_view(reads,d,screen,q):
    with reads._read(d,None if screen=="services" else q.get("service_id")) as r:
        view=(_raw(r,d,screen,q) if screen in ("logs","deployments") else
              _metric(r,d,q) if screen=="metrics" else
              _services(r,d,q) if screen=="services" else _analytics(r,d,q))
        return {**view,"services":r.all_services,"filters":filters(q),"levels":LEVELS,
                "deployment_statuses":DEPLOYMENT_STATUS,"dest":event_destination}
