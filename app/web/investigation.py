"""G5.3 presentation of persisted, dataset-scoped investigation reads."""
from urllib.parse import urlencode
from datetime import timedelta
from app.application.read_models import page, missing
from app.domain.ingestion import validation as v
from app.web.dashboard import event_text, words
from app.persistence import schema as s

LIMIT = 25

def url(d, screen, **params):
    values = {k: v.utc_text(x) if k in ("from", "to", "record_from", "record_to", "event_as_of") else x
              for k, x in params.items() if x is not None and x != ""}
    return f"/d/{d}/{screen}" + ("?" + urlencode(values) if values else "")

def event_destination(d, row, related=None, signal_id=None):
    """Link the exact stored event or its actual metric window to G5.4 routes."""
    e, data = row["event"], row["data"]
    if e["kind"] in ("log", "deployment"):
        return url(d, "logs" if e["kind"]=="log" else "deployments",
                   event_id=e["id"], service_id=e["service_id"], **(related or {}))
    if e["kind"]=="metric":
        selection={"signal_id":signal_id} if signal_id is not None else {"event_id":e["id"]}
        try:
            end=e["event_at"]+timedelta(microseconds=1)
        except OverflowError:
            return url(d,"metrics",service_id=e["service_id"],metric_definition_id=row["observation"].stream.definition_id,**selection,**(related or {}))
        return url(d,"metrics",service_id=e["service_id"],metric_definition_id=row["observation"].stream.definition_id,**selection,**(related or {}), **{
            "from":data["window_start"] or e["event_at"], "to":end})
    return None

def filters(q):
    return {("from" if k == "start" else "to" if k == "end" else k): x
            for k, x in q.items()}

def pagination(d, screen, listing, params, anchor=""):
    offset, limit, total = (listing[k] for k in ("offset", "limit", "total"))
    def link(n):
        return url(d, screen, **{**params, "offset": n, "limit": limit}) + anchor
    return {"previous": link(max(0, offset-limit)) if offset else None,
            "next": link(offset+limit) if offset+limit<total and offset+limit<=50000 else None,
            "first": offset+1 if listing["items"] else 0,
            "last": offset+len(listing["items"]) if listing["items"] else 0,
            "total": total, "capped": offset+limit<total and offset+limit>50000}

def incident_list(reads, d, q):
    listing = reads.incidents(d, service_id=q.get("service_id"), status=q.get("status"),
        severity=q.get("severity"), q=q.get("q"), start=q.get("start"), end=q.get("end"),
        limit=q.get("limit", LIMIT), offset=q.get("offset", 0))
    with reads._read(d) as r:
        services = r.all_services
    return {"listing": listing, "services": services, "filters": filters(q),
            "paging": pagination(d, "incidents", listing, filters(q)),
            "statuses": s.STATUS, "severities": s.SEVERITY}

def incident_detail(reads, d, i, q):
    panel = q.get("panel", "evidence")
    if panel not in ("evidence", "timeline", "revisions"):
        v.fail("panel", "Unknown investigation panel.")
    offset, limit = q.get("offset", 0), q.get("limit", LIMIT)
    with reads._read(d) as r:
        detail = r.detail(i, q.get("revision_id"))
        hist, revision = r.parent(i, detail["viewed_revision"]["id"])
        ev = r.evidence(revision)
        collections = {"evidence": ev, "timeline": r.timeline(revision), "revisions": hist[1][::-1]}
        panels = {}
        for key, items in collections.items():
            listing = page(items, limit if key==panel else LIMIT, offset if key==panel else 0)
            params = {"revision_id": q.get("revision_id"), "panel": key}
            # Evidence/timeline pages always pin the reviewed revision.
            if key != "revisions": params["revision_id"] = revision["id"]
            panels[key] = {"listing": listing, "paging": pagination(d, f"incidents/{i}", listing, params, "#"+key)}
        evidence_links = {x["id"]: url(d, f"incidents/{i}", revision_id=revision["id"],
            panel="evidence", limit=LIMIT, offset=(n//LIMIT)*LIMIT)+"#evidence-"+str(x["id"])
            for n,x in enumerate(ev)}
        return {"detail":detail, "panels":panels, "evidence_links":evidence_links,
                "relationships":{x["id"]:x["relationship"] for x in ev}}

def events_view(reads,d,q):
    i, rev = q.get("incident_id"), q.get("revision_id")
    if (i is None)!=(rev is None): v.fail("revision_id","Incident and revision must be supplied together.")
    if q.get("event_id") and q.get("signal_id"): v.fail("event_id","Select a single event or signal.")
    panel = q.get("panel","events")
    if panel not in ("events","associations","signal"):
        v.fail("panel","Unknown event panel.")
    if (panel=="associations" and not q.get("event_id")) or (panel=="signal" and not q.get("signal_id")):
        v.fail("panel","Select a record for this panel.")
    offset, limit=q.get("offset",0),q.get("limit",LIMIT)
    with reads._read(d,q.get("service_id")) as r:
        revision = r.parent(i,rev)[1] if i is not None else None
        listing = r.raw_list(q.get("kind"),q.get("start"),q.get("end"),q.get("q"),i,rev,None,
                             limit if panel=="events" else LIMIT,offset if panel=="events" else 0,point_time=True)
        focus = r.event(q["event_id"]) if q.get("event_id") else None
        sig = r.signal(q["signal_id"]) if q.get("signal_id") else None
        if revision:
            if focus and not any(row["event"]["event"]["id"]==focus["event"]["id"] for row in r.timeline(revision)):
                missing("event_id")
            if sig and not any(row["signal_id"]==sig["signal"]["id"] for row in r.evidence(revision)):
                missing("signal_id")
        assoc = page(r.associations(q["event_id"]),limit if panel=="associations" else LIMIT,
                     offset if panel=="associations" else 0) if focus else None
        sig_evidence = page(sig["evidence"],limit if panel=="signal" else LIMIT,
                            offset if panel=="signal" else 0) if sig else None
        evidence = r.evidence(revision) if revision else []
        relationships = {x["id"]: x["relationship"] for x in evidence}
        evidence_links = {x["id"]: url(d,f"incidents/{i}",revision_id=rev,panel="evidence",
                                          limit=LIMIT,offset=(n//LIMIT)*LIMIT)+"#evidence-"+str(x["id"])
                          for n,x in enumerate(evidence)}
        params=filters(q)
        base={k:x for k,x in params.items() if k not in ("panel","offset","limit","event_id","signal_id")}
        return {"listing":listing,"paging":pagination(d,"events",listing,{**base,"panel":"events"}),
            "services":r.all_services,"filters":params,"kinds":s.EVENT_KIND,"revision":revision,
            "relationships":relationships,"evidence_links":evidence_links,
            "focus":focus,"signal":sig,"metric_destination":event_destination(d,sig["anchor"],{"incident_id":i,"revision_id":rev} if revision else None,signal_id=sig["signal"]["id"]) if sig and sig["anchor"]["event"]["kind"]=="metric" else None,"destination":event_destination(d,focus,{"incident_id":i,"revision_id":rev} if revision else None) if focus else None,"association":assoc,"signal_evidence":sig_evidence,"base":base,
            "association_paging":pagination(d,"events",assoc,{**base,"event_id":q["event_id"],"panel":"associations"},"#selected-event") if assoc is not None else None,
            "signal_paging":pagination(d,"events",sig_evidence,{**base,"signal_id":q["signal_id"],"panel":"signal"},"#selected-signal") if sig_evidence is not None else None}
