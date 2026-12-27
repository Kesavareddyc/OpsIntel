/* G5.4. Render server-supplied actual points only; no network or writes. */
(() => {
  "use strict";
  if (!window.Chart) {
    for (const canvas of document.querySelectorAll("canvas[data-op-metric],canvas[data-op-trend]")) {
      canvas.hidden = true;
      const note=document.createElement("p");
      note.className="muted";
      note.textContent="Chart unavailable; use the exact data table.";
      canvas.parentElement.append(note);
    }
    return;
  }
  for (const canvas of document.querySelectorAll("canvas[data-op-metric]")) {
    const model = JSON.parse(canvas.dataset.opMetric);
    const make = (key, label, color, radius) => ({
      label, data: model.points.filter(p => key !== "marker" || p.markers.length)
        .map(p => ({x:p.x, y:key === "marker" ? p.value : p[key], utc:p.utc,id:p.id,markers:p.markers,point:p})),
      borderColor:color,backgroundColor:color,pointRadius:radius,pointHoverRadius:5,
      showLine:false,spanGaps:false
    });
    new Chart(canvas, {type:"scatter",data:{datasets:[
      make("value","Observed","#4c46dc",2),make("baseline","Baseline","#8491aa",2),
      make("marker","Persisted signal","#dc4763",4)
    ]},options:{responsive:true,maintainAspectRatio:false,animation:false,parsing:false,
      scales:{x:{type:"linear",min:0,max:model.span,title:{display:true,text:"Seconds from event range start (UTC)"}},
        y:{title:{display:true,text:model.unit}}},
      plugins:{tooltip:{callbacks:{title:items=>items[0]?.raw.utc ?? "",
        afterLabel:item=>{
          const p=item.raw.point;
          return ["Event #"+item.raw.id, p.eligible ? "Detector eligible" : "Not detector eligible: "+(p.eligibility_reason??"unknown"),
            ...(p.window_start ? ["Window start: "+p.window_start] : []),
            ...(p.numerator!==null ? ["Numerator / denominator: "+p.numerator+" / "+p.denominator] : []),
            ...(p.sample_count!==null ? ["Total / samples: "+p.total_value+" / "+p.sample_count] : []),
            ...(p.baseline_origin ? ["Baseline: "+p.baseline_origin] : p.reason ? ["Baseline unavailable: "+p.reason] : []),
            ...item.raw.markers.map(id=>"Signal #"+id)];
        }}}}}});
  }
  for (const canvas of document.querySelectorAll("canvas[data-op-trend]")) {
    const buckets = JSON.parse(canvas.dataset.opTrend);
    new Chart(canvas,{type:"bar",data:{labels:buckets.map(b=>b.label),datasets:[
      {label:"Opened",data:buckets.map(b=>b.opened),backgroundColor:"#4c46dc"},
      {label:"Resolved",data:buckets.map(b=>b.resolved),backgroundColor:"#27a885"}
    ]},options:{responsive:true,maintainAspectRatio:false,animation:false,scales:{
      x:{ticks:{maxTicksLimit:6,callback:function(i){return this.getLabelForValue(i).slice(0,16);}},title:{display:true,text:"Record time (UTC)"}},
      y:{beginAtZero:true,ticks:{precision:0},title:{display:true,text:"Investigations"}}},
      plugins:{tooltip:{callbacks:{afterTitle:items=>{const b=buckets[items[0].dataIndex];return "To "+b.end+(b.partial?" (partial)":"");}}}}}});
  }
})();
