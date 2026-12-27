"""Actual UI/API parity and guarded writes against migrated temporary stores."""
from datetime import timedelta
from html import unescape
from urllib.parse import urlencode
import pytest
from test_shell_g51 import Page
from test_dashboard_g52 import populated, analyze
from test_transport_g44 import api, imported, B, create, get, post, headers, select_dataset, push, cpu, record, E, v

def ids(response, key):
    return [a[key] for _,a in Page(response).tags if key in a]

def detail_fixture(imported):
    c,d,p,*_=imported
    f=populated(c,d,p)["focal"]
    i,r=f["incident"]["id"],f["viewed_revision"]["id"]
    return c,d,p,i,r,f

def test_empty_filters_and_readonly(imported):
    c,d,p,_,service,_=imported
    root=f"/d/{d}"
    assert "No recorded incidents match" in c.get(root+"/incidents").text
    assert "No recorded events match" in c.get(root+"/events").text
    before=get(c,p)
    for suffix in ["/incidents?status=open&severity=critical","/events?kind=log","/events?limit=1&offset=1"]:
        Page(c.get(root+suffix))
    assert get(c,p)["input_revision"]==before["input_revision"]
    assert get(c,p+"/analysis-runs")["total"]=="0"
    assert c.get("/static/css/investigation.css").headers["cache-control"]=="no-store"

def test_incident_list_filters_parity(imported):
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}/incidents"
    opened=v.timestamp(f["incident"]["opened_at"],"opened")
    for params in [{},{"status":"open"},{"status":"resolved"},{"severity":"critical"},{"severity":"low"},
                  {"service_id":f["service"]["id"]},{"q":f["viewed_revision"]["title"][:30]},
                  {"q":"not found"},{"limit":1,"offset":0},{"limit":1,"offset":1},
                  {"from":v.utc_text(opened-timedelta(microseconds=1)),"to":v.utc_text(opened+timedelta(microseconds=1))},
                  {"from":v.utc_text(opened-timedelta(seconds=1)),"to":v.utc_text(opened)}]:
        expected=get(c,p+"/incidents",params=params)["items"]
        response=c.get(root,params=params)
        assert ids(response,"data-incident-id")==[x["incident"]["id"] for x in expected]
        assert ids(response,"data-revision-id")==[x["revision"]["id"] for x in expected]
    for params in [{"status":"fake"},{"q":""},{"limit":101},{"offset":50001},{"from":v.utc_text(E)},{"revision_id":r}]:
        assert c.get(root,params=params).status_code==422

def test_detail_evidence_links_and_readonly_history(imported):
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}/incidents/{i}"
    expected=get(c,p+f"/incidents/{i}")
    response=c.get(root)
    page=Page(response)
    assert page.one("investigation-command")["data-version"]==expected["incident"]["lifecycle_version"]
    assert page.one("investigation-command")["data-revision"]==r
    assert ids(response,"data-hypothesis-id")==[x["id"] for x in expected["hypotheses"]]
    assert ids(response,"data-recommendation-id")==[x["id"] for x in expected["recommendations"]]
    assert ids(response,"data-evidence-id")==[x["id"] for x in get(c,p+f"/incidents/{i}/revisions/{r}/evidence",params={"limit":25})["items"]]
    assert ids(response,"data-timeline-event")==[x["event"]["event"]["id"] for x in get(c,p+f"/incidents/{i}/revisions/{r}/timeline",params={"limit":25})["items"]]
    assert ids(response,"data-lifecycle-sequence")==[x["sequence_no"] for x in expected["lifecycle"]]
    for x in expected["hypotheses"]:
        assert x["summary"] in unescape(response.text) and x["limitations"] in unescape(response.text)
    for x in expected["recommendations"]:
        assert x["advice"] in unescape(response.text) and x["rationale"] in unescape(response.text)
    pinned=c.get(root,params={"revision_id":r})
    assert "Viewing historical revision (read-only)" in pinned.text
    assert 'id="investigation-command"' not in pinned.text and 'id="analyze"' not in pinned.text
    for link in {a["href"] for a in page.matching("a") if a["href"].startswith(root+"?") or a["href"].startswith(f"/d/{d}/events?")}:
        assert c.get(link).status_code==200,link
    paged=c.get(root,params={"revision_id":r,"panel":"evidence","limit":1,"offset":1})
    assert ids(paged,"data-evidence-id")==[x["id"] for x in get(c,p+f"/incidents/{i}/revisions/{r}/evidence",params={"limit":1,"offset":1})["items"]]
    assert c.get(root,params={"panel":"nonsense"}).status_code==422

def test_workflow_commands_conflict_note_history_and_inactive(imported):
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}/incidents/{i}"; api_path=p+f"/incidents/{i}/commands"
    def cmd(action,page,key,note=None):
        form=Page(page).one("investigation-command")
        return c.post(api_path,headers=headers(c),json={"action":action,"expected_lifecycle_version":form["data-version"],
                  "observed_revision_id":form["data-revision"],"command_key":key,"note":note})
    before=c.get(root)
    assert cmd("resolve",before,"missing-note").status_code==422
    assert cmd("acknowledge",before,"ack","Review begun").status_code==200
    assert cmd("start",before,"stale").status_code==409
    acked=c.get(root)
    assert 'value="acknowledge"' not in acked.text and "Review begun" in acked.text
    assert cmd("start",acked,"start").status_code==200
    started=c.get(root)
    assert 'value="start"' not in started.text
    assert cmd("resolve",started,"resolve","Operator reviewed evidence; human decision.").status_code==200
    resolved=c.get(root)
    assert 'id="investigation-command"' not in resolved.text and "Operator reviewed evidence" in resolved.text
    assert "Human workflow does not establish service recovery" in resolved.text
    assert len(get(c,p+f"/incidents/{i}")["lifecycle"])==4
    pinned=c.get(root+"?revision_id="+r)
    assert "Current incident workflow" in pinned.text and "Resolved" in pinned.text
    select_dataset(c,create(c,"other")["id"])
    inactive=c.get(root);Page(inactive)
    assert 'id="investigation-command"' not in inactive.text and 'id="analyze"' not in inactive.text
    assert c.get("/d/999999/incidents/"+i).status_code==404

def test_events_filters_ascending_correlated_descending_raw(imported):
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}/events"
    for params in [{},{"kind":"metric"},{"kind":"log"},{"q":"release"},{"limit":1,"offset":1},
                   {"from":v.utc_text(E),"to":v.utc_text(E+timedelta(minutes=1))},
                   {"incident_id":i,"revision_id":r},{"incident_id":i,"revision_id":r,"kind":"metric","limit":2}]:
        expected=get(c,p+"/events",params=params)["items"]
        response=c.get(root,params=params)
        assert ids(response,"data-event-id")==[x["event"]["id"] for x in expected]
        assert ("oldest first" if "incident_id" in params else "newest first") in response.text
    assert c.get(root,params={"incident_id":i}).status_code==422
    assert c.get(root,params={"incident_id":i,"revision_id":"999999"}).status_code==404

def test_event_and_signal_inspection_escaping_and_scope(imported):
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}/events"
    timeline=get(c,p+f"/incidents/{i}/revisions/{r}/timeline")["items"]
    event=timeline[0]["event"]["event"]["id"]
    focus=c.get(root,params={"event_id":event,"incident_id":i,"revision_id":r})
    assert ids(focus,"data-selected-event")==[event] and 'id="analyze"' not in focus.text
    assert "Original typed record" in focus.text and "Persisted associations" in focus.text
    assert "Open exact investigation" in focus.text
    ev=get(c,p+f"/incidents/{i}/revisions/{r}/evidence")["items"]
    signal=next(x["signal_id"] for x in ev if x["signal_id"])
    signal_response=c.get(root,params={"signal_id":signal,"incident_id":i,"revision_id":r,"panel":"signal","limit":1})
    assert ids(signal_response,"data-selected-signal")==[signal]
    assert "Detector" in signal_response.text and "Signal evidence" in signal_response.text
    hostile='<img src=x onerror="alert(1)">'
    push(c,d,"hostile",[record("html","log",120,{"level":"info","message":hostile})])
    new=get(c,p+"/events",params={"q":"html"})["items"]
    if not new: new=get(c,p+"/events",params={"q":"onerror"})["items"]
    bad=new[0]["event"]["id"]
    html=c.get(root,params={"event_id":bad})
    Page(html)
    assert hostile not in html.text and "&lt;img" in html.text
    assert c.get(root,params={"event_id":bad,"incident_id":i,"revision_id":r}).status_code==404
    assert c.get(root,params={"event_id":event,"signal_id":signal}).status_code==422
    other=create(c,"other")["id"]
    assert c.get(f"/d/{other}/events",params={"signal_id":signal}).status_code==404

def test_g53_b01_b02_layout_preserves_filter_and_table_contract(imported):
    """Responsive classes must not replace live forms, rows, labels or links."""
    c,d,p,i,r,f=detail_fixture(imported)
    root=f"/d/{d}"
    specs=(
        ("/incidents",{"service_id","status","severity","q","from","to"},"inv-incidents-table"),
        ("/events",{"service_id","kind","q","from","to"},"inv-events-table"),
        (f"/events?incident_id={i}&revision_id={r}",{"service_id","kind","q","from","to","incident_id","revision_id"},"inv-correlated-table"),
    )
    for suffix,names,table_class in specs:
        page=Page(c.get(root+suffix))
        # Shared topbar fields have their own forms; the page filter remains GET.
        form=page.one("investigation-filter")
        assert form["method"]=="get" and form["action"].startswith(root)
        source=c.get(root+suffix).text.split('id="investigation-filter"',1)[1].split("</form>",1)[0]
        from html.parser import HTMLParser
        class Fields(HTMLParser):
            def __init__(self): super().__init__(); self.names=[]
            def handle_starttag(self,tag,attrs):
                if tag in ("input","select"): self.names.append(dict(attrs).get("name"))
        fields=Fields();fields.feed(source)
        assert len(fields.names)==len(names) and set(fields.names)==names
        assert any(table_class in a.get("class","").split() for a in page.matching("table"))
        assert any(a.get("role")=="region" and a.get("tabindex")=="0" and "inv-table-scroll" in a.get("class","") for a in page.matching("div"))
        assert "inv-wide-field" in source and "inv-service-field" in source
        assert "Apply filters" in source and "Clear" in source
    detail=Page(c.get(root+f"/incidents/{i}"))
    assert any("inv-revisions-table" in a.get("class","").split() for a in detail.matching("table"))
    current=get(c,p+f"/incidents/{i}")
    assert detail.one("investigation-command")["data-revision"]==current["viewed_revision"]["id"]
