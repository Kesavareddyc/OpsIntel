"""G5.4 isolated canonical-demo HTTP and actual Chrome/Edge acceptance."""
import argparse
import importlib.util
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g53",ROOT/"docs/G53-V01-browser-verification.py")
g53=importlib.util.module_from_spec(spec);spec.loader.exec_module(g53)
g=g53.g;g52=g53.g52;HTML=g53.HTML
SCREENS=("logs","metrics","deployments","services","analytics")

def path(root,screen,params=None):
    return root+"/"+screen+("?" + urlencode(params) if params else "")

def summary_fields(summary):
    if "current" not in summary: return []
    current=summary["current"]
    return [(name,str(value)) for name,value in (
        ("current",current["value"]),("total",current["total_value"]),
        ("previous",summary["previous"]["value"] if summary["previous"] else None),
        ("delta",summary["delta"])) if value is not None]

def exact_fields(view):
    return [(a["data-summary-field"],a["data-exact-value"]) for _,a in view.tags if "data-summary-field" in a]

def compare(c,d,snap,history,headers):
    root=f"/d/{d}";p=g.API+"/datasets/"+d
    f=snap["focal"];i=f["incident"]["id"];r=f["viewed_revision"]["id"];service=f["service"]["id"]
    revisions={"incident_id":i,"revision_id":r}
    checks={}
    for screen in ("logs","deployments"):
        for name,params in [("all",{"limit":25}),("second",{"limit":2,"offset":2}),("scoped",{"limit":25,"service_id":service}),("revision",{"limit":25,**revisions}),("filter",{"limit":25,**({"level":"error"} if screen=="logs" else {"deployment_status":"succeeded","version":"v2.8"})})]:
            actual=HTML(c.get(path(root,screen,params))).ids("data-event-id")
            expected=[x["event"]["id"] for x in g.api_get(c,path(p,screen,params))["items"]]
            g.require(actual==expected,screen+" filter/paging discrepancy: "+name)
            checks[screen+"_"+name]=actual
        focus=g.api_get(c,path(p,screen,{"limit":1,**revisions}))["items"][0]["event"]["id"]
        view=HTML(c.get(path(root,screen,{"event_id":focus,**revisions})))
        g.require(view.ids("data-selected-event")==[focus] and view.one("analyze") is None,"Exact revision focus failed.")
        checks[screen+"_focus"]=focus
    definitions={x["metric_key"]:x for x in g.api_get(c,p+"/metric-definitions")["items"]}
    start=snap["event_range"]["start"];end=snap["event_range"]["end"]
    params={"service_id":service,"metric_definition_id":definitions["error_rate"]["id"],"from":start,"to":end}
    view=HTML(c.get(path(root,"metrics",params)))
    chart=[json.loads(x) for x in view.ids("data-op-metric")]
    expected=g.api_get(c,path(p,"metrics/series",params))
    a={x["id"]:(x["utc"],x["value"],x["baseline"],x["markers"]) for st in chart for x in st["points"]}
    b={x["event_id"]:(x["event_at"],x["value"],x["baseline_value"],[m["id"] for m in x["detector_markers"]]) for st in expected["series"] for x in st["points"]}
    g.require(a==b and bool(a),"Metric chart mismatch.")
    g.require(view.ids("data-event-id")==[x["event"]["id"] for x in g.api_get(c,path(p,"metrics/observations",{**params,"limit":25}))["items"]],"Metric table mismatch.")
    checks["metric_points"]=len(a);checks["metric_chart"]=chart
    sums=g.api_get(c,path(p,"metrics/summary",{"service_id":service,"from":start,"to":end}))["metrics"]
    g.require(exact_fields(view)==summary_fields(sums["error_rate"]),"B01 exact metric summary mismatch.")
    checks["b01_metric_summary_exact"]=exact_fields(view)
    evidence=g.api_get(c,p+f"/incidents/{i}/revisions/{r}/evidence?limit=100")["items"]
    sig=next(x["signal_id"] for x in evidence if x["signal_id"] and x["fact"]["signal"]["metric_definition_id"])
    sv=HTML(c.get(path(root,"events",{"signal_id":sig,**revisions})))
    href=next(x["href"] for _,x in sv.tags if x.get("href","").startswith(root+"/metrics?"))
    selected=HTML(c.get(href))
    g.require(selected.ids("data-selected-signal")==[sig] and selected.one("analyze") is None,"Exact metric signal focus failed.")
    checks["metric_signal"]=sig
    service_api=g.api_get(c,p+"/services")
    view=HTML(c.get(root+"/services"))
    g.require(view.ids("data-service-id")==[x["id"] for x in service_api["items"]],"Service inventory mismatch.")
    anchor=f["viewed_revision"]["started_at"]
    historical=path(root,"services",{"service_id":service,"event_as_of":anchor})
    html=c.get(historical)
    hv=g.api_get(c,path(p,"health",{"service_id":service}))
    history_state=hv["services"]["items"][0]
    current=c.get(path(root,"services",{"service_id":service}))
    g.require(history_state["recorded"]["status"].capitalize() in current.text,"Current health mismatch.")
    g.require(HTML(html).ids("data-selected-service")==[service] and anchor in html.text and "Historical event-time reconstruction" in html.text and HTML(html).one("analyze") is None,"Historical health scope mismatch.")
    # The locked HTTP health API accepts current E only; historical UI uses the
    # same approved session read model rather than broadening the API contract.
    for _,attrs in HTML(html).tags:
        link=attrs.get("href","")
        if link.startswith(root+"/events?event_id="):
            raw=link.split("event_id=")[1].split("&")[0]
            fact=g.api_get(c,p+"/events/"+raw)
            g.require(fact["event"]["event_at"]<=anchor,"Historical health referenced future event.")
    checks["health"]=history_state["recorded"]["status"]
    # Explicit human workflow only on the disposable fixture. The browser itself stays read-only.
    for action in ("acknowledge","start","resolve"):
        state=g.api_get(c,p+"/incidents/"+i)
        g.api_write(c,headers,"POST",p+"/incidents/"+i+"/commands",{
            "action":action,"command_key":"g54-fixture-"+action,
            "expected_lifecycle_version":state["incident"]["lifecycle_version"],
            "observed_revision_id":state["revision"]["id"],"note":"G54 isolated verification decision" if action=="resolve" else None},200)
    opened=datetime.fromisoformat(f["incident"]["opened_at"].replace("Z","+00:00"))
    record={"record_from":(opened-timedelta(seconds=1)).isoformat().replace("+00:00","Z"),
            "record_to":datetime.now(timezone.utc).isoformat().replace("+00:00","Z")}
    # Pin independent event range to canonical recorded telemetry; record bounds are now.
    analytics={**record,"from":start,"to":end}
    av=g.api_get(c,path(p,"analytics",analytics))
    analytics_view=HTML(c.get(path(root,"analytics",analytics)))
    trend=json.loads(analytics_view.ids("data-op-trend")[0])
    completion=av["metrics"]["completion"]["percent"]
    expected_fields=[("completion",str(completion))] if completion is not None else []
    for key in analytics_view.ids("data-summary-metric"):
        expected_fields+=summary_fields(av["event_metrics"][key])
    g.require(exact_fields(analytics_view)==expected_fields,"B01 exact analytics values mismatch.")
    checks["b01_analytics_summary_exact"]=expected_fields
    g.require([(x["label"],x["opened"],x["resolved"]) for x in trend]==[
        (x["from"],int(x["opened"]) if x["opened"] is not None else None,int(x["resolved"]) if x["resolved"] is not None else None) for x in av["trend"]],"Trend mismatch.")
    checks["cohorts"]={}
    for cohort in ("opened","resolved","acknowledged","active_before_start","active_before_end"):
        hp=HTML(c.get(path(root,"analytics",{**analytics,"cohort":cohort})))
        ap=g.api_get(c,path(p,"analytics/incidents",{**record,"cohort":cohort,"limit":25}))
        g.require(hp.ids("data-incident-id")==[x["incident"]["id"] for x in ap["items"]] and hp.ids("data-revision-id")==[x["revision"]["id"] for x in ap["items"]],"Cohort mismatch: "+cohort)
        if ap["items"] and "action_revision" in ap["items"][0]:
            for x in ap["items"]:
                g.require(any(a.get("href","").endswith("revision_id="+x["action_revision"]["id"]) for _,a in hp.tags),"Missing observed action revision.")
        checks["cohorts"][cohort]=ap["total"]
    hd,hi,old,new,empty=history
    for screen in SCREENS:
        response=c.get(f"/d/{empty}/{screen}")
        g.require(HTML(response).one("analyze") is None,"Inactive empty screen exposes analysis.")
    return checks,params,analytics,historical

def browser_checks(c,d,history,params,analytics,historical,new_tab,out,result):
    a=new_tab();root=f"/d/{d}"
    def shot(label,w,h):
        a.ready()
        layout=a.js("""(()=>{const root=document.documentElement;const rect=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width}};
        const protectedText=[...document.querySelectorAll('.operational .inv-table td time,.operational .inv-table td .badge,.operational .inv-table td:last-child a,.operational .inv-table td .op-identifier')].filter(e=>e.getClientRects().length);
        const badText=protectedText.flatMap(e=>{const r=document.createRange();r.selectNodeContents(e);const lines=[...r.getClientRects()].filter(x=>x.width&&x.height);const cell=e.closest('td').getBoundingClientRect();return lines.length!==1||lines.some(x=>x.left<cell.left-2||x.right>cell.right+2)?[e.textContent.trim()]:[]});
        return {badText,viewport:[innerWidth,innerHeight],client:root.clientWidth,scroll:root.scrollWidth,cards:[...document.querySelectorAll('.operational .card')].map(rect),
        fields:[...document.querySelectorAll('#investigation-filter label input,#investigation-filter label select')].map(rect),
        tables:[...document.querySelectorAll('.inv-table-scroll')].filter(e=>e.getClientRects().length).map(e=>({...rect(e),scrollWidth:e.scrollWidth,clientWidth:e.clientWidth,scrollLeft:e.scrollLeft})),
        charts:[...document.querySelectorAll('.op-chart canvas')].map(e=>({width:e.width,height:e.height,rendered:!!Chart.getChart(e)}))};})()""")
        g.require(layout["viewport"]==[w,h] and layout["scroll"]<=layout["client"]+1 and layout["cards"] and all(x["left"]>=0 and x["right"]<=layout["client"]+1 for x in layout["cards"]+layout["fields"]+layout["tables"]), "Operational viewport containment failed: "+label)
        g.require(all(x["rendered"] and x["width"]>0 and x["height"]>0 for x in layout["charts"]),"Chart canvas not rendered.")
        g.require(not layout["badText"],"Protected table text split/clipped: "+str(layout["badText"][:5]))
        result["layouts"][label]=layout
        a.screenshot(out/(label+".png"),w,h)
    def check(label): result["checks"].append(label);print("PASS:",label,flush=True)
    try:
        a.viewport(1672,941);a.go(root+"/dashboard")
        for screen in SCREENS:
            a.nav(root+"/"+screen)
            g.require(a.js("!!document.querySelector('.operational')"),"Navigation missing operational view.")
            shot(screen+"-desktop",1672,941)
        check("Actual navigation to all five operational screens and desktop rendering.")
        a.go(path(root,"metrics",params))
        observed=a.js("""[...document.querySelectorAll('canvas[data-op-metric]')].flatMap(e=>Chart.getChart(e).data.datasets[0].data.map(p=>[p.id,p.utc,p.y]))""")
        expected=[[p["id"],p["utc"],p["value"]] for ch in result["http_comparison"]["metric_chart"] for p in ch["points"]]
        g.require(observed==expected,"Browser Chart.js rendered data differs from API.")
        a.js("document.querySelector('.op-chart').scrollIntoView({block:'center'})");shot("metric-chart-actual",1672,941)
        a.go(historical);a.js("document.querySelector('#service-detail').scrollIntoView({block:'start'})");shot("historical-service",1672,941)
        a.go(path(root,"analytics",{**analytics,"cohort":"resolved"}))
        a.js("document.querySelector('#cohort').scrollIntoView({block:'start'})");shot("resolved-cohort",1672,941)
        check("Actual Chart.js points, historical service health, and resolved cohort.")
        for w,h in ((1024,768),(390,844)):
            a.viewport(w,h)
            for screen in SCREENS:
                a.go(root+"/"+screen)
                shot(f"{screen}-{w}",w,h)
                if screen in ("logs","deployments","services","metrics"):
                    a.js("(()=>{const t=[...document.querySelectorAll('.inv-table-scroll')].find(e=>e.getClientRects().length);if(t){t.scrollIntoView({block:'center'});t.scrollLeft=0}return true})()")
                    shot(f"{screen}-{w}-table-left",w,h)
                    a.js("(()=>{const t=[...document.querySelectorAll('.inv-table-scroll')].find(e=>e.getClientRects().length);if(t)t.scrollLeft=t.scrollWidth;return true})()")
                    shot(f"{screen}-{w}-table-right",w,h)
                    tables=result["layouts"][f"{screen}-{w}-table-right"]["tables"]
                    g.require(tables and abs(tables[0]["scrollLeft"]-(tables[0]["scrollWidth"]-tables[0]["clientWidth"]))<=2,"Local table right edge unreachable.")
        # G54-B01/B03: real 390px selection width and exact detail disclosure.
        a.go(root+"/metrics")
        def metric_fit():
            return a.js("""(()=>{const e=document.querySelector('select[name=metric_definition_id]');
                const p=e.closest('form').getBoundingClientRect(),r=e.getBoundingClientRect(),s=getComputedStyle(e);
                const ctx=document.createElement('canvas').getContext('2d');ctx.font=s.fontWeight+' '+s.fontSize+' '+s.fontFamily;
                const available=e.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight)-24;
                return {width:r.width,form:p.width,available,labels:[...e.options].map(o=>({label:o.textContent,width:ctx.measureText(o.textContent).width})),
                  selected:e.selectedOptions[0].textContent};})()""")
        fit=metric_fit()
        g.require(fit["width"]>=fit["form"]-2 and all(x["width"]<=fit["available"] for x in fit["labels"]),
            "B03 mobile metric definition not readable: "+str(fit))
        result["b03_metric_select"]=fit
        a.click(".op-exact-summary summary")
        g.require(a.js("document.querySelector('.op-exact-summary').open&&document.querySelector('.op-exact-summary dd').innerText===document.querySelector('.op-value .op-number').dataset.exactValue"),
            "B01 accessible exact summary disclosure differs from the original number.")
        a.js("document.querySelector('.op-exact-summary').scrollIntoView({block:'center'})");shot("metrics-390-exact-summary",390,844)
        target=a.js("[...document.querySelector('select[name=metric_definition_id]').options].find(o=>o.textContent.includes('Response Time')).value")
        a.choose('select[name=metric_definition_id]',target);a.click("#investigation-filter button")
        a.wait("location.search.includes('metric_definition_id="+target+"')&&document.readyState==='complete'","Mobile metric definition filter failed.")
        after=metric_fit()
        g.require("Response Time" in after["selected"] and after["width"]>=after["form"]-2,
            "B03 selected non-default metric not retained.")
        shot("metrics-390-selected-definition",390,844)
        a.click("#investigation-filter .inv-filter-actions a");a.wait("!location.search&&document.readyState==='complete'","Metric clear failed.")
        a.go(path(root,"analytics",analytics))
        a.js("document.querySelector('[data-summary-field=completion]').scrollIntoView({block:'center'})")
        g.require(a.js("document.querySelector('[data-summary-field=completion]').innerText.trim()==='33.33%'"),"B01 completion not professionally formatted.")
        shot("analytics-390-completion",390,844)
        check("G54-B01 exact numeric disclosure and formatted completion; B02 identifier integrity; B03 fully readable mobile metric options and selection/clear.")
        a.go(root+"/logs");a.choose('select[name=level]',"error");a.click("#investigation-filter button")
        a.wait("location.search.includes('level=error')&&document.readyState==='complete'","Mobile log filtering failed.")
        g.require(a.js("Array.from(document.querySelectorAll('tr[data-event-id]')).every(x=>x.cells[2].textContent.trim()==='Error')"),"Filtered log levels differ.")
        a.click("#investigation-filter .inv-filter-actions a");a.wait("!location.search&&document.readyState==='complete'","Clear filter failed.")
        a.go(root+"/deployments");a.choose('select[name=deployment_status]',"failed");a.click("#investigation-filter button")
        a.wait("location.search.includes('deployment_status=failed')&&document.readyState==='complete'","Deployment filter failed.")
        g.require(a.js("document.body.innerText.includes('No recorded deployments match')"),"Failed deployment empty result incorrect.")
        a.click("#investigation-filter .inv-filter-actions a");a.wait("!location.search&&document.readyState==='complete'","Deployment clear failed.")
        a.go(root+"/services");a.choose('select[name=health_status]',"unhealthy");a.click("#investigation-filter button")
        a.wait("location.search.includes('health_status=unhealthy')&&document.readyState==='complete'","Health filter failed.")
        g.require(a.js("Array.from(document.querySelectorAll('tr[data-service-id]')).every(x=>x.cells[1].querySelector('.badge').textContent.trim()==='Unhealthy')"),"Health filter result differs.")
        check("All operational views contained at 1024 and 390 CSS px; intact badge/time/link text, local scrolling, mobile filter application/clear.")
        a.go(f"/d/{history[-1]}/services");g.require(a.js("!document.querySelector('#analyze')"),"Inactive guard failed.")
        a.js("document.readyState")
        g.require(all(x["url"].startswith(g.ORIGIN+"/") and x["method"]=="GET" for x in a.requests),"Unexpected external request or browser write.")
        g.require(all(x["cache_control"]=="no-store" and "frame-ancestors 'none'" in (x["csp"] or "") for x in a.responses),"Missing response protection.")
        g.require(not (a.errors or a.dialogs),"Unexpected browser JS error/dialog.")
        g.require(all(x["status"]<400 or (x["status"]==404 and x["url"]==g.ORIGIN+"/favicon.ico") for x in a.responses),"Unexpected HTTP error.")
        g.require(all(x["canceled"] or x["error"]=="net::ERR_ABORTED" for x in a.canceled),"Unexpected resource failure.")
        g.require(all(x["url"]==g.ORIGIN+"/favicon.ico" or (not x["url"] and "404" in x["text"]) for x in a.network_errors),"Unexpected resource log error.")
        check("Read-only browser, local-only requests, CSP/no-store, no JS errors.")
    finally:
        result["browser_observation"]={"requests":a.requests,"responses":a.responses,"javascript_errors":a.errors,"resource_errors":a.network_errors,"loading_failures":a.canceled}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--preflight-only",action="store_true")
    parser.add_argument("--output",type=Path);args=parser.parse_args()
    out=(args.output or ROOT.parent/("G54-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    g.require(not out.exists(),"Choose a new evidence directory.");out.mkdir(parents=True)
    before=g.protected_hashes()
    result={"gate":"G54-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before}
    code=1
    try:
        result["environment"]=g.environment_details()
        g.require(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Use approved Python 3.12 and pins.")
        with tempfile.TemporaryDirectory(prefix="opsintel-g54-v01-") as tmp:
            temporary=Path(tmp).resolve()
            g.require(ROOT not in temporary.parents and temporary!=ROOT,"Disposable database must be outside repository.")
            with g.test_server(temporary) as (c,headers):
                d,snap=g52.prepare_demo(c,headers)
                history=g53.prepare_history(c,headers,d)
                result["http_comparison"],params,analytics,historical=compare(c,d,snap,history,headers)
                print("PASS: canonical demo and real fixture HTTP/API operational parity, exact values and cohorts.",flush=True)
                if args.preflight_only: result["status"]="PREFLIGHT_PASSED_BROWSER_NOT_RUN"
                else:
                    result["status"]="HTTP_PASSED_BROWSER_BLOCKED_OR_FAILED"
                    with g.launch_browser(g.browser_path(args.browser),temporary) as (new_tab,info):
                        result["browser"]=info;browser_checks(c,d,history,params,analytics,historical,new_tab,out,result)
                    result["status"]="BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
                code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}";print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes();result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]:result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G54-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        archive=shutil.make_archive(str(out),"zip",root_dir=out)
        print("Status:",result["status"]);print("Evidence ZIP:",archive)
        print("Do not approve G5.4 before actual browser evidence and visual review. Do not start G5.5.")
    return code

if __name__=="__main__":
    raise SystemExit(main())
