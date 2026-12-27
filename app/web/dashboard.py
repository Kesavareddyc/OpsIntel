"""G5.2 presentation only: adapt the approved single-snapshot dashboard read."""
from urllib.parse import urlencode
from app.domain.ingestion import validation as v

METRICS = (
    ("error_rate", "Error Rate", "pulse", "%", "pp", "#e23d62"),
    ("response_time", "Avg. Response Time", "clock", "ms", "ms", "#7944dc"),
    ("cpu_usage", "CPU Usage", "cpu", "%", "pp", "#1968e9"),
)
REASONS = {
    "no_data": "No observations", "no_event_range": "No recorded event range",
    "unavailable_weights": "Required weights unavailable", "zero_denominator": "Zero denominator",
    "different_contributors": "Different contributors", "insufficient_coverage": "Insufficient comparable coverage",
    "historical_scope_unavailable": "Historical scope unavailable",
    "analysis_coverage_unavailable": "Analysis coverage unavailable",
    "range_too_large": "Range exceeds 5,000 points per stream; choose a narrower range",
    "needs_refresh": "New input / needs analysis", "needs_review": "Needs review",
    "not_analyzed": "Not analyzed", "no_longer_qualifies": "No longer qualifies",
}

def words(value):
    return REASONS.get(value, value.replace("_", " ").capitalize()) if value else ""

def number(value):
    if value is None:
        return "—"
    if isinstance(value,int):
        return f"{value:,}"
    if value != 0 and (abs(value)<0.05 or abs(value)>=1e9):
        return f"{value:.3g}"
    return f"{value:,.1f}".removesuffix(".0")

def delta(value, unit):
    return f"{'+' if value > 0 else '−' if value < 0 else ''}{number(abs(value))}{' ' + unit if unit else ''}"

def timestamp(value):
    return v.utc_text(value) if value is not None else "Unavailable"

def preview(text,limit=180):
    return text if len(text)<=limit else text[:limit-1]+"…"

def event_text(row):
    event, data = row["event"], row["data"]
    if event["kind"] == "metric":
        return f'{row["observation"].stream.definition.display_name}: {number(row["value"])} {row["unit"]}'
    if event["kind"] == "deployment":
        return f'Deployment {data["version"]} · {words(data["deployment_status"]) or "Status unavailable"}'
    if event["kind"] == "log":
        return preview(f'{words(data["level"])} log · {data["message"]}')
    return preview(f'{words(data["event_type"])} · {data["summary"]}')

def dashboard_view(dash, service_id):
    d = dash["dataset"]["id"]
    root = f"/d/{d}"
    window = dash["event_range"]
    scope = {"service_id": service_id} if service_id is not None else {}
    dates = {"from": timestamp(window.start), "to": timestamp(window.end)} if window else {}
    def link(page, *, query=None):
        return root + "/" + page + ("?" + urlencode(query) if query else "")
    def detail(row):
        return link(f'incidents/{row["incident"]["id"]}',query={"revision_id":row["revision"]["id"]})
    compare = dash["active_comparison"]
    cards = [{"label":"Active Incidents","icon":"incidents","tone":"danger",
              "value":number(dash["active_count"]),"unit":"","delta":delta(compare["delta"],"") if compare["delta"] is not None else None,
              "direction":compare["delta"],"reason":words(compare["reason"]),"partial":False,
              "basis":"vs prior record snapshot","raw_value":dash["active_count"]}]
    for key,label,icon,unit,delta_unit,_ in METRICS:
        val = dash["metrics"][key]
        cur = val.current if not isinstance(val,dict) else None
        value = cur.value if cur else None
        diff = val.delta if cur else None
        cards.append({"label":label,"icon":icon,"tone":"accent","value":number(value),
                      "unit":unit if value is not None else "", "raw_value":value,
                      "delta":delta(diff,delta_unit) if diff is not None else None,"direction":diff,
                      "reason":words((cur.reason or val.reason) if cur else val["reason"]),
                      "partial":bool(cur and (cur.partial or val.partial)), "basis":"vs previous event period"})
    focal = dash["focal"]
    focus = None
    chart_id = dash["chart_service_id"]
    services = dash["health"].services
    chart_service = next((x.display_name for x in services if x.service_id==chart_id), None)
    chart_scope = {"service_id":chart_id} if chart_id is not None else scope
    series, missing = [], []
    changes, change_total = {}, 0
    # Use relative seconds for an actual continuous UTC time scale; exact UTC is
    # kept per point and no values are interpolated or computed on the client.
    for key,label,_,unit,_,color in METRICS:
        streams = dash["series"].get(key,())
        if not streams:
            missing.append(f"{label}: no registered stream")
        for stream in streams:
            related_changes=stream.get("associated_changes")
            if related_changes:
                change_total=max(change_total,related_changes["total"])
                for row in related_changes["items"]:
                    ev=row["event"]
                    changes[ev["id"]]={"x":(ev["event_at"]-window.start).total_seconds(),
                        "at":timestamp(ev["event_at"]),"text":event_text(row),
                        "href":link("events",query={"service_id":chart_id,"event_id":ev["id"]})}
            if stream["reason"]:
                missing.append(f'{label}: {words(stream["reason"])}')
            points=[]
            for p in stream["points"]:
                points.append({"x": (p["event_at"]-window.start).total_seconds(),
                               "y":p["value"],"at":timestamp(p["event_at"]),
                               "from":timestamp(p["window_start"]) if p["window_start"] else None,
                               "id":str(p["event_id"]),
                               "signals":[str(s["id"]) for s in p["detector_markers"]]})
            actual_unit=stream["stream"].definition.unit
            if actual_unit not in ("percent","ms"):
                missing.append(f"{label}: incompatible chart unit ({actual_unit})")
                continue
            if points:
                series.append({"label":label + (f' · stream {stream["stream"].id}' if len(streams)>1 else ""),
                               "unit":"%" if actual_unit=="percent" else "ms","color":color,"points":points,
                               "representation":stream["stream"].representation})
    if focal:
        i,r=focal["incident"],focal["viewed_revision"]
        related={"service_id":i["service_id"],"incident_id":i["id"],"revision_id":r["id"]}
        evidence=[]
        for e in focal["evidence"]["items"]:
            row = e["fact"]["anchor"] if e["signal_id"] is not None else e["fact"]
            evidence.append({"relationship":words(e["relationship"]), "text":e["explanation"],
                             "description":event_text(row), "href":link("events",query={**related,"event_id":row["event"]["id"]})})
        timeline=[]
        for row in focal["timeline"]["items"]:
            event=row["event"]
            timeline.append({"time":timestamp(event["event"]["event_at"]), "kind":event["event"]["kind"],
                             "text":event_text(event), "why":" · ".join(dict.fromkeys(words(x["role"]) for x in row["memberships"])),
                             "href":link("events",query={**related,"event_id":event["event"]["id"]})})
        focus={"incident":i,"revision":r,"service":focal["service"],"freshness":focal["freshness"],
               "hypothesis":focal["hypotheses"][0] if focal["hypotheses"] else None,
               "recommendations":focal["recommendations"][:3],"recommendation_total":len(focal["recommendations"]),
               "evidence":evidence,"evidence_total":focal["evidence"]["total"],
               "timeline":timeline,"timeline_total":focal["timeline"]["total"],
               "detail":detail(focal),"events":link("events",query=related),
               "can_start":"start" in focal["valid_actions"]}
    return {"cards":cards,"focus":focus,"active": [{"row":x,"href":detail(x)} for x in dash["active"]["items"]],
            "count":dash["active_count"],"withdrawn":dash["active_withdrawn"],"needs_review":dash["active_needs_review"],
            "health":services[:10],"health_total":len(services),"service_options":services,"service_id":service_id,
            "service_name":next((x.display_name for x in services if x.service_id==service_id),"All services"),
            "scope_url":link("dashboard"),"incidents":link("incidents",query=scope),
            "services":link("services",query=scope),"metrics":link("metrics",query={**chart_scope,**dates}),
            "chart_service":chart_service,"missing":missing,
            "chart_preview":[{"label":s["label"],"unit":s["unit"],"total":len(s["points"]),
                              "points":s["points"][:5]} for s in series],"chart":{"series":series,"changes":list(changes.values()),"anchor":timestamp(window.start) if window else None,
                         "duration":(window.end-window.start).total_seconds() if window else None},
            "changes":list(changes.values()),"change_total":change_total,"event_as_of":timestamp(dash["dataset_event_as_of"]),"record_as_of":timestamp(dash["record_as_of"]),
            "from":timestamp(window.start) if window else None,"to":timestamp(window.end) if window else None,
            "coverage":dash["coverage"],"dates":dates}
