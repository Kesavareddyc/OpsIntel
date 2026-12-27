"""G5.1 server-rendered shared shell. Domain screens arrive in later G5 gates."""
from datetime import timedelta

from fastapi import Request
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from starlette.responses import HTMLResponse, RedirectResponse, FileResponse

from app.api.contracts import query, status_code
from app.application.local_settings import Local
from app.application.read_models import Reads
from app.config import PROJECT_ROOT
from app.web.dashboard import dashboard_view, words
from app.web.investigation import incident_list, incident_detail, events_view, url, event_text
from app.domain.ingestion import validation as v
from app.web.operational import OP_PAGES, operational_view, summary_number

NAV = (
    ("dashboard", "Dashboard", "Operations Dashboard", "G5.2"),
    ("incidents", "Incidents", "Incidents", "G5.3"),
    ("events", "Events & Correlation", "Events & Correlation", "G5.3"),
    ("logs", "Logs", "Logs", "G5.4"),
    ("metrics", "Metrics", "Metrics", "G5.4"),
    ("deployments", "Deployments", "Deployments", "G5.4"),
    ("services", "Services", "Services", "G5.4"),
    ("analytics", "Analytics", "Analytics", "G5.4"),
    ("settings", "Settings", "Settings", "G5.5"),
)
BY_PAGE = {x[0]: x for x in NAV}
EVENT_PAGES = {"dashboard", "events", "logs", "metrics", "deployments", "analytics"}
ALL_EVENT_PAGES = {"events", "logs", "deployments"}
COVERAGE_LABELS = {
    "current": "Current",
    "needs_refresh": "New input / needs analysis",
    "needs_review": "Needs review",
    "not_analyzed": "Not analyzed",
    "unknown": "Unknown",
}
templates = Environment(
    loader=FileSystemLoader(str(PROJECT_ROOT / "app" / "templates")),
    autoescape=select_autoescape(("html",)),
    undefined=StrictUndefined,
)


def utc(value):
    return v.utc_text(value) if value is not None else None


def _ranges(page, ds, q):
    """Author exact UTC choices server-side (no JS millisecond truncation)."""
    if page not in EVENT_PAGES or ds is None:
        return [], None
    explicit = (q["start"], q["end"]) if "start" in q else None
    latest = ds["event_to"]
    options = []
    default_all = page in ALL_EVENT_PAGES
    if default_all:
        options.append({"label": "All retained events", "start": None, "end": None, "selected": explicit is None})
    if latest is not None:
        try:
            end = latest + timedelta(microseconds=1)
        except OverflowError:
            v.fail("range", "Event anchor cannot be represented.")
        for hours in (1, 6, 24, 48):
            try:
                start = end - timedelta(hours=hours)
            except OverflowError:
                continue
            options.append({"label": f"Last {hours} hour" + ("s" if hours != 1 else ""),
                            "start": utc(start), "end": utc(end),
                            "selected": explicit == (start, end) or (explicit is None and not default_all and hours == 24)})
    if explicit is not None:
        selected = {"label": "Custom event range", "start": utc(explicit[0]), "end": utc(explicit[1]), "selected": True}
        if not any(x["selected"] for x in options):
            options.append(selected)
    elif not default_all and latest is None:
        return [], None
    chosen = next((x for x in options if x["selected"]), None)
    return options, chosen


def _navigation(viewed, current):
    links=[]
    for key, label, title, _ in NAV:
        href = "/settings" if key == "settings" else f"/d/{viewed}/{key}" if viewed is not None else "/" if key == "dashboard" else None
        links.append({"key": key, "label": label, "href": href, "current": key == current})
    return links


def _render(token, request, page, ds_id=None, incident_id=None):
    local = Local(request.app.state.database)
    settings, _ = local.get_settings()
    active = settings["active_dataset_id"]
    metadata = None
    dataset = None
    detail = None
    first_incident = None
    investigation = None
    operation = None
    if page == "settings":
        ds_id = active
    if ds_id is not None:
        dataset, metadata = local.dataset(ds_id)
        # Dataset projection has the authoritative active selection for this read.
        active = metadata["active_dataset_id"]
    allowed = ("from","to") if page in EVENT_PAGES else ()
    if page == "detail":
        allowed += ("revision_id","panel","limit","offset")
    elif page == "services":
        allowed += ("service_id",)
    elif page in ("events","logs","deployments"):
        allowed += ("event_id","service_id","incident_id","revision_id")
    elif page in ("dashboard","metrics","analytics","incidents"):
        allowed += ("service_id",)
    if page == "incidents":
        allowed += ("status","severity","q","from","to","limit","offset")
    if page == "events":
        allowed += ("signal_id","kind","q","panel","limit","offset")
    if page in OP_PAGES:
        allowed += ("limit","offset")
        allowed += {"logs":("level","q","panel"),"deployments":("deployment_status","version","q","panel"),
                    "metrics":("metric_definition_id","event_id","signal_id","incident_id","revision_id"),
                    "services":("q","health_status","event_as_of"),
                    "analytics":("record_from","record_to","cohort")}[page]
    q = query(request, allowed)
    reads = Reads(request.app.state.database)
    if ds_id is not None:
        # Validate real linked identifiers without rendering their full screens.
        # Detail's history precondition is exactly the existing API read model.
        if page == "detail":
            investigation = incident_detail(reads, ds_id, incident_id, q)
            detail = investigation["detail"]
        elif page == "events":
            investigation = events_view(reads, ds_id, q)
        elif page == "incidents":
            investigation = incident_list(reads, ds_id, q)
        elif page in OP_PAGES:
            operation = operational_view(reads,ds_id,page,q)
        else:
            if "service_id" in q and page != "dashboard":
                local.services(ds_id, service_id=q["service_id"])
            if "event_id" in q:
                reads.event(ds_id, q["event_id"], service_id=q.get("service_id"))
            if ("incident_id" in q) != ("revision_id" in q):
                v.fail("revision_id", "Incident and revision must be supplied together.")
            if "incident_id" in q:
                reads.incident(ds_id, q["incident_id"], service_id=q.get("service_id"), revision_id=q["revision_id"])
    dashboard = None
    if page == "dashboard" and dataset is not None:
        composite = reads.dashboard(ds_id,service_id=q.get("service_id"),start=q.get("start"),end=q.get("end"))
        dashboard = dashboard_view(composite,q.get("service_id"))
        # All KPIs, focal, series, health and coverage use this one read snapshot.
        # The run indicator is a separately read operational status, not a KPI.
        dataset = {**dataset,**composite["dataset"],"event_to":composite["dataset_event_as_of"],
                   "analysis_coverage":composite["coverage"]}
        metadata = reads.meta
        active = metadata["active_dataset_id"]
    if investigation is not None or operation is not None:
        metadata = reads.meta
        active = metadata["active_dataset_id"]
    listing, _ = local.datasets(limit=100)
    options = list(listing["items"])
    # Keep the viewed and active choices addressable even outside page one.
    known = {x["id"] for x in options}
    for row in (dataset, settings["active_dataset"]):
        if row is not None and row["id"] not in known:
            options.append(row)
            known.add(row["id"])
    range_options, chosen_range = _ranges(page, dataset, q)
    latest = dataset["latest_run"] if dataset is not None else None
    coverage = {}
    if dataset is not None:
        for value in dataset["analysis_coverage"].values():
            label = COVERAGE_LABELS.get(value["status"], "Unknown")
            coverage[label] = coverage.get(label, 0) + 1
    current = "incidents" if page == "detail" else page
    title = "Incident Details" if page == "detail" else BY_PAGE[current][2]
    gate = "G5.3" if page == "detail" else BY_PAGE[current][3]
    # When there is a time filter, the shared context reports a true raw event
    # count using the scoped read model's point-event semantics (not a KPI).
    range_count = None
    if chosen_range and dataset is not None and page != "dashboard":
        if chosen_range["start"] is None:
            if "service_id" not in q:
                range_count = dataset["event_count"]
            else:
                range_count = reads.events(ds_id,service_id=q["service_id"],limit=1,point_time=True)["total"]
        else:
            range_count = reads.events(ds_id,service_id=q.get("service_id"),
                start=v.timestamp(chosen_range["start"],"from"),end=v.timestamp(chosen_range["end"],"to"),
                limit=1,point_time=True)["total"]
    management = (settings if page == "settings" else
                  settings if page in ("services", "metrics") and dataset and dataset["kind"] == "imported"
                  and ds_id == active and not operation["read_only"] else None)
    return _html(request, token, management=management, title=title, page=page, gate=gate,
        navigation=_navigation(ds_id,current), dataset=dataset, active=active,
        active_name=(settings["active_dataset"]["name"] if settings["active_dataset"] and
                     settings["active_dataset"]["id"]==active else None),
        selected=ds_id is not None and ds_id==active, settings_revision=settings["revision"],
        dataset_options=options, dataset_total=listing["total"], dataset_page=len(listing["items"]),
        metadata=metadata, range_options=range_options, chosen_range=chosen_range,
        range_count=range_count, coverage=coverage, latest=latest, detail=detail, first_incident=first_incident, dashboard=dashboard, words=words, investigation=investigation, inv_url=url, event_text=event_text, operation=operation, fault=None)


def _html(request, token, management=None, **context):
    return HTMLResponse(templates.get_template("shell.html").render(
        csrf=token, request_id=request.state.request_id, utc=utc, summary_number=summary_number, management=management, **context))


def _fault(request, token, exc):
    # Never attempt a second database read just to render a failed scope.
    code=exc.code
    message = ("Requested dataset or linked record was not found in this scope."
               if code=="not_found_in_scope" else exc.message)
    response=_html(request,token,title="Page unavailable",page="error",gate="",navigation=_navigation(None,None),
        dataset=None,active=None,active_name=None,selected=False,settings_revision=0,
        dataset_options=[],dataset_total=0,dataset_page=0,metadata=None,range_options=[],
        chosen_range=None,range_count=None,coverage={},latest=None,detail=None,first_incident=None,
        investigation=None, operation=None, fault={"code":code,"message":message})
    response.status_code=status_code(code)
    return response


def register_pages(app, token):
    def guarded(request, page, dataset_id=None, incident_id=None):
        try:
            d = v.decimal_id(dataset_id,"dataset_id") if dataset_id is not None else None
            i = v.decimal_id(incident_id,"incident_id") if incident_id is not None else None
            return _render(token,request,page,d,i)
        except v.ContractError as exc:
            return _fault(request,token,exc)

    @app.get("/")
    def root(request: Request):
        try:
            query(request)
            settings,_=Local(request.app.state.database).get_settings()
            if settings["active_dataset_id"] is not None:
                return RedirectResponse(f'/d/{settings["active_dataset_id"]}/dashboard',status_code=303)
            return _render(token,request,"dashboard")
        except v.ContractError as exc:
            return _fault(request,token,exc)

    @app.get("/settings")
    def settings_page(request: Request):
        return guarded(request,"settings")

    @app.get("/d/{dataset_id}/incidents/{incident_id}")
    def incident_page(request: Request,dataset_id: str,incident_id: str):
        return guarded(request,"detail",dataset_id,incident_id)

    def make_page(page):
        def endpoint(request: Request,dataset_id: str):
            return guarded(request,page,dataset_id)
        endpoint.__name__=f"{page}_page"
        return endpoint

    for key,_,_,_ in NAV:
        if key != "settings":
            app.add_api_route(f"/d/{{dataset_id}}/{key}",make_page(key),methods=["GET"])

    @app.get("/static/css/investigation.css")
    def investigation_style(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/css/investigation.css",media_type="text/css")

    @app.get("/static/css/dashboard.css")
    def dashboard_style(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/css/dashboard.css",media_type="text/css")

    @app.get("/static/js/dashboard.js")
    def dashboard_script(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/js/dashboard.js",media_type="application/javascript")

    @app.get("/static/css/operational.css")
    def operational_style(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/css/operational.css",media_type="text/css")

    @app.get("/static/js/operational.js")
    def operational_script(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/js/operational.js",media_type="application/javascript")

    # Explicitly allowed local assets only. No general static filesystem route.
    @app.get("/static/css/shell.css")
    def shell_style(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/css/shell.css",media_type="text/css")

    @app.get("/static/js/shell.js")
    def shell_script(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/js/shell.js",media_type="application/javascript")

    @app.get("/static/css/management.css")
    def management_style(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/css/management.css", media_type="text/css")

    @app.get("/static/js/management.js")
    def management_script(request: Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app/static/js/management.js", media_type="application/javascript")
