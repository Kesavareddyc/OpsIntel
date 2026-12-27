/* G5.5: only explicit same-origin commands. Exact import bytes stay opaque. */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const root = $("management");
  if (!root) return;
  const scope = document.body.dataset;
  const bridge = window.OpsIntelManagement;
  const csrf = document.querySelector('meta[name="opsintel-csrf"]').content;
  const base = "/api/v1/datasets/" + scope.dataset;
  const idPattern = /^[1-9][0-9]*$/;
  const revisionPattern = /^(0|[1-9][0-9]*)$/;
  const selected = idPattern.test(scope.dataset) && scope.dataset === scope.active;
  const forms = [...root.querySelectorAll("form")];
  const result = $("management-result");
  let locked = false, pendingImport = null, catalogReady = false;
  const catalog = {};
  const csvStorageKey = "opsintel-csv-batch:" + scope.dataset;
  // Only the nonsecret batch key is retained in this browser tab, never
  // telemetry or file contents. A refresh after an unknown outcome retains
  // the original key; the operator must reselect the exact same file.
  function savedCsvKey() {
    try { return window.sessionStorage.getItem(csvStorageKey); } catch (_) { return null; }
  }
  function storeCsvKey(value) {
    try { window.sessionStorage.setItem(csvStorageKey,value); } catch (_) { /* same-page retry still retains the key */ }
  }
  function clearCsvKey(payload) {
    if (!(payload.body instanceof FormData) || payload.body.get("format")!=="csv") return;
    try { window.sessionStorage.removeItem(csvStorageKey); } catch (_) { /* key rotates on fresh page */ }
  }
  class RequestError extends Error {
    constructor(response, envelope) {
      super(envelope.error?.message || "Local request failed.");
      this.code = envelope.error?.code;
      this.responseStatus = response.status;
      this.detail = envelope.error;
      this.requestId = envelope.meta?.request_id;
    }
  }
  async function request(path, method = "GET", body, raw = false) {
    if (!path.startsWith("/api/v1/")) throw new Error("Invalid API path");
    const headers = {Accept:"application/json"};
    const opts = {method, headers, credentials:"same-origin", cache:"no-store", redirect:"error", signal:bridge.signal};
    if (method !== "GET") {
      headers["X-OpsIntel-CSRF"] = csrf;
      if (!(body instanceof FormData)) headers["Content-Type"] = "application/json";
      opts.body = raw ? body : JSON.stringify(body);
    }
    const response = await fetch(path, opts);
    const envelope = await response.json();
    if (!response.ok || envelope.error) throw new RequestError(response,envelope);
    if (!envelope.data) throw new Error("Unexpected response");
    return envelope.data;
  }
  function display(title, message, detail, tone = "success", scroll = true) {
    $("management-result-title").textContent = title;
    $("management-result-text").textContent = message;
    const pre = $("management-result-detail");
    pre.hidden = !detail;
    pre.textContent = detail ? JSON.stringify(detail,null,2) : "";
    result.dataset.tone = tone;
    result.hidden = false;
    if (scroll) result.scrollIntoView({block:"start"});
  }
  function failure(error, prefix = "") {
    if (error.name === "AbortError") return;
    const known = error instanceof RequestError;
    display("Operation not confirmed", prefix + (known
      ? error.message + (error.requestId ? " · Request: " + error.requestId : "")
      : "Connection interrupted or response unavailable. Refresh to check committed state before starting a new operation."),
      known ? error.detail : null, "error");
  }
  function controls(disabled) {
    locked = disabled;
    for (const form of forms) for (const item of form.elements) {
      item.disabled = disabled || (!catalogReady && (form.id === "register-stream" || form.id === "import-form"));
    }
  }
  function begin() {
    if (locked || !bridge.begin()) return false;
    controls(true);
    $("management-retry").hidden = true;
    return true;
  }
  function release() { bridge.end(); controls(false); syncFormat(); }
  // Following a committed mutation or stale/uncertain scope, refresh rather
  // than silently retrying with freshly fetched revisions.
  function requireRefresh() { controls(true); }
  $("management-refresh").addEventListener("click", () => window.location.reload());

  function addText(parent, tag, text, cls) {
    const el = document.createElement(tag);
    el.textContent = String(text ?? "—");
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  }
  function row(container, heading, line, status, record) {
    const wrap = document.createElement("div"); wrap.className = "manage-row";
    const left = document.createElement("div"); wrap.append(left);
    addText(left,"strong",heading); addText(left,"p",line,"muted");
    if (status) addText(wrap,"span",status,"badge neutral");
    if (record) {
      const details = document.createElement("details");
      addText(details,"summary","Exact recorded details");
      addText(details,"pre",JSON.stringify(record,null,2));
      wrap.append(details);
    }
    container.append(wrap);
  }
  function label(kind, item) {
    if (kind === "sources") return item.name + " · " + item.source_key;
    if (kind === "services") return item.display_name + " · " + item.service_key;
    return item.display_name + " (" + item.unit + ") · " + item.metric_key;
  }
  function lookup(kind,id) {
    const item = (catalog[kind] || []).find(x=>x.id===id);
    return item ? label(kind,item) : "#" + id;
  }
  async function all(kind) {
    let offset = 0, items = [];
    do {
      const page = await request(base + "/" + kind + "?limit=100&offset=" + offset);
      items.push(...page.items); offset += page.items.length;
      if (!page.has_more) return items;
      if (!page.items.length || offset > 50000) throw new Error("Catalog pagination limit");
    } while (true);
  }
  async function loadCatalog() {
    if (!selected || root.dataset.kind !== "imported") return;
    for (const kind of ["sources","services","metric-definitions"]) catalog[kind] = await all(kind);
    for (const select of root.querySelectorAll("[data-options]")) {
      const kind = select.dataset.options;
      select.replaceChildren(new Option("Choose " + (kind==="metric-definitions"?"metric definition":kind.slice(0,-1)),""));
      for (const item of catalog[kind]) {
        const value = select.dataset.keyValue ? item.source_key : item.id;
        select.append(new Option(label(kind,item),value));
      }
    }
    for (const [kind, box] of [["sources","sources-list"],["metric-definitions","definitions-list"]]) {
      const el = $(box); if (!el) continue; el.replaceChildren();
      if (!catalog[kind].length) addText(el,"p","No registered entries.","muted");
      for (const item of catalog[kind]) row(el,label(kind,item),kind==="sources"?item.kind:item.semantic_kind,null,item);
    }
    catalogReady = true;
  }
  async function loadList(kind, box, offset = 0) {
    const el = $(box); if (!el || !selected) return;
    try {
      const data = await request(base + "/" + kind + "?limit=25&offset=" + offset);
      el.replaceChildren();
      if (!data.items.length) addText(el,"p","No recorded entries.","muted");
      for (const item of data.items) {
        if (kind==="metric-streams") row(el,lookup("services",item.service_id) + " · " + item.definition.display_name,
          lookup("sources",item.source_id) + " · " + item.representation, item.detector_context.replaceAll("_"," "), item);
        else if (kind==="import-batches") row(el,item.batch_key + " · #" + item.batch_id,
          (lookup("sources",item.source_id) + " · " + item.received_at + " · Accepted " + item.accepted_count + " / Duplicate " + item.duplicate_count + " / Rejected " + item.rejected_count),item.status,item);
        else row(el,"Run #" + item.id + " · Input revision " + item.input_revision,
          item.requested_at + " · " + (item.service_id ? lookup("services",item.service_id) : "All services") + (item.attempt_no != null ? " · Attempt " + item.attempt_no : ""),item.status,item);
      }
      addText(el,"p",data.items.length ? (offset+1)+"–"+(offset+data.items.length)+" of "+data.total : "0 results","muted");
      for (const [show,label,next] of [[offset>0,"Previous",Math.max(0,offset-25)],[data.has_more,"Next",offset+25]]) {
        if (!show) continue;
        const btn = addText(el,"button",label,"button secondary"); btn.type="button";
        btn.addEventListener("click",()=>loadList(kind,box,next));
      }
    } catch (error) {
      el.replaceChildren();addText(el,"p","Could not read " + kind + ". Refresh to retry. " + error.message,"muted");
    }
  }
  function syncFormat() {
    if (!$("import-form")) return;
    const format = $("import-format").value;
    $("paste-label").hidden = format !== "json-paste";
    $("file-label").hidden = format === "json-paste";
    $("csv-source-label").hidden = $("csv-key-label").hidden = format !== "csv";
    $("import-json").required = format === "json-paste";
    $("import-file").required = format !== "json-paste";
    $("csv-source").required = format === "csv";
    $("import-file").accept = format === "csv" ? ".csv,text/csv" : ".json,application/json";
    if (format === "csv" && !$("csv-key").value) {
      $("csv-key").value = savedCsvKey() || window.crypto.randomUUID();
      storeCsvKey($("csv-key").value);
    }
  }

  for (const form of root.querySelectorAll("[data-command]")) {
    form.addEventListener("submit",async event => {
      event.preventDefault();
      const command = form.dataset.command;
      const body = Object.fromEntries(new FormData(form));
      if (!form.reportValidity()) return;
      if (command === "demo-reset" && (root.dataset.kind !== "demo" || !selected ||
          body.confirm_dataset_key !== root.dataset.key || !body.confirm)) {
        display("Confirmation required","Type the exact demo key and confirm deletion.",null,"error"); return;
      }
      const global = command === "datasets" || command === "demo-datasets";
      if (!global && !selected) return;
      if (!begin()) return;
      display("Working…","Submitting explicit " + command.replaceAll("-"," ") + " request to the local server.",null,"success");
      let demoKey = null;
      try {
        let data;
        if (command === "demo-datasets") {
          const seed = Number(body.seed);
          if (!Number.isInteger(seed) || seed<0 || seed>2147483647) throw new Error("Invalid seed");
          demoKey = "demo-"+window.crypto.randomUUID();
          display("Working…","Generating new synthetic dataset " + demoKey + ". Check that key in Settings if the response is lost.",null);
          data = await request("/api/v1/demo-datasets","POST",{dataset_key:demoKey,scenario:root.dataset.scenario,seed});
          if (!idPattern.test(data.dataset_id)) throw new Error("Unexpected demo scope");
          try {
            const selection = await request("/api/v1/settings","PATCH",{active_dataset_id:data.dataset_id,expected_revision:scope.settingsRevision});
            if (selection.active_dataset_id!==data.dataset_id) throw new Error("Unexpected selection");
          } catch (e) {
            failure(e,"Demo created as " + data.dataset_key + ". It remains available. Refresh and explicitly choose it in the header. "); requireRefresh(); return;
          }
          display("Demo created and selected","Generated " + data.event_count + " recorded events. Refresh committed view, then use Analyze separately.",data);
        } else if (command === "demo-reset") {
          data = await request(base+"/demo-reset","POST",{confirm_dataset_key:body.confirm_dataset_key,expected_settings_revision:scope.settingsRevision,expected_input_revision:scope.inputRevision});
          display("Demo reset","The selected synthetic demo was removed. Refresh to review the cleared selection.",data);
        } else {
          for (const key of Object.keys(body)) if (body[key]==="" && key==="description") delete body[key];
          data = await request(global?"/api/v1/"+command:base+"/"+command,"POST",body);
          display(data.replayed?"Existing registration confirmed":"Registration committed",global?"Dataset created or confirmed. Refresh and explicitly select it in the header.":"Registration confirmed. Refresh for the updated catalog and input revision.",data);
        }
        requireRefresh();
      } catch (error) {
        failure(error,demoKey ? "Requested demo key: " + demoKey + ". " : "");
        if (error instanceof RequestError && error.responseStatus < 500 && !["settings_conflict","active_dataset_changed","analysis_state_changed","demo_scope_conflict"].includes(error.code)) release();
        else requireRefresh();
      }
    });
  }

  // The original textarea string, or immutable File, is sent without parsing
  // and reserializing. Retrying preserves the captured request and batch key.
  function importPayload(intent) {
    const format = $("import-format").value;
    const file = $("import-file").files[0];
    const limit = Number(root.dataset.limit);
    if (format === "json-paste") {
      const raw = $("import-json").value;
      if (!raw.trim() || new TextEncoder().encode(raw).length > limit) throw new Error("JSON must be nonempty and at most 1 MiB.");
      return {body:raw,intent};
    }
    if (!file || !file.size || file.size > limit) throw new Error("Choose a nonempty file no larger than 1 MiB.");
    const body = new FormData();
    body.append("format",format==="json-file"?"json":"csv");
    if (format==="csv") {
      if (!$("csv-source").value || !$("csv-key").value) throw new Error("Select a registered CSV source.");
      body.append("source_key",$("csv-source").value);
      body.append("batch_key",$("csv-key").value);
    }
    body.append("file",file);
    return {body,intent};
  }
  async function submitImport(payload) {
    $("management-retry").hidden = true;
    display("Importing…","Submitting the exact selected input to the local server.",null);
    let batch;
    try {
      batch = await request(base+"/import-batches","POST",payload.body,true);
      if (batch.status!=="accepted" || batch.dataset_id!==scope.dataset || !revisionPattern.test(batch.current_input_revision)) throw new Error("Unexpected batch response");
    } catch (error) {
      failure(error);
      if (error instanceof RequestError && error.detail?.batch?.status==="rejected") {
        display("Batch rejected","No raw events from this batch were committed. Refresh history and use a new batch key for corrected input.",error.detail,"error");
        clearCsvKey(payload); pendingImport = null; requireRefresh();
      } else if (error instanceof RequestError && error.responseStatus < 500) {
        pendingImport = null;
        if (error.code==="batch_key_conflict") clearCsvKey(payload);
        if (["active_dataset_changed","batch_key_conflict","settings_conflict"].includes(error.code)) requireRefresh();
        else release();
      } else {
        pendingImport = payload; requireRefresh(); $("management-retry").hidden=false;
      }
      return;
    }
    clearCsvKey(payload);
    pendingImport = null;
    const message = "Batch #" + batch.batch_id + " accepted: " + batch.accepted_count + " new, " + batch.duplicate_count + " duplicates. " + (batch.replayed?"Existing batch replayed. ":"");
    display("Import accepted",message + "Refresh to inspect persisted history.",batch);
    if (payload.intent==="analyze") {
      try {
        const run = await request(base+"/analysis-runs","POST",{expected_input_revision:batch.current_input_revision});
        if (!idPattern.test(run.run_id) || run.dataset_id!==scope.dataset) throw new Error("Unexpected run scope");
        let status=run;
        while (["queued","running"].includes(status.status)) {
          display("Import accepted · analysis pending",message+" Run #"+run.run_id+" "+status.status+".",{batch,run:status},"success",false);
          await new Promise(resolve=>setTimeout(resolve,500));
          status = await request(base+"/analysis-runs/"+run.run_id);
        }
        if (!["succeeded","failed"].includes(status.status)) throw new Error("Unexpected run state");
        display("Import accepted · analysis "+status.status,message+" Run #"+run.run_id+" "+status.status+". Refresh for committed history and coverage.",{batch,run:status},status.status==="failed"?"error":"success");
      } catch (error) {
        display("Import accepted · analysis not confirmed",message+" Analysis admission or polling failed; refresh the run ledger before retrying analysis. "+error.message,{batch,error:error.detail,request_id:error.requestId},"error");
      }
    }
    requireRefresh();
  }
  if ($("import-form")) {
    $("import-format").addEventListener("change",syncFormat);
    $("use-json-template").addEventListener("click",()=>{
      if (locked) return;
      $("import-format").value="json-paste";
      $("import-json").value=$("json-template").textContent;
      syncFormat();
    });
    $("copy-csv-template").addEventListener("click",async()=>{
      try { await navigator.clipboard.writeText($("csv-template").textContent); display("Template copied","CSV template copied. Replace example keys with registered keys.",null,"success",false); }
      catch (_) { display("Copy unavailable","Select and copy the exact CSV template text manually.",null,"error",false); }
    });
    $("import-form").addEventListener("submit",event=>{
      event.preventDefault();
      if (!selected || root.dataset.kind!=="imported" || !catalogReady || locked || !$("import-form").reportValidity()) return;
      let payload;
      try { payload=importPayload(event.submitter?.value==="analyze"?"analyze":"only"); }
      catch (error) { display("Check input",error.message,null,"error"); return; }
      if (begin()) submitImport(payload);
    });
    $("management-retry").addEventListener("click",()=>{
      if (pendingImport && locked) { const payload=pendingImport; pendingImport=null; submitImport(payload); }
    });
  }
  async function initialize() {
    controls(true);
    try { await loadCatalog(); }
    catch (error) { failure(error,"Catalog read failed. "); }
    if (bridge.signal.aborted) return;
    controls(false); syncFormat();
    await Promise.all([loadList("metric-streams","streams-list"),loadList("import-batches","batches-list"),loadList("analysis-runs","runs-list")]);
  }
  initialize();
})();
