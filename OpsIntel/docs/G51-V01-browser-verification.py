"""G51-V01 verification only; Python stdlib + the approved httpx dependency.

Uses an already-installed Chromium-family browser (Chrome/Edge/Chromium), an
ephemeral browser profile and a separately migrated SQLite DB. The browser
debugger and OpsIntel bind only to loopback. No install, cloud/tunnel, existing
browser profile, app source edit, main-DB mutation, or product dependency.
Run from the fresh OpsIntel root:
    python docs/G51-V01-browser-verification.py
Optional: --browser PATH, --preflight-only (NO browser acceptance claim).
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
import platform
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import httpx
from app.config import DatabaseTarget
from app.persistence.migrate import upgrade_head
from test_publication_g34 import cpu, fault, ratio, record

ORIGIN = "http://127.0.0.1:8000"
API = "/api/v1"
FIXTURE_LABEL = "G51 browser fixture"
LITERAL_LABEL = "<script>alert(1)</script>"
SCREENSHOTS = [(1672, 941), (1920, 1080), (390, 844)]
# Only timing of real analysis in this isolated test process is varied. No
# detector, publication, response, security, or selection state is substituted.
SERVER_CODE = """
import sys,time
from pathlib import Path
from app.config import DatabaseTarget
from app.main import create_app
from app.application.analysis import Analysis
import uvicorn
original_execute = Analysis.execute
original_compute = Analysis._compute
def queued_delay(self, admission):
    time.sleep(2.5)
    return original_execute(self, admission)
def running_delay(self, *args, **kwargs):
    time.sleep(5)
    return original_compute(self, *args, **kwargs)
Analysis.execute = queued_delay
Analysis._compute = running_delay
uvicorn.run(create_app(DatabaseTarget.temporary(Path(sys.argv[1]))),
            host="127.0.0.1",port=8000,workers=1,reload=False,
            proxy_headers=False,forwarded_allow_ips="",access_log=False,
            server_header=False)
"""


class CheckFailed(RuntimeError):
    pass


class CDPError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def environment_details():
    # Verify approved package versions; do not install or resolve anything here.
    pins = {}
    for line in (ROOT / "requirements-linux.lock").read_text().splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^ ]+)", line)
        if match:
            pins[match[1]] = match[2]
    installed = {}
    for name in pins:
        try:
            installed[name] = version(name)
        except PackageNotFoundError:
            installed[name] = None
    mismatch = {k: {"approved": pins[k], "installed": installed[k]}
                for k in pins if pins[k] != installed[k]}
    return {"platform": platform.system(), "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version, "pins": installed, "pin_mismatches": mismatch,
            "approved_runtime_exact": platform.python_version() == "3.12.16" and sqlite3.sqlite_version == "3.55.0"}


def protected_hashes():
    return {str(p.relative_to(ROOT)): digest(p) for p in (
        ROOT / "data/opsintel.sqlite3", ROOT / "requirements.txt",
        ROOT / "requirements-linux.lock", ROOT / "docs/Blueprint Reference.md",
        ROOT / "docs/OpsIntel Operations Dashboard Interface.png",
        ROOT / "app/static/vendor/chart.umd.min.js",
    )}


def terminate(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@contextmanager
def test_server(root):
    """Refuse an existing port; use only the dedicated temporary target."""
    directory = root / "database"
    directory.mkdir()
    upgrade_head(DatabaseTarget.temporary(directory.resolve()))
    with socket.socket() as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", 8000))
        except OSError as exc:
            raise CheckFailed("Port 8000 is occupied; stop your existing local OpsIntel instance first.") from exc
    with (root / "server.log").open("wb") as log, httpx.Client(
        base_url=ORIGIN, trust_env=False, timeout=20, follow_redirects=False
    ) as client:
        proc = subprocess.Popen(
            [sys.executable, "-c", SERVER_CODE, str(directory.resolve())],
            cwd=ROOT, stdout=log, stderr=log,
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                require(proc.poll() is None, "Isolated server exited before readiness.")
                try:
                    response = client.get("/health")
                    if response.status_code == 200 and response.json() == {"status": "ok"}:
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(.1)
            else:
                raise CheckFailed("Isolated server did not become ready.")
            page = client.get("/")
            require(page.status_code == 200 and "No dataset selected" in page.text,
                    "Initial empty page not served.")
            token = re.search(r'name="opsintel-csrf" content="([^"]+)"', page.text)
            require(token is not None, "CSRF token missing from initial page.")
            require(client.get(API + "/datasets").json()["data"]["total"] == "0",
                    "Test server did not start with an empty dataset store.")
            yield client, {"Origin": ORIGIN, "X-OpsIntel-CSRF": token[1]}
        finally:
            terminate(proc)


def api_get(c, path):
    res = c.get(path)
    require(res.status_code == 200, f"GET {path} returned {res.status_code}")
    return res.json()["data"]


def api_write(c, headers, method, path, body, expected):
    res = c.request(method, path, headers=headers, json=body)
    require(res.status_code == expected, f"{method} {path} returned {res.status_code}, expected {expected}")
    return res.json()["data"]


def select_api(c, headers, identifier):
    return api_write(c, headers, "PATCH", API + "/settings",
                     {"active_dataset_id": identifier, "expected_revision": api_get(c, API + "/settings")["revision"]}, 200)


def seed(c, headers):
    """Small canonical actual incident fixture and literal label fixture."""
    post = lambda path, body: api_write(c, headers, "POST", path, body, 201)
    d = post(API + "/datasets", {"dataset_key": "g51-browser", "name": FIXTURE_LABEL})["id"]
    other = post(API + "/datasets", {"dataset_key": "g51-literal", "name": LITERAL_LABEL})["id"]
    p = API + "/datasets/" + d
    select_api(c, headers, d)
    source = post(p + "/sources", {"source_key": "source", "name": "Source"})["id"]
    service = post(p + "/services", {"service_key": "order", "display_name": "Order"})["id"]
    definitions = {m["metric_key"]: m["id"] for m in api_get(c, p + "/metric-definitions")["items"]}
    for key, representation in (
        ("cpu_usage", "gauge"), ("error_rate", "count_ratio"),
        ("response_time", "sample_mean"), ("db_connections", "gauge"),
    ):
        post(p + "/metric-streams", {"service_id": service, "metric_definition_id": definitions[key],
                                      "source_id": source, "representation": representation})
    push(c, headers, d, "first", [fault(0), ratio(0), ratio(1), cpu(0), cpu(1),
        record("release", "deployment", -1, {"version": "v2.8.0", "deployment_status": "succeeded"})])
    select_api(c, headers, None)
    require(api_get(c, p + "/events")["total"] == "6", "Canonical event fixture incomplete.")
    require(api_get(c, p + "/analysis-runs")["total"] == "0", "Seed admitted an implicit run.")
    return d, other


def push(c, headers, d, key, records):
    return api_write(c, headers, "POST", API + "/datasets/" + d + "/import-batches",
                     {"schema_version": 1, "dataset_id": d, "source_key": "source",
                      "batch_key": key, "records": records}, 201)


def run_status(c, d):
    runs = api_get(c, API + "/datasets/" + d + "/analysis-runs")["items"]
    return runs[0] if runs else None


def wait_run(c, d, timeout=60):
    states = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        latest = run_status(c, d)
        if latest and (not states or states[-1] != latest["status"]):
            states.append(latest["status"])
        if latest and latest["status"] in ("succeeded", "failed"):
            require(latest["status"] == "succeeded", "Fixture analysis failed.")
            return latest, states
        time.sleep(.1)
    raise CheckFailed("Real fixture analysis did not complete.")


def preflight(c, headers, d):
    select_api(c, headers, d)
    p = API + "/datasets/" + d
    rev = api_get(c, p)["input_revision"]
    api_write(c, headers, "POST", p + "/analysis-runs", {"expected_input_revision": rev}, 202)
    latest, states = wait_run(c, d)
    require(latest["service_id"] is None and states == ["queued", "running", "succeeded"],
            "Did not observe all expected real execution states.")
    incidents = api_get(c, p + "/incidents")["items"]
    require(bool(incidents), "Fixture did not publish a real incident.")
    push(c, headers, d, "second", [fault(-2)])
    api_write(c, headers, "POST", p + "/analysis-runs",
              {"expected_input_revision": api_get(c, p)["input_revision"]}, 202)
    second, states2 = wait_run(c, d)
    require(second["id"] != latest["id"] and states2 == ["queued", "running", "succeeded"],
            "Second real analysis state sequence missing.")
    i = incidents[0]["incident"]["id"]
    revisions = api_get(c, p + f"/incidents/{i}/revisions")["items"]
    require(len(revisions) >= 2, "Fixture did not create historical revision.")
    return {"first_run_states": states, "second_run_states": states2,
            "incident_id": i, "revision_count": len(revisions)}


def browser_path(explicit=None):
    choices = [Path(explicit).expanduser()] if explicit else []
    if not explicit:
        for name in ("chrome", "google-chrome", "chromium", "chromium-browser", "msedge"):
            if cmd := shutil.which(name):
                choices.append(Path(cmd))
        if sys.platform == "win32":
            for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
                if base := os.environ.get(env):
                    choices.extend([Path(base) / "Google/Chrome/Application/chrome.exe",
                                    Path(base) / "Microsoft/Edge/Application/msedge.exe"])
        elif sys.platform == "darwin":
            choices.extend([Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")])
    for candidate in choices:
        if not candidate.is_file():
            continue
        # Linux wrappers may be present with no browser payload.
        if sys.platform.startswith("linux"):
            try:
                version = subprocess.run([str(candidate), "--version"], timeout=8, capture_output=True)
                if version.returncode:
                    continue
            except (OSError, subprocess.TimeoutExpired):
                continue
        return candidate
    raise CheckFailed("No usable installed Chrome, Edge or Chromium. Use --browser with an installed executable.")


class LocalWebSocket:
    """Minimal bounded RFC6455 text transport for the ephemeral local CDP target."""
    LIMIT = 32 * 1024 * 1024

    def __init__(self, endpoint, port):
        parsed = urlsplit(endpoint)
        require(parsed.scheme == "ws" and parsed.hostname == "127.0.0.1" and parsed.port == port,
                "Refusing a nonlocal or wrong-port debugger endpoint.")
        require(parsed.path.startswith("/devtools/") and not parsed.query and not parsed.fragment,
                "Unexpected debugger endpoint shape.")
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=20)
        self.stream = self.sock.makefile("rb")
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        try:
            self.sock.sendall((
                f"GET {parsed.path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii"))
            status = self.stream.readline(4096)
            require(status.startswith(b"HTTP/1.1 101 "), "Debugger did not upgrade to WebSocket.")
            headers = {}
            for _ in range(100):
                line = self.stream.readline(8192)
                if line == b"\r\n":
                    break
                require(b":" in line, "Malformed debugger response header.")
                k, v = line.split(b":", 1)
                headers[k.lower()] = v.strip()
            else:
                raise CheckFailed("Debugger handshake headers exceeded bound.")
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            require(headers.get(b"sec-websocket-accept") == accept, "Debugger handshake accept failed.")
        except BaseException:
            self.close()
            raise

    def send(self, payload, opcode=1):
        require(len(payload) <= self.LIMIT, "Debugger frame exceeds limit.")
        n = len(payload)
        suffix = bytes([n | 128]) if n < 126 else (b"\xfe" + struct.pack("!H", n) if n < 65536
                                                               else b"\xff" + struct.pack("!Q", n))
        mask = secrets.token_bytes(4)
        encoded = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(bytes([0x80 | opcode]) + suffix + mask + encoded)

    def read(self, n):
        data = self.stream.read(n)
        if len(data) != n:
            raise CDPError("Debugger connection ended.")
        return data

    def receive(self):
        parts = bytearray()
        started = False
        while True:
            first, second = self.read(2)
            require(not first & 0x70 and not second & 0x80, "Unsupported debugger frame.")
            fin, opcode, size = bool(first & 128), first & 15, second & 127
            if size == 126:
                size = struct.unpack("!H", self.read(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self.read(8))[0]
            require(size + len(parts) <= self.LIMIT, "Debugger message exceeds limit.")
            payload = self.read(size)
            if opcode == 8:
                raise CDPError("Debugger closed connection.")
            if opcode == 9:
                self.send(payload, 10)
                continue
            if opcode == 10:
                continue
            require((opcode == 1 and not started) or (opcode == 0 and started), "Unexpected debugger frame opcode.")
            started = True
            parts.extend(payload)
            if fin:
                return json.loads(parts.decode("utf-8"))

    def close(self):
        try:
            self.stream.close()
        finally:
            self.sock.close()


class CDP:
    def __init__(self, endpoint, port):
        self.ws = LocalWebSocket(endpoint, port)
        self.sequence = 0
        self.requests = []
        self.responses = []
        self.errors = []
        self.network_errors = []
        self.canceled = []
        self.dialogs = 0
        self.run_statuses = []

    def event(self, data):
        method, p = data.get("method"), data.get("params", {})
        if method == "Network.requestWillBeSent":
            r = p["request"]
            self.requests.append({"method": r["method"], "url": r["url"],
                                  "request_id": p.get("requestId")})
        elif method == "Network.responseReceived":
            r = p["response"]
            h = {k.lower(): v for k, v in r["headers"].items()}
            self.responses.append({"url": r["url"], "status": int(r["status"]),
                                   "cache_control": h.get("cache-control"), "csp": h.get("content-security-policy"),
                                   "request_id": p.get("requestId")})
        elif method == "Network.loadingFailed":
            self.canceled.append({"request_id": p.get("requestId"), "canceled": bool(p.get("canceled")),
                                  "error": p.get("errorText", "")})
        elif method == "Runtime.exceptionThrown":
            self.errors.append({"kind": "exception", "text": p.get("exceptionDetails", {}).get("text", "")})
        elif method == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.errors.append({"kind": "console", "text": "browser console.error"})
        elif method == "Log.entryAdded":
            entry = p["entry"]
            if entry.get("level") == "error":
                item = {"kind": entry.get("source"), "text": entry.get("text", "")[:300], "url": entry.get("url")}
                (self.network_errors if entry.get("source") == "network" else self.errors).append(item)
        elif method == "Page.javascriptDialogOpening":
            self.dialogs += 1

    def call(self, method, **params):
        self.sequence += 1
        ident = self.sequence
        self.ws.send(json.dumps({"id": ident, "method": method, "params": params}).encode())
        while True:
            data = self.ws.receive()
            if data.get("id") == ident:
                if "error" in data:
                    raise CDPError(f"{method}: {data['error'].get('message', 'CDP failure')}")
                return data.get("result", {})
            self.event(data)

    def enable(self):
        for method in ("Page.enable", "Runtime.enable", "Network.enable", "Log.enable"):
            self.call(method)
        self.call("Network.setCacheDisabled", cacheDisabled=True)

    def js(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if result.get("exceptionDetails"):
            raise CDPError("Runtime.evaluate failed: " + result["exceptionDetails"].get("text", "unknown"))
        return result.get("result", {}).get("value")

    def wait(self, expression, message, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                value = self.js(expression)
                if value:
                    return value
            except CDPError as exc:
                if not any(s in str(exc).lower() for s in ("context", "navigat", "inspected target")):
                    raise
            time.sleep(.08)
        raise CheckFailed(message)

    def ready(self):
        self.wait("document.readyState === 'complete' && !!document.body", "Document did not finish loading.")

    def go(self, path, final=None):
        self.call("Page.bringToFront")
        require(path.startswith("/") and not path.startswith("//"), "Not a local application path.")
        result = self.call("Page.navigate", url=ORIGIN + path)
        require(not result.get("errorText"), f"Browser navigation failed for {path}.")
        final = final or path
        self.wait(f"location.origin === {json.dumps(ORIGIN)} && location.pathname+location.search === {json.dumps(final)} && document.readyState === 'complete' && !!document.body",
                  f"Browser did not reach {final}.")

    def viewport(self, width, height):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                  deviceScaleFactor=1, mobile=False, screenWidth=width, screenHeight=height)
        self.wait(f"innerWidth === {width} && innerHeight === {height}", "Viewport size not applied.")

    def click(self, selector):
        self.call("Page.bringToFront")
        box = self.js(f"""(() => {{const e=document.querySelector({json.dumps(selector)});
            if (!e || e.disabled || !e.getClientRects().length) return null;
            e.scrollIntoView({{block:'center',inline:'nearest'}});
            const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
            const top=document.elementFromPoint(x,y);
            return e===top || e.contains(top) ? [x,y] : null;}})()""")
        require(box is not None, f"Real browser control unavailable or obscured: {selector}")
        x, y = box
        self.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
        self.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)

    def key(self, key, value):
        self.call("Page.bringToFront")
        self.call("Input.dispatchKeyEvent", type="rawKeyDown", key=key, code=key, windowsVirtualKeyCode=value)
        self.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=key, windowsVirtualKeyCode=value)

    def choose(self, selector, value):
        # Native select's value/change in the actual browser DOM; click Apply
        # separately through real CDP mouse input to test explicit mutation.
        require(self.js(f"""(() => {{const e=document.querySelector({json.dumps(selector)});
           if(!e || e.disabled) return false; e.value={json.dumps(value)};
           if(e.value!=={json.dumps(value)}) return false;
           e.dispatchEvent(new Event('change',{{bubbles:true}}));return true;}})()"""),
                f"Select value not available: {selector}")

    def nav(self, path):
        self.click(f"nav a[href={json.dumps(path)}]")
        self.wait(f"location.pathname === {json.dumps(path)} && document.readyState === 'complete'",
                  f"Navigation link did not open {path}.")
        require(self.js(f"document.querySelector('nav a[aria-current=page]')?.getAttribute('href') === {json.dumps(path)}"),
                f"Current navigation indicator wrong for {path}.")

    def refresh(self):
        previous = self.js("performance.timeOrigin")
        self.click("#refresh")
        self.wait(f"performance.timeOrigin !== {previous} && document.readyState === 'complete'",
                  "Refresh did not reload.")

    def screenshot(self, path, width, height):
        self.ready()
        png = base64.b64decode(self.call("Page.captureScreenshot", format="png", fromSurface=True)["data"])
        require(png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack("!II", png[16:24]) == (width, height),
                "Browser screenshot dimensions do not match requested viewport.")
        path.write_bytes(png)

    def layout(self, width, height, mobile=False):
        result = self.js("""(() => {
           const q=s=>document.querySelector(s), r=s=>q(s).getBoundingClientRect();
           const rect=s=>{const b=r(s);return {left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height}};
           const visible=s=>getComputedStyle(q(s)).display!=='none';
           return {viewport:[innerWidth,innerHeight],scrollWidth:document.documentElement.scrollWidth,
             header:rect('.topbar'),workspace:rect('.workspace'),sidebar:rect('.sidebar'),
             sidebarVisible:visible('.sidebar'),toggleVisible:visible('#nav-toggle'),
             headerColor:getComputedStyle(q('.topbar')).backgroundColor,
             sidebarColor:getComputedStyle(q('.sidebar')).backgroundColor,
             workspaceColor:getComputedStyle(q('.workspace')).backgroundColor,
             controls:[...document.querySelectorAll('.header-controls button,.header-controls select')]
               .filter(e=>e.getClientRects().length).map(e=>({id:e.id,left:e.getBoundingClientRect().left,right:e.getBoundingClientRect().right})),
             chartVersion:window.Chart?.version};})()""")
        require(result["viewport"] == [width, height], "Unexpected CSS viewport.")
        require(result["scrollWidth"] <= width + 1, f"Horizontal overflow at {width}x{height}.")
        require(result["workspace"]["width"] > 0, "Workspace did not render.")
        require(all(x["left"] >= -1 and x["right"] <= width+1 for x in result["controls"]),
                "Header control clipped.")
        require(result["headerColor"] == "rgb(17, 26, 44)" and
                result["sidebarColor"] == "rgb(20, 29, 49)" and
                result["workspaceColor"] == "rgb(243, 245, 250)", "Shared palette not applied.")
        require(result["chartVersion"] == "4.6.2", "Pinned local Chart.js did not execute.")
        if mobile:
            require(result["toggleVisible"] and not result["sidebarVisible"], "Mobile collapsed navigation incorrect.")
        else:
            require(not result["toggleVisible"] and result["sidebarVisible"]
                    and abs(result["sidebar"]["width"] - 218) <= 1, "Desktop sidebar geometry incorrect.")
        return result

    def close(self):
        self.ws.close()


@contextmanager
def launch_browser(executable, root):
    profile = root / "browser-profile"
    profile.mkdir()
    with (root / "browser.log").open("wb") as log, httpx.Client(trust_env=False, timeout=10) as client:
        proc = subprocess.Popen([str(executable),
            "--headless=new", f"--user-data-dir={profile}", "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--disable-component-update", "--disable-default-apps",
            "--disable-sync", "--disable-extensions", "--window-size=1920,1080", "about:blank"],
            stdout=log, stderr=log)
        tabs = []
        root_cdp = None
        try:
            active = profile / "DevToolsActivePort"
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and not active.is_file():
                require(proc.poll() is None, "Installed browser exited before debugger readiness.")
                time.sleep(.1)
            require(active.is_file(), "Installed browser did not start its local debugger.")
            port = int(active.read_text().splitlines()[0])
            require(1024 < port < 65536 and port != 8000, "Unexpected local debugger port.")
            base = f"http://127.0.0.1:{port}"
            res = client.get(base + "/json/version")
            require(res.status_code == 200, "Local browser debugger version request failed.")
            version = res.json()
            root_cdp = CDP(version["webSocketDebuggerUrl"], port)

            def new_tab():
                res = client.put(base + "/json/new?about:blank")
                require(res.status_code == 200, "Could not create isolated test tab.")
                tab = CDP(res.json()["webSocketDebuggerUrl"], port)
                tabs.append(tab)
                tab.enable()
                return tab

            yield new_tab, {"browser": version["Browser"], "protocol": version["Protocol-Version"]}
        finally:
            for tab in tabs:
                tab.close()
            if root_cdp:
                try:
                    root_cdp.call("Browser.close")
                except (OSError, CDPError, CheckFailed):
                    pass
                finally:
                    root_cdp.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                terminate(proc)


def run_browser(c, headers, d, other, new_tab, output, result):
    a, b = new_tab(), new_tab()
    p = API + "/datasets/" + d
    path = lambda key, ident=d: f"/d/{ident}/{key}"
    checks = result["checks"]
    layouts = result["layouts"]
    def checked(label):
        checks.append(label)
        print("PASS:", label, flush=True)
    def word(tab, phrase):
        return tab.js(f"document.body.innerText.includes({json.dumps(phrase)})")
    def active(tab, ident):
        tab.wait(f"document.body.dataset.active === {json.dumps(ident)} && document.readyState==='complete'",
                 "Active browser selection did not update.")
    def snapshot(tab, name, wh, mobile=False):
        tab.viewport(*wh)
        layouts[name] = tab.layout(*wh, mobile=mobile)
        tab.screenshot(output / f"{name}.png", *wh)

    try:
        a.viewport(1672, 941)
        b.viewport(1920, 1080)
        a.go("/")
        require(word(a, "No dataset selected") and a.js("document.querySelectorAll('.kpi-value').length===4 && [...document.querySelectorAll('.kpi-value')].every(e=>e.textContent==='—')"), "Empty KPI state fabricated data.")
        require(a.js("!document.querySelector('#analyze') && document.querySelector('#dataset-apply').disabled"),
                "Empty view exposes unsupported actions.")
        snapshot(a, "01-empty-1672x941", SCREENSHOTS[0])
        a.key("Tab", 9)
        a.wait("document.activeElement?.classList.contains('skip-link')", "Keyboard skip link not focused.")
        require(a.js("getComputedStyle(document.activeElement).outlineStyle !== 'none'"), "Keyboard focus indicator absent.")
        a.key("Enter", 13)
        a.wait("document.activeElement?.id === 'workspace'", "Skip link did not focus main workspace.")
        checked("Empty data state, keyboard skip/focus, actual 1672x941 render.")
        # Separate stale tab is read BEFORE the first browser selection.
        a.go("/settings")
        b.go("/settings")
        before = api_get(c, API + "/settings")
        require(before["active_dataset_id"] is None, "Test did not start unselected.")
        require(a.js("document.querySelectorAll('script').length===2 && Array.from(document.querySelectorAll('#dataset-select option')).some(e=>e.textContent.includes('<script>alert(1)</script>'))"),
                "Literal dataset label escaped incorrectly.")
        a.choose("#dataset-select", d)
        b.choose("#dataset-select", other)
        require(api_get(c, API + "/settings") == before and a.js("!document.querySelector('#dataset-apply').disabled"),
                "Dataset selection wrote before Apply.")
        a.click("#dataset-apply")
        active(a, d)
        require(api_get(c, API + "/settings")["active_dataset_id"] == d, "Selection not committed.")
        b.click("#dataset-apply")
        b.wait("!document.querySelector('#shell-error').hidden", "Stale selection did not show conflict.")
        require(api_get(c, API + "/settings")["active_dataset_id"] == d, "Stale tab replaced active selection.")
        b.click("#retry-refresh")
        active(b, d)
        checked("Explicit dataset Apply, escaped label, two-tab stale CAS conflict and recovery.")
        a.go("/", path("dashboard"))
        require(a.js("document.querySelector('nav a[aria-current=page]')?.getAttribute('href') === " + json.dumps(path("dashboard"))), "Active root redirect did not identify Dashboard.")
        require(word(a, "Imported data") and word(a, "Active selection") and word(a, FIXTURE_LABEL), "Dataset context missing.")
        snapshot(a, "02-selected-1672x941", SCREENSHOTS[0])
        snapshot(a, "03-selected-1920x1080", SCREENSHOTS[1])
        settings = api_get(c, API + "/settings")
        dataset = api_get(c, p)["input_revision"]
        for key in ("incidents", "events", "logs", "metrics", "deployments", "services", "analytics"):
            a.nav(path(key))
            require(a.js(f"document.body.dataset.dataset === {json.dumps(d)}"), f"Scope lost on {key}.")
        a.nav("/settings")
        a.nav(path("dashboard"))
        require(api_get(c, API + "/settings") == settings and api_get(c, p)["input_revision"] == dataset
                and api_get(c, p + "/analysis-runs")["total"] == "0", "Page navigation wrote state.")
        checked("Nine actual sidebar links and read-only dataset scope across all primary views.")
        a.nav(path("events"))
        choice = a.js("""(() => {const e=document.querySelector('#range-select'),o=[...e.options].find(x=>x.textContent.trim()==='Last 1 hour');
                                 return o && {value:o.value,from:o.dataset.from,to:o.dataset.to};})()""")
        require(choice and choice["to"].endswith(".000001Z"), "Microsecond range option missing.")
        a.choose("#range-select", choice["value"])
        a.wait(f"new URL(location.href).searchParams.get('from')==={json.dumps(choice['from'])} && new URL(location.href).searchParams.get('to')==={json.dumps(choice['to'])} && document.readyState==='complete'",
               "Event range did not navigate with exact bounds.")
        a.refresh()
        require(a.js(f"new URL(location.href).searchParams.get('to') === {json.dumps(choice['to'])}"), "Refresh lost event range.")
        require(api_get(c, API + "/settings") == settings and api_get(c, p)["input_revision"] == dataset
                and api_get(c, p + "/analysis-runs")["total"] == "0", "Range/refresh wrote state.")
        checked("Exact UTC microsecond event range and refresh without mutation.")
        a.nav(path("dashboard"))
        a.click("#analyze")
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Queued' && document.querySelector('#analyze').disabled", "Queued browser state not observed.")
        a.run_statuses.append("queued")
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Running' && document.querySelector('#analyze').disabled", "Running browser state not observed.")
        a.run_statuses.append("running")
        snapshot(a, "04-analysis-running", SCREENSHOTS[1])
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Succeeded' && document.readyState==='complete' && !document.querySelector('#analyze').disabled", "Terminal browser state missing.", timeout=60)
        a.run_statuses.append("succeeded")
        first = run_status(c, d)
        require(first["status"] == "succeeded" and first["service_id"] is None and api_get(c, p + "/analysis-runs")["total"] == "1",
                "Analyze did not admit exactly one real dataset-wide run.")
        a.nav(path("incidents"))
        incident = api_get(c, p + "/incidents")["items"][0]
        iid, rid = incident["incident"]["id"], incident["revision"]["id"]
        detail = path("incidents/" + iid)
        a.click(f"a[href={json.dumps(detail)}]")
        a.wait(f"location.pathname==={json.dumps(detail)} && document.readyState==='complete'", "Actual incident detail hyperlink failed.")
        require(word(a, "Incident Details"), "Incident detail rendering missing.")
        checked("Real queued/running/terminal browser polling, one full-dataset run, actual tenth incident detail route.")
        # Add late real evidence through the approved API: import UI is G5.5.
        push(c, headers, d, "second", [fault(-2)])
        a.nav(path("dashboard"))
        a.click("#analyze")
        a.wait("document.querySelector('#run-state')?.textContent.trim()==='Running'", "Second real run did not become running.")
        a.choose("#dataset-select", other)
        a.click("#dataset-apply")
        a.wait(f"location.pathname==={json.dumps(path('dashboard',other))} && document.readyState==='complete'",
               "Dataset scope did not switch during actual run.")
        active(a, other)
        second, _ = wait_run(c, d)
        require(second["id"] != first["id"], "Second run was not a new attempt.")
        require(word(a, LITERAL_LABEL) and a.js("document.querySelector('#run-state').textContent.trim()==='Not run'"),
                "Old run state appeared on another dataset.")
        old_polls = sum(r["url"].startswith(ORIGIN+p+"/analysis-runs/") for r in a.requests)
        time.sleep(1)
        a.js("document.body.dataset.dataset")
        require(sum(r["url"].startswith(ORIGIN+p+"/analysis-runs/") for r in a.requests) == old_polls,
                "Old-scope polling continued after navigation.")
        b.go(path("dashboard"))
        require(word(b, "Read-only view") and not b.js("!!document.querySelector('#analyze')"), "Inactive page exposed analysis action.")
        a.choose("#dataset-select", d)
        a.click("#dataset-apply")
        a.wait(f"location.pathname==={json.dumps(path('dashboard'))} && document.readyState==='complete'", "Return to original scope failed.")
        a.go(detail + "?revision_id=" + rid)
        require(word(a, "Viewing historical revision (read-only)"), "Historical revision not identified.")
        a.click(f"a[href={json.dumps(detail)}]")
        a.wait(f"location.pathname==={json.dumps(detail)} && !location.search && document.readyState==='complete'", "Current revision link failed.")
        require(not word(a, "Viewing historical revision"), "Historical marker leaked into current revision.")
        checked("Scope switch during real run, no old-scope polling/state, inactive guard and historical revision navigation.")
        a.go("/d/999999/dashboard")
        require(word(a, "Page unavailable"), "Bad dataset route did not present scoped error page.")
        a.go(detail + "?revision_id=999999")
        require(word(a, "Page unavailable"), "Bad revision route did not present scoped error page.")
        a.go(path("dashboard"))
        snapshot(a, "05-mobile-390x844", SCREENSHOTS[2], mobile=True)
        a.click("#nav-toggle")
        a.wait("document.querySelector('#nav-toggle').getAttribute('aria-expanded')==='true' && getComputedStyle(document.querySelector('.sidebar')).display!=='none'", "Mobile menu did not expand.")
        a.screenshot(output/"06-mobile-menu-390x844.png", *SCREENSHOTS[2])
        a.key("Escape", 27)
        a.wait("document.querySelector('#nav-toggle').getAttribute('aria-expanded')==='false' && document.activeElement.id==='nav-toggle'", "Mobile Escape/focus restoration failed.")
        require(a.js("document.documentElement.scrollWidth<=innerWidth+1"), "Mobile viewport overflow.")
        checked("Scoped bad-ID error pages, mobile render, navigation toggle and Escape focus restoration.")
        # Drain actual events before network/console checks; no credential headers or bodies saved.
        for tab in (a, b):
            tab.js("document.readyState")
        requests = a.requests + b.requests
        responses = a.responses + b.responses
        require(all(r["url"].startswith(ORIGIN+"/") or r["url"] == ORIGIN or r["url"].startswith("data:") for r in requests),
                "External page request observed.")
        local = [r for r in responses if r["url"].startswith(ORIGIN+"/")]
        require(bool(local) and all(r["cache_control"] == "no-store" and "frame-ancestors 'none'" in (r["csp"] or "") for r in local),
                "Missing CSP/no-store on actual browser response.")
        for url in ("/static/css/shell.css","/static/js/shell.js","/static/vendor/chart.umd.min.js"):
            require(any(r["url"]==ORIGIN+url and r["status"]==200 for r in local), f"Local asset not loaded: {url}")
        require(sum(r["method"]=="POST" and r["url"]==ORIGIN+p+"/analysis-runs" for r in requests)==2,
                "Unexpected browser analysis mutations.")
        require(all(r["method"]=="GET" or (r["method"]=="PATCH" and r["url"]==ORIGIN+API+"/settings") or
                    (r["method"]=="POST" and r["url"]==ORIGIN+p+"/analysis-runs") for r in requests),
                "Unexpected browser write.")
        require(not (a.errors or b.errors or a.dialogs or b.dialogs), "Browser JS/console error or unexpected dialog.")
        expected_bad = {ORIGIN+API+"/settings":409, ORIGIN+"/d/999999/dashboard":404,
                        ORIGIN+detail+"?revision_id=999999":404, ORIGIN+"/favicon.ico":404}
        require(all(r["status"]<400 or expected_bad.get(r["url"])==r["status"] for r in local),
                "Unexpected failed local browser response.")
        require(all(r["canceled"] or r["error"]=="net::ERR_ABORTED" for r in a.canceled+b.canceled),
                "Unexpected browser network loading failure.")
        require(all(r["url"] in expected_bad or (not r["url"] and any(str(code) in r["text"] for code in (404,409)))
                    for r in a.network_errors+b.network_errors), "Unexpected browser resource error log.")
        checked("Actual browser network: local assets/API only; CSP/no-store; no unexpected writes or JS errors.")
    finally:
        # Preserve observations even when a check fails; never store CSRF/token,
        # browser debugger endpoint, temp profile, or raw request/response body.
        result["browser_observation"] = {
            "requests": a.requests+b.requests, "responses": a.responses+b.responses,
            "javascript_errors": a.errors+b.errors, "resource_log_errors": a.network_errors+b.network_errors,
            "loading_failures": a.canceled+b.canceled, "dialogs": a.dialogs+b.dialogs,
            "first_run_browser_states": a.run_statuses,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="Path to an already installed Chrome, Edge, or Chromium executable.")
    parser.add_argument("--preflight-only", action="store_true", help="Exercise fixture/server without browser; never passes G51-V01.")
    parser.add_argument("--output", type=Path, help="New evidence directory; must not already exist.")
    args = parser.parse_args()
    timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
    output = (args.output or ROOT.parent / ("G51-V01-evidence-" + timestamp)).resolve()
    require(not output.exists(), "Output directory already exists; choose a new directory.")
    output.mkdir(parents=True)
    before = protected_hashes()
    result = {"gate": "G51-V01", "status": "BLOCKED_OR_FAILED", "checks": [], "layouts": {},
              "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "fixture_only_timing": {"queued_delay_s": 2.5, "running_compute_delay_s": 5},
              "protected_before": before}
    code = 1
    try:
        result["environment"] = environment_details()
        require(not result["environment"]["pin_mismatches"], "Installed packages do not match the approved lock. Use the verified environment; do not change pins.")
        require(sys.version_info[:2] == (3, 12), "Use the approved Python 3.12 environment.")
        browser = None if args.preflight_only else browser_path(args.browser)
        with tempfile.TemporaryDirectory(prefix="opsintel-g51-v01-") as temp:
            root = Path(temp).resolve()
            require(ROOT not in root.parents and root != ROOT, "Temporary directory inside project prohibited.")
            with test_server(root) as (c, headers):
                d, other = seed(c, headers)
                if args.preflight_only:
                    result["fixture_preflight"] = preflight(c, headers, d)
                    result["status"] = "PREFLIGHT_PASSED_BROWSER_NOT_RUN"
                    code = 0
                else:
                    with launch_browser(browser, root) as (new_tab, browser_info):
                        result["browser"] = browser_info
                        run_browser(c, headers, d, other, new_tab, output, result)
                    result["status"] = "BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
                    code = 0
    except (Exception, KeyboardInterrupt) as exc:
        result["failure"] = f"{type(exc).__name__}: {exc}"
        print("NOT PASSED:", result["failure"], flush=True)
    finally:
        result["protected_after"] = protected_hashes()
        result["protected_unchanged"] = before == result["protected_after"]
        if not result["protected_unchanged"]:
            result["status"] = "PROTECTED_INPUT_CHANGED"
            code = 1
        result["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        (output/"G51-V01-result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        archive = shutil.make_archive(str(output), "zip", root_dir=output)
        print("Status:", result["status"])
        print("Evidence ZIP:", archive)
        print("Do not mark G5.1 approved until actual browser evidence and screenshots are reviewed.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
