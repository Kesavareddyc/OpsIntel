"""G5.3 isolated HTTP + real Chrome/Edge verification; no production DB writes."""
import argparse
import importlib.util
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g52",ROOT/"docs/G52-V01-browser-verification.py")
g52=importlib.util.module_from_spec(spec)
spec.loader.exec_module(g52)
g=g52.g

class HTML(HTMLParser):
    def __init__(self,response):
        g.require(response.status_code==200,f"Investigation HTML returned {response.status_code}: {response.url}")
        super().__init__()
        self.tags=[]; self.feed(response.text)
    def handle_starttag(self,t,a): self.tags.append((t,dict(a)))
    def ids(self,key): return [a[key] for _,a in self.tags if key in a]
    def one(self,ident): return next((a for _,a in self.tags if a.get("id")==ident),None)

def prepare_history(c,headers,active):
    d,empty=g.seed(c,headers)
    p=g.API+"/datasets/"+d
    g.select_api(c,headers,d)
    def analyze():
        g.api_write(c,headers,"POST",p+"/analysis-runs",{"expected_input_revision":g.api_get(c,p)["input_revision"]},202)
        g.wait_run(c,d)
    analyze()
    incident=g.api_get(c,p+"/incidents")["items"][0]
    i=incident["incident"]["id"]; old=incident["revision"]["id"]
    g.push(c,headers,d,"second",[g.fault(-2)])
    analyze()
    inf=g.api_get(c,p+"/incidents/"+i)
    g.require(inf["revision"]["id"]!=old,"Fixture failed to publish a second actual revision.")
    g.select_api(c,headers,active)
    return d,i,old,inf["revision"]["id"],empty

def compare(c,d,snap,history):
    p=g.API+"/datasets/"+d; root="/d/"+d
    f=snap["focal"]; i=f["incident"]["id"]; r=f["viewed_revision"]["id"]
    def same(screen,endpoint,key,extract,params=None):
        qs="?"+urlencode(params) if params else ""
        actual=HTML(c.get(root+screen+qs)).ids(key)
        expected=[extract(x) for x in g.api_get(c,p+endpoint+qs)["items"]]
        g.require(actual==expected,"Rendered record identifiers do not match API: "+screen+qs)
        return len(actual)
    checks={}
    for label,params in (("all",{"limit":25}),("critical",{"limit":25,"severity":"critical"}),("open",{"limit":25,"status":"open"}),("service",{"limit":25,"service_id":f["incident"]["service_id"]})):
        checks[label]=same("/incidents","/incidents","data-incident-id",lambda x:x["incident"]["id"],params)
    detail=HTML(c.get(root+"/incidents/"+i))
    g.require(detail.ids("data-hypothesis-id")==[x["id"] for x in f["hypotheses"]],"Hypothesis parity failed.")
    g.require(detail.ids("data-recommendation-id")==[x["id"] for x in f["recommendations"]],"Recommendation parity failed.")
    g.require(detail.ids("data-evidence-id")==[x["id"] for x in g.api_get(c,p+f"/incidents/{i}/revisions/{r}/evidence?limit=25")["items"]],"Evidence parity failed.")
    g.require(detail.ids("data-timeline-event")==[x["event"]["event"]["id"] for x in g.api_get(c,p+f"/incidents/{i}/revisions/{r}/timeline?limit=25")["items"]],"Timeline parity failed.")
    for label,params in (("raw",{"limit":25}),("raw-page-two",{"limit":25,"offset":25}),("logs",{"kind":"log","limit":25}),("correlated",{"limit":25,"incident_id":i,"revision_id":r})):
        checks[label]=same("/events","/events","data-event-id",lambda x:x["event"]["id"],params)
    raw=g.api_get(c,p+f"/incidents/{i}/revisions/{r}/timeline?limit=1")["items"][0]["event"]["event"]["id"]
    signal=next(x["signal_id"] for x in g.api_get(c,p+f"/incidents/{i}/revisions/{r}/evidence?limit=100")["items"] if x["signal_id"])
    for key,value in (("event_id",raw),("signal_id",signal)):
        view=HTML(c.get(root+"/events",params={key:value,"incident_id":i,"revision_id":r}))
        g.require(view.ids("data-selected-"+key[:-3])==[value],"Selected linked record was not rendered.")
        g.require(view.one("analyze") is None,"Pinned correlation exposed analysis control.")
    hd,hi,old,new,_=history
    old_url=f"/d/{hd}/incidents/{hi}?revision_id={old}"
    historical=HTML(c.get(old_url))
    g.require(historical.ids("data-revision-id")==[old] and historical.one("investigation-command") is None and historical.one("analyze") is None,"Historical UI not pinned/read-only.")
    checks["history"]={"dataset":hd,"incident":hi,"old_revision":old,"new_revision":new}
    return checks,raw,signal

def browser_checks(c,d,snap,history,raw,signal,new_tab,out,result):
    a,b=new_tab(),new_tab()
    p=g.API+"/datasets/"+d; root="/d/"+d; f=snap["focal"]; i=f["incident"]["id"]; r=f["viewed_revision"]["id"]
    detail=root+"/incidents/"+i; correlated=root+"/events?"+urlencode({"incident_id":i,"revision_id":r})
    q=json.dumps
    def checked(label):
        result["checks"].append(label); print("PASS:",label,flush=True)
    def shot(name,w,h):
        a.call("Page.bringToFront")
        if a.js("[innerWidth,innerHeight]") != [w,h]:
            a.viewport(w,h)
        a.ready()
        layout=a.js("""(()=>{const root=document.documentElement;
          const cards=[...document.querySelectorAll('.investigation .card')].map(e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width}});
          const protectedText=[...document.querySelectorAll('.inv-table td .badge,.inv-table td time,.inv-incidents-table td:last-child a,.inv-correlated-table td:nth-child(4) a,.inv-revisions-table td:first-child a')];
          const badText=protectedText.flatMap(e=>{
            const range=document.createRange();range.selectNodeContents(e);
            const lines=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
            const cell=e.closest('td').getBoundingClientRect();
            return lines.length!==1||lines.some(r=>r.left<cell.left-2||r.right>cell.right+2)?
              [{text:e.textContent.trim(),rectangles:lines.length}]:[];
          });
          const filter=document.querySelector('.inv-filter-card'),form=document.querySelector('#investigation-filter');
          const fields=form?[...form.querySelectorAll('label input,label select')].map(e=>{
            const r=e.getBoundingClientRect();return {name:e.name,width:r.width,left:r.left,right:r.right,height:r.height};
          }):[];
          const table=document.querySelector('.inv-table-card');
          return {viewport:[innerWidth,innerHeight],clientWidth:root.clientWidth,scrollWidth:root.scrollWidth,cards,
            protectedText:protectedText.length,badText,
            filter:filter?{height:filter.getBoundingClientRect().height,fields,resultsTop:table.getBoundingClientRect().top+scrollY}:null,
            tableFrames:[...document.querySelectorAll('.inv-table-scroll')].map(e=>({width:e.clientWidth,scrollWidth:e.scrollWidth,scrollLeft:e.scrollLeft,right:e.getBoundingClientRect().right}))};})()""")
        result["layouts"][name]=layout
        g.require(layout["viewport"]==[w,h] and layout["scrollWidth"]<=layout["clientWidth"]+1 and layout["cards"] and
                  all(0<=x["left"] and x["right"]<=layout["clientWidth"]+1 for x in layout["cards"]) and
                  all(x["right"]<=layout["clientWidth"]+1 for x in layout["tableFrames"]),"Investigation layout overflow.")
        g.require(layout["protectedText"]>0 and not layout["badText"],"Wrapped or clipped badge, timestamp, or review link: "+str(layout["badText"][:5]))
        a.call("Page.bringToFront");a.screenshot(out/(name+".png"),w,h)
    def table_shots(prefix,w,h):
        # Scroll the document vertically to the actual results table, then its
        # own region horizontally; do not move the document horizontally.
        a.js("""(()=>{const t=document.querySelector('.inv-table-scroll');
          t.scrollLeft=0;window.scrollBy(0,t.getBoundingClientRect().top-90);return true;})()""")
        shot(prefix+"-left",w,h)
        extent=a.js("""(()=>{const t=document.querySelector('.inv-table-scroll');
          return {width:t.clientWidth,total:t.scrollWidth};})()""")
        g.require(extent["total"]>extent["width"],"Expected independently scrollable results table.")
        a.js("""(()=>{const t=document.querySelector('.inv-table-scroll');t.scrollLeft=t.scrollWidth;return t.scrollLeft;})()""")
        shot(prefix+"-right",w,h)
        region=result["layouts"][prefix+"-right"]["tableFrames"][0]
        g.require(region["scrollLeft"]>=region["scrollWidth"]-region["width"]-2 and
                  a.js("window.scrollX===0"),"Right-hand table columns not reachable locally.")
    def mobile_filters(name,expected_names,max_height):
        layout=result["layouts"][name];form=layout["filter"]
        g.require(form is not None and set(x["name"] for x in form["fields"])==set(expected_names),
                  "Mobile filter fields removed or duplicated.")
        g.require(form["height"]<=max_height and form["resultsTop"]<layout["viewport"][1] and
                  all(x["width"]>=110 and x["height"]>=35 and x["left"]>=0 and
                      x["right"]<=layout["clientWidth"]+1 for x in form["fields"]),
                  "Mobile filter density or control readability regressed: "+str(form))
    def nav(path):
        a.wait("location.pathname+location.search==="+q(path)+" && document.readyState==='complete'","Expected investigation navigation failed.")
    def change(action,note=None,confirm=False,tab=None):
        tab=tab or a
        tab.choose("#incident-action",action)
        if note is not None:
            tab.js("(()=>{const e=document.querySelector('#incident-note');e.value="+q(note)+";e.dispatchEvent(new Event('input',{bubbles:true}));return true;})()")
        if confirm: tab.click("#incident-confirm")
        tab.click("#incident-command-submit")
    try:
        a.viewport(1672,941);a.go(root+"/dashboard");a.nav(root+"/incidents")
        g.require(a.js("document.querySelectorAll('tr[data-incident-id]').length===3"),"Canonical incident list mismatch.")
        shot("01-incidents-1672x941",1672,941)
        a.choose("#investigation-filter select[name=severity]","critical")
        a.click("#investigation-filter button")
        nav(root+"/incidents?severity=critical")
        g.require(a.js("document.querySelectorAll('tr[data-incident-id]').length===1"),"Actual filter mismatch.")
        a.click("tr[data-incident-id="+q(i)+"] a")
        nav(detail)
        shot("02-incident-detail-1920x1080",1920,1080)
        a.js("document.querySelector('#workflow').scrollIntoView()")
        shot("03-workflow-1920x1080",1920,1080)
        a.js("document.querySelector('#evidence').scrollIntoView()")
        shot("04-evidence-1920x1080",1920,1080)
        checked("Actual navigation, incident severity filter, hypothesis/actions and revision evidence.")
        a.go(correlated)
        g.require(a.js("document.body.innerText.includes('oldest first')&&!document.querySelector('#analyze')"),"Pinned correlation mode incorrect.")
        shot("05-correlation-1672x941",1672,941)
        a.go(root+"/events?"+urlencode({"event_id":raw,"incident_id":i,"revision_id":r}))
        g.require(a.js("document.querySelector('[data-selected-event]').dataset.selectedEvent==="+q(raw)),"Raw inspection failed.")
        a.js("document.querySelector('#selected-event').scrollIntoView()")
        shot("06-raw-event-1672x941",1672,941)
        a.go(root+"/events?"+urlencode({"signal_id":signal,"incident_id":i,"revision_id":r}))
        g.require(a.js("document.querySelector('[data-selected-signal]').dataset.selectedSignal==="+q(signal)),"Signal inspection failed.")
        shot("07-signal-1672x941",1672,941)
        a.go(root+"/events")
        a.choose("#investigation-filter select[name=kind]","log")
        a.click("#investigation-filter button")
        nav(root+"/events?kind=log")
        g.require(a.js("document.body.innerText.includes('newest first')"),"Raw ordering label incorrect.")
        checked("Persisted correlation roles, exact raw/signal links and raw event filtering.")
        hd,hi,old,new,empty=history
        a.go(f"/d/{hd}/incidents/{hi}?revision_id={old}")
        g.require(a.js("document.body.innerText.includes('Viewing historical revision (read-only)')&&!document.querySelector('#investigation-command')&&!document.querySelector('#analyze')"),"Historical write guard missing.")
        shot("08-historical-1672x941",1672,941)
        a.click("a.button[href="+q(f"/d/{hd}/incidents/{hi}")+"]")
        nav(f"/d/{hd}/incidents/{hi}")
        g.require(a.js("document.querySelector('[data-revision-id]').dataset.revisionId==="+q(new)+"&&!document.querySelector('#investigation-command')"),"Historical current link or inactive guard failed.")
        a.go(f"/d/{empty}/incidents")
        g.require(a.js("document.body.innerText.includes('No recorded incidents match')&&!document.querySelector('#analyze')"),"Empty inactive incident view wrong.")
        checked("Actual two-revision history, inactive guard, empty state.")
        for path,name in ((root+"/incidents","09-incidents-narrow"),(detail,"10-detail-narrow"),(correlated,"11-events-narrow")):
            a.viewport(1024,768);a.go(path);shot(name,1024,768)
        a.go(root+"/incidents");table_shots("16-incidents-narrow-table",1024,768)
        for path,name in ((root+"/incidents","12-incidents-mobile"),(detail,"13-detail-mobile"),(correlated,"14-events-mobile")):
            a.viewport(390,844);a.go(path);shot(name,390,844)
        mobile_filters("12-incidents-mobile",("service_id","status","severity","q","from","to"),400)
        mobile_filters("14-events-mobile",("service_id","kind","q","from","to"),350)
        a.go(root+"/incidents")
        a.choose("#investigation-filter select[name=severity]","critical")
        a.click("#investigation-filter button");nav(root+"/incidents?severity=critical")
        g.require(a.js("document.querySelectorAll('tr[data-incident-id]').length===1"),"Mobile filter submit mismatch.")
        a.click("#investigation-filter .inv-filter-actions a");nav(root+"/incidents")
        g.require(a.js("document.querySelectorAll('tr[data-incident-id]').length===3"),"Mobile clear filter mismatch.")
        table_shots("17-incidents-mobile-table",390,844)
        a.go(detail);table_shots("18-revisions-mobile-table",390,844)
        a.go(correlated);table_shots("19-events-mobile-table",390,844)
        checked("All three screens contained at 1024 and 390 CSS px, in actual browser.")
        checked("G53-B01: badge, exact UTC timestamp, review and evidence links remain unbroken; local table scrolling reaches both sides.")
        checked("G53-B02: mobile filter card compact; all fields visible, filter apply/clear works; real result-table screenshots captured.")
        a.viewport(1672,941);a.go(detail);b.viewport(1672,941);b.go(detail)
        change("acknowledge","Browser verification acknowledge",tab=a)
        a.wait("document.readyState==='complete' && document.querySelector('#investigation-command')?.dataset.version==='2'","Acknowledgement failed.")
        change("start",tab=b)
        b.wait("!document.querySelector('#shell-error').hidden&&document.querySelector('#incident-command-submit').disabled","Stale command not safely blocked.")
        change("start",tab=a)
        a.wait("document.readyState==='complete'&&document.querySelector('#investigation-command')?.dataset.version==='3'","Start failed.")
        a.choose("#incident-action","resolve")
        g.require(a.js("document.querySelector('#incident-command-submit').disabled"),"Resolve allowed without note or confirmation.")
        change("resolve","Browser verification resolution; human decision.",True,a)
        a.wait("document.readyState==='complete'&&!document.querySelector('#investigation-command')&&document.body.innerText.includes('Browser verification resolution')","Resolution did not render.")
        state=g.api_get(c,p+"/incidents/"+i)
        g.require(state["incident"]["status"]=="resolved" and len(state["lifecycle"])==4,"Actual lifecycle state differs.")
        a.js("document.querySelector('#workflow').scrollIntoView()")
        shot("15-resolved-workflow-1672x941",1672,941)
        checked("Explicit acknowledge/start/resolve persisted; stale second tab conflicts; note and confirmation required.")
        for tab in (a,b):tab.js("document.readyState")
        requests=a.requests+b.requests;responses=a.responses+b.responses
        g.require(all(x["url"].startswith(g.ORIGIN+"/") for x in requests),"External request.")
        g.require(all(x["cache_control"]=="no-store" and "frame-ancestors 'none'" in (x["csp"] or "") for x in responses),"Missing local response protection.")
        writes=[x for x in requests if x["method"]!="GET"]
        cmd=g.ORIGIN+p+"/incidents/"+i+"/commands"
        g.require(len(writes)==4 and all(x["method"]=="POST" and x["url"]==cmd for x in writes),"Unexpected browser writes.")
        g.require(not (a.errors or b.errors or a.dialogs or b.dialogs),"Unexpected JS errors or dialogs.")
        g.require(all(x["status"]<400 or (x["status"],x["url"]) in ((404,g.ORIGIN+"/favicon.ico"),(409,cmd)) for x in responses),"Unexpected HTTP error.")
        g.require(all(x["canceled"] or x["error"]=="net::ERR_ABORTED" for x in a.canceled+b.canceled),"Unexpected loading failure.")
        g.require(all(x["url"] in (g.ORIGIN+"/favicon.ico",cmd) or (not x["url"] and any(str(code) in x["text"] for code in (404,409))) for x in a.network_errors+b.network_errors),"Unexpected resource error.")
        checked("Local-only network, no unexpected browser writes/errors, CSP and no-store.")
    finally:
        result["browser_observation"]={"requests":a.requests+b.requests,"responses":a.responses+b.responses,
            "javascript_errors":a.errors+b.errors,"resource_log_errors":a.network_errors+b.network_errors,
            "loading_failures":a.canceled+b.canceled,"dialogs":a.dialogs+b.dialogs}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--preflight-only",action="store_true")
    parser.add_argument("--output",type=Path);args=parser.parse_args()
    out=(args.output or ROOT.parent/("G53-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    g.require(not out.exists(),"Choose a new evidence directory.");out.mkdir(parents=True)
    before=g.protected_hashes()
    result={"gate":"G53-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before}
    code=1
    try:
        result["environment"]=g.environment_details()
        g.require(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Use approved Python 3.12 and pins.")
        with tempfile.TemporaryDirectory(prefix="opsintel-g53-v01-") as tmp:
            root=Path(tmp).resolve()
            g.require(ROOT not in root.parents and root!=ROOT,"Temporary database must be outside repository.")
            with g.test_server(root) as (c,headers):
                d,snap=g52.prepare_demo(c,headers)
                history=prepare_history(c,headers,d)
                result["http_comparison"],raw,signal=compare(c,d,snap,history)
                print("PASS: canonical demo + actual multi-revision fixture, HTTP/API and rendered investigation comparison.",flush=True)
                if args.preflight_only:
                    result["status"]="PREFLIGHT_PASSED_BROWSER_NOT_RUN"
                else:
                    with g.launch_browser(g.browser_path(args.browser),root) as (new_tab,info):
                        result["browser"]=info; browser_checks(c,d,snap,history,raw,signal,new_tab,out,result)
                    result["status"]="BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
                code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}";print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes();result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]:result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G53-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        archive=shutil.make_archive(str(out),"zip",root_dir=out)
        print("Status:",result["status"]);print("Evidence ZIP:",archive)
        print("Do not approve G5.3 before actual browser evidence and visual review.")
    return code

if __name__=="__main__":
    raise SystemExit(main())
