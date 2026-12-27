"""G5.5: genuine local HTTP and Windows Chrome/Edge management acceptance.

All writes go to separate temporary migrated stores. Browser scenario starts
with no datasets and all mutations in that scenario are through actual UI.
"""
import argparse
import importlib.util
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g51",ROOT/"docs/G51-V01-browser-verification.py")
g=importlib.util.module_from_spec(spec);spec.loader.exec_module(g)
B=g.API
CSV=("service_key,metric_key,representation,event_at,window_start,scalar_value,numerator_count,denominator_count,total_value,sample_count,external_event_key\n"
     "order,cpu_usage,gauge,2026-01-15T12:02:00Z,,35,,,,,csv-gauge\n")
def p(d): return B+"/datasets/"+d
def envelope(d,key,records,source="local"):
    return {"schema_version":1,"dataset_id":d,"source_key":source,"batch_key":key,"records":records}
def precision_record():
    return {"service_key":"order","external_event_key":"exact-64bit","kind":"metric","event_at":"2026-01-15T12:00:00Z",
        "data":{"metric_key":"error_rate","representation":"count_ratio","window_start":"2026-01-15T11:59:00Z",
                "numerator_count":9007199254740991,"denominator_count":9007199254740993}}
def log_record():
    return {"service_key":"order","external_event_key":"json-file","kind":"log","event_at":"2026-01-15T12:01:00Z",
            "data":{"level":"error","message":"Imported evidence — verification"}}
def selected(c): return g.api_get(c,B+"/settings")["active_dataset_id"]
def ensure(c,d,key,total):
    view=g.api_get(c,p(d));g.require(view["dataset_key"]==key and view["event_count"]==str(total),"Unexpected dataset facts.")
    return view
def select(c,h,d):
    rev=g.api_get(c,B+"/settings")["revision"]
    return g.api_write(c,h,"PATCH",B+"/settings",{"active_dataset_id":d,"expected_revision":rev},200)
def http(c,h):
    g.require("create-demo" in c.get("/settings").text and selected(c) is None,"Empty Settings unavailable.")
    d=g.api_write(c,h,"POST",B+"/datasets",{"dataset_key":"imported","name":"Imported verification"},201)["id"]
    g.require(selected(c) is None,"Creation must not select imported dataset.")
    select(c,h,d)
    source=g.api_write(c,h,"POST",p(d)+"/sources",{"source_key":"local","name":"Local source"},201)["id"]
    service=g.api_write(c,h,"POST",p(d)+"/services",{"service_key":"order","display_name":"Order"},201)["id"]
    defs={x["metric_key"]:x["id"] for x in g.api_get(c,p(d)+"/metric-definitions")["items"]}
    for key,rep in (("cpu_usage","gauge"),("error_rate","count_ratio")):
        g.api_write(c,h,"POST",p(d)+"/metric-streams",{"service_id":service,"metric_definition_id":defs[key],"source_id":source,"representation":rep},201)
    raw=json.dumps(envelope(d,"precision",[precision_record()])).encode()
    r=c.post(p(d)+"/import-batches",headers={**h,"Content-Type":"application/json"},content=raw)
    g.require(r.status_code==201 and r.json()["data"]["accepted_count"]=="1","Exact JSON import failed.")
    r=c.post(p(d)+"/import-batches",headers={**h,"Content-Type":"application/json"},content=raw)
    g.require(r.status_code==200 and r.json()["data"]["replayed"],"Exact replay failed.")
    g.require("9007199254740993" in json.dumps(g.api_get(c,p(d)+"/metrics/observations")),"Exact count lost.")
    r=c.post(p(d)+"/import-batches",headers=h,data={"format":"json"},files={"file":("test.json",json.dumps(envelope(d,"json-file",[log_record()])).encode(),"application/json")})
    g.require(r.status_code==201,"JSON file import failed.")
    r=c.post(p(d)+"/import-batches",headers=h,data={"format":"csv","source_key":"local","batch_key":"csv-key"},files={"file":("test.csv",CSV.encode(),"text/csv")})
    g.require(r.status_code==201,"CSV import failed.")
    bad=precision_record();bad["external_event_key"]="different-slot-key"
    r=c.post(p(d)+"/import-batches",headers=h,json=envelope(d,"reject-slot",[bad]))
    g.require(r.status_code==409 and r.json()["error"]["batch"]["status"]=="rejected","Atomic conflict rejection missing.")
    snapshot=ensure(c,d,"imported",3)
    run=g.api_write(c,h,"POST",p(d)+"/analysis-runs",{"expected_input_revision":snapshot["input_revision"]},202)
    imported_run,_=g.wait_run(c,d,120)
    g.require(imported_run["id"]==run["run_id"],"Wrong import run.")
    old=g.api_get(c,B+"/settings")["revision"]
    demo=g.api_write(c,h,"POST",B+"/demo-datasets",{"dataset_key":"verify-demo","scenario":"operations_incident_v1","seed":42},201)
    dd=demo["dataset_id"];g.require(demo["event_count"]=="37448" and selected(c)==d,"Demo manifest/selection incorrect.")
    setting=select(c,h,dd)
    stale=c.patch(B+"/settings",headers=h,json={"active_dataset_id":d,"expected_revision":old})
    g.require(stale.status_code==409 and selected(c)==dd,"Selection CAS failed.")
    g.api_write(c,h,"POST",p(dd)+"/analysis-runs",{"expected_input_revision":demo["input_revision"]},202)
    demo_run,_=g.wait_run(c,dd,120)
    dashboard=g.api_get(c,p(dd)+"/dashboard")
    g.require(dashboard["active_count"]=="3","Canonical demo analysis mismatch.")
    reset={"confirm_dataset_key":"verify-demo","expected_settings_revision":setting["revision"],"expected_input_revision":demo["input_revision"]}
    g.require(c.post(p(dd)+"/demo-reset",headers=h,json={**reset,"confirm_dataset_key":"wrong"}).status_code==409,"Wrong reset confirmation accepted.")
    g.api_write(c,h,"POST",p(dd)+"/demo-reset",reset,200)
    g.require(selected(c) is None and c.get(p(dd)).status_code==404,"Reset did not clear demo.")
    ensure(c,d,"imported",3)
    select(c,h,d)
    g.require(c.post(p(d)+"/demo-reset",headers=h,json={"confirm_dataset_key":"imported","expected_settings_revision":g.api_get(c,B+"/settings")["revision"],"expected_input_revision":snapshot["input_revision"]}).status_code==403,"Imported dataset reset allowed.")
    g.require(g.api_get(c,p(d)+"/events")["total"]=="3","Imported data not protected.")
    return {"imported_events":3,"demo_events":37448,"imported_run":imported_run["status"],"demo_run":demo_run["status"],"rejected_batch":True,"stale_selection":True,"imported_protected":True,"exact_integer":"9007199254740993"}

def fill(a,selector,value):
    g.require(a.js(f"""(()=>{{const e=document.querySelector({json.dumps(selector)});if(!e||e.disabled)return false;
        e.value={json.dumps(value)};e.dispatchEvent(new Event('input',{{bubbles:true}}));e.dispatchEvent(new Event('change',{{bubbles:true}}));return e.value==={json.dumps(value)};}})()"""),"Input unavailable: "+selector)
def ready(a,selector):
    a.wait(f"!!document.querySelector({json.dumps(selector)}) && !document.querySelector({json.dumps(selector)}).disabled","Form loading did not complete: "+selector,40)
def outcome(a,text,timeout=120):
    a.wait(f"document.querySelector('#management-result-title')?.textContent === {json.dumps(text)} && !document.querySelector('#management-result').hidden","Missing outcome: "+text,timeout)
def refresh(a,selector):
    a.refresh();ready(a,selector)
def write_form(a,form,fields,expected="Registration committed"):
    selector="#"+form+" button[type=submit]"
    ready(a,selector)
    for name,value in fields.items(): fill(a,"#"+form+" [name="+name+"]",value)
    a.click(selector);outcome(a,expected)
def select_ui(a,c,d):
    a.choose("#dataset-select",d or "")
    old=a.js("performance.timeOrigin");a.click("#dataset-apply")
    a.wait(f"performance.timeOrigin !== {old} && document.readyState === 'complete' && document.body.dataset.active === {json.dumps(d or '')}","Selection not committed.")
    g.require(selected(c)==d,"Browser selection differs from API.")
def wait_demo_reload(a,demo,old_document,result):
    # The in-place "Succeeded" badge may render before the automatic reload
    # settles. Require a *new*, complete Settings document for this dataset,
    # without a pending run, before interacting with its navigation.
    a.wait(f"performance.timeOrigin !== {old_document} && location.pathname === '/settings' && "
           f"document.readyState === 'complete' && document.body.dataset.active === {json.dumps(demo)} && "
           "document.body.dataset.runId === '' && document.querySelector('#run-state')?.textContent === 'Succeeded' "
           "&& !!document.querySelector('#analyze') && !document.querySelector('#analyze').disabled",
           "Completed analysis did not reload authoritative Settings.",120)
    result["analysis_reload"]={"before":old_document,"after":a.js("performance.timeOrigin"),
                               "dataset_id":demo,"path":a.js("location.pathname")}
    g.require(result["analysis_reload"]["after"]!=old_document,"Analysis used stale document.")

def nav(a,path,result):
    # Real keyboard activation of the actual nav anchor avoids stale pointer
    # coordinates when a long Settings page restores its scroll or grows as
    # history loads. Do not use Page.navigate, assign location, JS click or
    # retry the wrong destination. Validate document, focus, actual HTTP GET
    # and current-navigation marker. Keep diagnostics even on failure.
    a.call("Page.bringToFront")
    a.ready()
    old=a.js("performance.timeOrigin")
    entry={"from":a.js("location.pathname"),"expected":path,"mode":"focused anchor + CDP Enter",
           "before_document":old}
    result.setdefault("navigation",[]).append(entry)
    selector=f"nav a[href={json.dumps(path)}]"
    try:
        focused=a.js(f"""(()=>{{const e=document.querySelector({json.dumps(selector)});
            if(!e || e.getAttribute('href')!=={json.dumps(path)} || !e.getClientRects().length)return false;
            e.scrollIntoView({{block:'center',inline:'nearest',behavior:'instant'}});
            e.focus({{preventScroll:true}});
            return document.activeElement===e && e.isConnected;}})()""")
        g.require(focused,"Navigation link could not be focused: "+path)
        g.require(a.js(f"performance.timeOrigin === {old} && document.activeElement === document.querySelector({json.dumps(selector)})"),
                  "Navigation focus or document changed before activation: "+path)
        entry["focused"]=True
        start=len(a.requests)
        a.key("Enter",13)
        a.wait(f"performance.timeOrigin !== {old} && location.pathname === {json.dumps(path)} && document.readyState === 'complete'",
               "Navigation link did not open "+path+".")
        g.require(a.js(f"document.querySelector('nav a[aria-current=page]')?.getAttribute('href') === {json.dumps(path)}"),
                  "Current navigation indicator wrong for "+path+".")
        get_ids={r["request_id"] for r in a.requests[start:] if r["method"]=="GET" and r["url"]==g.ORIGIN+path}
        g.require(get_ids,"No actual navigation GET for "+path+".")
        g.require(any(r["request_id"] in get_ids and r["status"]==200 and r["url"]==g.ORIGIN+path for r in a.responses),
                  "No successful navigation response for "+path+".")
        entry["get_request_ids"]=sorted(get_ids)
        entry["passed"]=True
    finally:
        try:
            entry["actual"]=a.js("location.pathname")
            entry["after_document"]=a.js("performance.timeOrigin")
        except Exception:
            entry["actual"]="unavailable"

def capture(a,out,result,name,selector=None):
    for w,h in [(1672,941),(1024,768),(390,844)]:
        a.viewport(w,h)
        a.js("window.scrollTo(0,0)" if not selector else f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block:'center'}})")
        # Measure after layout/paint has caught up with the viewport and scroll.
        a.js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
        layout=a.js("""(()=>{
            const visible=e=>e.getClientRects().length>0;
            const contentBounds=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);
              return {left:r.left+parseFloat(s.borderLeftWidth)+parseFloat(s.paddingLeft),
                      right:r.right-parseFloat(s.borderRightWidth)-parseFloat(s.paddingRight)};};
            const buttonChecks=[...document.querySelectorAll('#management button,#management a.button')].filter(visible).map(e=>{
              const r=e.getBoundingClientRect(),card=e.closest('.card'),actions=e.closest('.manage-actions');
              const bounds=[card,actions].filter(Boolean).map(contentBounds);
              const bad=!card || r.left<-1 || r.right>document.documentElement.clientWidth+1 ||
                  bounds.some(b=>r.left<b.left-1 || r.right>b.right+1) || e.scrollWidth>e.clientWidth+1;
              return {text:e.textContent.trim(),left:r.left,right:r.right,bounds,contentWidth:e.clientWidth,
                      scrollWidth:e.scrollWidth,bad};
            });
            return {viewport:[innerWidth,innerHeight],client:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
              bad:[...document.querySelectorAll('#management input:not([type=checkbox]),#management select,#management textarea,#management .card')].filter(visible)
              .map(e=>({left:e.getBoundingClientRect().left,right:e.getBoundingClientRect().right})).filter(r=>r.left<-1||r.right>document.documentElement.clientWidth+1),
              button_checks:buttonChecks,bad_buttons:buttonChecks.filter(b=>b.bad)};
          })()""")
        key=name+"-"+str(w);result["layouts"][key]=layout;a.screenshot(out/(key+".png"),w,h)
        g.require(layout["client"]==layout["scroll"] and not layout["bad"],"Management horizontal overflow: "+key)
        g.require(layout["button_checks"] and not layout["bad_buttons"],"Management button overflow: "+key)
    a.viewport(1672,941)
def upload_file(a,path):
    root=a.call("DOM.getDocument")["root"]["nodeId"]
    node=a.call("DOM.querySelector",nodeId=root,selector="#import-file")["nodeId"]
    g.require(node!=0,"File input missing.")
    a.call("DOM.setFileInputFiles",nodeId=node,files=[str(path.resolve())])
def browser(c,new_tab,out,tmp,result):
    a=new_tab();tabs=[a]
    try:
        a.viewport(1672,941);a.go("/")
        g.require(selected(c) is None,"Browser fixture must start with no data.")
        a.click('.empty-card a[href="/settings"]')
        a.wait("location.pathname==='/settings' && document.readyState==='complete'","Could not reach Settings.")
        ready(a,"#create-demo button")
        capture(a,out,result,"empty-settings")
        a.click("#create-demo button");outcome(a,"Demo created and selected",180)
        demo=selected(c);g.require(demo is not None,"Demo selection missing.")
        dm=g.api_get(c,p(demo));g.require(dm["kind"]=="demo" and dm["event_count"]=="37448","No actual demo data.")
        refresh(a,"#reset-demo button")
        capture(a,out,result,"demo-settings","#reset-demo")
        analysis_document=a.js("performance.timeOrigin")
        a.click("#analyze")
        run,_=g.wait_run(c,demo,180)
        wait_demo_reload(a,demo,analysis_document,result)
        nav(a,f"/d/{demo}/dashboard",result)
        g.require(g.api_get(c,p(demo)+"/dashboard")["active_count"]=="3","Demo analysis mismatch.")
        nav(a,"/settings",result)
        write_form(a,"create-dataset",{"dataset_key":"browser-imported","name":"Browser Imported"})
        g.require(selected(c)==demo,"Imported creation silently selected.")
        imported=next(x["id"] for x in g.api_get(c,B+"/datasets")["items"] if x["dataset_key"]=="browser-imported")
        refresh(a,"#create-dataset button");select_ui(a,c,imported)
        write_form(a,"register-source",{"source_key":"local","name":"Local source"})
        refresh(a,"#register-source button")
        nav(a,f"/d/{imported}/services",result)
        write_form(a,"register-service",{"service_key":"order","display_name":"Order Service"})
        refresh(a,"#register-service button")
        nav(a,"/settings",result)
        write_form(a,"register-definition",{"metric_key":"queue_depth","display_name":"Queue depth","unit":"count","semantic_kind":"gauge"})
        refresh(a,"#register-definition button")
        nav(a,f"/d/{imported}/metrics",result)
        source=g.api_get(c,p(imported)+"/sources")["items"][0]["id"]
        service=g.api_get(c,p(imported)+"/services")["items"][0]["id"]
        defs={x["metric_key"]:x["id"] for x in g.api_get(c,p(imported)+"/metric-definitions")["items"]}
        for key,rep in (("error_rate","count_ratio"),("cpu_usage","gauge")):
            write_form(a,"register-stream",{"service_id":service,"source_id":source,"metric_definition_id":defs[key],"representation":rep})
            refresh(a,"#register-stream button")
        nav(a,"/settings",result)
        ready(a,"#import-form button")
        capture(a,out,result,"import-settings","#import-form")
        raw=json.dumps(envelope(imported,"exact-paste",[precision_record()]))
        fill(a,"#import-json",raw);a.click('#import-form button[value="only"]');outcome(a,"Import accepted")
        ensure(c,imported,"browser-imported",1)
        g.require("9007199254740993" in json.dumps(g.api_get(c,p(imported)+"/metrics/observations")),"Browser changed exact integer.")
        capture(a,out,result,"import-accepted","#management-result")
        refresh(a,"#import-form button")
        fill(a,"#import-json",raw);a.click('#import-form button[value="only"]');outcome(a,"Import accepted")
        ensure(c,imported,"browser-imported",1)
        g.require("replayed" in a.js("document.querySelector('#management-result-text').textContent"),"Replay not disclosed.")
        refresh(a,"#import-form button")
        a.choose("#import-format","json-file")
        f=tmp/"import.json";f.write_text(json.dumps(envelope(imported,"file-json",[log_record()])),encoding="utf-8")
        upload_file(a,f);a.click('#import-form button[value="only"]');outcome(a,"Import accepted")
        ensure(c,imported,"browser-imported",2)
        refresh(a,"#import-form button")
        a.choose("#import-format","csv");a.choose("#csv-source","local")
        f=tmp/"metrics.csv";f.write_text(CSV,encoding="utf-8")
        upload_file(a,f);a.click('#import-form button[value="analyze"]');outcome(a,"Import accepted · analysis succeeded",120)
        ensure(c,imported,"browser-imported",3)
        refresh(a,"#import-form button")
        fill(a,"#import-json","{ malformed");a.click('#import-form button[value="only"]');outcome(a,"Operation not confirmed")
        ensure(c,imported,"browser-imported",3)
        conflict=precision_record();conflict["external_event_key"]="conflicting-slot"
        fill(a,"#import-json",json.dumps(envelope(imported,"bad-batch",[conflict])))
        a.click('#import-form button[value="only"]');outcome(a,"Batch rejected")
        capture(a,out,result,"batch-rejected","#management-result")
        ensure(c,imported,"browser-imported",3)
        refresh(a,"#import-form button")
        capture(a,out,result,"batch-history","#batches-list")
        capture(a,out,result,"analysis-history","#runs-list")
        g.require(not a.js("!!document.querySelector('#reset-demo')"),"Imported reset control visible.")
        stale=new_tab();tabs.append(stale);stale.viewport(1672,941);stale.go("/settings")
        ready(stale,"#register-source button")
        select_ui(a,c,demo)
        write_form(stale,"register-source",{"source_key":"stale-source","name":"Stale source"},"Operation not confirmed")
        g.require(len(g.api_get(c,p(imported)+"/sources")["items"])==1,"Stale tab mutated imported catalog.")
        ready(a,"#reset-demo button")
        fill(a,"#reset-demo input[name=confirm_dataset_key]","incorrect")
        a.click("#reset-demo input[name=confirm]");a.click("#reset-demo button");outcome(a,"Confirmation required")
        fill(a,"#reset-demo input[name=confirm_dataset_key]",dm["dataset_key"])
        a.click("#reset-demo button");outcome(a,"Demo reset")
        g.require(selected(c) is None and c.get(p(demo)).status_code==404,"Demo reset failed.")
        ensure(c,imported,"browser-imported",3)
        refresh(a,"#create-dataset button");select_ui(a,c,imported)
        ensure(c,imported,"browser-imported",3)
        for tab in tabs:
            tab.js("document.readyState")
            g.require(all(r["url"].startswith(g.ORIGIN+"/") for r in tab.requests),"Non-local browser request.")
            g.require(not tab.errors and not tab.dialogs,"Unexpected JS errors or dialogs.")
            g.require(all(r["cache_control"]=="no-store" and "frame-ancestors 'none'" in (r["csp"] or "") for r in tab.responses),"Missing security headers.")
            g.require(all(r["status"]<400 or r["status"] in (400,409) and "/api/v1/" in r["url"] or r["status"]==404 and r["url"].endswith("/favicon.ico") for r in tab.responses),"Unexpected browser HTTP error.")
        result["checks"]=["Empty root → Settings → real fresh demo → selected → explicit analysis → actual dashboard.",
                          "Real imported dataset creation and selection, source, service, custom definition, metric streams.",
                          "Original JSON integer precision, exact replay, real JSON file and CSV upload, explicit import & analyze.",
                          "Malformed JSON, persisted rejected batch, batch and run history, stale tab guard, demo reset/import preservation.",
                          "B01 new analysis document and genuine keyboard navigation with exact GET/current link. B02 card/action-relative button containment at 1672, 1024 and 390 CSS px; local-only requests; CSP/no-store; zero JS errors."]
    finally:
        result["browser_observation"]=[{"requests":t.requests,"responses":t.responses,"javascript_errors":t.errors,"resource_errors":t.network_errors,"loading_failures":t.canceled} for t in tabs]
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--preflight-only",action="store_true");parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    out=(args.output or ROOT.parent/("G55-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    g.require(not out.exists(),"Choose a new evidence directory.");out.mkdir(parents=True)
    before=g.protected_hashes()
    result={"gate":"G55-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before}
    code=1
    try:
        result["environment"]=g.environment_details()
        g.require(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Use approved Python 3.12 and pins.")
        # Each invocation owns one server. Run preflight and browser as
        # separate commands, avoiding a second bind while the OS retains
        # closing connections from a previous isolated fixture.
        if args.preflight_only:
            with tempfile.TemporaryDirectory(prefix="opsintel-g55-http-") as t:
                with g.test_server(Path(t)) as (c,h): result["http_comparison"]=http(c,h)
            print("PASS: real isolated HTTP import, replay, rejection, exact integer, analysis, demo, stale CAS and reset protection.",flush=True)
            result["status"]="PREFLIGHT_PASSED_BROWSER_NOT_RUN"
        else:
            result["status"]="BROWSER_BLOCKED_OR_FAILED"
            with tempfile.TemporaryDirectory(prefix="opsintel-g55-browser-") as t:
                tmp=Path(t)
                with g.test_server(tmp) as (c,h):
                    with g.launch_browser(g.browser_path(args.browser),tmp) as (new_tab,info):
                        result["browser"]=info;browser(c,new_tab,out,tmp,result)
            result["status"]="BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
        code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}";print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes();result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]: result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G55-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        print("Status:",result["status"]);print("Evidence ZIP:",shutil.make_archive(str(out),"zip",root_dir=out))
        print("Do not approve G5.5 without actual browser evidence and visual review. Do not start G5.6.")
    return code
if __name__=="__main__": raise SystemExit(main())
