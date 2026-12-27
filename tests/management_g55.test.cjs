const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const code = fs.readFileSync("app/static/js/management.js", "utf8");
const tick = () => new Promise(r=>setImmediate(r));
class Element {
  constructor(id) { this.id=id; this.dataset={}; this.value=""; this.hidden=false; this.disabled=false; this.children=[]; this.handlers={}; this.files=[]; this.elements=[]; }
  addEventListener(k,fn) {this.handlers[k]=fn;}
  append(...els){this.children.push(...els);}
  replaceChildren(...els){this.children=els;}
  scrollIntoView(){}
  reportValidity(){return true;}
  emit(k,event={}) {return this.handlers[k]({preventDefault(){},...event});}
}
async function harness(respond, storage = new Map()) {
  const ids=["management","management-result","management-result-title","management-result-text","management-result-detail","management-refresh","management-retry","import-form","import-format","import-file","import-json","csv-source","csv-key","csv-source-label","csv-key-label","paste-label","file-label","use-json-template","copy-csv-template","json-template","csv-template"];
  const elements=Object.fromEntries(ids.map(id=>[id,new Element(id)]));
  const $=id=>elements[id]||null;
  const form=$("import-form"), root=$("management");
  Object.assign(root.dataset,{kind:"imported",limit:"1048576",key:"test"});
  $("import-format").value="json-paste";
  form.elements=[$("import-format"),$("import-file"),$("import-json"),$("csv-source"),$("csv-key")];
  root.querySelectorAll=s=>s==="form"?[form]:[];
  const dom={getElementById:$,body:{dataset:{dataset:"1",active:"1",settingsRevision:"1",inputRevision:"2"}},querySelector:()=>({content:"csrf"}),createElement:()=>new Element("")};
  let lock=false;
  const requests=[];
  const window={sessionStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},crypto:{randomUUID:()=>"stable-key"},location:{reload(){}},OpsIntelManagement:{begin(){if(lock)return false;lock=true;return true;},end(){lock=false;},signal:new AbortController().signal}};
  const fetch=async(path,opts)=>{
    requests.push({path,...opts});
    if(opts.method==="GET") return {ok:true,status:200,json:async()=>({data:{items:[],has_more:false,total:"0"}})};
    return respond(path,opts);
  };
  vm.runInNewContext(code,{document:dom,window,fetch,FormData,TextEncoder,Option:Element,setTimeout,console,Error,JSON,Number,Promise});
  for(let i=0;i<8;i++)await tick();
  return {$,form,requests,window};
}
const accepted={status:"accepted",batch_id:"1",dataset_id:"1",accepted_count:"1",duplicate_count:"0",current_input_revision:"9"};
function response(data,status=201){return {ok:status<400,status,json:async()=>status<400?{data}:{error:data,meta:{request_id:"local-id"}}};}
async function waitFor(fn){for(let i=0;i<100;i++){if(fn())return;await tick();}assert.fail("Expected state not reached");}
test("paste sends original JSON integer bytes and admission uses committed revision", async()=>{
  const h=await harness((path,opts)=>path.endsWith("/import-batches")?response(accepted):response({run_id:"4",dataset_id:"1",status:"succeeded"},200));
  const raw=' { "count": 9007199254740993 }\n';
  h.$("import-json").value=raw;
  h.form.emit("submit",{submitter:{value:"analyze"}});
  await waitFor(()=>h.$("management-result-title").textContent==="Import accepted · analysis succeeded");
  const writes=h.requests.filter(r=>r.method!=="GET");
  assert.equal(writes.length,2);
  assert.equal(writes[0].body,raw);
  assert.equal(writes[0].headers["Content-Type"],"application/json");
  assert.equal(writes[0].headers["X-OpsIntel-CSRF"],"csrf");
  assert.deepEqual(JSON.parse(writes[1].body),{expected_input_revision:"9"});
});
test("unknown transport outcome retries identical captured bytes, not edited input", async()=>{
  let attempts=0;
  const h=await harness(()=>{if(++attempts===1)throw new Error("connection lost");return response(accepted);});
  h.$("import-json").value='{"count":9007199254740993}';
  h.form.emit("submit",{submitter:{value:"only"}});
  await waitFor(()=>h.$("management-retry").hidden===false);
  h.$("import-json").value='{"count":1}';
  h.$("management-retry").emit("click");
  await waitFor(()=>h.$("management-result-title").textContent==="Import accepted");
  const writes=h.requests.filter(r=>r.method==="POST");
  assert.equal(writes.length,2);
  assert.equal(writes[0].body,writes[1].body);
});
test("accepted batch stays accepted when analysis admission is rejected",async()=>{
  const h=await harness(path=>path.endsWith("/import-batches")?response(accepted):response({code:"analysis_state_changed",message:"New input"},409));
  h.$("import-json").value='{"count":9007199254740993}';
  h.form.emit("submit",{submitter:{value:"analyze"}});
  await waitFor(()=>h.$("management-result-title").textContent==="Import accepted · analysis not confirmed");
  assert.match(h.$("management-result-text").textContent,/Batch #1 accepted/);
  assert.equal(h.$("management-retry").hidden,true);
});

test("CSV key survives refresh after unknown outcome and clears only after confirmed result",async()=>{
  const storage=new Map();
  const h=await harness(()=>{throw new Error("connection lost");},storage);
  h.$("import-format").value="csv";h.$("import-format").emit("change");
  h.$("csv-source").value="source";
  h.$("import-file").files=[new Blob(["exact,csv\n"])];
  h.form.emit("submit",{submitter:{value:"only"}});
  await waitFor(()=>h.$("management-retry").hidden===false);
  assert.equal(storage.get("opsintel-csv-batch:1"),"stable-key");
  const persisted=await harness(()=>response(accepted),storage);
  persisted.$("import-format").value="csv";persisted.$("import-format").emit("change");
  assert.equal(persisted.$("csv-key").value,"stable-key");
  persisted.$("csv-source").value="source";
  persisted.$("import-file").files=[new Blob(["exact,csv\n"])];
  persisted.form.emit("submit",{submitter:{value:"only"}});
  await waitFor(()=>persisted.$("management-result-title").textContent==="Import accepted");
  assert.equal(storage.has("opsintel-csv-batch:1"),false);
  const req=persisted.requests.find(r=>r.method==="POST");
  assert.deepEqual([...req.body.keys()],["format","source_key","batch_key","file"]);
  assert.equal(req.body.get("batch_key"),"stable-key");
  assert.equal(await req.body.get("file").text(),"exact,csv\n");
});
