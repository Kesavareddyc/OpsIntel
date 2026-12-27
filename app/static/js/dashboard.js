/* G5.2 chart: pure rendering of server-projected observations, no requests. */
(() => {
  "use strict";
  const canvas = document.getElementById("dashboard-chart");
  if (!canvas) return;
  const note = document.getElementById("chart-note");
  try {
    const data = JSON.parse(canvas.dataset.chart);
    if (!window.Chart || !Array.isArray(data.series) || !data.series.length) throw new Error("No chart data");
    const anchor = Date.parse(data.anchor);
    if (!Number.isFinite(anchor)) throw new Error("Invalid anchor");
    const formatTime = seconds => new Date(anchor + seconds * 1000).toISOString().slice(5,16).replace("T"," ");
    const sets = data.series.map(s => ({
      label: s.label, unit:s.unit, data:s.points, yAxisID:s.unit === "ms" ? "ms" : "pct",
      backgroundColor:s.color, borderColor:s.color, borderWidth:1.5, pointRadius:ctx => ctx.raw?.signals?.length ? 4 : (s.points.length > 120 ? 1 : 2),
      pointHoverRadius:5, pointHitRadius:6, tension:0, showLine:true, spanGaps:false,
      // Do not connect noncontiguous samples or imply an interval value at a gap.
      segment:{borderColor:ctx => {
        const a=s.points[ctx.p0DataIndex], b=s.points[ctx.p1DataIndex];
        if (!a || !b || a.y===null || b.y===null) return "transparent";
        if (b.from) return b.from === a.at ? s.color : "transparent";
        // Gauge points: only adjacent minute samples, not an inferred baseline.
        return b.x-a.x <= 60 ? s.color : "transparent";
      }}
    }));
    const changeMarkers={id:"recordedChanges",afterDatasetsDraw(chart) {
      const {ctx,chartArea,scales}=chart;
      if (!chartArea) return;
      ctx.save(); ctx.strokeStyle="#6b7280"; ctx.lineWidth=1; ctx.setLineDash([4,4]);
      for (const change of data.changes || []) {
        const x=scales.x.getPixelForValue(change.x);
        if (x < chartArea.left || x > chartArea.right) continue;
        ctx.beginPath();ctx.moveTo(x,chartArea.top);ctx.lineTo(x,chartArea.bottom);ctx.stroke();
      }
      ctx.restore();
    }};
    new window.Chart(canvas, {
      plugins:[changeMarkers],
      type:"scatter", data:{datasets:sets},
      options:{responsive:true,maintainAspectRatio:false,animation:false,parsing:false,
        interaction:{mode:"nearest",intersect:false},
        scales:{
          x:{type:"linear",min:0,max:data.duration,title:{display:true,text:"UTC event time"},
             ticks:{count:5,autoSkip:true,autoSkipPadding:14,includeBounds:false,maxTicksLimit:5,minRotation:0,maxRotation:0,font:{size:11},callback:formatTime}},
          pct:{position:"left",beginAtZero:true,title:{display:true,text:"%"},suggestedMax:100,display:sets.some(x=>x.yAxisID==="pct")},
          ms:{position:"right",beginAtZero:true,title:{display:true,text:"ms"},grid:{drawOnChartArea:false},display:sets.some(x=>x.yAxisID==="ms")}
        },
        plugins:{legend:{position:"top",labels:{usePointStyle:true,boxWidth:8,font:{size:11}}},
          tooltip:{callbacks:{title:items=>items[0]?.raw?.at||"",
            label:item=>item.dataset.label+": "+(item.raw.y===null?"Unavailable":item.raw.y+" "+item.dataset.unit),
            afterLabel:item=>["Event #"+item.raw.id,...(item.raw.from?["Interval start: "+item.raw.from]:[]),...(item.raw.signals.length?["Persisted signals: "+item.raw.signals.join(", ")]:[])]}}}
      }
    });
  } catch (error) {
    canvas.hidden = true;
    if (note) note.textContent="Chart unavailable. Open Metrics for the recorded data.";
  }
})();
