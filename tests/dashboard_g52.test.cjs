/* Verify chart config with actual code and a fake Chart constructor (not browser). */
const {test}=require("node:test"), assert=require("node:assert/strict"), vm=require("node:vm"), fs=require("node:fs"), path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../app/static/js/dashboard.js"),"utf8");
test("actual timestamps, raw nulls, units and gaps are preserved",()=>{
  const points=[{x:0,y:20,at:"2026-01-15T12:00:00.000000Z",from:null,id:"1",signals:[]},
                {x:60,y:null,at:"2026-01-15T12:01:00.000000Z",from:null,id:"2",signals:[]},
                {x:180,y:95,at:"2026-01-15T12:03:00.000000Z",from:null,id:"3",signals:["9007199254740993"]}];
  const data={anchor:points[0].at,duration:600,series:[{label:"CPU Usage",unit:"%",color:"#1968e9",points},{label:"Avg. Response Time",unit:"ms",color:"#7944dc",points}],changes:[{x:30,at:"2026-01-15T12:00:30.000000Z"}]};
  const canvas={dataset:{chart:JSON.stringify(data)}}, note={};
  let output;
  function Chart(el,config){output=config;}
  vm.runInNewContext(source,{window:{Chart},document:{getElementById:id=>id==="dashboard-chart"?canvas:note}});
  assert.equal(output.type,"scatter");
  assert.equal(output.data.datasets[0].yAxisID,"pct");
  assert.equal(output.data.datasets[1].yAxisID,"ms");
  assert.equal(output.data.datasets[0].data[1].y,null);
  assert.equal(output.data.datasets[0].pointRadius({raw:points[2]}),4);
  assert.equal(output.data.datasets[0].segment.borderColor({p0DataIndex:0,p1DataIndex:1}),"transparent");
  assert.equal(output.data.datasets[0].segment.borderColor({p0DataIndex:0,p1DataIndex:2}),"transparent");
  assert.equal(output.options.scales.x.max,600);
  assert.equal(output.options.plugins.tooltip.callbacks.title([{raw:points[2]}]),points[2].at);
  assert.equal(output.plugins[0].id,"recordedChanges");
});
test("missing chart library produces honest error and does not fabricate plot",()=>{
  const canvas={dataset:{chart:"{}"}},note={};
  vm.runInNewContext(source,{window:{},document:{getElementById:id=>id==="dashboard-chart"?canvas:note}});
  assert.equal(canvas.hidden,true);assert.match(note.textContent,/Chart unavailable/);
});

test("dense rendering preserves all points and anomaly markers, with spaced UTC ticks",()=>{
  const at="2026-01-15T12:00:00.000000Z";
  const points=Array.from({length:1440},(_,i)=>({x:i*60,y:i===1439?95:25,at,from:null,id:String(i+1),signals:i===1439?["8"]:[]}));
  const data={anchor:at,duration:86400,series:[{label:"CPU Usage",unit:"%",color:"#1968e9",points}],changes:[]};
  let output;
  const canvas={dataset:{chart:JSON.stringify(data)}},note={};
  function Chart(el,config){output=config;}
  vm.runInNewContext(source,{window:{Chart},document:{getElementById:id=>id==="dashboard-chart"?canvas:note}});
  const s=output.data.datasets[0],ticks=output.options.scales.x.ticks;
  assert.equal(JSON.stringify(s.data),JSON.stringify(points));
  assert.equal(s.pointRadius({raw:points[0]}),1);
  assert.equal(s.pointRadius({raw:points[1439]}),4);
  assert.equal(s.pointHitRadius,6);
  assert.equal(s.segment.borderColor({p0DataIndex:0,p1DataIndex:1}),"#1968e9");
  assert.equal(ticks.count,5);
  assert.equal(ticks.autoSkip,true);
  assert.equal(ticks.includeBounds,false);
  assert.equal(ticks.maxRotation,0);
  assert.ok(ticks.autoSkipPadding>=10);
  assert.equal(ticks.callback(3600),"01-15 13:00");
  assert.equal(output.options.scales.x.max,86400);
});
