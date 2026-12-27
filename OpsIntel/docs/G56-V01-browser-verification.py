"""G5.6 cumulative UI gate. Real local HTTP, and actual Chrome/Edge, no production writes.

The accepted G51--G55 runners/evidence remain independent proofs of the
behavioral flows. This runner adds a fresh all-screen/state/keyboard/layout
pass on the final source, and reuses the exact read-model comparators.
"""
import argparse
import hashlib
import importlib.util
import json
import shutil
import struct
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ("docs/" + name + "-V01-browser-verification.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

g54 = load("G54")
g53, g52, g = g54.g53, g54.g52, g54.g
g55 = load("G55")
HTML = g54.HTML
WIDTHS = ((1672,941),(1920,1080),(1024,768),(390,844))
SCREENS = ("dashboard","incidents","detail","events","logs","metrics","deployments","services","analytics","settings")
PRIOR = {
    "G51":"G51-V01-evidence/browser-review",
    "G52":"G52-V01-evidence/browser-review",
    "G53":"G53-V01-evidence/corrected/browser-review",
    "G54":"G54-V01-evidence/corrected/browser-review",
    "G55":"G55-V01-evidence/corrected/browser-review",
}
EMPTY = {
    "dashboard":"No recorded active incidents", "incidents":"No recorded incidents match this scope",
    "events":"No recorded events match this scope", "logs":"No recorded logs match this scope",
    "metrics":"No registered metric streams in this scope", "deployments":"No recorded deployments match this scope",
    "services":"No registered services match this scope", "analytics":"Telemetry window analytics",
    "settings":"Create imported dataset",
}
FILTERABLE = ("incidents","events","logs","deployments","services")
# G56-B02: the HTML route selects a panel; the versioned events read
# accepts only the data filters in its locked contract (app/api/routes.py).
EVENTS_API_QUERY = frozenset(("service_id","from","to","limit","offset","kind","q","incident_id","revision_id"))
FEATURES = {
    "F01":("Service inventory","G55","services"), "F02":("Telemetry ingestion","G55","settings"),
    "F03":("Anomaly detection","G54","metrics"), "F04":("Event correlation","G53","events"),
    "F05":("Incident investigation","G53","detail"), "F06":("Cause hypotheses","G53","detail"),
    "F07":("Recommended actions","G52/G53","dashboard/detail"), "F08":("Incident lifecycle","G52/G53","detail"),
    "F09":("Service health","G54","services/dashboard"), "F10":("Metrics and trends","G52/G54","metrics/dashboard"),
    "F11":("Logs","G54","logs"), "F12":("Deployments","G54","deployments"),
    "F13":("Analytics","G54","analytics"), "F14":("Local demo","G55","settings/dashboard"),
    "F15":("Settings","G55","settings"),
}

def routes(dataset, incident):
    root = "/d/" + str(dataset)
    return {k: ("/settings" if k=="settings" else root+"/incidents/"+str(incident) if k=="detail" else root+"/"+k) for k in SCREENS}

def png_dimensions(path):
    with path.open("rb") as f:
        header=f.read(24)
    g.require(header[:8]==b"\x89PNG\r\n\x1a\n" and len(header)==24 and header[12:16]==b"IHDR","Not a PNG: "+path.name)
    return list(struct.unpack("!II",header[16:24]))

def prior_evidence():
    """Verify existing frozen evidence without rewriting it or claiming new execution."""
    evidence={}
    for gate,relative in PRIOR.items():
        folder=ROOT/"docs"/relative
        result=folder/(gate+"-V01-result.json")
        payload=json.loads(result.read_text(encoding="utf-8-sig"))
        g.require(payload["status"]=="BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING" and payload["protected_unchanged"],"Previous accepted browser result missing: "+gate)
        images=sorted(folder.glob("*.png"))
        g.require(bool(images),"Previous screenshots missing: "+gate)
        manifest=folder/"SHA256SUMS"
        if manifest.exists():
            for line in manifest.read_text().splitlines():
                digest,name=line.split("  ",1)
                g.require(hashlib.sha256((folder/name).read_bytes()).hexdigest()==digest,"Prior evidence hash mismatch: "+name)
        for image in images:
            g.require(all(n>0 for n in png_dimensions(image)),"Invalid previous image.")
            layout=payload.get("layouts",{}).get(image.stem)
            if layout and "viewport" in layout:
                g.require(png_dimensions(image)==layout["viewport"],"Prior viewport mismatch: "+image.name)
        evidence[gate]={"result":str(result.relative_to(ROOT)),"status":payload["status"],"screenshots":len(images),
                        "sha256":g.digest(result),"checks":payload["checks"]}
    return evidence

def check(label,result):
    result["checks"].append(label)
    print("PASS:",label,flush=True)

def audit_html(response, expected_page=None):
    """Structural HTTP check, not an accessibility-tree/browser substitute."""
    view=HTML(response)
    bodies=[a for t,a in view.tags if t=="body"]
    g.require(len(bodies)==1 and (not expected_page or bodies[0]["data-page"]==expected_page),"Incorrect screen")
    for tag in ("main","h1","nav","header"):
        g.require(sum(t==tag for t,a in view.tags)==1,"Missing or duplicate semantic "+tag)
    ids=[a["id"] for _,a in view.tags if "id" in a]
    g.require(len(ids)==len(set(ids)),"Duplicate DOM IDs in "+str(response.url))
    g.require(view.one("workspace") and view.one("shell-status")["role"]=="status" and view.one("shell-error")["role"]=="alert","Missing shared live status")
    for tag,a in view.tags:
        target=a.get("href") if tag in ("a","link") else a.get("src") if tag=="script" else None
        if target is not None:
            g.require(target.startswith(("/", "#")) and not target.startswith("//") and target!="#","Nonlocal/placeholder link: "+str(target))
            if target.startswith("#"):
                g.require(target[1:] in ids,"Broken same-document link: "+target)
        if tag=="canvas":
            g.require(a.get("role")=="img" and a.get("aria-label"),"Chart has no accessible description.")
    g.require(response.headers.get("cache-control")=="no-store" and "frame-ancestors 'none'" in response.headers.get("content-security-policy",""),"Missing CSP/no-store")
    return {"page":bodies[0]["data-page"],"links":sum(t=="a" for t,a in view.tags),"charts":sum(t=="canvas" for t,a in view.tags)}

def no_dataset(c):
    r=c.get("/")
    g.require("No dataset selected" in r.text and "Unavailable · no dataset" in r.text and "id=\"analyze\"" not in r.text,"Unselected dashboard not honest.")
    g.require(r.text.count('class="kpi-value">—')==4,"Missing four unavailable KPIs.")
    return {"dashboard":audit_html(r,"dashboard"),"settings":audit_html(c.get("/settings"),"settings")}

def fault_cases(d,i):
    return {k: u+"?g56_invalid_filter=1" for k,u in routes(d,i).items()}

def error_html(c,path):
    r=c.get(path)
    g.require(r.status_code==422 and 'id="fault-title"' in r.text and "Request:" in r.text and 'id="analyze"' not in r.text,"Expected scoped 422 page: "+path+" saw "+str(r.status_code))
    g.require("no-store"==r.headers.get("cache-control"),"Fault caching")
    return r.status_code

def fixture(c,h):
    d,snap=g52.prepare_demo(c,h)
    history=g53.prepare_history(c,h,d)
    return d,snap,history

def events_page_api_path(dataset, href):
    """Translate the actual rendered Events Next href, not a fabricated page.

    Only the proven UI panel selector may be removed. Unknown/duplicate
    parameters, wrong paths/panels, or missing pagination fail explicitly.
    """
    root="/d/"+str(dataset)+"/events"
    g.require(isinstance(href,str) and href.startswith(root+"?"),"Missing actual events next page.")
    parts=urlsplit(href)
    g.require(parts.path==root and not (parts.scheme or parts.netloc or parts.fragment),
              "Unexpected events pagination URL.")
    try:
        pairs=parse_qsl(parts.query,keep_blank_values=True,strict_parsing=True,errors="strict")
    except (ValueError,UnicodeError) as exc:
        raise g.CheckFailed("Malformed events pagination query.") from exc
    names=[k for k,_ in pairs]
    g.require(len(names)==len(set(names)) and set(names)<=EVENTS_API_QUERY|{"panel"},
              "Unexpected or duplicate events pagination query parameter.")
    params=dict(pairs)
    g.require(params.get("panel")=="events" and {"offset","limit"}<=params.keys(),
              "Wrong events panel or missing pagination parameters.")
    return g.API+"/datasets/"+str(dataset)+"/events?"+urlencode([(k,v) for k,v in pairs if k!="panel"])

def compare_events_page(c,d,href,actual,result):
    """Require ordered DOM/API identity, preserving the actual comparison."""
    api_path=events_page_api_path(d,href)
    data=g.api_get(c,api_path)
    expected=[r["event"]["id"] for r in data["items"]]
    requested=dict(parse_qsl(urlsplit(api_path).query))
    result.update({"ui_href":href,"api_path":api_path,
                   "actual_event_ids":actual,"expected_event_ids":expected,
                   "offset":data["offset"],"limit":data["limit"],"total":data["total"],
                   "passed":actual==expected and bool(expected)
                       and str(data["offset"])==requested["offset"]
                       and str(data["limit"])==requested["limit"]})
    g.require(result["passed"],"Actual paginated events did not match API.")

def read_matrix(c,h,d,snap,history,result):
    root="/d/"+d; p=g.API+"/datasets/"+d
    iid=snap["focal"]["incident"]["id"]; empty=history[-1]
    html={}
    before=g.api_get(c,g.API+"/settings"),g.api_get(c,p),g.api_get(c,p+"/analysis-runs")["total"]
    for k,u in routes(d,iid).items():
        html[k]=audit_html(c.get(u),k)
    for k,u in fault_cases(d,iid).items():
        html[k]["fault_status"]=error_html(c,u)
    # Read-only empty fixture and impossible detail (no fabricated incident).
    for k,u in routes(empty,"999999").items():
        if k=="settings": continue # Settings follows active selection.
        r=c.get(u)
        if k=="detail":
            g.require(r.status_code==404 and 'id="fault-title"' in r.text,"Empty detail invented record.")
            continue
        g.require(EMPTY[k] in r.text and 'id="analyze"' not in r.text,"Empty/inactive screen contract: "+k)
        audit_html(r,k)
    for k in FILTERABLE:
        r=c.get(root+"/"+k,params={"q":"g56-no-match-7e6c98"})
        g.require(r.status_code==200 and EMPTY[k] in r.text,"Filter no-match not displayed: "+k)
    hd,hi,old,new,_=history
    r=c.get(f"/d/{hd}/incidents/{hi}?revision_id={old}")
    g.require(r.status_code==200 and "Historical revision — commands unavailable." in r.text and 'id="investigation-command"' not in r.text,"Historical command guard.")
    g.require((g.api_get(c,g.API+"/settings"),g.api_get(c,p),g.api_get(c,p+"/analysis-runs")["total"])==before,"GET changed committed state.")
    result["http_screens"]=html
    # Exercise the very same projection against an actual server-rendered
    # Next link and persisted events; this is HTTP preflight, not browser proof.
    first=HTML(c.get(root+"/events"))
    href=next((a["href"] for t,a in first.tags if t=="a"
               and a.get("href","").startswith(root+"/events?")
               and dict(parse_qsl(urlsplit(a["href"]).query)).get("panel")=="events"
               and dict(parse_qsl(urlsplit(a["href"]).query)).get("offset")=="25"),None)
    g.require(href is not None,"Missing rendered events next page in HTTP preflight.")
    page=c.get(href)
    g.require(page.status_code==200,"Events next page HTTP failed.")
    result["http_events_pagination"]={}
    compare_events_page(c,d,href,HTML(page).ids("data-event-id"),result["http_events_pagination"])
    g.require((g.api_get(c,g.API+"/settings"),g.api_get(c,p),g.api_get(c,p+"/analysis-runs")["total"])==before,
              "Events pagination changed committed state.")
    # Exact stable API comparisons from previous accepted gates against this
    # new canonical demo; G54 compare also creates real workflow history.
    result["http_dashboard"]=g52.compare_html(c,d,snap)
    result["http_investigation"],_,_=g53.compare(c,d,snap,history)
    op,params,analytics,historical=g54.compare(c,d,snap,history,h)
    # Avoid dumping every observed chart point into a giant evidence JSON.
    result["http_operational"]={k:v for k,v in op.items() if k!="metric_chart"}
    result["http_operational"]["chart_stream_count"]=len(op["metric_chart"])
    check("Fresh deterministic HTTP: ten screens; ten scoped invalid-query errors; empty/inactive, filter-no-match and historical guards; actual KPI/rows/evidence/series/analytics comparisons.",result)

def focus_enter(a,selector,expected,result,nav=False):
    """Actual focused control + trusted Enter, verified new document and GET."""
    a.call("Page.bringToFront")
    before=a.js("performance.timeOrigin")
    ok=a.js(f"""(()=>{{const e=document.querySelector({json.dumps(selector)});if(!e||!e.getClientRects().length||e.disabled)return false;
        e.scrollIntoView({{block:'center',inline:'nearest',behavior:'instant'}});e.focus({{preventScroll:true}});
        return e===document.activeElement && e.isConnected;}})()""")
    g.require(ok,"Could not focus "+selector)
    n=len(a.requests)
    a.key("Enter",13)
    a.wait(f"performance.timeOrigin!=={before} && location.pathname+location.search==={json.dumps(expected)} && document.readyState==='complete'","Keyboard link destination mismatch: "+expected,60)
    ids={r["request_id"] for r in a.requests[n:] if r["method"]=="GET" and r["url"]==g.ORIGIN+expected}
    g.require(ids and any(r["request_id"] in ids and r["status"]==200 for r in a.responses),"Keyboard navigation missing actual 200: "+expected)
    if nav:
        g.require(a.js(f"document.querySelector('nav a[aria-current=page]')?.getAttribute('href')==={json.dumps(expected)}"),"Active navigation marker wrong.")
    result.setdefault("keyboard_links",[]).append({"selector":selector,"expected":expected,"request_ids":sorted(ids),"before":before,"after":a.js("performance.timeOrigin")})

LAYOUT_JS = """(()=> {
    const r=document.documentElement, visible=e=>e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden',
      rect=e=>{const b=e.getBoundingClientRect();return {tag:e.tagName,id:e.id,cls:String(e.className),left:b.left,right:b.right,width:b.width}};
    const cards=[...document.querySelectorAll('main .card')].filter(visible).map(rect);
    const regions=[...document.querySelectorAll('main .table-scroll,main .inv-table-scroll')].filter(visible).map(e=>({...rect(e),client:e.clientWidth,scroll:e.scrollWidth}));
    const controls=[...document.querySelectorAll('.header-controls button,.header-controls select,main input:not([type=hidden]),main select,main textarea,main button,main a.button')].filter(e=>visible(e)&&!e.closest('.inv-table-scroll,.table-scroll')).map(rect);
    const bad=[...cards,...regions,...controls].filter(x=>x.left< -1||x.right>r.clientWidth+1||x.width<=0);
    const graphs=[...document.querySelectorAll('canvas')].filter(visible).map(e=>{
      const c=window.Chart?.getChart(e);return {label:e.getAttribute('aria-label'),ready:!!c,width:c?.width,frame:e.parentElement.clientWidth,role:e.getAttribute('role')};
    });
    const labels=[...document.querySelectorAll('main input:not([type=hidden]),main select,main textarea,.header-controls select')].filter(visible)
        .filter(e=>!(e.labels?.length||e.getAttribute('aria-label')||e.getAttribute('aria-labelledby'))).map(e=>e.id||e.name||e.tagName);
    const ids=[...document.querySelectorAll('[id]')].map(e=>e.id);
    return {viewport:[innerWidth,innerHeight],client:r.clientWidth,scroll:r.scrollWidth,cards:cards.length,regions,controls:controls.length,bad,graphs,labels,
        duplicateIds:ids.filter((x,i)=>ids.indexOf(x)!==i),
        main:document.querySelectorAll('main').length,h1:document.querySelectorAll('h1').length,
        page:document.body.dataset.page, sidebar:visible(document.querySelector('.sidebar')),toggle:visible(document.querySelector('#nav-toggle')),
        status:document.querySelector('#shell-status')?.getAttribute('role'),alert:document.querySelector('#shell-error')?.getAttribute('role'),
        reducedMotion:getComputedStyle(document.documentElement).scrollBehavior,chartVersion:window.Chart?.version};
})()"""

def assert_layout(info,w,h,expected_page):
    g.require(info["viewport"]==[w,h] and info["scroll"]<=info["client"]+1 and not info["bad"],"Page/card/control overflow: "+str(info["bad"][:6]))
    g.require(info["page"]==expected_page and info["main"]==info["h1"]==1 and info["cards"]>0 and info["status"]=="status" and info["alert"]=="alert","Semantic shell mismatch.")
    g.require(not info["labels"] and not info["duplicateIds"],"Unlabelled controls or duplicate IDs: "+str(info["labels"]+info["duplicateIds"]))
    g.require(info["sidebar"]==(w!=390) and info["toggle"]==(w==390),"Responsive navigation mismatch.")
    g.require(info["chartVersion"]=="4.6.2" and all(x["ready"] and x["label"] and x["role"]=="img" and abs(x["width"]-x["frame"])<=2 for x in info["graphs"]),"Unready/clipped/unlabelled actual chart.")

def shot(a,out,result,name,wh,page,scroll=None):
    w,h=wh
    a.call("Page.bringToFront");a.viewport(w,h)
    a.js("window.scrollTo(0,0)" if not scroll else f"document.querySelector({json.dumps(scroll)}).scrollIntoView({{block:'center',behavior:'instant'}})")
    a.wait("""[...document.querySelectorAll('canvas')].filter(e=>e.getClientRects().length).every(e=>{const c=window.Chart?.getChart(e);return c && Math.abs(c.width-e.parentElement.clientWidth)<=2})""","Actual chart did not resize.",60)
    a.js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
    info=a.js(LAYOUT_JS);result["layouts"][name]=info
    a.screenshot(out/(name+".png"),w,h)
    assert_layout(info,w,h,page)
    return info

def ax_audit(a,result,key):
    nodes=a.call("Accessibility.getFullAXTree")["nodes"]
    active=[x for x in nodes if not x.get("ignored")]
    roles=Counter(x.get("role",{}).get("value","") for x in active)
    interactive={"button","link","combobox","textbox","searchbox","checkbox","spinbutton","DisclosureTriangle"}
    unnamed=[x.get("role",{}).get("value") for x in active if x.get("role",{}).get("value") in interactive and not str(x.get("name",{}).get("value","")).strip()]
    result.setdefault("accessibility",{})[key]={"roles":dict(roles),"unnamed":unnamed}
    g.require(roles["main"]==1 and roles["navigation"]==1 and not unnamed,"Accessibility tree missing landmark or accessible name: "+key+" "+str(unnamed[:8]))

# Sample real text colors; this is not a full WCAG certification.
CONTRAST_JS = """(()=> {
 const rgb=s=>s.match(/[0-9.]+/g)?.map(Number);
 const lum=c=>c.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4})
   .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
 const samples=[],skipped=[];
 for(const e of document.querySelectorAll('h1,h2,.badge,.nav-link[href],.text-link,.button:not(:disabled),.muted,.field-label')) {
   if(!e.getClientRects().length || !e.innerText.trim() || e.closest('[hidden]'))continue;
   const st=getComputedStyle(e);if(st.visibility!=='visible')continue;
   const fg=rgb(st.color);let bg=null;
   for(let p=e;p;p=p.parentElement){const b=getComputedStyle(p),c=rgb(b.backgroundColor);
     if(b.backgroundImage!=='none'||Number(b.opacity)!==1){bg=null;break;}
     if(c&&(c.length===3||c[3]===1)){bg=c;break;}
     if(c&&c.length===4&&c[3]!==0){bg=null;break;}
   }
   if(!fg||!bg||(fg.length===4&&fg[3]!==1)){skipped.push(e.tagName+'.'+e.className);continue;}
   const a=lum(fg),b=lum(bg),ratio=(Math.max(a,b)+.05)/(Math.min(a,b)+.05);
   const large=parseFloat(st.fontSize)>=24||(parseFloat(st.fontSize)>=18.666&&parseInt(st.fontWeight)>=700);
   samples.push({tag:e.tagName,text:e.innerText.trim().slice(0,80),ratio,minimum:large?3:4.5});
 }
 return {count:samples.length,minimum:Math.min(...samples.map(s=>s.ratio)),failures:samples.filter(s=>s.ratio<s.minimum),skipped:skipped.length};
})()"""

def accessibility_styles(a,result,key):
    a.call("Emulation.setEmulatedMedia",features=[{"name":"prefers-reduced-motion","value":"reduce"}])
    try:
        g.require(a.js("matchMedia('(prefers-reduced-motion: reduce)').matches && getComputedStyle(document.documentElement).scrollBehavior==='auto' && getComputedStyle(document.querySelector('main')).animationName==='none' && getComputedStyle(document.querySelector('main')).transitionProperty==='none'"),"Reduced-motion CSS did not apply.")
        info=a.js(CONTRAST_JS)
        result["accessibility"][key]["contrast"]=info
        result["accessibility"][key]["reduced_motion"]=True
        g.require(info["count"]>0 and not info["failures"],"Sampled text contrast below threshold: "+key+" "+str(info["failures"][:5]))
    finally:
        a.call("Emulation.setEmulatedMedia",features=[])

def skip_keyboard(a):
    # Freshly navigated document; actual keyboard Tab then Enter.
    a.key("Tab",9)
    a.wait("document.activeElement?.classList.contains('skip-link')","Keyboard skip link not first focus.")
    g.require(a.js("getComputedStyle(document.activeElement).outlineStyle!=='none'"),"Missing visible keyboard focus.")
    a.key("Enter",13);a.wait("document.activeElement?.id==='workspace'","Skip link cannot focus workspace.")
    a.js("history.replaceState(null,'',location.pathname+location.search)") # clear fragment only, no navigation/write

# G56-B01: a native button needs a complete keyboard sequence. The older
# shared helper deliberately sends only rawKeyDown/keyUp (sufficient for its
# accepted anchor/Escape checks). Do not change the frozen G51--G55 runners.
NATIVE_BUTTON_KEYS = {
    "Enter": {"key":"Enter","code":"Enter","windowsVirtualKeyCode":13,"text":"\r"},
    "Space": {"key":" ","code":"Space","windowsVirtualKeyCode":32,"text":" "},
}

def native_button_key(a,key):
    config=NATIVE_BUTTON_KEYS[key]
    a.call("Input.dispatchKeyEvent",type="keyDown",**config,unmodifiedText=config["text"])
    a.call("Input.dispatchKeyEvent",type="keyUp",**{k:v for k,v in config.items() if k!="text"})

# Passive capture only: never dispatch DOM events, call click(), modify ARIA,
# or open the menu from JS. The separate blank-page probe is not app proof.
TRACE_INSTALL = """(()=> {
 const types=['focusin','keydown','keypress','keyup','click'];
 if(window.__g56KeyObserver) for(const t of types)
   document.removeEventListener(t,window.__g56KeyObserver,true);
 window.__g56KeyTrace=[];
 window.__g56KeyObserver=e=>window.__g56KeyTrace.push({
   type:e.type,key:e.key??null,code:e.code??null,trusted:e.isTrusted,
   target:e.target?.id||e.target?.tagName||null,active:document.activeElement?.id||null,
   detail:e.detail??null,expanded:document.querySelector('#nav-toggle')?.getAttribute('aria-expanded')??null
 });
 for(const t of types)document.addEventListener(t,window.__g56KeyObserver,true);
 return true;
})()"""
TRACE_REMOVE = """(()=>{for(const t of ['focusin','keydown','keypress','keyup','click'])
 document.removeEventListener(t,window.__g56KeyObserver,true);
 delete window.__g56KeyObserver;delete window.__g56KeyTrace;return true;})()"""

def assert_trusted_key_sequence(trace,key,target):
    config=NATIVE_BUTTON_KEYS[key]
    keys=[e for e in trace if e["target"]==target and e["key"]==config["key"] and e["code"]==config["code"]]
    g.require(any(e["type"]=="keydown" and e["trusted"] for e in keys)
              and any(e["type"]=="keyup" and e["trusted"] for e in keys),
              "Missing trusted native "+key+" key events: "+target)

def assert_native_activation(trace,key,target):
    assert_trusted_key_sequence(trace,key,target)
    clicks=[e for e in trace if e["type"]=="click"]
    g.require(len(clicks)==1 and clicks[0]["trusted"] and clicks[0]["target"]==target and clicks[0]["detail"]==0,
              "Missing or duplicate trusted keyboard-generated click: "+target)

def native_keyboard_probe(new_tab,result):
    """Real browser diagnostic on a neutral blank page; never an app acceptance substitute."""
    a=new_tab();a.ws.sock.settimeout(90)
    a.call("Page.bringToFront");a.ready()
    g.require(a.js("location.href==='about:blank'"),"Native diagnostic must be isolated from the application.")
    a.js("""(()=>{const b=document.createElement('button');b.type='button';
      b.id='g56-native-probe';b.textContent='Native keyboard diagnostic';
      document.body.append(b);return true;})()""")
    a.js(TRACE_INSTALL)
    proof=result.setdefault("native_keyboard_probe",{})
    try:
        for mode in ("legacy_raw_enter","native_enter","native_space"):
            entry=proof[mode]={}
            a.js("window.__g56KeyTrace.length=0;document.querySelector('#g56-native-probe').focus()")
            entry["focused"]=a.js("document.hasFocus()&&document.activeElement.id==='g56-native-probe'")
            g.require(entry["focused"],"Blank-page native probe could not focus its button.")
            try:
                if mode=="legacy_raw_enter":
                    a.key("Enter",13)  # diagnostic A: original failing transport
                else:
                    native_button_key(a,"Enter" if mode=="native_enter" else "Space")
                a.js("new Promise(r=>requestAnimationFrame(()=>r(true)))")
            finally:
                entry["trace"]=a.js("window.__g56KeyTrace.slice()")
                entry["trusted_clicks"]=sum(e["type"]=="click" and e["trusted"] and e["target"]=="g56-native-probe" for e in entry["trace"])
            if mode=="legacy_raw_enter":
                assert_trusted_key_sequence(entry["trace"],"Enter","g56-native-probe")
            else:
                assert_native_activation(entry["trace"],"Enter" if mode=="native_enter" else "Space","g56-native-probe")
        proof["legacy_raw_enter_activated"]=proof["legacy_raw_enter"]["trusted_clicks"]==1
        proof["diagnosis"]=("Legacy raw Enter generated no single trusted native click; complete native sequence did."
            if not proof["legacy_raw_enter_activated"] else
            "Both transports activated the isolated button; the original application failure cause remains unconfirmed.")
    finally:
        # The diagnostic tab is not part of application traversal, but it
        # must also remain free of external requests and script errors.
        proof["browser_observation"]={"requests":a.requests,"responses":a.responses,
            "javascript_errors":a.errors,"resource_errors":a.network_errors,
            "loading_failures":a.canceled,"dialogs":a.dialogs}
        original_error=sys.exc_info()[0] is not None
        try:
            a.js(TRACE_REMOVE)
            g.require(all(r["url"]=="about:blank" for r in a.requests) and not a.errors
                      and not a.network_errors and not a.canceled and not a.dialogs,
                      "Unexpected activity in isolated native keyboard diagnostic.")
        except Exception as exc:
            proof["cleanup_or_network_error"]=f"{type(exc).__name__}: {exc}"
            if not original_error:
                raise

MOBILE_STATE = """(()=> {
 const b=document.querySelector('#nav-toggle'),s=document.querySelector('#sidebar');
 const visible=e=>!!e&&e.getClientRects().length>0&&getComputedStyle(e).visibility==='visible';
 const r=b.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,top=document.elementFromPoint(x,y);
 return {viewport:[innerWidth,innerHeight],documentFocused:document.hasFocus(),
   active:document.activeElement?.id||null,activeTag:document.activeElement?.tagName||null,
   nativeButton:b.tagName==='BUTTON'&&b.type==='button',enabled:!b.disabled,
   name:b.getAttribute('aria-label'),controls:b.getAttribute('aria-controls'),
   toggleVisible:visible(b),toggleInView:r.width>0&&r.height>0&&r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,
   toggleUnobscured:b===top||b.contains(top),outline:getComputedStyle(b).outlineStyle,
   expanded:b.getAttribute('aria-expanded'),open:s.classList.contains('is-open'),sidebarVisible:visible(s),
   sidebarDisplay:getComputedStyle(s).display,sidebarLinks:[...s.querySelectorAll('nav a[href]')].filter(visible).length,
   client:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
   scrollY:window.scrollY};
})()"""

def assert_mobile_state(state,expanded,focused=False):
    g.require(state["viewport"]==[390,844] and state["nativeButton"] and state["enabled"]
              and state["name"] and state["controls"]=="sidebar" and state["toggleVisible"],
              "Mobile native button missing or inaccessible.")
    g.require(state["expanded"]==str(expanded).lower() and state["open"]==expanded
              and state["sidebarVisible"]==expanded and (state["sidebarLinks"]>0 if expanded else state["sidebarLinks"]==0)
              and state["scroll"]<=state["client"]+1,"Mobile menu actual/ARIA/visibility mismatch.")
    if focused:
        g.require(state["documentFocused"] and state["active"]=="nav-toggle"
                  and state["toggleInView"] and state["toggleUnobscured"] and state["outline"]!="none",
                  "Mobile menu button did not receive visible, unobscured keyboard focus.")

def mobile_keyboard(a,out,result,page):
    """Test keyboard reachability, Enter, Space and Escape on the shared real application shell."""
    log=result.setdefault("mobile_keyboard",{}).setdefault(page,{"steps":[],"passed":False})
    a.call("Page.bringToFront")
    a.viewport(390,844)
    a.js("window.scrollTo(0,0)")
    a.js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
    a.js(TRACE_INSTALL)

    def snapshot(label):
        entry={"step":label,"state":a.js(MOBILE_STATE),"trace":a.js("window.__g56KeyTrace.slice()")}
        log["steps"].append(entry)
        return entry

    try:
        assert_mobile_state(snapshot("initial")["state"],False)
        # The mobile toggle immediately follows the skip link in real DOM
        # order. Focus the known starting link, then reach the menu by Tab,
        # rather than assuming an unchecked JS focus() succeeded.
        g.require(a.js("""(()=>{const e=document.querySelector('.skip-link');e.focus();
          return document.hasFocus()&&document.activeElement===e;})()"""),"Could not focus skip link before mobile Tab.")
        a.key("Tab",9)
        a.wait("document.activeElement.id==='nav-toggle'","Mobile Tab did not reach the menu button.")
        focused=snapshot("tab-focus")
        assert_mobile_state(focused["state"],False,focused=True)
        g.require(any(e["type"]=="keydown" and e["key"]=="Tab" and e["trusted"] for e in focused["trace"]),
                  "Mobile focus was not reached with actual Tab.")
        if page=="dashboard":
            # Differential on the exact real app control with proven focus.
            # This is diagnostic A only: the legacy transport is not a valid
            # acceptance substitute. Regardless of A, both complete native
            # activation checks below are mandatory on every screen.
            a.js("window.__g56KeyTrace.length=0")
            a.key("Enter",13)
            a.js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
            old=snapshot("legacy-raw-enter-diagnostic")
            assert_trusted_key_sequence(old["trace"],"Enter","nav-toggle")
            clicks=[e for e in old["trace"] if e["type"]=="click"]
            log["legacy_raw_enter_activated"]=bool(clicks)
            if clicks:
                assert_native_activation(old["trace"],"Enter","nav-toggle")
                assert_mobile_state(old["state"],True)
                a.key("Escape",27)
                a.wait("document.querySelector('#nav-toggle').getAttribute('aria-expanded')==='false' && document.activeElement.id==='nav-toggle'","Legacy diagnostic menu did not close.")
                assert_mobile_state(snapshot("legacy-diagnostic-closed")["state"],False,focused=True)
            else:
                assert_mobile_state(old["state"],False,focused=True)
        for key in ("Enter","Space"):
            a.js("window.__g56KeyTrace.length=0")
            assert_mobile_state(snapshot(key+"-before")["state"],False,focused=True)
            native_button_key(a,key)
            a.wait("document.querySelector('#nav-toggle').getAttribute('aria-expanded')==='true' && document.querySelector('#sidebar').classList.contains('is-open') && getComputedStyle(document.querySelector('#sidebar')).display!=='none'","Mobile keyboard toggle failed ("+key+").")
            opened=snapshot(key+"-opened")
            assert_native_activation(opened["trace"],key,"nav-toggle")
            assert_mobile_state(opened["state"],True)
            if key=="Enter":
                name=page+"-mobile-menu-open.png"
                a.screenshot(out/name,390,844)
                opened["screenshot"]=name
            # Move focus into the genuine visible menu, then Escape must
            # close it and restore focus to the toggle, not merely leave
            # focus there from the initial button activation.
            g.require(a.js("""(()=>{const e=document.querySelector('#sidebar nav a[href]');
              if(!e||!e.getClientRects().length)return false;e.focus();
              return document.activeElement===e;})()"""),"Could not focus an open mobile navigation link.")
            a.js("window.__g56KeyTrace.length=0")
            snapshot(key+"-escape-before")
            a.key("Escape",27)
            a.wait("document.querySelector('#nav-toggle').getAttribute('aria-expanded')==='false' && !document.querySelector('#sidebar').classList.contains('is-open') && document.activeElement.id==='nav-toggle' && getComputedStyle(document.querySelector('#sidebar')).display==='none'","Mobile Escape/focus restoration failed ("+key+").")
            closed=snapshot(key+"-closed")
            assert_mobile_state(closed["state"],False,focused=True)
            g.require(any(e["type"]=="keydown" and e["key"]=="Escape" and e["trusted"] for e in closed["trace"]),
                      "Mobile Escape lacked an actual trusted key event.")
        if page=="dashboard":
            log["diagnosis"]=("Reproduced legacy raw Enter with focused real menu button: no click or expansion; complete native Enter and Space succeeded."
                if not log["legacy_raw_enter_activated"] else
                "Legacy raw Enter also activated after proven focus; original failure was not reproduced, so exact historical cause remains unconfirmed.")
        log["passed"]=True
    except Exception:
        # Preserve original failure and last browser state even if the
        # diagnostic screenshot itself is unavailable.
        try:
            failed=snapshot("failure")
            name=page+"-mobile-menu-failure.png"
            a.screenshot(out/name,390,844)
            failed["screenshot"]=name
        except Exception as exc:
            log["diagnostic_error"]=f"{type(exc).__name__}: {exc}"
        raise
    finally:
        original_error=sys.exc_info()[0] is not None
        try:
            a.js(TRACE_REMOVE)
        except Exception as exc:
            log["observer_cleanup_error"]=f"{type(exc).__name__}: {exc}"
            log["passed"]=False
            if not original_error:
                raise

def check_live_dom(c,a,d,snap,key):
    p=g.API+"/datasets/"+d
    if key=="dashboard":
        values=a.js("[...document.querySelectorAll('.dashboard-kpis .kpi-value')].map(e=>e.dataset.value===''?null:Number(e.dataset.value))")
        expected=[float(snap["active_count"])]+[snap["metrics"][k]["current"]["value"] for k in ("error_rate","response_time","cpu_usage")]
        g.require(values==expected,"Dashboard KPIs differ from exact API.")
        actual=a.js("Object.fromEntries(Chart.getChart(document.querySelector('#dashboard-chart')).data.datasets.flatMap(s=>s.data.map(p=>[p.id,[p.at,p.y]])))")
        g.require(actual==g52.expected_points(snap),"Live chart does not match API.")
    elif key in ("incidents","events","logs","deployments","services"):
        attr="data-incident-id" if key=="incidents" else "data-service-id" if key=="services" else "data-event-id"
        actual=a.js(f"[...document.querySelectorAll('tr[{attr}]')].map(e=>e.getAttribute('{attr}'))")
        expected=g.api_get(c,p+"/"+key+"?limit=25")["items"]
        expected=[x["incident"]["id"] if key=="incidents" else x["id"] if key=="services" else x["event"]["id"] for x in expected]
        g.require(actual==expected,"Live API row parity: "+key)
    elif key=="detail":
        f=snap["focal"]
        for attr,expected in (("data-hypothesis-id",f["hypotheses"]),("data-recommendation-id",f["recommendations"])):
            g.require(a.js(f"[...document.querySelectorAll('[{attr}]')].map(e=>e.getAttribute('{attr}'))")==[r["id"] for r in expected],"Live incident evidence parity.")
    elif key=="metrics":
        actual=a.js("""Object.fromEntries([...document.querySelectorAll('canvas[data-op-metric]')].flatMap(e=>Chart.getChart(e).data.datasets[0].data.map(p=>[p.id,[p.utc,p.y,p.point.baseline,p.markers]])))""")
        params=a.js("Object.fromEntries([...new FormData(document.querySelector('#investigation-filter'))].filter(([k,v])=>v!==''&&['service_id','metric_definition_id','from','to'].includes(k)))")
        # The locked series transport requires one service; default Metrics
        # displays all services, so combine independently fetched scoped series.
        services=[params["service_id"]] if "service_id" in params else [r["id"] for r in g.api_get(c,p+"/services")["items"]]
        expected={}
        for service in services:
            series=g.api_get(c,p+"/metrics/series?"+urlencode({**params,"service_id":service}))
            expected.update({x["event_id"]:[x["event_at"],x["value"],x["baseline_value"],[m["id"] for m in x["detector_markers"]]] for st in series["series"] for x in st["points"]})
        g.require(actual==expected and bool(actual),"Actual metric chart point/API parity.")
        rows=g.api_get(c,p+"/metrics/observations?"+urlencode({**params,"limit":25}))["items"]
        g.require(a.js("[...document.querySelectorAll('tr[data-event-id]')].map(e=>e.dataset.eventId)")==[r["event"]["id"] for r in rows],"Actual metric observations/API parity.")
    elif key=="analytics":
        chart=a.js("""(()=>{const e=document.querySelector('canvas[data-op-trend]');const c=Chart.getChart(e);return {model:JSON.parse(e.dataset.opTrend),labels:c.data.labels,opened:c.data.datasets[0].data,resolved:c.data.datasets[1].data}})()""")
        g.require(all(chart[k]==[r[{"labels":"label","opened":"opened","resolved":"resolved"}[k]] for r in chart["model"]] for k in ("labels","opened","resolved")),"Actual trend chart differs from authoritative rendered model.")
        params=a.js("Object.fromEntries([...new FormData(document.querySelector('#investigation-filter'))].filter(([k,v])=>v!==''&&['service_id','record_from','record_to','from','to'].includes(k)))")
        g.require("record_from" in params and "record_to" in params,"Missing pinned analytics record range.")
        expected=g.api_get(c,p+"/analytics?"+urlencode(params))["trend"]
        g.require(list(zip(chart["labels"],chart["opened"],chart["resolved"]))==[(x["from"],int(x["opened"]) if x["opened"] is not None else None,int(x["resolved"]) if x["resolved"] is not None else None) for x in expected],"Actual analytics chart/API parity.")
    elif key=="settings":
        a.wait("!!document.querySelector('#reset-demo button') && !document.querySelector('#reset-demo button').disabled","Demo controls not ready.",60)
        g.require(a.js("document.body.innerText.includes('Scenario operations_incident_v1') && document.body.innerText.includes('37448')"),"Demo provenance/count missing.")

def browser(c,h,new_tab,out,result):
    a=new_tab(); a.ws.sock.settimeout(90)
    b=None
    try:
        a.viewport(1672,941);a.go("/")
        g.require(a.js("[...document.querySelectorAll('.kpi-value')].length===4 && [...document.querySelectorAll('.kpi-value')].every(e=>e.textContent==='—') && !document.querySelector('#analyze')"),"Unselected browser KPIs.")
        skip_keyboard(a);shot(a,out,result,"unselected-dashboard",(1672,941),"dashboard")
        g55.nav(a,"/settings",result)
        shot(a,out,result,"unselected-settings",(390,844),"settings")
        d,snap,history=fixture(c,h)
        i=snap["focal"]["incident"]["id"]; root="/d/"+d; p=g.API+"/datasets/"+d
        result["fixture"]={"dataset":d,"incident":i,"events":g.api_get(c,p)["event_count"],"active":snap["active_count"]}
        before=(g.api_get(c,g.API+"/settings"),g.api_get(c,p),g.api_get(c,p+"/analysis-runs")["total"])
        # Start again at selected dashboard. This is fixture setup through API,
        # not a claim that this browser created the demo; G55 proved that flow.
        a.viewport(1672,941);a.go(root+"/dashboard")
        paths=routes(d,i)
        for k,u in paths.items():
            a.viewport(1672,941)
            if k=="detail":
                focus_enter(a,f'a[href={json.dumps(u)}]',u,result)
            elif k!="dashboard":
                g55.nav(a,u,result)
            a.ready()
            skip_keyboard(a)
            ax_audit(a,result,k);accessibility_styles(a,result,k);check_live_dom(c,a,d,snap,k)
            for wh in WIDTHS:
                shot(a,out,result,k+"-"+str(wh[0]),wh,k)
            if k=="dashboard":
                shot(a,out,result,"dashboard-lower-1920",(1920,1080),k,".dashboard-bottom")
            # G56-B01: real native button activation and independently
            # evidenced focus/ARIA/display/Escape on every screen.
            mobile_keyboard(a,out,result,k)
            check("Actual "+k+": four responsive viewports, shared keyboard skip/focus, semantic AX roles/labels, mobile keyboard toggle.",result)
        g.require((g.api_get(c,g.API+"/settings"),g.api_get(c,p),g.api_get(c,p+"/analysis-runs")["total"])==before,"Current screen traversal changed committed state.")
        check("All ten real screens; API facts and actual dashboard chart; GET-only traversal.",result)
        # Shared error rendering on each of the ten routes; distinct actual 422,
        # no fake empty result; keyboard refresh replays the same invalid GET.
        a.viewport(1024,768)
        for k,u in fault_cases(d,i).items():
            a.go(u)
            g.require(a.js("!!document.querySelector('#fault-title') && document.body.innerText.includes('Request:') && !document.querySelector('#analyze')"),"Error page missing scoped failure: "+k)
            shot(a,out,result,"fault-"+k,(1024,768),"error")
        a.go(root+"/logs")
        a.js("document.querySelector('#investigation-filter input[name=q]').focus()")
        a.call("Input.insertText",text="g56-no-match-7e6c98")
        g.require(a.js("document.querySelector('#investigation-filter input[name=q]').value==='g56-no-match-7e6c98'"),"Real filter input missing.")
        g.require(a.js("""(()=>{const e=document.querySelector('#investigation-filter button[type=submit]');
          if(!e||e.disabled||!e.getClientRects().length)return false;e.focus();
          return document.hasFocus()&&document.activeElement===e;})()"""),"Filter submit button could not receive focus.")
        native_button_key(a,"Enter")
        a.wait("new URLSearchParams(location.search).get('q')==='g56-no-match-7e6c98' && document.readyState==='complete' && document.body.innerText.includes('No recorded logs match this scope')","Keyboard filter/no-match failed.")
        filtered=a.js("location.pathname+location.search")
        shot(a,out,result,"no-matching-logs",(390,844),"logs")
        focus_enter(a,f'#investigation-filter a[href={json.dumps(root+"/logs")}]',root+"/logs",result)
        a.js("history.back()")
        a.wait(f"location.pathname+location.search==={json.dumps(filtered)} && document.readyState==='complete' && document.body.innerText.includes('No recorded logs match this scope')","Browser Back did not restore filter.")
        a.js("history.forward()")
        a.wait(f"location.pathname+location.search==={json.dumps(root+'/logs')} && document.readyState==='complete'","Browser Forward did not restore cleared view.")
        a.viewport(1024,768)
        a.go(root+"/events")
        next_url=a.js("[...document.querySelectorAll('.inv-pagination a')].find(e=>e.textContent.trim()==='Next')?.getAttribute('href')")
        g.require(next_url and next_url.startswith(root+"/events?"),"Missing actual events next page.")
        focus_enter(a,f'.inv-pagination a[href={json.dumps(next_url)}]',next_url,result)
        result["events_pagination"]={}
        compare_events_page(c,d,next_url,a.js("[...document.querySelectorAll('tr[data-event-id]')].map(e=>e.dataset.eventId)"),result["events_pagination"])
        check("Real keyboard filter/clear, browser history, and events next page/API parity.",result)
        a.viewport(1024,768)
        # Active empty dataset, with no data fabricated. Detail must be a fault.
        empty=history[-1]; g.select_api(c,h,empty)
        for k,u in routes(empty,"999999").items():
            a.go(u)
            if k=="detail":
                g.require(a.js("!!document.querySelector('#fault-title')"),"Empty detail invented record")
                shot(a,out,result,"empty-detail-error",(1024,768),"error")
            else:
                g.require(a.js(f"document.body.innerText.includes({json.dumps(EMPTY[k])})"),"Empty screen state wrong: "+k)
                if k=="dashboard":
                    g.require(a.js("[...document.querySelectorAll('.dashboard-kpis .kpi-value')].map(e=>e.dataset.value).join(',')==='0,,,' && !document.querySelector('#dashboard-chart')"),"Empty dataset fabricates chart/KPIs.")
                shot(a,out,result,"empty-"+k,(1024,768),k)
        # Current and exact historical detail; inline resolution confirmation
        # (no modal in the implemented design); dismiss by changing action.
        hd,hi,old,new,_=history;g.select_api(c,h,hd)
        a.go(f"/d/{hd}/incidents/{hi}?revision_id={old}")
        g.require(a.js("!document.querySelector('#investigation-command') && !document.querySelector('#analyze')"),"Historical view exposed mutation.")
        shot(a,out,result,"historical-detail",(1024,768),"detail")
        a.go(f"/d/{hd}/incidents/{hi}")
        if a.js("!!document.querySelector('#incident-action option[value=resolve]')"):
            a.choose("#incident-action","resolve")
            g.require(a.js("!document.querySelector('#resolution-confirmation').hidden && document.querySelector('#incident-command-submit').disabled && document.querySelector('#incident-note').required"),"Resolve guard missing.")
            shot(a,out,result,"resolution-guard",(1024,768),"detail","#investigation-command")
            a.choose("#incident-action","")
            g.require(a.js("document.querySelector('#resolution-confirmation').hidden && document.querySelector('#incident-command-submit').disabled"),"Resolution cancellation not safe.")
        else:
            raise g.CheckFailed("Current historical fixture has no resolution action to verify.")
        # Actual new telemetry produces a fresh admitted run. Delay only
        # executing real analysis in the isolated harness, as G51 does.
        g.push(c,h,hd,"g56-loading",[g.fault(-3)])
        a.go(f"/d/{hd}/dashboard")
        previous=a.js("performance.timeOrigin")
        a.click("#analyze")
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Queued' && document.querySelector('#analyze').disabled","Real queued indicator missing.",60)
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Running' && document.querySelector('#analyze').disabled","Real running indicator missing.",60)
        shot(a,out,result,"analysis-running",(1672,941),"dashboard")
        b=new_tab();b.ws.sock.settimeout(90);b.viewport(1024,768);b.go(f"/d/{hd}/incidents")
        # A second route may observe the run already complete on slow systems.
        # Preserve its actual state instead of asserting it stayed artificially running.
        cross=b.js("({state:document.querySelector('#run-state')?.textContent.trim(),disabled:document.querySelector('#analyze')?.disabled})")
        g.require(cross["state"] in ("Queued","Running","Succeeded") and (cross["state"]=="Succeeded" or cross["disabled"]),"Cross-screen run indicator wrong.")
        result["cross_screen_run"]=cross
        run,states=g.wait_run(c,hd,180)
        a.wait(f"performance.timeOrigin!=={previous} && document.readyState==='complete' && document.querySelector('#run-state')?.textContent.trim()==='Succeeded' && !document.querySelector('#analyze').disabled","Committed run not rendered.",120)
        result["loading"]={"observed_browser":["queued","running","succeeded"],"terminal_run_id":run["id"],"api_poll_states":states}
        shot(a,out,result,"analysis-succeeded",(1672,941),"dashboard")
        check("Actual scoped error and empty pages, historical read-only, resolution confirmation/cancel and real queued/running/committed run.",result)
        # No other browser mutation is authorized in this gate-wide read pass.
        tabs=[a,b]; [z.js("document.readyState") for z in tabs]
        requests=[r for z in tabs for r in z.requests]; responses=[r for z in tabs for r in z.responses]
        g.require(all(x["url"].startswith(g.ORIGIN+"/") for x in requests),"Unexpected external browser request.")
        writes=[x for x in requests if x["method"]!="GET"]
        g.require(len(writes)==1 and writes[0]["method"]=="POST" and writes[0]["url"]==g.ORIGIN+g.API+"/datasets/"+hd+"/analysis-runs","Unexpected browser write.")
        g.require(all(x["cache_control"]=="no-store" and "frame-ancestors 'none'" in (x["csp"] or "") for x in responses),"Missing response security.")
        allowed={g.ORIGIN+u for u in fault_cases(d,i).values()}|{g.ORIGIN+"/favicon.ico",g.ORIGIN+f"/d/{empty}/incidents/999999"}
        g.require(all(x["status"]<400 or (x["url"] in allowed and x["status"] in (404,422)) for x in responses),"Unexpected HTTP error.")
        g.require(not any(z.errors or z.dialogs for z in tabs),"Unexpected browser JS error/dialog.")
        g.require(all(x["canceled"] or x["error"]=="net::ERR_ABORTED" for z in tabs for x in z.canceled),"Unexpected browser load failure.")
        g.require(all(x["url"] in allowed or (not x["url"] and any(code in x["text"] for code in ("404","422"))) for z in tabs for x in z.network_errors),"Unexpected resource log error.")
        check("Local-only network, precisely one explicit analysis write, CSP/no-store, zero unexpected script errors.",result)
    finally:
        result["browser_observation"]=[{"requests":z.requests,"responses":z.responses,"javascript_errors":z.errors,
            "resource_errors":z.network_errors,"loading_failures":z.canceled,"dialogs":z.dialogs} for z in (a,b) if z is not None]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--preflight-only",action="store_true");parser.add_argument("--output",type=Path);args=parser.parse_args()
    out=(args.output or ROOT.parent/("G56-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    g.require(not out.exists(),"Choose a new evidence directory.");out.mkdir(parents=True)
    before=g.protected_hashes(); result={"gate":"G56-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before,"features":FEATURES}
    code=1
    try:
        result["environment"]=g.environment_details()
        g.require(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Use approved Python 3.12 and pins.")
        result["prior_accepted_browser_evidence"]=prior_evidence()
        with tempfile.TemporaryDirectory(prefix="opsintel-g56-") as t:
            tmp=Path(t)
            with g.test_server(tmp) as (c,h):
                result["unselected_http"]=no_dataset(c)
                if args.preflight_only:
                    d,snap,history=fixture(c,h)
                    read_matrix(c,h,d,snap,history,result)
                else:
                    result["status"]="BROWSER_BLOCKED_OR_FAILED"
                    with g.launch_browser(g.browser_path(args.browser),tmp) as (new_tab,info):
                        result["browser"]=info
                        native_keyboard_probe(new_tab,result)
                        browser(c,h,new_tab,out,result)
        result["status"]="PREFLIGHT_PASSED_BROWSER_NOT_RUN" if args.preflight_only else "BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
        code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}";print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes();result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]:result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G56-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        print("Status:",result["status"]);print("Evidence ZIP:",shutil.make_archive(str(out),"zip",root_dir=out))
        print("Do not approve G5.6 or G5 without real browser and visual review. Do not start G6.")
    return code
if __name__=="__main__":raise SystemExit(main())
