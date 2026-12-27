/* Verify actual chart config without claiming a browser run. */
const {test}=require("node:test"),assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../app/static/js/operational.js"),"utf8");
function run(metric,trend){
  const output=[];
  function Chart(canvas,config){output.push(config);}
  const elements=[{dataset:{opMetric:JSON.stringify(metric)}},{dataset:{opTrend:JSON.stringify(trend)}}];
  vm.runInNewContext(source,{window:{Chart},Chart,document:{querySelectorAll:q=>q.includes("data-op-metric")?[elements[0]]:[elements[1]]}});
  return output;
}
test("metric plots exact points, nulls, separate baseline and persisted marker IDs",()=>{
  const at="2026-01-15T12:00:00.123456Z";
  const points=[{x:0,utc:at,id:"9007199254740993",value:0,baseline:null,markers:[],eligible:true,window_start:null,numerator:null,sample_count:null},
    {x:60,utc:at,id:"2",value:null,baseline:1,markers:[],eligible:false,window_start:null,numerator:null,sample_count:null},
    {x:90,utc:at,id:"3",value:95,baseline:20,markers:["9007199254740994"],eligible:true,window_start:at,numerator:"95",denominator:"100",sample_count:null,baseline_origin:"persisted"}];
  const [config]=run({points,unit:"%",span:180},[]);
  assert.equal(config.data.datasets[0].data[0].y,0);
  assert.equal(config.data.datasets[0].data[1].y,null);
  assert.equal(config.data.datasets[1].data[0].y,null);
  assert.equal(config.data.datasets[1].data[2].y,20);
  assert.equal(config.data.datasets[2].data[0].markers[0],"9007199254740994");
  assert.equal(config.data.datasets[0].showLine,false);
  assert.equal(config.options.scales.y.title.text,"%");
  const raw=config.data.datasets[0].data[2];
  assert.equal(config.options.plugins.tooltip.callbacks.title([{raw}]),at);
  assert.match(config.options.plugins.tooltip.callbacks.afterLabel({raw}).join(" "),/95 \/ 100/);
});
test("analytics keeps unavailable buckets distinct from observed zero",()=>{
  const [,config]=run({points:[],unit:"ms",span:1},[
    {label:"2026-01-15T12:00:00Z",end:"2026-01-15T13:00:00Z",opened:null,resolved:null,partial:true},
    {label:"2026-01-15T13:00:00Z",end:"2026-01-15T14:00:00Z",opened:0,resolved:1,partial:false}]);
  assert.equal(config.data.datasets[0].data[0],null);
  assert.equal(config.data.datasets[0].data[1],0);
  assert.equal(config.data.datasets[1].data[1],1);
  assert.match(config.options.plugins.tooltip.callbacks.afterTitle([{dataIndex:0}]),/partial/);
});
