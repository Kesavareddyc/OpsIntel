"""G5.2 isolated real-demo browser acceptance. Reuses G51-V01 local CDP tooling."""
import argparse
import importlib.util
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g51_browser",ROOT/"docs/G51-V01-browser-verification.py")
g=importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

def prepare_demo(c,headers):
    # The full approved deterministic scenario, not a hand-authored dashboard fixture.
    c.timeout=type(c.timeout)(180)
    demo=g.api_write(c,headers,"POST",g.API+"/demo-datasets",
                     {"dataset_key":"g52-verification","scenario":"operations_incident_v1","seed":42},201)
    d=demo["dataset_id"]
    g.select_api(c,headers,d)
    p=g.API+"/datasets/"+d
    ds=g.api_get(c,p)
    g.require(int(ds["event_count"])==37448,"Canonical demo count mismatch.")
    admitted=g.api_write(c,headers,"POST",p+"/analysis-runs",{"expected_input_revision":ds["input_revision"]},202)
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        run=g.api_get(c,p+"/analysis-runs/"+admitted["run_id"])
        if run["status"] in ("succeeded","failed"):
            break
        time.sleep(.5)
    else:
        raise g.CheckFailed("Canonical demo analysis timed out.")
    g.require(run["status"]=="succeeded","Canonical demo did not publish successfully.")
    snap=g.api_get(c,p+"/dashboard")
    f=snap["focal"]
    g.require(f and f["viewed_revision"]["severity"]=="critical","Expected actual canonical focal investigation.")
    g.require(f["hypotheses"] and f["hypotheses"][0]["rule_key"]=="H_DB_POOL","Canonical database-pool hypothesis missing.")
    g.require(int(snap["active_count"])==int(snap["active"]["total"]),"Inconsistent dashboard count.")
    return d,snap

def expected_points(snap):
    return {str(pt["event_id"]):[pt["event_at"],pt["value"]] for streams in snap["series"].values()
            for stream in streams for pt in stream["points"]}

def compare_html(c,d,snap):
    from html.parser import HTMLParser
    class Parser(HTMLParser):
        def __init__(self,html):
            super().__init__();self.tags=[];self.feed(html)
        def handle_starttag(self,t,a):self.tags.append((t,dict(a)))
    r=c.get("/d/"+d+"/dashboard")
    g.require(r.status_code==200,"Canonical dashboard HTML failed.")
    page=Parser(r.text)
    cards=[a["data-value"] for _,a in page.tags if "data-value" in a]
    expected=[snap["active_count"]]+[snap["metrics"][key]["current"]["value"] for key in ("error_rate","response_time","cpu_usage")]
    g.require([float(x) if x else None for x in cards]==[float(x) if x is not None else None for x in expected],"KPI HTML differs from API.")
    f=snap["focal"];focus=next(a for _,a in page.tags if a.get("id")=="focal-incident")
    g.require(focus["data-incident"]==f["incident"]["id"] and focus["data-revision"]==f["viewed_revision"]["id"],"Focal mismatch.")
    data=json.loads(next(a for _,a in page.tags if a.get("id")=="dashboard-chart")["data-chart"])
    actual={pt["id"]:[pt["at"],pt["y"]] for series in data["series"] for pt in series["points"]}
    g.require(actual==expected_points(snap),"Rendered chart points differ from actual API.")
    g.require({s["unit"] for s in data["series"]}=={"%","ms"},"Incorrect plotted units.")
    return {"active_count":snap["active_count"],"focal_id":f["incident"]["id"],"focal_revision":f["viewed_revision"]["id"],
            "hypothesis":f["hypotheses"][0]["rule_key"],"kpis":expected,"chart_points":len(actual),"chart_streams":len(data["series"]),
            "service_health":{x["display_name"]:x["recorded"]["status"] for x in snap["health"]["services"]},
            "recommendation_count":len(f["recommendations"]),"timeline_total":f["timeline"]["total"]}

def browser_checks(c,d,snap,new_tab,output,result,empty_id):
    a,b=new_tab(),new_tab(); route="/d/"+d+"/dashboard"
    p=g.API+"/datasets/"+d; f=snap["focal"]; iid=f["incident"]["id"]; rev=f["viewed_revision"]["id"]
    q=lambda x:json.dumps(x)
    def check(label):
        result["checks"].append(label);print("PASS:",label,flush=True)
    def shots(name,width,height,mobile=False):
        # The other tab must not suspend ResizeObserver/painting. Do not
        # weaken overflow checks: wait for the actual chart resize, then measure.
        a.call("Page.bringToFront")
        a.viewport(width,height)
        a.wait("""(()=>{const e=document.getElementById('dashboard-chart'), c=e&&Chart.getChart(e);
          return !!c && Math.abs(c.width-e.parentElement.clientWidth)<=2 &&
                 Math.abs(c.height-e.parentElement.clientHeight)<=2;})()""",
               "Actual chart did not settle at the requested viewport.")
        detail=a.js("""(()=>{const root=document.documentElement, canvas=document.querySelector('#dashboard-chart'),
          c=Chart.getChart(canvas), s=c.scales.x, ctx=c.ctx;
          ctx.save();ctx.font='11px '+Chart.defaults.font.family;
          const ticks=s.ticks.map((t,i)=>({label:String(t.label),x:s.getPixelForTick(i),width:ctx.measureText(String(t.label)).width}));
          ctx.restore();
          const cards=['.dashboard-kpis','.investigation-grid','.dashboard-middle','.dashboard-bottom'].map(sel=>{
            const r=document.querySelector(sel).getBoundingClientRect();return {selector:sel,top:r.top+scrollY,bottom:r.bottom+scrollY,height:r.height};});
          const beyond=[...document.querySelectorAll('.workspace *')].filter(e=>e.getClientRects().length &&
            !e.closest('.table-scroll') && e.getBoundingClientRect().right>root.clientWidth+1).slice(0,20)
            .map(e=>({tag:e.tagName,cls:e.getAttribute('class'),right:e.getBoundingClientRect().right}));
          return {clientWidth:root.clientWidth,scrollWidth:root.scrollWidth,documentHeight:root.scrollHeight,
            canvasWidth:c.width,frameWidth:canvas.parentElement.clientWidth,panels:cards,ticks,beyond,
            ticksSeparated:ticks.every((t,i)=>i===0||t.x-t.width/2>=ticks[i-1].x+ticks[i-1].width/2+1)};
        })()""")
        result.setdefault("responsive_diagnostics",{})[name]=detail
        if width==1024:
            result["layouts"][name]=a.js("""(()=>({viewport:[innerWidth,innerHeight],scrollWidth:document.documentElement.scrollWidth,
               sidebarWidth:document.querySelector('.sidebar').getBoundingClientRect().width,
               controls:[...document.querySelectorAll('.header-controls button,.header-controls select')].filter(e=>e.getClientRects().length).map(e=>[e.getBoundingClientRect().left,e.getBoundingClientRect().right])}))()""")
            layout=result["layouts"][name]
            g.require(layout["scrollWidth"]<=width+1 and layout["sidebarWidth"]==196 and
                      all(x[0]>=-1 and x[1]<=width+1 for x in layout["controls"]),"Narrow desktop layout overflow.")
        else:
            result["layouts"][name]=a.layout(width,height,mobile=mobile)
        g.require(a.js("""(()=>{const q=s=>document.querySelector(s), r=s=>q(s).getBoundingClientRect();
           const cards=[...document.querySelectorAll('.dashboard-kpis .kpi,.investigation-grid>.card,.dashboard-middle>.card,.dashboard-bottom>.card')];
           return cards.length>=10 && cards.every(e=>{const b=e.getBoundingClientRect();return b.width>0&&b.left>=-1&&b.right<=innerWidth+1;});})()"""),"Dashboard panel clipped.")
        a.screenshot(output/(name+".png"),width,height)
        g.require(detail["scrollWidth"]<=detail["clientWidth"]+1 and not detail["beyond"],
                  "Document overflow outside the local scrollable table.")
        g.require(detail["ticksSeparated"],"Actual chart tick labels overlap.")
        if name in ("01-dashboard-1672x941","02-dashboard-1920x1080"):
            g.require(detail["panels"][-1]["top"]<height,"Compact default dashboard: bottom panels not visible at desktop size.")
    try:
        # Full deterministic demo can take longer to render on a slower laptop.
        for tab in (a,b): tab.ws.sock.settimeout(90)
        a.viewport(1672,941);a.go(route);b.viewport(1920,1080);b.go(route)
        g.require(a.js("!!window.Chart.getChart(document.getElementById('dashboard-chart'))"),"Actual chart did not initialize.")
        points=a.js("""(()=>{const c=Chart.getChart(document.getElementById('dashboard-chart'));return Object.fromEntries(c.data.datasets.flatMap(s=>s.data.map(p=>[p.id,[p.at,p.y]])));})()""")
        g.require(points==expected_points(snap),"Actual browser chart data differs from API.")
        g.require(a.js("document.querySelectorAll('.dashboard-kpis .kpi').length===4 && document.querySelector('#focal-incident').dataset.incident==="+q(iid)+" && document.querySelector('#focal-incident').dataset.revision==="+q(rev)), "KPI/focal browser data missing.")
        kpis=a.js("[...document.querySelectorAll('.dashboard-kpis .kpi-value')].map(e=>e.dataset.value===''?null:Number(e.dataset.value))")
        expected=[float(snap["active_count"])]+[snap["metrics"][key]["current"]["value"] for key in ("error_rate","response_time","cpu_usage")]
        g.require(kpis==expected,"Actual browser KPI values differ from API.")
        shots("01-dashboard-1672x941",1672,941)
        shots("02-dashboard-1920x1080",1920,1080)
        a.js("document.querySelector('.dashboard-bottom').scrollIntoView({block:'end'});true")
        shots("03-desktop-lower-1920x1080",1920,1080)
        check("Full canonical demo, actual charts, true KPI/focal, desktop panels and screenshots.")
        a.js("window.scrollTo(0,0);true")
        shots("07-dashboard-1024x768",1024,768)
        shots("04-dashboard-mobile-390x844",390,844,True)
        a.js("document.querySelector('.metric-panel').scrollIntoView({block:'start'});true")
        shots("05-mobile-chart-390x844",390,844,True)
        a.js("document.querySelector('.dashboard-bottom').scrollIntoView({block:'start'});true")
        shots("06-mobile-table-390x844",390,844,True)
        check("Narrow desktop and mobile stacking, actual chart and table within viewport; non-overlapping ticks.")
        a.js("window.scrollTo(0,0);true")
        # Compact titles must expand to all original advice and rationale.
        recs=f["recommendations"][:3]
        contents=a.js("""[...document.querySelectorAll('.action-detail')].map(e=>({
          title:e.querySelector('summary').textContent,advice:e.querySelector('p').textContent,
          rationale:e.querySelector('p:last-child').textContent,open:e.open}))""")
        g.require(contents==[{"title":r["title"],"advice":r["advice"],"rationale":r["rationale"],"open":False} for r in recs],
                  "Compact action disclosure lost or changed persisted content.")
        a.click(".action-detail summary")
        g.require(a.js("document.querySelector('.action-detail').open && document.documentElement.scrollWidth<=document.documentElement.clientWidth+1"),
                  "Expanded action clips narrow viewport or cannot open.")
        a.click(".action-detail summary")
        g.require(a.js("!document.querySelector('.action-detail').open"),"Action disclosure did not close.")
        check("Compact action titles expand to full unchanged stored advice and rationale on mobile.")
        a.viewport(1672,941);a.go(route)
        a.choose("#dashboard-service",f["incident"]["service_id"])
        a.click(".service-filter button")
        a.wait("location.search.includes('service_id=') && document.readyState==='complete'","Service filtering did not navigate.")
        g.require(a.js("document.querySelector('#focal-incident').dataset.incident==="+q(iid)),"Focal service scope changed unexpectedly.")
        a.choose("#dashboard-service","");a.click(".service-filter button")
        a.wait("!location.search && document.readyState==='complete'","Clear service failed.")
        check("Read-only service selection and clearing.")
        a.click("#dashboard-start")
        a.wait("!document.querySelector('#dashboard-start') && document.readyState==='complete'","Start did not render committed workflow.")
        g.require(g.api_get(c,p+"/incidents/"+iid)["incident"]["status"]=="in_progress","Actual start not committed.")
        b.click("#dashboard-start")
        b.wait("!document.querySelector('#shell-error').hidden && document.querySelector('#dashboard-start').disabled","Stale browser start did not fail safely.")
        check("Explicit start succeeds once; stale second tab conflicts without retry.")
        a.go("/d/"+empty_id+"/dashboard")
        g.require(a.js("""(()=>{const values=[...document.querySelectorAll('.dashboard-kpis .kpi-value')].map(e=>e.dataset.value);
            return values.length===4 && values[0]==='0' && values.slice(1).every(v=>v==='') &&
            !document.querySelector('#dashboard-start') && !document.querySelector('#analyze') &&
            document.body.innerText.includes('Read-only view') && !document.querySelector('#dashboard-chart');})()"""),"Empty/inactive dashboard falsely presents data or actions.")
        result["layouts"]["08-empty-inactive-1672x941"]=a.layout(1672,941)
        a.call("Page.bringToFront")
        a.screenshot(output/"08-empty-inactive-1672x941.png",1672,941)
        check("Empty/inactive dashboard: true zero recorded incidents, null metrics and no writes/plot.")
        a.go(route)
        detail=route.replace("/dashboard","/incidents/"+iid)+"?revision_id="+rev
        a.click("#focal-incident .focal-title a")
        a.wait("location.pathname+location.search==="+q(detail)+" && document.readyState==='complete'","Revision-scoped detail link failed.")
        check("Exact persisted revision link.")
        for tab in (a,b):tab.js("document.readyState")
        requests=a.requests+b.requests; responses=a.responses+b.responses
        g.require(all(r["url"].startswith(g.ORIGIN+"/") for r in requests),"Unexpected external browser request.")
        g.require(all(r["cache_control"]=="no-store" and "frame-ancestors 'none'" in (r["csp"] or "") for r in responses),"Missing local response protection.")
        writes=[r for r in requests if r["method"]!="GET"]
        g.require(len(writes)==2 and all(r["method"]=="POST" and r["url"]==g.ORIGIN+p+"/incidents/"+iid+"/commands" for r in writes),"Unexpected browser writes.")
        g.require(not (a.errors or b.errors or a.dialogs or b.dialogs),"Unexpected browser script errors or dialogs.")
        expected_bad={g.ORIGIN+"/favicon.ico",g.ORIGIN+p+"/incidents/"+iid+"/commands"}
        g.require(all(r["url"] in expected_bad or (not r["url"] and any(str(code) in r["text"] for code in (404,409))) for r in a.network_errors+b.network_errors),"Unexpected browser resource error.")
        g.require(all(r["status"]<400 or (r["status"],r["url"]) in ((404,g.ORIGIN+"/favicon.ico"),(409,g.ORIGIN+p+"/incidents/"+iid+"/commands")) for r in responses),"Unexpected HTTP error.")
        g.require(all(r["canceled"] or r["error"]=="net::ERR_ABORTED" for r in a.canceled+b.canceled),"Unexpected loading failure.")
        check("Browser network local only; guarded writes and security headers.")
    finally:
        result["browser_observation"]={"requests":a.requests+b.requests,"responses":a.responses+b.responses,
            "javascript_errors":a.errors+b.errors,"resource_log_errors":a.network_errors+b.network_errors,
            "loading_failures":a.canceled+b.canceled,"dialogs":a.dialogs+b.dialogs}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--preflight-only",action="store_true")
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    out=(args.output or ROOT.parent/("G52-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    g.require(not out.exists(),"Choose a new evidence directory.")
    out.mkdir(parents=True)
    before=g.protected_hashes()
    result={"gate":"G52-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before,
            "started_at_utc":datetime.now(timezone.utc).isoformat()}
    code=1
    try:
        result["environment"]=g.environment_details()
        g.require(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Use approved Python 3.12 and pins.")
        browser=None if args.preflight_only else g.browser_path(args.browser)
        with tempfile.TemporaryDirectory(prefix="opsintel-g52-v01-") as temp:
            root=Path(temp).resolve()
            g.require(ROOT not in root.parents and root!=ROOT,"Temporary database cannot be in repository.")
            with g.test_server(root) as (c,headers):
                d,snap=prepare_demo(c,headers)
                result["demo_http_comparison"]=compare_html(c,d,snap)
                print("PASS: full deterministic demo HTTP/API and rendered HTML comparison.",flush=True)
                if args.preflight_only:
                    result["status"]="PREFLIGHT_PASSED_BROWSER_NOT_RUN"
                else:
                    empty_id=g.api_write(c,headers,"POST",g.API+"/datasets",{"dataset_key":"g52-empty","name":"G52 empty verification"},201)["id"]
                    with g.launch_browser(browser,root) as (new_tab,info):
                        result["browser"]=info
                        browser_checks(c,d,snap,new_tab,out,result,empty_id)
                    result["status"]="BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
                code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}"
        print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes()
        result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]:
            result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G52-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        archive=shutil.make_archive(str(out),"zip",root_dir=out)
        print("Status:",result["status"]);print("Evidence ZIP:",archive)
        print("Do not approve G5.2 before actual browser evidence and visual review.")
    return code

if __name__=="__main__":
    raise SystemExit(main())
