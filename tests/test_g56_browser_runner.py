"""Pure gate-harness checks; these do not substitute for a real browser."""
import importlib.util
from pathlib import Path
import struct

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("g56_runner", ROOT / "docs/G56-V01-browser-verification.py")
g56 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(g56)


def test_locked_screens_features_widths_and_fault_paths():
    assert set(g56.routes("42", "7")) == set(g56.SCREENS)
    assert len(g56.SCREENS) == 10
    assert g56.routes("42", "7")["detail"] == "/d/42/incidents/7"
    assert g56.routes("42", "7")["settings"] == "/settings"
    assert set(g56.FEATURES) == {f"F{i:02d}" for i in range(1, 16)}
    assert set(g56.WIDTHS) == {(1672,941),(1920,1080),(1024,768),(390,844)}
    assert len(set(g56.fault_cases("42","7").values())) == 10


def test_prior_accepted_actual_browser_evidence_inventory():
    data = g56.prior_evidence()
    assert {k:v["screenshots"] for k,v in data.items()} == {"G51":4,"G52":8,"G53":23,"G54":37,"G55":21}
    assert all(v["checks"] for v in data.values())


def test_png_header(tmp_path):
    file = tmp_path / "test.png"
    file.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack("!I",13) + b"IHDR" + struct.pack("!II",390,844))
    assert g56.png_dimensions(file) == [390,844]
    file.write_bytes(b"not a PNG")
    with pytest.raises(g56.g.CheckFailed):
        g56.png_dimensions(file)


def layout():
    return dict(viewport=[390,844], client=390, scroll=390, bad=[], page="dashboard",
                main=1,h1=1,cards=2,status="status",alert="alert",labels=[],duplicateIds=[],
                sidebar=False,toggle=True,chartVersion="4.6.2",
                graphs=[dict(ready=True,label="Real points",role="img",width=300,frame=300)])


def test_layout_accepts_local_chart_and_contained_view():
    g56.assert_layout(layout(),390,844,"dashboard")


@pytest.mark.parametrize("change", [
    {"scroll":403}, {"bad":[{"left":-10}]}, {"labels":["missing"]},
    {"duplicateIds":["x"]}, {"sidebar":True},
    {"graphs":[dict(ready=False,label="Real points",role="img",width=300,frame=300)]},
    {"graphs":[dict(ready=True,label="",role="img",width=300,frame=300)]},
    {"graphs":[dict(ready=True,label="Real points",role="img",width=315,frame=300)]},
])
def test_layout_rejects_real_failures(change):
    info=layout()
    info.update(change)
    with pytest.raises(g56.g.CheckFailed):
        g56.assert_layout(info,390,844,"dashboard")


def response(extra="", headers=None):
    return httpx.Response(200, text=(
        '<body data-page="dashboard"><header></header><nav></nav><main id="workspace"><h1>Home</h1>'
        '<div id="shell-status" role="status"></div><div id="shell-error" role="alert"></div>'
        + extra + '</main></body>'),
        headers=headers if headers is not None else {"Cache-Control":"no-store","Content-Security-Policy":"frame-ancestors 'none'"},
        request=httpx.Request("GET","http://127.0.0.1:8000/"))


def test_structural_http_accepts_local_named_chart():
    assert g56.audit_html(response('<a href="#workspace">Home</a><canvas role="img" aria-label="Actual values"></canvas>'),"dashboard") == {"page":"dashboard","links":1,"charts":1}


@pytest.mark.parametrize("extra", [
    '<a href="https://example.org/">External</a>', '<a href="//example.org/">External</a>',
    '<a href="#missing">broken</a>', '<a href="#">placeholder</a>',
    '<span id="workspace"></span>', '<canvas></canvas>',
])
def test_structural_http_rejects_contract_violation(extra):
    with pytest.raises(g56.g.CheckFailed):
        g56.audit_html(response(extra),"dashboard")


def test_structural_http_requires_security_headers():
    with pytest.raises(g56.g.CheckFailed):
        g56.audit_html(response(headers={}),"dashboard")


class RecordingCDP:
    """Pure call recorder for transport contract; not browser execution."""
    def __init__(self):
        self.calls=[]

    def call(self,method,**kwargs):
        self.calls.append((method,kwargs))


@pytest.mark.parametrize("key,dom_key,code,number,text", [
    ("Enter","Enter","Enter",13,"\r"),
    ("Space"," ","Space",32," "),
])
def test_b01_native_button_key_transmits_complete_native_sequence(key,dom_key,code,number,text):
    a=RecordingCDP()
    g56.native_button_key(a,key)
    assert a.calls==[
        ("Input.dispatchKeyEvent",dict(type="keyDown",key=dom_key,code=code,
             windowsVirtualKeyCode=number,text=text,unmodifiedText=text)),
        ("Input.dispatchKeyEvent",dict(type="keyUp",key=dom_key,code=code,
             windowsVirtualKeyCode=number)),
    ]


def trace(key="Enter",target="nav-toggle"):
    config=g56.NATIVE_BUTTON_KEYS[key]
    return [
        dict(type="keydown",key=config["key"],code=config["code"],target=target,trusted=True,detail=0),
        dict(type="keypress",key=config["key"],code=config["code"],target=target,trusted=True,detail=0),
        dict(type="click",key=None,code=None,target=target,trusted=True,detail=0),
        dict(type="keyup",key=config["key"],code=config["code"],target=target,trusted=True,detail=0),
    ]


@pytest.mark.parametrize("key",["Enter","Space"])
def test_b01_native_trace_accepts_trusted_keyboard_click(key):
    g56.assert_native_activation(trace(key),key,"nav-toggle")


@pytest.mark.parametrize("bad_trace", [
    lambda e:e[:2]+e[3:],                   # no click
    lambda e:e[:2]+[dict(e[2],trusted=False)]+e[3:],  # synthetic JS click
    lambda e:e[:2]+[dict(e[2],detail=1)]+e[3:],       # pointer activation
    lambda e:e[:2]+[dict(e[2],target="other")]+e[3:], # wrong control
    lambda e:e[:3]+[e[2]]+e[3:],            # two activations
    lambda e:e[:-1],                       # no trusted key-up
    lambda e:[dict(e[0],trusted=False)]+e[1:],     # no trusted key-down
    lambda e:[dict(e[0],code="Space")]+e[1:],       # wrong physical key
])
def test_b01_native_trace_rejects_incomplete_or_fake_activation(bad_trace):
    with pytest.raises(g56.g.CheckFailed):
        g56.assert_native_activation(bad_trace(trace()),"Enter","nav-toggle")


def mobile_state(expanded=False):
    return dict(viewport=[390,844],documentFocused=True,active="nav-toggle",activeTag="BUTTON",
                nativeButton=True,enabled=True,name="Toggle navigation",controls="sidebar",
                toggleVisible=True,toggleInView=True,toggleUnobscured=True,outline="solid",
                expanded=str(expanded).lower(),open=expanded,sidebarVisible=expanded,
                sidebarDisplay="flex" if expanded else "none",sidebarLinks=9 if expanded else 0,
                client=375,scroll=375,scrollY=0)


@pytest.mark.parametrize("expanded",[False,True])
def test_b01_mobile_state_accepts_real_aria_and_visual_agreement(expanded):
    g56.assert_mobile_state(mobile_state(expanded),expanded,focused=True)


@pytest.mark.parametrize("expanded,update", [
    (False,{"active":"workspace"}), (False,{"documentFocused":False}),
    (False,{"outline":"none"}), (False,{"toggleInView":False}),
    (False,{"toggleUnobscured":False}), (False,{"nativeButton":False}),
    (False,{"enabled":False}), (False,{"controls":"wrong-sidebar"}),
    (False,{"expanded":"true"}), (False,{"sidebarVisible":True}),
    (False,{"sidebarLinks":1}), (True,{"sidebarVisible":False}),
    (True,{"open":False}), (True,{"sidebarLinks":0}),
    (True,{"scroll":390}), (True,{"name":""}),
])
def test_b01_mobile_state_rejects_wrong_focus_aria_or_visual_state(expanded,update):
    info=mobile_state(expanded)
    info.update(update)
    with pytest.raises(g56.g.CheckFailed):
        g56.assert_mobile_state(info,expanded,focused=True)


def test_b01_failed_windows_evidence_remains_frozen():
    import hashlib
    import json
    folder=ROOT/"docs/G56-V01-evidence/initial-windows-browser-review"
    payload=json.loads((folder/"G56-V01-result.json").read_text(encoding="utf-8-sig"))
    assert payload["failure"]=="CheckFailed: Mobile keyboard toggle failed."
    assert payload["status"]=="BROWSER_BLOCKED_OR_FAILED"
    assert payload["protected_unchanged"]
    assert len(payload["layouts"])==7
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        digest,name=line.split("  ",1)
        assert hashlib.sha256((folder/name).read_bytes()).hexdigest()==digest
    for name,layout in payload["layouts"].items():
        assert g56.png_dimensions(folder/(name+".png"))==layout["viewport"]


def test_b02_exact_failed_windows_query_projection():
    href="/d/1/events?panel=events&offset=25&limit=25"
    assert g56.events_page_api_path("1",href)=="/api/v1/datasets/1/events?offset=25&limit=25"


def test_b02_preserves_all_valid_filters_and_encoding():
    from urllib.parse import parse_qsl, urlencode, urlsplit
    params=[("q","pool + queue & café / 東京"),("service_id","17"),("kind","log"),
            ("from","2026-01-15T00:00:00+00:00"),("to","2026-01-16T00:00:00Z"),
            ("incident_id","8"),("revision_id","9"),("offset","50"),("limit","25")]
    href="/d/42/events?"+urlencode(params[:3]+[("panel","events")]+params[3:])
    result=urlsplit(g56.events_page_api_path("42",href))
    assert result.path=="/api/v1/datasets/42/events"
    assert parse_qsl(result.query)==params


@pytest.mark.parametrize("href",[
    None, "/d/2/events?panel=events&offset=25&limit=25",
    "/d/1/logs?panel=events&offset=25&limit=25",
    "https://example.invalid/d/1/events?panel=events&offset=25&limit=25",
    "/d/1/events?panel=associations&offset=25&limit=25",
    "/d/1/events?panel=signal&offset=25&limit=25",
    "/d/1/events?offset=25&limit=25",
    "/d/1/events?panel=events&limit=25",
    "/d/1/events?panel=events&offset=25",
    "/d/1/events?panel=events&offset=25&limit=25&unexpected=1",
    "/d/1/events?panel=events&offset=25&limit=25&event_id=1",
    "/d/1/events?panel=events&offset=25&limit=25&offset=50",
    "/d/1/events?panel=events&offset=25&limit=25&panel=events",
    "/d/1/events?panel=events&offset=25&limit=25&broken",
    "/d/1/events?panel=events&offset=25&limit=25#selected-event",
])
def test_b02_rejects_wrong_or_ambiguous_pagination_href(href):
    with pytest.raises(g56.g.CheckFailed):
        g56.events_page_api_path("1",href)


@pytest.mark.parametrize("actual,offset,limit",[
    (["2","1"],"25","25"), (["1"],"25","25"),
    (["1","2","3"],"25","25"), (["1","2"],"0","25"),
    (["1","2"],"25","50"), ([], "25","25"),
])
def test_b02_comparator_rejects_wrong_order_count_or_page(monkeypatch,actual,offset,limit):
    def api_get(c,path):
        assert path=="/api/v1/datasets/1/events?offset=25&limit=25"
        return {"items":[{"event":{"id":i}} for i in ("1","2")],
                "offset":offset,"limit":limit,"total":"27"}
    monkeypatch.setattr(g56.g,"api_get",api_get)
    report={}
    with pytest.raises(g56.g.CheckFailed):
        g56.compare_events_page(None,"1","/d/1/events?panel=events&offset=25&limit=25",actual,report)
    assert report["passed"] is False and report["actual_event_ids"]==actual


def test_b02_comparator_rejects_api_failure_and_empty_page(monkeypatch):
    href="/d/1/events?panel=events&offset=25&limit=25"
    def fail(c,path):
        raise g56.g.CheckFailed("HTTP 422")
    monkeypatch.setattr(g56.g,"api_get",fail)
    with pytest.raises(g56.g.CheckFailed,match="HTTP 422"):
        g56.compare_events_page(None,"1",href,[],{})
    monkeypatch.setattr(g56.g,"api_get",lambda c,path:{"items":[],"offset":"25","limit":"25","total":"25"})
    with pytest.raises(g56.g.CheckFailed,match="Actual paginated events"):
        g56.compare_events_page(None,"1",href,[],{})


def test_b02_real_rendered_next_matches_api_contract(target):
    from urllib.parse import parse_qsl,urlencode,urlsplit
    from test_transport_g44 import client,imported,push,cpu,get
    with client(target) as c:
        c,d,p,_,service,_=imported.__wrapped__(c)
        push(c,d,"pagination-test",[cpu(n,30) for n in range(55)])
        root=f"/d/{d}/events"
        before=(get(c,p),get(c,p+"/analysis-runs"),get(c,g56.g.API+"/settings"))
        for params in ({},{"service_id":service,"kind":"metric"}):
            first=g56.HTML(c.get(root,params=params))
            href=next(a["href"] for t,a in first.tags if t=="a"
                      and a.get("href","").startswith(root+"?")
                      and dict(parse_qsl(urlsplit(a["href"]).query)).get("panel")=="events"
                      and dict(parse_qsl(urlsplit(a["href"]).query)).get("offset")=="25")
            query=dict(parse_qsl(urlsplit(href).query))
            assert all(query[k]==v for k,v in params.items())
            bad=c.get(p+"/events?"+urlsplit(href).query)
            assert bad.status_code==422 and bad.json()["error"]["code"]=="invalid_input"
            assert bad.json()["error"]["message"]=="Unsupported or duplicate query parameter."
            rendered=c.get(href)
            assert rendered.status_code==200
            actual=g56.HTML(rendered).ids("data-event-id")
            result={}
            g56.compare_events_page(c,d,href,actual,result)
            assert result["passed"] and len(actual)==25
            assert actual==result["expected_event_ids"]
            assert not set(actual)&set(first.ids("data-event-id"))
            assert dict(parse_qsl(urlsplit(result["api_path"]).query))=={k:v for k,v in query.items() if k!="panel"}
        assert (get(c,p),get(c,p+"/analysis-runs"),get(c,g56.g.API+"/settings"))==before


def test_b02_failed_windows_repeat_evidence_remains_frozen():
    import hashlib,json
    folder=ROOT/"docs/G56-V01-evidence/B01-windows-repeat"
    payload=json.loads((folder/"G56-V01-result.json").read_text(encoding="utf-8-sig"))
    assert payload["status"]=="BROWSER_BLOCKED_OR_FAILED"
    assert payload["failure"]=="CheckFailed: GET /api/v1/datasets/1/events?panel=events&offset=25&limit=25 returned 422"
    assert payload["protected_unchanged"] and len(payload["mobile_keyboard"])==10
    assert all(x["passed"] for x in payload["mobile_keyboard"].values())
    assert len(list(folder.glob("*.png")))==64
    assert len(payload["layouts"])==54
    for line in (folder/"SHA256SUMS").read_text().splitlines():
        digest,name=line.split("  ",1)
        assert hashlib.sha256((folder/name).read_bytes()).hexdigest()==digest
    for name,layout in payload["layouts"].items():
        assert g56.png_dimensions(folder/(name+".png"))==layout["viewport"]
    assert any(x["url"].endswith("/d/1/events?panel=events&offset=25&limit=25") and x["status"]==200
               for x in payload["browser_observation"][0]["responses"])
