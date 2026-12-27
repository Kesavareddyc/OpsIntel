/* Dependency-free Node test of shared shell handlers. This is not browser E2E. */
const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../app/static/js/shell.js"),"utf8");

function harness(options={}) {
  const events=[], calls=[], navigations=[], timers=[];
  const elements={};
  const scope={active:"1",dataset:"1",settingsRevision:"2",inputRevision:"7",page:"dashboard",runId:"",...options.scope};
  function element(id) {
    const handlers={};
    let set=new Set();
    const el={id,handlers,hidden:false,disabled:false,dataset:{},value:"",options:[],selectedOptions:[],
      textContent:"",addEventListener:(name,fn)=>handlers[name]=fn,
      classList:{contains:k=>set.has(k),remove:k=>set.delete(k),toggle:k=>set.has(k)?(set.delete(k),false):(set.add(k),true)},
      setAttribute:(key,val)=>el[key]=val,focus:()=>{el.focused=true},
      append:x=>el.options.push(x)};
    elements[id]=el;
    return el;
  }
  for (const id of ["shell-status","shell-error","shell-error-text","dataset-select","dataset-apply","dataset-form","range-select","refresh","retry-refresh","nav-toggle","sidebar","run-state","run-description","analyze"]) element(id);
  elements["dataset-select"].value=scope.active;
  if(options.more){element("dataset-more").dataset.offset="100";elements["dataset-select"].options=[{value:"1"}]}
  if(options.noAnalyze) delete elements.analyze;
  if(options.command) {
    element("investigation-command").dataset={incident:"9007199254740993",version:"2",revision:"9007199254740995"};
    for(const id of ["incident-action","incident-note","incident-confirm","resolution-confirmation","incident-command-submit"]) element(id);
  }
  if(options.start) element("dashboard-start").dataset={incident:"9007199254740993",version:"1",revision:"9007199254740995"};
  if(options.serviceFilter) { const form=element("dashboard-service-form"); element("dashboard-service").closest=()=>form; }
  const windowEvents={}, documentEvents={};
  const window={location:{href:"http://127.0.0.1:8000/d/1/dashboard?service_id=4",assign:url=>navigations.push(url),reload:()=>navigations.push("reload")},
    crypto:{randomUUID:()=>"test-command-key"},addEventListener:(n,fn)=>windowEvents[n]=fn,setTimeout:fn=>{timers.push(fn);return timers.length-1},
    clearTimeout:i=>{timers[i]=null}};
  const document={body:{dataset:scope},getElementById:id=>elements[id]||null,querySelector:()=>({content:"test-only-token"}),createElement:tag=>({tag}),addEventListener:(n,fn)=>documentEvents[n]=fn};
  const fetch=async(path,opts)=>{
    calls.push({path,opts});
    if(!options.response) throw new Error("unexpected fetch");
    return options.response(path,opts);
  };
  vm.runInNewContext(source,{document,window,fetch,AbortController,URL});
  return {elements,scope,calls,navigations,timers,windowEvents,documentEvents,
    dispatch:async(id,event,extra={})=>elements[id].handlers[event]({preventDefault(){events.push("preventDefault")},...extra})};
}
const ok=(data)=>({ok:true,json:async()=>({data})});
const bad=(code,message)=>({ok:false,json:async()=>({error:{code,message},meta:{request_id:"request-test"}})});

test("dataset CAS mutation is explicit, same-origin and canonical",async()=>{
  const h=harness({response:()=>ok({active_dataset_id:"9007199254740993"})});
  const e=h.elements;
  assert.equal(e["dataset-apply"].disabled,true);
  e["dataset-select"].value="9007199254740993";
  await h.dispatch("dataset-select","change");
  assert.equal(h.calls.length,0);assert.equal(e["dataset-apply"].disabled,false);
  await h.dispatch("dataset-form","submit");
  assert.equal(h.calls[0].path,"/api/v1/settings");
  assert.equal(h.calls[0].opts.method,"PATCH");
  assert.equal(h.calls[0].opts.credentials,"same-origin");
  assert.equal(h.calls[0].opts.headers["X-OpsIntel-CSRF"],"test-only-token");
  assert.deepEqual(JSON.parse(h.calls[0].opts.body),{active_dataset_id:"9007199254740993",expected_revision:"2"});
  assert.deepEqual(h.navigations,["/d/9007199254740993/dashboard"]);
});

test("stale selection remains uncommitted; no replay or navigation",async()=>{
  const h=harness({response:()=>bad("settings_conflict","Selection changed")});
  h.elements["dataset-select"].value="2";
  await h.dispatch("dataset-form","submit");
  assert.equal(h.calls.length,1);
  assert.equal(h.elements["dataset-apply"].disabled,true);
  assert.match(h.elements["shell-error-text"].textContent,/Selection changed.*request-test/);
  assert.deepEqual(h.navigations,[]);
});

test("range navigation preserves exact UTC microseconds; refresh is GET navigation",async()=>{
  const h=harness();
  h.elements["range-select"].selectedOptions=[{dataset:{from:"2026-01-15T12:00:00.000001Z",to:"2026-01-15T13:00:00.000001Z"}}];
  await h.dispatch("range-select","change");
  const u=new URL(h.navigations[0],"http://127.0.0.1:8000");
  assert.equal(u.searchParams.get("from"),"2026-01-15T12:00:00.000001Z");
  assert.equal(u.searchParams.get("to"),"2026-01-15T13:00:00.000001Z");
  assert.equal(u.searchParams.get("service_id"),"4");
  await h.dispatch("refresh","click");
  assert.equal(h.navigations[1],"reload");assert.equal(h.calls.length,0);
});

test("explicit analysis admits one run, polls scoped GET, keeps selector usable",async()=>{
  const h=harness({response:(url,opts)=>opts.method==="POST"?ok({run_id:"19",dataset_id:"1",status:"queued"}):ok({id:"19",input_revision:"7",service_id:null,status:"succeeded"})});
  await h.dispatch("analyze","click");
  assert.equal(h.calls[0].path,"/api/v1/datasets/1/analysis-runs");
  assert.deepEqual(JSON.parse(h.calls[0].opts.body),{expected_input_revision:"7"});
  assert.equal(h.elements.analyze.disabled,true);
  assert.equal(h.elements["dataset-select"].disabled,false);
  await h.dispatch("analyze","click");
  assert.equal(h.calls.length,1);
  await h.timers[0]();
  assert.equal(h.calls[1].path,"/api/v1/datasets/1/analysis-runs/19");
  assert.equal(h.calls[1].opts.method,"GET");
  assert.equal(h.calls[1].opts.headers["X-OpsIntel-CSRF"],undefined);
  assert.deepEqual(h.navigations,["reload"]);
});

test("page departure aborts scope and clears scheduled polls",async()=>{
  const h=harness({scope:{runId:"19"}});
  assert.equal(h.timers.length,1);
  h.windowEvents.pagehide();
  assert.equal(h.timers[0],null);
  assert.equal(h.calls.length,0);
  h.windowEvents.pageshow({persisted:true});
  assert.deepEqual(h.navigations,["reload"]);
});

test("dataset pagination inserts literal text and excludes duplicates",async()=>{
  const h=harness({more:true,response:()=>ok({items:[{id:"1",name:"dup",kind:"demo"},{id:"2",name:"<img src=x onerror=evil()>",kind:"imported"}],has_more:false})});
  await h.dispatch("dataset-more","click");
  const e=h.elements["dataset-select"];
  assert.equal(e.options.length,2);
  assert.equal(e.options[1].textContent,"<img src=x onerror=evil()> · Imported");
  assert.equal(h.elements["dataset-more"].hidden,true);
  assert.equal(h.calls[0].opts.method,"GET");
});

test("mobile navigation exposes expanded state and Escape restores focus",async()=>{
  const h=harness({noAnalyze:true});
  await h.dispatch("nav-toggle","click");
  assert.equal(h.elements["nav-toggle"]["aria-expanded"],"true");
  assert.equal(h.elements.sidebar.classList.contains("is-open"),true);
  h.documentEvents.keydown({key:"Escape"});
  assert.equal(h.elements["nav-toggle"]["aria-expanded"],"false");
  assert.equal(h.elements["nav-toggle"].focused,true);
});

test("dashboard start sends exact displayed CAS fields and single explicit POST",async()=>{
  const h=harness({start:true,response:()=>ok({})});
  assert.equal(h.calls.length,0);
  await h.dispatch("dashboard-start","click");
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0].path,"/api/v1/datasets/1/incidents/9007199254740993/commands");
  assert.equal(h.calls[0].opts.method,"POST");
  assert.equal(h.calls[0].opts.headers["X-OpsIntel-CSRF"],"test-only-token");
  assert.deepEqual(JSON.parse(h.calls[0].opts.body),{action:"start",command_key:"test-command-key",expected_lifecycle_version:"1",observed_revision_id:"9007199254740995",note:null});
  assert.deepEqual(h.navigations,["reload"]);
});
test("dashboard start stale error stays disabled and never retries",async()=>{
  const h=harness({start:true,response:()=>bad("stale_lifecycle","Incident changed")});
  await h.dispatch("dashboard-start","click");
  assert.equal(h.elements["dashboard-start"].disabled,true);
  assert.match(h.elements["shell-error-text"].textContent,/Incident changed/);
  await h.dispatch("dashboard-start","click");
  assert.equal(h.calls.length,1);
  assert.deepEqual(h.navigations,[]);
});
test("dashboard start refuses inactive scope; service filter only navigates",async()=>{
  const h=harness({start:true,serviceFilter:true,scope:{active:"2"}});
  await h.dispatch("dashboard-start","click");
  h.elements["dashboard-service"].value="9007199254740993";
  await h.dispatch("dashboard-service-form","submit");
  assert.equal(h.calls.length,0);
  assert.equal(h.navigations[0],"/d/1/dashboard?service_id=9007199254740993");
  h.elements["dashboard-service"].value="";
  await h.dispatch("dashboard-service-form","submit");
  assert.equal(h.navigations[1],"/d/1/dashboard");
});

test("G5.3 resolve requires explicit action, nonblank note and confirmation; CAS identities stay strings",async()=>{
  const h=harness({command:true,response:()=>ok({})});
  const e=h.elements;
  assert.equal(e["incident-command-submit"].disabled,true);
  e["incident-action"].value="resolve";
  await h.dispatch("incident-action","change");
  assert.equal(e["resolution-confirmation"].hidden,false);
  await h.dispatch("investigation-command","submit");
  assert.equal(h.calls.length,0);
  e["incident-note"].value=" reviewed ";
  await h.dispatch("incident-note","input");
  assert.equal(e["incident-command-submit"].disabled,true);
  e["incident-confirm"].checked=true;
  await h.dispatch("incident-confirm","change");
  assert.equal(e["incident-command-submit"].disabled,false);
  await h.dispatch("investigation-command","submit");
  assert.equal(h.calls.length,1);
  assert.equal(h.calls[0].path,"/api/v1/datasets/1/incidents/9007199254740993/commands");
  assert.deepEqual(JSON.parse(h.calls[0].opts.body),{action:"resolve",command_key:"test-command-key",expected_lifecycle_version:"2",observed_revision_id:"9007199254740995",note:"reviewed"});
  assert.equal(h.calls[0].opts.headers["X-OpsIntel-CSRF"],"test-only-token");
  assert.deepEqual(h.navigations,["reload"]);
});

test("G5.3 stale command blocks all subsequent actions until a fresh read",async()=>{
  const h=harness({command:true,response:()=>bad("stale_investigation_revision","Revision changed")});
  h.elements["incident-action"].value="acknowledge";
  await h.dispatch("incident-action","change");
  await h.dispatch("investigation-command","submit");
  assert.equal(h.calls.length,1);
  assert.equal(h.elements["incident-command-submit"].disabled,true);
  assert.equal(h.elements["incident-action"].disabled,true);
  await h.dispatch("investigation-command","submit");
  assert.equal(h.calls.length,1);
  assert.match(h.elements["shell-error-text"].textContent,/Revision changed/);
  assert.deepEqual(h.navigations,[]);
});

test("G5.3 inactive dataset guard refuses even a fabricated visible command",async()=>{
  const h=harness({command:true,scope:{active:"2"}});
  h.elements["incident-action"].value="start";
  await h.dispatch("incident-action","change");
  await h.dispatch("investigation-command","submit");
  assert.equal(h.calls.length,0);
});
