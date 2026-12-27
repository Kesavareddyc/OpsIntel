"""G5.1 HTTP integration checks. All writes target migrated temporary stores."""
from html.parser import HTMLParser
from datetime import timedelta
import pytest
from test_transport_g44 import (api, imported, B, base, create, get, post, headers,
    select_dataset, push, unwrap, wait_run, cpu, ratio, fault, record, E, v)


class Page(HTMLParser):
    def __init__(self, response):
        assert response.status_code == 200, response.text[:1000]
        assert "text/html" in response.headers["content-type"]
        super().__init__()
        self.tags = []
        self.feed(response.text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def one(self, id):
        return next(a for _, a in self.tags if a.get("id") == id)

    def matching(self, tag):
        return [a for t,a in self.tags if t == tag]


def test_empty_shell_and_exact_assets(api):
    r = api.get("/")
    page = Page(r)
    assert r.text.count("Unavailable · no dataset") == 4
    assert "No dataset selected" in r.text and "create a fresh demo or imported dataset" in r.text
    assert not any(a.get("id") == "analyze" for _,a in page.tags)
    assert len([a for a in page.matching("span") if a.get("aria-disabled") == "true"]) == 7
    assert page.one("dataset-apply")["disabled"] is None
    assert page.one("workspace")["tabindex"] == "-1"
    assert page.matching("script") == [
        {"src":"/static/vendor/chart.umd.min.js","defer":None},
        {"src":"/static/js/shell.js","defer":None}]
    assert page.matching("link") == [{"rel":"stylesheet","href":"/static/css/shell.css"}]
    for a in page.matching("a"):
        assert a["href"].startswith(("/", "#")) and not a["href"].startswith("//")
    for url in ("/static/css/shell.css","/static/js/shell.js","/static/vendor/chart.umd.min.js"):
        asset=api.get(url)
        assert asset.status_code==200 and asset.headers["cache-control"]=="no-store"
    for url in ("/static/js/../main.py","/static/css/../../config.py","/static/js/shell.js?q=1"):
        assert api.get(url).status_code in (404,422)
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "No active dataset" in api.get("/settings").text
    assert get(api,B+"/datasets")["total"] == "0"


def test_scoped_routes_and_read_only_refresh(imported):
    c,d,p,_,serv,_=imported
    push(c,d,"batch",[cpu(0,30),cpu(1,35)])
    settings=get(c,B+"/settings")
    snapshot=get(c,p)
    redirect=c.get("/",follow_redirects=False)
    assert redirect.status_code==303 and redirect.headers["location"]==f"/d/{d}/dashboard"
    for key in ("dashboard","incidents","events","logs","metrics","deployments","services","analytics","settings"):
        url="/settings" if key=="settings" else f"/d/{d}/{key}"
        r=c.get(url)
        html=Page(r)
        assert html.matching("body")[0]["data-dataset"] == d
        assert html.matching("body")[0]["data-input-revision"] == snapshot["input_revision"]
        current=[a for a in html.matching("a") if a.get("aria-current")=="page"]
        assert len(current)==1 and current[0]["href"]==url
        assert "Active selection" in r.text and "Not analyzed" in r.text
        assert len([a for a in html.matching("a") if "nav-link" in a.get("class","")])==9
        assert html.one("analyze")["type"]=="button"
    assert get(c,B+"/settings")==settings
    assert get(c,p)["input_revision"]==snapshot["input_revision"]
    assert get(c,p+"/analysis-runs")["total"]=="0"
    assert get(c,p+"/events")["total"]=="2"


def test_range_microseconds_and_link_scope(imported):
    c,d,p,_,service,_=imported
    push(c,d,"batch",[cpu(0,30),cpu(1,35)])
    r=c.get(f"/d/{d}/dashboard")
    page=Page(r)
    choice=next(a for a in page.matching("option") if a.get("data-to") and "selected" in a)
    assert choice["data-to"]==v.utc_text(E+timedelta(minutes=1,microseconds=1))
    params={"from":v.utc_text(E),"to":v.utc_text(E+timedelta(minutes=1)),"service_id":service}
    r=c.get(f"/d/{d}/events",params=params)
    Page(r)
    assert "Custom event range" in r.text
    assert "Raw events in range (event time)</span><strong>1</strong>" in r.text
    for path,code in [(f"/d/{d}/dashboard?from={params['from']}",422),
                      (f"/d/{d}/events?service_id=9999",404),
                      (f"/d/{d}/events?revision_id=1",422),
                      ("/d/9999/dashboard",404),("/d/01/dashboard",422)]:
        bad=c.get(path)
        assert bad.status_code==code and "Page unavailable" in bad.text


def test_selection_cas_inactive_scope_and_escaping(imported):
    c,d,p,_,service,_=imported
    hostile=post(c,B+"/datasets",{"dataset_key":"hostile","name":"<script>alert(1)</script>"})["id"]
    original=Page(c.get("/settings"))
    rev=original.matching("body")[0]["data-settings-revision"]
    selected=unwrap(c.patch(B+"/settings",headers=headers(c),json={"active_dataset_id":hostile,"expected_revision":rev}))
    assert selected["active_dataset_id"]==hostile
    stale=c.patch(B+"/settings",headers=headers(c),json={"active_dataset_id":d,"expected_revision":rev})
    assert stale.status_code==409 and stale.json()["error"]["code"]=="settings_conflict"
    r=c.get(f"/d/{d}/dashboard")
    page=Page(r)
    assert "not the active dataset" in r.text and "Read-only view" in r.text
    assert not any(a.get("id")=="analyze" for _,a in page.tags)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text and "<script>alert(1)</script>" not in r.text
    assert c.get(f"/d/{hostile}/services?service_id={service}").status_code==404
    select_dataset(c,None)
    assert "No dataset selected" in c.get("/").text
    assert get(c,p)["input_revision"]=="7"


def test_actual_analysis_and_tenth_screen(imported):
    c,d,p,*_=imported
    push(c,d,"fault",[fault(0),ratio(0),ratio(1),cpu(0),cpu(1),
                      record("release","deployment",-1,{"version":"v2.8.0","deployment_status":"succeeded"})])
    rev=Page(c.get("/")).matching("body")[0]["data-input-revision"]
    adm=c.post(p+"/analysis-runs",headers=headers(c),json={"expected_input_revision":rev})
    run=wait_run(c,adm.headers["Location"])
    assert run["status"]=="succeeded"
    r=c.get(f"/d/{d}/incidents")
    page=Page(r)
    assert "Succeeded" in r.text and "Current" in r.text
    incident=get(c,p+"/incidents")["items"][0]
    iid=incident["incident"]["id"]; rid=incident["revision"]["id"]
    link=f"/d/{d}/incidents/{iid}"
    assert any(a.get("href")==link for a in page.matching("a"))
    current=c.get(link)
    Page(current)
    assert "Incident Details" in current.text and f"Incident #{iid}" in current.text
    history=c.get(link+"?revision_id="+rid)
    Page(history)
    assert "Viewing historical revision (read-only)" in history.text
    assert c.get(link+"?revision_id=99999").status_code==404
    other=create(c,"other")["id"]
    assert c.get(f"/d/{other}/incidents/{iid}").status_code==404
