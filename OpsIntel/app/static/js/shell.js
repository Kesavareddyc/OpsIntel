/* OpsIntel shared shell. No CDN, generated HTML, external calls, or implicit writes. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const scope = document.body.dataset;
  const csrf = document.querySelector('meta[name="opsintel-csrf"]').content;
  const controller = new AbortController();
  const idPattern = /^[1-9][0-9]*$/;
  const revisionPattern = /^(0|[1-9][0-9]*)$/;
  let pageLeaving = false;
  let pollTimer = null;
  let busy = false;
  let running = false;
  let startBlocked = false;
  const status = $("shell-status");
  const alertBox = $("shell-error");
  const alertText = $("shell-error-text");
  const select = $("dataset-select");
  const apply = $("dataset-apply");
  const analyze = $("analyze");
  const start = $("dashboard-start");
  const command = $("investigation-command");
  const action = $("incident-action");
  const note = $("incident-note");
  const confirm = $("incident-confirm");
  const commandSubmit = $("incident-command-submit");
  let commandBlocked = false;

  function syncCommand() {
    if (!command) return;
    const resolving = action.value === "resolve";
    $("resolution-confirmation").hidden = !resolving;
    note.required = resolving;
    confirm.required = resolving;
    commandSubmit.disabled = busy || commandBlocked || !action.value || (resolving && (!note.value.trim() || !confirm.checked));
    action.disabled = busy || commandBlocked;
    note.disabled = busy || commandBlocked;
    confirm.disabled = busy || commandBlocked;
  }

  function say(text) {
    if (pageLeaving) return;
    status.textContent = text;
    status.hidden = !text;
  }

  function failure(error) {
    if (pageLeaving || error.name === "AbortError") return;
    const message = error instanceof ApiError
      ? `${error.message}${error.requestId ? " · Request: " + error.requestId : ""}`
      : "The local server could not be reached or returned an unexpected response. Refresh to check committed state.";
    // Only textContent accepts untrusted response text.
    alertText.textContent = message;
    alertBox.hidden = false;
    say("");
  }

  class ApiError extends Error {
    constructor(message, code, requestId) {
      super(message);
      this.code = code;
      this.requestId = requestId;
    }
  }

  async function api(path, method = "GET", body) {
    if (!path.startsWith("/api/v1/") || path.startsWith("//")) throw new Error("Invalid local API path");
    const headers = {"Accept": "application/json"};
    const opts = {method, headers, credentials:"same-origin", cache:"no-store",
      redirect:"error", signal:controller.signal};
    if (method !== "GET") {
      headers["Content-Type"] = "application/json";
      headers["X-OpsIntel-CSRF"] = csrf;
      opts.body = JSON.stringify(body);
    }
    const response = await fetch(path, opts);
    const envelope = await response.json();
    if (!response.ok || envelope.error) {
      const error = envelope.error || {};
      throw new ApiError(error.message || "Local request failed.", error.code, envelope.meta?.request_id);
    }
    return envelope.data;
  }

  function syncApply() {
    if (apply) apply.disabled = busy || select.value === scope.active;
  }

  function lockContext(value) {
    busy = value;
    if (select) select.disabled = value;
    syncApply();
    if (analyze) analyze.disabled = value || running;
    if ($("dataset-more")) $("dataset-more").disabled = value;
    if ($("range-select")) $("range-select").disabled = value;
    if (start) start.disabled = value || startBlocked;
    if ($("dashboard-service")) $("dashboard-service").disabled = value;
    syncCommand();
  }

  // Management views share the same mutation lock with the header. Refresh
  // remains available after a committed or uncertain operation.
  if ($("management")) window.OpsIntelManagement = {
    begin() {
      if (busy || running || pageLeaving) {
        say("An operation or analysis is in progress. Wait for its result or refresh to check the ledger.");
        return false;
      }
      alertBox.hidden = true;
      lockContext(true);
      return true;
    },
    end() { if (!pageLeaving) lockContext(false); },
    signal: controller.signal,
  };

  function committedSelection(id) {
    if (scope.page === "settings") return "/settings";
    if (!id) return "/";
    const pages = new Set(["dashboard","incidents","events","logs","metrics","deployments","services","analytics"]);
    return "/d/" + id + "/" + (pages.has(scope.page) ? scope.page : "dashboard");
  }

  if (select && apply) {
    select.addEventListener("change", syncApply);
    $("dataset-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy || select.value === scope.active || !revisionPattern.test(scope.settingsRevision)) return;
      const id = select.value;
      if (id && !idPattern.test(id)) return;
      alertBox.hidden = true;
      lockContext(true);
      say("Applying dataset selection…");
      try {
        // CAS uses the revision rendered for this tab, not a fresh silent retry.
        const data = await api("/api/v1/settings", "PATCH",
          {active_dataset_id:id || null, expected_revision:scope.settingsRevision});
        if (!pageLeaving) {
          const selected = data.active_dataset_id || "";
          if (selected !== id || (selected && !idPattern.test(selected))) throw new Error("Unexpected committed selection");
          window.location.assign(committedSelection(selected));
        }
      } catch (error) {
        failure(error);
        lockContext(false);
        // If CAS failed, insist on a new read rather than repeat a stale write.
        apply.disabled = true;
      }
    });
    syncApply();
  }

  const more = $("dataset-more");
  if (more) more.addEventListener("click", async () => {
    if (busy) return;
    const offset = Number(more.dataset.offset);
    if (!Number.isSafeInteger(offset) || offset < 0 || offset > 50000) {
      say("The dataset list limit was reached. Refresh for current selections.");
      return;
    }
    more.disabled = true;
    try {
      const page = await api("/api/v1/datasets?limit=100&offset=" + offset);
      if (pageLeaving) return;
      const known = new Set(Array.from(select.options, x => x.value));
      for (const item of page.items) {
        if (!idPattern.test(item.id) || known.has(item.id)) continue;
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = item.name + " · " + (item.kind === "demo" ? "Demo" : "Imported");
        select.append(option);
        known.add(item.id);
      }
      more.dataset.offset = String(offset + page.items.length);
      if (!page.has_more) more.hidden = true;
    } catch (error) { failure(error); }
    finally { if (!pageLeaving) more.disabled = false; }
  });

  const serviceForm = $("dashboard-service")?.closest("form");
  if (serviceForm) serviceForm.addEventListener("submit", event => {
    event.preventDefault();
    if (busy) return;
    const value = $("dashboard-service").value;
    if (value && !idPattern.test(value)) return;
    const url = new URL(window.location.href);
    if (value) url.searchParams.set("service_id", value);
    else url.searchParams.delete("service_id");
    window.location.assign(url.pathname + url.search);
  });
  if (start) start.addEventListener("click", async () => {
    const {incident, version, revision} = start.dataset;
    if (busy || startBlocked || !idPattern.test(scope.dataset) || scope.dataset !== scope.active ||
        !idPattern.test(incident) || !idPattern.test(version) || !idPattern.test(revision)) return;
    alertBox.hidden = true;
    lockContext(true);
    say("Recording incident workflow change…");
    try {
      const key = window.crypto.randomUUID();
      await api("/api/v1/datasets/" + scope.dataset + "/incidents/" + incident + "/commands", "POST",
        {action:"start",command_key:key,expected_lifecycle_version:version,observed_revision_id:revision,note:null});
      if (!pageLeaving) window.location.reload();
    } catch (error) {
      failure(error);
      lockContext(false);
      // A stale or uncertain command is never silently retried.
      startBlocked = true;
      start.disabled = true;
    }
  });

  const filter = $("investigation-filter");
  if (filter) filter.addEventListener("submit", event => {
    event.preventDefault();
    if (busy) return;
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(filter)) {
      const text = value.trim();
      if (text) params.set(key, text);
    }
    if (params.has("from") !== params.has("to") || params.has("record_from") !== params.has("record_to")) {
      alertText.textContent = "Provide both UTC range endpoints, or leave both blank.";
      alertBox.hidden = false;
      return;
    }
    window.location.assign(filter.getAttribute("action") + (params.size ? "?" + params : ""));
  });

  if (command) {
    action.addEventListener("change", () => { confirm.checked = false; syncCommand(); });
    note.addEventListener("input", syncCommand);
    confirm.addEventListener("change", syncCommand);
    syncCommand();
    command.addEventListener("submit", async event => {
      event.preventDefault();
      const {incident, version, revision} = command.dataset;
      const chosen = action.value, operatorNote = note.value.trim();
      if (busy || commandBlocked || scope.dataset !== scope.active || !idPattern.test(scope.dataset) ||
          !idPattern.test(incident) || !idPattern.test(version) || !idPattern.test(revision) ||
          !["acknowledge","start","resolve"].includes(chosen) ||
          (chosen === "resolve" && (!operatorNote || !confirm.checked))) return;
      alertBox.hidden = true;
      lockContext(true);
      say("Recording explicit incident workflow change…");
      try {
        await api("/api/v1/datasets/" + scope.dataset + "/incidents/" + incident + "/commands", "POST",
          {action:chosen,command_key:window.crypto.randomUUID(),expected_lifecycle_version:version,
           observed_revision_id:revision,note:operatorNote || null});
        if (!pageLeaving) window.location.reload();
      } catch (error) {
        // Never automatically repeat a stale or uncertain workflow command.
        commandBlocked = true;
        failure(error);
        lockContext(false);
      }
    });
  }

  const range = $("range-select");
  if (range) range.addEventListener("change", () => {
    if (busy) return;
    const option = range.selectedOptions[0];
    const url = new URL(window.location.href);
    if (option.dataset.from && option.dataset.to) {
      url.searchParams.set("from", option.dataset.from);
      url.searchParams.set("to", option.dataset.to);
    } else {
      url.searchParams.delete("from");
      url.searchParams.delete("to");
    }
    if (["events","logs","deployments","metrics","analytics"].includes(scope.page)) { url.searchParams.delete("offset"); url.searchParams.delete("panel"); }
    if (scope.page === "analytics" && filter) {
      // Telemetry range changes never silently shift the record-time cohort.
      for (const name of ["record_from","record_to"]) {
        const field=filter.elements.namedItem(name);
        if (field && field.value.trim()) url.searchParams.set(name,field.value.trim());
      }
    }
    // A read-only full navigation discards previous-scope queued responses.
    window.location.assign(url.pathname + url.search);
  });
  $("refresh").addEventListener("click", () => window.location.reload());
  $("retry-refresh").addEventListener("click", () => window.location.reload());

  function showRun(run) {
    const badge = $("run-state");
    const description = $("run-description");
    if (badge) {
      badge.textContent = run.status.charAt(0).toUpperCase() + run.status.slice(1);
      badge.className = "badge " + (run.status === "succeeded" ? "success" : run.status === "failed" ? "danger" : "warning");
    }
    if (description) description.textContent = "Run #" + run.id + " · Input revision " + run.input_revision +
      " · " + (run.service_id ? "Service #" + run.service_id : "All services");
  }

  function poll(id) {
    if (pageLeaving || !idPattern.test(id) || !idPattern.test(scope.dataset)) return;
    pollTimer = window.setTimeout(async () => {
      try {
        const run = await api("/api/v1/datasets/" + scope.dataset + "/analysis-runs/" + id);
        if (pageLeaving) return;
        showRun(run);
        if (run.status === "queued" || run.status === "running") {
          say("Analysis run #" + id + " · " + run.status + "…");
          poll(id);
        } else if (run.status === "succeeded" || run.status === "failed") {
          // A new GET displays both authoritative run state and new coverage.
          running = false;
          if (!busy) window.location.reload();
          else say("Analysis completed. Refresh to review the committed state.");
        } else throw new Error("Unexpected run status");
      } catch (error) {
        failure(error);
        // No automatic retry on unknown admission/poll outcome.
        running = true;
        if (analyze) analyze.disabled = true;
      }
    }, 500);
  }

  if (analyze) {
    analyze.addEventListener("click", async () => {
      if (busy || running || !idPattern.test(scope.dataset) || scope.dataset !== scope.active ||
          !revisionPattern.test(scope.inputRevision)) return;
      alertBox.hidden = true;
      lockContext(true);
      say("Admitting explicit analysis for all services…");
      try {
        const run = await api("/api/v1/datasets/" + scope.dataset + "/analysis-runs", "POST",
          {expected_input_revision:scope.inputRevision});
        if (pageLeaving) return;
        if (!idPattern.test(run.run_id) || run.dataset_id !== scope.dataset) throw new Error("Unexpected run scope");
        if (run.status === "succeeded") window.location.reload();
        else {
          running = true;
          lockContext(false);
          poll(run.run_id);
        }
      } catch (error) {
        failure(error);
        lockContext(false);
        analyze.disabled = true;
      }
    });
  }
  if (scope.runId && idPattern.test(scope.runId) && analyze) {
    running = true;
    lockContext(false);
    say("Checking persisted analysis run #" + scope.runId + "…");
    poll(scope.runId);
  }

  const toggle = $("nav-toggle");
  const sidebar = $("sidebar");
  function closeMenu() {
    sidebar.classList.remove("is-open");
    toggle.setAttribute("aria-expanded", "false");
  }
  toggle.addEventListener("click", () => {
    const open = sidebar.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
      closeMenu();
      toggle.focus();
    }
  });
  window.addEventListener("pagehide", () => {
    pageLeaving = true;
    controller.abort();
    if (pollTimer !== null) window.clearTimeout(pollTimer);
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) window.location.reload();
  });
})();
