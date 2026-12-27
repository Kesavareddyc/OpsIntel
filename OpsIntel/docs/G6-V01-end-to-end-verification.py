"""G6 integration runner. Real local process, disposable migrated data only.

Default: actual Chrome/Edge UI journey. --http-only is independent live HTTP,
restart/crash and isolation proof, never a browser pass. No new dependencies,
no production changes, no listener override or real-user-data access.
"""
from __future__ import annotations

import argparse
import errno
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "docs" / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
v = load("g56", "G56-V01-browser-verification.py")
g, m, d52 = v.g, v.g55, v.g52
from app.config import DatabaseTarget
from app.persistence.migrate import upgrade_head
import httpx
from docs import g6_process_identity as owner

B = g.API
NOTE = "G6 operator disposition — not a claim of measured recovery."
LITERAL = "<script>window.g6LiteralExecuted=true</script>"
# B02: fixed-port, private-child lifecycle only. No reuse on Windows.
# Initial guard is immediate; delay is permitted only after a proven clean
# exit of our previous child. Five minutes bounds Windows socket release.
HOST, PORT = "127.0.0.1", 8000
PORT_RELEASE_TIMEOUT = 300.0
PORT_RELEASE_INTERVAL = .25
SHUTDOWN_TIMEOUT = 40.0
START_TIMEOUT = 30.0

SERVER = """
import asyncio
import os
from pathlib import Path
import socket
import sys
import threading
import uvicorn
from app.config import DatabaseTarget
from app.main import create_app
from docs import g6_process_identity as owner

ready, stopped = Path(sys.argv[2]), Path(sys.argv[3])
shutdown_requested = threading.Event()
challenge = owner.read_challenge()
identity = owner.current_identity()
def marker(path, phase):
    owner.write_marker(path, challenge, identity, phase)

class OwnedServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started:
            loop = asyncio.get_running_loop()
            def control():
                # Only the parent's private stdin pipe, never a public route
                # or a process-name/port-based signal. EOF cleans up if the
                # parent exits. os.read avoids a daemon buffered-I/O lock.
                os.read(sys.stdin.fileno(), 1)
                shutdown_requested.set()
                try:
                    loop.call_soon_threadsafe(setattr, self, "should_exit", True)
                except RuntimeError:
                    pass
            threading.Thread(target=control, daemon=True).start()
            marker(ready, "ready")

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
    # Repeat exclusive ownership in the real child (not just a probe).
    # If a competing process wins the race, bind/listen fails before ready.
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 8000))
    listener.listen()
    server = OwnedServer(uvicorn.Config(
        create_app(DatabaseTarget.temporary(Path(sys.argv[1]))),
        host="127.0.0.1", port=8000, workers=1, reload=False,
        proxy_headers=False, forwarded_allow_ips="", access_log=False,
        server_header=False, timeout_graceful_shutdown=25))
    server.run(sockets=[listener])
    if (server.started and shutdown_requested.is_set() and not server.force_exit
        and server.lifespan.shutdown_event.is_set()
        and not server.lifespan.shutdown_failed and not server.lifespan.error_occurred):
        marker(stopped, "stopped")
"""
LOCK = """
from pathlib import Path
import sys
from app.config import DatabaseTarget
from app.persistence.database import Database, DatabaseInUse
try:
    with Database(DatabaseTarget.temporary(Path(sys.argv[1]))).open(): pass
except DatabaseInUse:
    print('DatabaseInUse',flush=True)
    sys.exit(73)
raise SystemExit(0)
"""
# Fault injection in a separate child only, using actual domain methods;
# no fixture row fabrication. Crash after real admission; in the real stream
# evaluation; or after real signal writes while publish transaction is open.
CRASH = """
from pathlib import Path
import os,sys
from app.config import DatabaseTarget
from app.persistence.database import Database
from app.application.analysis import Analysis
import app.application.analysis as mod
with Database(DatabaseTarget.temporary(Path(sys.argv[1]))).open() as db:
    a=Analysis(db)
    admission=a.admit(int(sys.argv[2]),expected_input_revision=int(sys.argv[3]))
    assert not admission.replayed
    print(admission.run_id,flush=True)
    stage=sys.argv[4]
    if stage=='queued': os._exit(73)
    if stage=='compute':
        original=mod.evaluate_stream
        def crash(*args,**kwargs):
            original(*args,**kwargs)
            os._exit(73)
        mod.evaluate_stream=crash
    elif stage=='publish':
        original=mod.p.persist_signals
        def crash(*args,**kwargs):
            result=original(*args,**kwargs)
            assert result[0], 'no real signals to exercise publication rollback'
            os._exit(73)
        mod.p.persist_signals=crash
    else: raise AssertionError(stage)
    a.execute(admission)
raise AssertionError('trigger did not crash')
"""

def req(ok, msg):
    g.require(ok, msg)
def api(c,path):
    return g.api_get(c,path)
def base(d):
    return B+"/datasets/"+d
def check(result, msg):
    v.check(msg,result)

def probe_port():
    """Bind-only guard; never connect to or signal an unknown listener."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((HOST, PORT))


def port_guard(after_owned_exit, evidence):
    """Bounded retries ONLY for a normal owned restart, never initial use."""
    started = time.monotonic()
    deadline = started + (PORT_RELEASE_TIMEOUT if after_owned_exit else 0)
    evidence.update(after_owned_exit=after_owned_exit, attempts=0,
                    max_wait_seconds=PORT_RELEASE_TIMEOUT if after_owned_exit else 0)
    while True:
        evidence["attempts"] += 1
        try:
            probe_port()
        except OSError as exc:
            details = {"errno": exc.errno, "winerror": getattr(exc, "winerror", None),
                       "message": str(exc)}
            evidence.setdefault("first_bind_error", details)
            evidence["last_bind_error"] = details
            evidence["elapsed_seconds"] = round(time.monotonic()-started, 3)
            # Windows exclusive bind may report WSAEACCES (10013), or
            # WSAEADDRINUSE (10048). Never retry unrelated error classes.
            busy = (exc.errno in (errno.EADDRINUSE, errno.EACCES, 10013, 10048)
                    or getattr(exc, "winerror", None) in (10013, 10048))
            remaining = deadline-time.monotonic()
            if not after_owned_exit or not busy or remaining <= 0:
                evidence["available"] = False
                raise g.CheckFailed("Port 8000 unavailable; do not stop an unrelated instance. "
                                    + ("Bounded owned-restart guard expired or failed. " if after_owned_exit else "")
                                    + str(exc)) from exc
            if evidence["attempts"] == 1:
                print("Waiting for fixed port 8000 after owned server exit (bounded, no process termination).", flush=True)
            time.sleep(min(PORT_RELEASE_INTERVAL, remaining))
        else:
            evidence["available"] = True
            evidence["elapsed_seconds"] = round(time.monotonic()-started, 3)
            return


class Server:
    """Own one server and one real DB; restart same DB without remigration."""
    def __init__(self, tmp, out, result):
        self.db=(tmp/"database").resolve()
        self.db.mkdir()
        upgrade_head(DatabaseTarget.temporary(self.db))
        self.out=out
        self.process=None; self.log=None; self.starts=0
        self.lifecycle=result.setdefault("server_lifecycle", [])
        self.after_owned_exit=False
        self.ready_path=None; self.stopped_path=None; self.entry=None
        self.challenge=None; self.identity=None; self.worker=None
        # Retain one client object for existing journey references, but
        # do not leave pooled idle connections across owned restarts.
        self.c=httpx.Client(base_url=g.ORIGIN,timeout=180,trust_env=False,
                            follow_redirects=False,
                            limits=httpx.Limits(max_keepalive_connections=0))
        self.h=None
    def owned_alive(self):
        return (self.process.poll() is None and
                (self.worker is None or self.worker.poll() is None))

    def start(self):
        req(self.process is None,"Server already owned.")
        entry={"start":self.starts+1,"port":PORT,"host":HOST,"port_guard":{}}
        self.lifecycle.append(entry);self.entry=entry
        port_guard(self.after_owned_exit,entry["port_guard"])
        self.after_owned_exit=False
        self.challenge=secrets.token_hex(32)
        self.identity=None; self.worker=None
        self.starts+=1
        # Markers are per-child, in the private temporary directory, and
        # authenticate the server instance that actually bound and started the app.
        self.ready_path=self.db.parent/f"server-{self.starts}.ready"
        self.stopped_path=self.db.parent/f"server-{self.starts}.stopped"
        req(not self.ready_path.exists() and not self.stopped_path.exists(),"Unexpected existing child marker.")
        self.log=(self.out/f"normal-server-{self.starts}.log").open("wb")
        try:
            self.process=subprocess.Popen(
                [sys.executable,"-c",SERVER,str(self.db),str(self.ready_path),str(self.stopped_path)],
                cwd=ROOT,stdin=subprocess.PIPE,stdout=self.log,stderr=self.log)
            entry["pid"]=self.process.pid  # legacy field; always launcher
            entry["launcher_pid"]=self.process.pid
            entry["runner_pid"]=os.getpid()
            self.process.stdin.write(self.challenge.encode("ascii"))
            self.process.stdin.flush()
            deadline=time.monotonic()+START_TIMEOUT
            while time.monotonic()<deadline:
                req(self.process.poll() is None,"Owned server exited before readiness (possible bind race).")
                identity=owner.read_marker(self.ready_path,self.challenge,"ready")
                if identity is not None:
                    entry["observed_worker_identity"]=identity
                    kind=owner.relationship(identity,self.process.pid,os.getpid(),
                                            windows=sys.platform=="win32")
                    if sys.platform=="win32":
                        self.worker=owner.WindowsWorker(identity)
                    self.identity=identity
                    entry["worker_pid"]=identity["pid"]
                    entry["identity_relationship"]=kind
                    entry["worker_handle_verified"]=self.worker is not None
                    req(self.owned_alive(),"Owned worker exited during identity verification.")
                    entry["owned_ready_marker"]=True
                    break
                time.sleep(.1)
            else: raise g.CheckFailed("Owned server did not prove its own readiness.")
            req(self.owned_alive(),"Owned server exited after readiness.")
            # No HTTP probe is sent until our child has proven actual bind
            # and completed startup. Never make requests to a raced listener.
            while time.monotonic()<deadline:
                req(self.owned_alive(),"Owned server exited before health.")
                try:
                    r=self.c.get("/health")
                    if r.status_code==200 and r.json()=={"status":"ok"}: break
                except (httpx.HTTPError,ValueError): pass
                time.sleep(.1)
            else: raise g.CheckFailed("Owned server not ready.")
            req(self.owned_alive(),"Owned server exited after health.")
            page=self.c.get("/")
            active=api(self.c,B+"/settings")["active_dataset_id"]
            if active is not None:
                target="/d/"+active+"/dashboard"
                req(page.status_code==303 and page.headers.get("location")==target,
                    "Root redirect differs from authoritative selection.")
                page=self.c.get(target)
            req(page.status_code==200,"No actual root page.")
            token=re.search(r'name="opsintel-csrf" content="([^"]+)"',page.text)
            req(token is not None,"No real session token.")
            self.h={"Origin":g.ORIGIN,"X-OpsIntel-CSRF":token[1]}
            req(self.owned_alive(),"Owned server exited before startup verification completed.")
            entry["healthy"]=True
            return self
        except BaseException:
            self.stop(require_graceful=False);raise
    def stop(self, *, require_graceful=True):
        proc=self.process
        if proc is None:
            if self.log is not None: self.log.close();self.log=None
            return
        shutdown={"pid":proc.pid,"launcher_pid":proc.pid,
                  "worker_pid":self.identity["pid"] if self.identity else None,
                  "requested":False,"forced_owned_cleanup":False}
        self.entry["shutdown"]=shutdown
        self.after_owned_exit=False
        try:
            if proc.poll() is None:
                try:
                    proc.stdin.write(b"q");proc.stdin.flush()
                    shutdown["requested"]=True
                except (BrokenPipeError,OSError) as exc:
                    shutdown["pipe_error"]=str(exc)
                finally:
                    try: proc.stdin.close()
                    except OSError as exc: shutdown["pipe_close_error"]=str(exc)
                try:
                    proc.wait(timeout=SHUTDOWN_TIMEOUT)
                except subprocess.TimeoutExpired:
                    # Cleanup only the Popen handle that we created. A
                    # forced stop cannot count as a successful restart.
                    shutdown["forced_owned_cleanup"]=True
                    g.terminate(proc)
            shutdown["returncode"]=proc.poll()
            # Windows requires both the original launcher and the retained,
            # exact worker handle to be exited successfully. No PID-based kill.
            shutdown["worker_returncode"]=(self.worker.poll() if self.worker is not None
                                           else proc.poll() if self.identity else None)
            try:
                stopped=owner.read_marker(self.stopped_path,self.challenge,"stopped")
                shutdown["shutdown_marker"]=self.identity is not None and stopped==self.identity
                shutdown["observed_worker_identity"]=stopped
            except ValueError as exc:
                shutdown["shutdown_marker"]=False
                shutdown["marker_error"]=str(exc)
            graceful=(shutdown["returncode"]==0 and shutdown["worker_returncode"]==0
                      and shutdown["requested"] and shutdown["shutdown_marker"]
                      and not shutdown["forced_owned_cleanup"])
            shutdown["graceful"]=graceful
            req(proc.poll() is not None,"Owned process did not exit.")
            self.process=None
            self.after_owned_exit=graceful and bool(self.entry.get("healthy"))
            if require_graceful:
                req(graceful,"Owned server did not complete graceful shutdown; restart verification failed.")
        finally:
            if proc.stdin is not None and not proc.stdin.closed:
                try: proc.stdin.close()
                except OSError: pass
            if self.worker is not None:
                self.worker.close();self.worker=None
            if self.log is not None: self.log.close();self.log=None
    def restart(self):
        old=self.h.copy()
        previous=self.identity.copy()
        self.stop();self.start()
        req(self.identity!=previous,"Server process identity did not change on restart.")
        req(old!=self.h,"Session token not rotated on process restart.")
        self.entry["session_token_rotated"]=True
        return old
    def close(self, *, require_graceful=True):
        try: self.stop(require_graceful=require_graceful)
        finally: self.c.close()
    def __enter__(self):
        try: return self.start()
        except BaseException: self.close(require_graceful=False);raise
    def __exit__(self, exc_type, exc, traceback):
        self.close(require_graceful=exc_type is None)


def error(r,status,code=None):
    req(r.status_code==status,f"Expected {status}, saw {r.status_code}: {r.request.method} {r.request.url.path}")
    if code: req(r.json()["error"]["code"]==code,"Wrong error code: "+code)
    req(r.headers.get("cache-control")=="no-store" and "frame-ancestors 'none'" in r.headers.get("content-security-policy",""),"Error security headers missing.")
    return {"status":status,"request_id":r.headers.get("x-request-id"),"code":code}

def write(s,method,path,payload,status):
    return g.api_write(s.c,s.h,method,path,payload,status)
def run(s,d,expect_replay=False):
    p=base(d); revision=api(s.c,p)["input_revision"]
    response=write(s,"POST",p+"/analysis-runs",{"expected_input_revision":revision},200 if expect_replay else 202)
    req(response["replayed"]==expect_replay,"Wrong admission replay.")
    row,states=g.wait_run(s.c,d,180)
    req(row["id"]==response["run_id"],"Wrong completed run.")
    return row,states
def command(s,d,i,action,key,note=None,version=None):
    p=base(d)+"/incidents/"+i
    current=api(s.c,p)
    body={"action":action,"command_key":key,"note":note,
          "expected_lifecycle_version":version or current["incident"]["lifecycle_version"],
          "observed_revision_id":current["viewed_revision"]["id"]}
    data=write(s,"POST",p+"/commands",body,200)
    return body,data
def counts(c,d):
    p=base(d)
    return {k:api(c,p+"/"+k)["total"] for k in ("events","incidents","analysis-runs")}
def canonical(c,d):
    snap=api(c,base(d)+"/dashboard")
    f=snap["focal"]
    req(api(c,base(d))["event_count"]=="37448" and snap["active_count"]=="3","Wrong real canonical counts.")
    req(f["viewed_revision"]["severity"]=="critical" and f["hypotheses"][0]["rule_key"]=="H_DB_POOL","Canonical focal hypothesis mismatch.")
    req(len(f["recommendations"])==4 and f["timeline"]["total"]=="57","Canonical advice/evidence mismatch.")
    health={x["display_name"]:x["recorded"]["status"] for x in snap["health"]["services"]}
    req(health=={"Order Service":"unhealthy","Payment Service":"healthy","User Service":"healthy","Web Service":"degraded"},"Wrong canonical health.")
    return snap

def perimeter(s,result):
    c=s.c;p=B+"/datasets"; before=api(c,p)["total"]
    q={"dataset_key":"probe-denied","name":"G6_DENIED_BODY_9b7e"}
    out=[]
    out.append(error(c.get("/health",headers={"Host":"localhost:8000"}),400,"host_not_allowed"))
    out.append(error(c.get("/health",headers={"Origin":"https://example.invalid"}),403,"origin_not_allowed"))
    out.append(error(c.post(p,json=q),403,"origin_not_allowed"))
    out.append(error(c.post(p,headers={"Origin":g.ORIGIN},json=q),403,"csrf_invalid"))
    out.append(error(c.post(p,headers={**s.h,"Sec-Fetch-Site":"cross-site"},json=q),403,"origin_not_allowed"))
    out.append(error(c.post(p,headers={**s.h,"Origin":"null"},json=q),403,"origin_not_allowed"))
    out.append(error(c.post(p,headers={**s.h,"Content-Type":"text/plain"},content="{}"),415,"unsupported_media_type"))
    out.append(error(c.post(p,headers={**s.h,"Content-Type":"application/json"},content=b" "*(1048576+1)),413,"upload_too_large"))
    out.append(error(c.post(p,headers={**s.h,"Content-Type":"application/json"},content=b" "*(2097152+1)),413,"body_too_large"))
    out.append(error(c.post(p,headers={**s.h,"Content-Type":"application/json"},content=b'{"name":"x","name":"y"}'),400,"malformed_json"))
    for path in ("/data/test.sqlite3","/data/opsintel.sqlite3","/docs","/openapi.json","/static/vendor/CHARTJS-LICENSE.txt",
                 "/static/%2e%2e/requirements.txt","/static/vendor/%2e%2e/%2e%2e/app/main.py"):
        r=c.get(path);req(r.status_code in (400,404),"Protected path served: "+path)
        req(not r.content.startswith(b"SQLite format 3") and b"sqlalchemy==" not in r.content,"File contents leaked.")
        out.append({"path":path,"status":r.status_code})
    r=c.get("/static/vendor/chart.umd.min.js")
    req(r.status_code==200 and "javascript" in r.headers["content-type"],"Local chart asset unavailable.")
    req(not any(k.startswith("access-control-allow") for k in c.get("/health").headers),"Unexpected CORS.")
    req(api(c,p)["total"]==before,"Denied requests changed data.")
    probe=subprocess.run([sys.executable,"-c",LOCK,str(s.db)],cwd=ROOT,capture_output=True,text=True,timeout=30)
    req(probe.returncode==73 and "DatabaseInUse" in probe.stdout,"Independent process lock not enforced.")
    result["security"]={"checks":out,"independent_process_lock":probe.stdout.strip(),"dataset_count_unchanged":True}
    check(result,"Actual HTTP Host/origin/token/body/path/asset guards; independent process ownership.")

@contextmanager
def readonly_cursor(s):
    # B04: sqlite3's connection context manages transactions, not lifetime.
    # Close the actual cursor first, then its owning connection, even on error.
    # Keep mode=ro; never rely on collection or suppressed cleanup failures.
    with closing(sqlite3.connect((s.db/"test.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        with closing(db.cursor()) as cursor:
            yield cursor


def inspect_db(s,d=None):
    # Read-only independent connection; no schema or row modification.
    with readonly_cursor(s) as cursor:
        integrity=cursor.execute("pragma integrity_check").fetchall()
        fk=cursor.execute("pragma foreign_key_check").fetchall()
        req(integrity==[("ok",)] and not fk,"SQLite integrity/FK violation.")
        tables=("telemetry_events","detected_signals","incidents","incident_revisions","incident_evidence",
                "cause_hypotheses","recommendations","lifecycle_events")
        return {"integrity":"ok","foreign_key_violations":len(fk),"count":{t:cursor.execute(
            f"select count(*) from {t}"+(" where dataset_id=?" if d is not None else ""),
            (int(d),) if d is not None else ()).fetchone()[0] for t in tables}}

def read_run_status(s,run_id):
    with readonly_cursor(s) as cursor:
        return cursor.execute("select status from analysis_runs where id=?",(int(run_id),)).fetchone()[0]

def recovery(s,d,result):
    c=s.c; rev=api(c,base(d))["input_revision"]
    before=inspect_db(s,d); stages=[]
    # Three real abrupt process exits with no successful publication.
    # Each attempt uses same input until a final normal retry.
    for stage in ("queued","compute","publish"):
        s.stop()
        child=subprocess.run([sys.executable,"-c",CRASH,str(s.db),d,rev,stage],
                             cwd=ROOT,capture_output=True,text=True,timeout=120)
        req(child.returncode==73 and child.stdout.strip().isdigit(),"Crash trigger not reached: "+stage+" "+child.stderr[-300:])
        run_id=child.stdout.strip()
        status=read_run_status(s,run_id)
        req(status==("queued" if stage=="queued" else "running"),"Interrupted state not committed.")
        req(inspect_db(s,d)==before,"Interrupted analysis partially published: "+stage)
        s.start()
        row=api(c,base(d)+"/analysis-runs/"+run_id)
        req(row["status"]=="failed" and row["error_summary"]["code"]=="interrupted","Startup recovery missing: "+stage)
        req(inspect_db(s,d)==before,"Recovery changed raw/derived rows.")
        stages.append({"stage":stage,"abrupt_exit":73,"run_id":run_id,"before_restart":status,"after_restart":row["status"],
                       "error":row["error_summary"],"raw_derived_counts_unchanged":True})
    row,states=run(s,d)
    req(row["attempt_no"]=="4" and api(c,base(d)+"/dashboard")["active_count"]=="1","Normal retry did not publish after three interruptions.")
    result["recovery"]={"stages":stages,"retry":row["id"],"attempt_no":row["attempt_no"],"states":states,
                        "after":inspect_db(s,d)}
    check(result,"Actual queued, compute and publish process exits; startup recovery, rollback and normal retry.")

def http_journey(s,result):
    c=s.c
    result["empty_root"]=v.no_dataset(c)
    req(api(c,B+"/datasets")["total"]=="0","Not a fresh store.")
    perimeter(s,result)
    demo=write(s,"POST",B+"/demo-datasets",{"dataset_key":"g6-canonical","scenario":"operations_incident_v1","seed":42},201)
    d=demo["dataset_id"];g.select_api(c,s.h,d)
    row,states=run(s,d)
    snap=canonical(c,d); f=snap["focal"]; i=f["incident"]["id"]; rid=f["viewed_revision"]["id"]
    result["canonical"]=d52.compare_html(c,d,snap);result["canonical"]["run_id"]=row["id"]
    for k,u in v.routes(d,i).items(): v.audit_html(c.get(u),k)
    for k,u in v.fault_cases(d,i).items(): v.error_html(c,u)
    p=base(d); cmd=p+"/incidents/"+i+"/commands"
    # Independent API evidence IDs, all advice links and raw records.
    detail=api(c,p+"/incidents/"+i)
    req(detail["viewed_revision"]["id"]==rid,"Detail revision mismatch.")
    for kind,entries in (("hypotheses",detail["hypotheses"]),("recommendations",detail["recommendations"])):
        for e in entries: req(api(c,p+"/incidents/"+i+"/revisions/"+rid+"/"+kind+"/"+e["id"]+"/evidence")["total"]!="0","Missing evidence link.")
    replay,_=run(s,d,True);req(replay["id"]==row["id"],"Same input created duplicate run.")
    original=inspect_db(s,d)
    ack,_=command(s,d,i,"acknowledge","g6-ack","G6 acknowledgement")
    again=write(s,"POST",cmd,ack,200);req(again["replayed"],"Exact workflow command not replayed.")
    error(c.post(cmd,headers=s.h,json={**ack,"command_key":"g6-stale"}),409,"stale_lifecycle")
    command(s,d,i,"start","g6-start")
    command(s,d,i,"resolve","g6-resolve",NOTE)
    closed=api(c,p+"/incidents/"+i)
    req(closed["incident"]["status"]=="resolved" and len(closed["lifecycle"])==4,"Resolution ledger mismatch.")
    after=api(c,p+"/dashboard")
    req(after["active_count"]=="2" and next(x["recorded"]["status"] for x in after["health"]["services"] if x["display_name"]=="Order Service")=="unhealthy","Human disposition fabricated recovery.")
    result["lifecycle"]={"incident_id":i,"revision_id":rid,"status":closed["incident"]["status"],"ledger":closed["lifecycle"],
                         "active_after":"2","order_health_after":"unhealthy","analytics":api(c,p+"/analytics")["metrics"]}
    req(api(c,p+"/incidents/"+i+"?revision_id="+rid)["valid_actions"]==[],"Exact historical command guard missing.")
    old=s.restart()
    error(c.post(cmd,headers=old,json=ack),403,"csrf_invalid")
    req(api(c,p+"/incidents/"+i)==closed,"Lifecycle detail did not persist across restart.")
    req(api(c,p+"/dashboard")["active_count"]=="2" and api(c,B+"/settings")["active_dataset_id"]==d,"Restart lost scope/count.")
    check(result,"Real canonical run; independent raw/chart/evidence parity, exact command replay/stale conflict, resolved order remains unhealthy, process restart persists ledger.")
    # Isolated imported fixture created from real normalized typed records.
    imported,empty=g.seed(c,s.h)
    g.select_api(c,s.h,imported)
    p2=base(imported)
    mixed=[g.record("g6-literal","log",-2,{"level":"info","message":LITERAL}),
           g.record("g6-op","operational",-2,{"event_type":"restart","summary":"Recorded restart"})]
    push=g.push(c,s.h,imported,"g6-mixed",mixed)
    req(push["accepted_count"]=="2","Mixed JSON did not commit.")
    repeat=write(s,"POST",p2+"/import-batches",m.envelope(imported,"g6-mixed",mixed,source="source"),200)
    req(repeat["replayed"],"Mixed JSON replay missing.")
    req("&lt;script&gt;" in c.get("/d/"+imported+"/logs").text and LITERAL not in c.get("/d/"+imported+"/logs").text,"Literal log not escaped.")
    csv=m.CSV.replace("2026-01-15T12:02:00Z","2026-01-15T12:04:00Z")
    r=c.post(p2+"/import-batches",headers=s.h,data={"format":"csv","source_key":"source","batch_key":"g6-csv"},files={"file":("telemetry.csv",csv.encode(),"text/csv")})
    req(r.status_code==201,"Real multipart CSV import failed.")
    status=api(c,p2)["event_count"]
    conflict=g.cpu(0,99)
    error(c.post(p2+"/import-batches",headers=s.h,json=m.envelope(imported,"g6-conflict",[conflict],source="source")),409,"event_key_conflict")
    error(c.post(p2+"/import-batches",headers={**s.h,"Content-Type":"application/json"},content=b"{ malformed"),400,"malformed_json")
    req(api(c,p2)["event_count"]==status,"Rejected import committed raw data.")
    recovery(s,imported,result)
    oldi=api(c,p2+"/dashboard")["focal"]["incident"]["id"]
    command(s,imported,oldi,"resolve","g6-import-close",NOTE)
    run(s,imported)
    req(api(c,p2+"/incidents")["total"]=="1","Same input caused recurrence.")
    # Old evidence may revise historical context, not resurrect the closed episode.
    g.push(c,s.h,imported,"g6-late",[g.fault(-3,key="g6-late-fault")]);run(s,imported)
    req(api(c,p2+"/incidents")["total"]=="1","Late old evidence caused false recurrence.")
    g.push(c,s.h,imported,"g6-recurrence",[g.ratio(5),g.ratio(6),g.fault(6,key="g6-fresh-fault")]);run(s,imported)
    cases=api(c,p2+"/incidents")["items"]
    req(len(cases)==2 and {x["incident"]["status"] for x in cases}=={"resolved","open"},"Fresh recurrence not separate.")
    req(api(c,p2+"/incidents/"+oldi)["incident"]["status"]=="resolved","Old episode was reopened.")
    result["imported"]={"id":imported,"mixed_json":push,"csv_status":201,"replay":True,
                        "late_no_false_recurrence":True,"incidents":[x["incident"] for x in cases],"rejected_no_raw_write":True}
    check(result,"Real mixed JSON/CSV, exact replay, atomic rejected batch and late vs distinct recurring episode.")
    # Read empty dataset and empty analysis, no fake KPI.
    g.select_api(c,s.h,empty);emptyrun,_=run(s,empty)
    emptydash=api(c,base(empty)+"/dashboard")
    req(emptydash["active_count"]=="0" and emptydash["event_range"] is None and emptydash["focal"] is None and not emptydash["series"]
        and all(emptydash["metrics"][k]=={"metric_key":k,"value":None,"reason":"no_data","comparison":None}
                for k in ("error_rate","response_time","cpu_usage")),"Empty metrics fabricated.")
    blank=c.get("/d/"+empty+"/dashboard")
    req(blank.status_code==200 and blank.text.count('class="kpi-value" data-value="">—')==3 and 'id="dashboard-chart"' not in blank.text,
        "Empty dashboard fabricated telemetry/chart.")
    req(c.get(base(empty)+"/incidents/"+i).status_code==404,"Cross-scope incident disclosed.")
    result["empty_run"]={"id":emptyrun["id"],"status":emptyrun["status"]}
    g.select_api(c,s.h,imported)
    imported_before=inspect_db(s,imported)
    refused=c.post(p2+"/demo-reset",headers=s.h,json={
        "confirm_dataset_key":"g51-browser","expected_settings_revision":api(c,B+"/settings")["revision"],
        "expected_input_revision":api(c,p2)["input_revision"]})
    req(refused.status_code==403 and inspect_db(s,imported)==imported_before,"Imported dataset reset not protected.")
    g.select_api(c,s.h,d)
    original_imported=inspect_db(s,imported)
    reset={"confirm_dataset_key":"g6-canonical","expected_settings_revision":api(c,B+"/settings")["revision"],
           "expected_input_revision":api(c,base(d))["input_revision"]}
    error(c.post(base(d)+"/demo-reset",headers=s.h,json={**reset,"confirm_dataset_key":"wrong"}),409,"demo_scope_conflict")
    write(s,"POST",base(d)+"/demo-reset",reset,200)
    req(api(c,B+"/settings")["active_dataset_id"] is None,"Reset did not clear selection.")
    error(c.get(base(d)),404,"not_found_in_scope")
    req(c.get("/d/"+d+"/incidents/"+i).status_code==404 and inspect_db(s,imported)==original_imported,"Reset cross-scope or stale link failure.")
    new=write(s,"POST",B+"/datasets",{"dataset_key":"g6-new","name":"New after reset"},201)["id"]
    req(int(new)>int(d),"Recycled dataset identity.")
    req(c.get(base(d)+"/incidents/"+i).status_code==404,"Stale old path remapped.")
    result["reset"]={"old_dataset":d,"new_dataset":new,"old_incident":i,"imported_preserved":True}
    result["final_db"]=inspect_db(s)
    check(result,"Mixed JSON/CSV, replay, atomic rejected batch, late vs recurring case, empty and foreign scope, confirmed reset/import preservation and stale identity.")

def follow_link(a, selector, result):
    # Follow an actually rendered anchor with trusted keyboard activation.
    # Hash anchors may accompany scope; compare network URL without fragment.
    a.call("Page.bringToFront")
    href=a.js(f"document.querySelector({json.dumps(selector)})?.getAttribute('href')")
    req(href and href.startswith("/d/"),"Missing real scoped link: "+selector)
    parts=urlsplit(href); expected=parts.path+("?" + parts.query if parts.query else "")
    before=a.js("performance.timeOrigin");n=len(a.requests)
    req(a.js(f"""(()=>{{const e=document.querySelector({json.dumps(selector)});e.scrollIntoView({{block:'center'}});
        e.focus({{preventScroll:true}});return document.activeElement===e;}})()"""),"Could not focus exact link.")
    a.key("Enter",13)
    a.wait(f"performance.timeOrigin!=={before} && location.pathname+location.search==={json.dumps(expected)} && document.readyState==='complete'","Real link did not open: "+href,60)
    ids={x["request_id"] for x in a.requests[n:] if x["method"]=="GET" and x["url"]==g.ORIGIN+expected}
    req(ids and any(x["request_id"] in ids and x["status"]==200 for x in a.responses),"No actual linked HTTP 200.")
    result.setdefault("scoped_links",[]).append({"href":href,"request_ids":sorted(ids)})

def fresh_skip_keyboard(a, screen, path, detail, result):
    """G6-B01: prove a new real document before the frozen first-Tab audit."""
    a.viewport(1672,941)
    before=a.js("performance.timeOrigin");start=len(a.requests)
    entry=result.setdefault("skip_keyboard",{})[screen]={
        "path":path,"before_document":before,"passed":False}
    # Dashboard is intentionally included: the preceding advisory clicks
    # leave focus in the old document. Never focus/blur the skip target to
    # manufacture a first-Tab pass. All routes use real link navigation.
    if screen=="detail":
        follow_link(a,f'a[href="{detail}"]',result)
    else:
        m.nav(a,path,result)
    a.ready()
    state=a.js("""({document:performance.timeOrigin,path:location.pathname+location.search,
        ready:document.readyState,focused:document.hasFocus(),
        active:{tag:document.activeElement?.tagName,id:document.activeElement?.id,
        css:document.activeElement?.getAttribute('class')}})""")
    entry["before_tab"]=state
    get_ids={r["request_id"] for r in a.requests[start:]
             if r["method"]=="GET" and r["url"]==g.ORIGIN+path}
    entry["get_request_ids"]=sorted(get_ids)
    req(state["document"]!=before and state["path"]==path and state["ready"]=="complete",
        "Skip-link audit requires a fresh document: "+screen)
    req(get_ids and any(r["request_id"] in get_ids and r["status"]==200
                        and r["url"]==g.ORIGIN+path for r in a.responses),
        "Skip-link audit requires actual navigation HTTP 200: "+screen)
    # Passive event trace; the frozen G56 helper still performs genuine
    # Tab/Enter and all original skip-link, outline and workspace assertions.
    a.js(v.TRACE_INSTALL)
    try:
        v.skip_keyboard(a)
        entry["passed"]=True
    finally:
        original_error=sys.exc_info()[0] is not None
        try:
            entry["trace"]=a.js("window.__g56KeyTrace.slice()")
            entry["after"]=a.js("""({active:{tag:document.activeElement?.tagName,
                id:document.activeElement?.id,css:document.activeElement?.getAttribute('class')},
                document:performance.timeOrigin,path:location.pathname+location.search})""")
            a.js(v.TRACE_REMOVE)
        except Exception as exc:
            entry["diagnostic_error"]=f"{type(exc).__name__}: {exc}"
            if not original_error:
                raise

def browser_journey(s,new_tab,out,tmp,result):
    c=s.c;a=new_tab();a.ws.sock.settimeout(180);tabs=[a]
    try:
        a.viewport(1672,941);a.go("/")
        req(m.selected(c) is None and a.js("[...document.querySelectorAll('.kpi-value')].every(e=>e.textContent==='—')"),"Unselected initial KPI.")
        v.shot(a,out,result,"initial-dashboard",(1672,941),"dashboard")
        a.click('.empty-card a[href="/settings"]');a.wait("location.pathname==='/settings' && document.readyState==='complete'","Settings link failed.")
        m.ready(a,"#create-demo button")
        a.click("#create-demo button");m.outcome(a,"Demo created and selected",180)
        d=m.selected(c);p=base(d);root="/d/"+d
        dm=api(c,p);req(dm["kind"]=="demo" and dm["event_count"]=="37448" and api(c,p+"/analysis-runs")["total"]=="0","Demo creation facts.")
        m.refresh(a,"#reset-demo button")
        v.shot(a,out,result,"demo-created",(1672,941),"settings")
        previous=a.js("performance.timeOrigin")
        a.click("#analyze")
        row,_=g.wait_run(c,d,180)
        m.wait_demo_reload(a,d,previous,result)
        snap=canonical(c,d);i=snap["focal"]["incident"]["id"];rid=snap["focal"]["viewed_revision"]["id"];detail=root+"/incidents/"+i
        m.nav(a,root+"/dashboard",result)
        before=counts(c,d)
        # Real select changes the URL; compare independent scoped API values.
        range_choice=a.js("Array.from(document.querySelector('#range-select').options).find(e=>e.textContent.trim()==='Last 1 hour')?.value")
        req(range_choice is not None,"One-hour recorded range missing.")
        stamp=a.js("performance.timeOrigin")
        a.choose("#range-select",range_choice)
        a.wait(f"performance.timeOrigin!=={stamp} && document.readyState==='complete' && new URLSearchParams(location.search).has('from')","Recorded range did not navigate.")
        range_query=a.js("location.search")
        v.shot(a,out,result,"dashboard-range-1h",(1672,941),"dashboard")
        scoped=api(c,p+"/dashboard"+range_query)
        v.check_live_dom(c,a,d,scoped,"dashboard")
        result["range"]={"query":range_query,"active":scoped["active_count"],"metrics":scoped["metrics"]}
        stamp=a.js("performance.timeOrigin")
        a.click("#refresh")
        a.wait(f"performance.timeOrigin!=={stamp} && document.readyState==='complete' && location.search==={json.dumps(range_query)}","Refresh lost selected range.")
        v.check_live_dom(c,a,d,api(c,p+"/dashboard"+range_query),"dashboard")
        m.nav(a,root+"/dashboard",result)
        v.shot(a,out,result,"dashboard-lower-1920",(1920,1080),"dashboard",".dashboard-bottom")
        recs=snap["focal"]["recommendations"][:3]
        a.viewport(390,844)
        contents=a.js("""[...document.querySelectorAll('.action-detail')].map(e=>({title:e.querySelector('summary').textContent,advice:e.querySelector('p').textContent,rationale:e.querySelector('p:last-child').textContent,open:e.open}))""")
        req(contents==[{"title":r["title"],"advice":r["advice"],"rationale":r["rationale"],"open":False} for r in recs],"Rendered advisory text differs from persisted advice.")
        a.click(".action-detail summary")
        req(a.js("document.querySelector('.action-detail').open"),"Real advisory disclosure failed.")
        v.shot(a,out,result,"advisory-expanded-mobile",(390,844),"dashboard",".action-detail")
        a.click(".action-detail summary")
        req(a.js("!document.querySelector('.action-detail').open"),"Real advisory disclosure did not close.")
        for k,u in v.routes(d,i).items():
            fresh_skip_keyboard(a,k,u,detail,result)
            v.ax_audit(a,result,k);v.accessibility_styles(a,result,k)
            v.shot(a,out,result,k+"-1672",v.WIDTHS[0],k)
            v.check_live_dom(c,a,d,snap,k)
            for wh in v.WIDTHS[1:]:v.shot(a,out,result,k+"-"+str(wh[0]),wh,k)
            v.mobile_keyboard(a,out,result,k)
        req(counts(c,d)==before,"Read traversal mutated demo.")
        check(result,"Browser created canonical demo and analyzed; ten actual screens, chart/API IDs, four viewports, keyboard and semantic audit.")
        # All ten genuine fault routes; not just a happy-path screenshot.
        a.viewport(1024,768)
        fault_paths=v.fault_cases(d,i)
        for key,path in fault_paths.items():
            a.go(path)
            req(a.js("!!document.querySelector('#fault-title') && document.body.innerText.includes('Request:') && !document.querySelector('#analyze')"),"Scoped fault not rendered: "+key)
            v.shot(a,out,result,"fault-"+key,(1024,768),"error")
        a.go(root+"/logs")
        m.fill(a,"#investigation-filter input[name=q]","g6-no-match-7e6c98")
        a.click("#investigation-filter button[type=submit]")
        a.wait("new URLSearchParams(location.search).get('q')==='g6-no-match-7e6c98' && document.readyState==='complete' && document.body.innerText.includes('No recorded logs match this scope')","No-match filter did not settle.")
        v.shot(a,out,result,"no-match-logs",(390,844),"logs")
        req(counts(c,d)==before,"Scoped fault or filters mutated demo.")
        # Traverse scoped rendered investigation destinations from actual evidence.
        a.viewport(1672,941);m.nav(a,root+"/incidents",result)
        follow_link(a,f'tr[data-incident-id="{i}"] a[href="{detail}"]',result)
        explore='#evidence .card-heading a[href*="revision_id="]'
        follow_link(a,explore,result)
        req(a.js("!document.querySelector('#analyze')"),"Pinned Events unexpectedly writable.")
        v.shot(a,out,result,"scoped-events",(1672,941),"events")
        for kind,screen in (("log","logs"),("metric","metrics"),("deployment","deployments")):
            a.go(detail);follow_link(a,explore,result)
            a.choose("#investigation-filter select[name=kind]",kind)
            previous=a.js("performance.timeOrigin")
            a.click("#investigation-filter button[type=submit]")
            a.wait(f"performance.timeOrigin!=={previous} && document.readyState==='complete' && new URLSearchParams(location.search).get('kind')==={json.dumps(kind)}","Correlated filter did not commit.")
            params={"incident_id":i,"revision_id":rid,"kind":kind,"limit":25}
            expected=[row["event"]["id"] for row in api(c,p+"/events?"+urlencode(params))["items"]]
            actual=a.js("[...document.querySelectorAll('tr[data-event-id]')].map(e=>e.dataset.eventId)")
            req(expected and actual==expected,"Correlated filtered IDs differ from API: "+kind)
            event=expected[0]
            follow_link(a,f'tr[data-event-id="{event}"] a[href*="event_id="]',result)
            req(a.js(f'document.querySelector("#selected-event")?.dataset.selectedEvent==={json.dumps(event)}'),"Selected event differs from API.")
            follow_link(a,f'#selected-event a[href^="{root}/{screen}?"][href*="revision_id="]',result)
            req(a.js(f'!document.querySelector("#analyze") && document.querySelector("#selected-record")?.dataset.selectedEvent==={json.dumps(event)}'),"Pinned destination scope or record mismatch.")
            v.shot(a,out,result,"scoped-"+screen,(1672,941),screen)
            result.setdefault("correlated_filter_ids",{})[kind]={"expected":expected,"actual":actual,"selected":event}
        a.go(root+"/events")
        next_href=a.js("[...document.querySelectorAll('.inv-pagination a')].find(e=>e.textContent.trim()==='Next')?.getAttribute('href')")
        req(next_href,"No Events Next.")
        v.focus_enter(a,f'a[href={json.dumps(next_href)}]',next_href,result)
        result["events_pagination"]={}
        v.compare_events_page(c,d,next_href,a.js("[...document.querySelectorAll('tr[data-event-id]')].map(e=>e.dataset.eventId)"),result["events_pagination"])
        # Retry unchanged analysis through genuine header control.
        a.go(root+"/dashboard");previous=a.js("performance.timeOrigin");a.click("#analyze")
        a.wait(f"performance.timeOrigin!=={previous} && document.readyState==='complete' && document.querySelector('#run-state')?.textContent==='Succeeded'","Replayed analysis did not settle.",180)
        req(api(c,p+"/analysis-runs")["total"]==before["analysis-runs"],"Repeat analysis duplicated run.")
        a.go(detail);b=new_tab();tabs.append(b);b.viewport(1672,941);b.go(detail)
        def change(tab,action,note=None,confirm=False):
            tab.call("Page.bringToFront");tab.choose("#incident-action",action)
            if note is not None:m.fill(tab,"#incident-note",note)
            if confirm:tab.click("#incident-confirm")
            tab.click("#incident-command-submit")
        change(a,"acknowledge","G6 acknowledgement")
        a.wait("document.readyState==='complete' && document.querySelector('#investigation-command')?.dataset.version==='2'","Acknowledgement failed.")
        change(b,"start")
        b.wait("!document.querySelector('#shell-error').hidden && document.querySelector('#incident-command-submit').disabled","Stale tab not blocked.")
        change(a,"start")
        a.wait("document.readyState==='complete' && document.querySelector('#investigation-command')?.dataset.version==='3'","Start failed.")
        a.choose("#incident-action","resolve")
        req(a.js("document.querySelector('#incident-command-submit').disabled && document.querySelector('#incident-note').required"),"Resolve guard absent.")
        change(a,"resolve",NOTE,True)
        a.wait("document.readyState==='complete' && !document.querySelector('#investigation-command') && document.body.innerText.includes('G6 operator disposition')","Resolution not rendered.")
        closed=api(c,p+"/incidents/"+i)
        req(closed["incident"]["status"]=="resolved" and len(closed["lifecycle"])==4,"Lifecycle not persisted.")
        v.shot(a,out,result,"resolved-workflow",(1672,941),"detail","#workflow")
        s.restart();a.go(detail)
        req(api(c,p+"/incidents/"+i)==closed and a.js("document.body.innerText.includes('G6 operator disposition')"),"Browser restart lost resolution.")
        a.go(detail+"?revision_id="+rid)
        req(a.js("!document.querySelector('#investigation-command') && !document.querySelector('#analyze')"),"Historical mutation guard.")
        a.go(root+"/dashboard");after=api(c,p+"/dashboard")
        req(after["active_count"]=="2" and next(x["recorded"]["status"] for x in after["health"]["services"] if x["display_name"]=="Order Service")=="unhealthy","Human closure fabricated recovery.")
        v.shot(a,out,result,"after-restart-dashboard",(1672,941),"dashboard")
        v.check_live_dom(c,a,d,after,"dashboard")
        m.nav(a,root+"/services",result);v.shot(a,out,result,"after-resolution-health",(1672,941),"services")
        m.nav(a,root+"/analytics",result);v.shot(a,out,result,"after-resolution-analytics",(1672,941),"analytics")
        check(result,"Actual linked investigation, replay, stale-tab refusal, lifecycle note, process restart, historical and measured health.")
        # Independent imported dataset, real UI-only catalog and byte/file input.
        m.nav(a,"/settings",result);m.write_form(a,"create-dataset",{"dataset_key":"g6-browser-imported","name":"G6 imported"})
        imp=next(x["id"] for x in api(c,B+"/datasets")["items"] if x["dataset_key"]=="g6-browser-imported")
        req(m.selected(c)==d,"Creation changed selection.")
        m.refresh(a,"#create-dataset button");m.select_ui(a,c,imp)
        empty_root="/d/"+imp
        m.nav(a,empty_root+"/dashboard",result)
        req(a.js("[...document.querySelectorAll('.dashboard-kpis .kpi-value')].map(e=>e.dataset.value).join(',')==='0,,,' && !document.querySelector('#dashboard-chart')"),"Empty imported dashboard fabricated data.")
        v.shot(a,out,result,"empty-imported-dashboard",(1672,941),"dashboard")
        for key,path in v.routes(imp,"999999").items():
            if key=="dashboard": continue
            a.go(path)
            if key=="detail":
                req(a.js("!!document.querySelector('#fault-title')"),"Empty scope invented detail.")
                v.shot(a,out,result,"empty-imported-detail",(1024,768),"error")
            else:
                req(a.js(f"document.body.innerText.includes({json.dumps(v.EMPTY[key])})"),"Empty scope screen mismatch: "+key)
                v.shot(a,out,result,"empty-imported-"+key,(1024,768),key)
        a.viewport(1672,941);m.ready(a,"#register-source button")
        m.write_form(a,"register-source",{"source_key":"local","name":"Local"})
        m.refresh(a,"#register-source button");m.nav(a,"/d/"+imp+"/services",result)
        m.write_form(a,"register-service",{"service_key":"order","display_name":"Order Service"})
        m.refresh(a,"#register-service button");m.nav(a,"/d/"+imp+"/metrics",result)
        source=api(c,base(imp)+"/sources")["items"][0]["id"];service=api(c,base(imp)+"/services")["items"][0]["id"]
        defs={x["metric_key"]:x["id"] for x in api(c,base(imp)+"/metric-definitions")["items"]}
        for key,rep in (("error_rate","count_ratio"),("cpu_usage","gauge")):
            m.write_form(a,"register-stream",{"service_id":service,"source_id":source,"metric_definition_id":defs[key],"representation":rep})
            m.refresh(a,"#register-stream button")
        m.nav(a,"/settings",result);m.ready(a,"#import-form button")
        literal=m.log_record();literal["data"]["message"]=LITERAL
        mixed=[m.precision_record(),literal,{"service_key":"order","external_event_key":"g6-operational","kind":"operational",
                "event_at":"2026-01-15T12:01:00Z","data":{"event_type":"restart","summary":"Recorded restart"}},
               {"service_key":"order","external_event_key":"g6-deployment","kind":"deployment","event_at":"2026-01-15T12:01:00Z",
                "data":{"version":"v2.8.0","deployment_status":"succeeded"}}]
        raw=json.dumps(m.envelope(imp,"mixed",mixed));m.fill(a,"#import-json",raw)
        a.click('#import-form button[value="only"]');m.outcome(a,"Import accepted")
        m.ensure(c,imp,"g6-browser-imported",4)
        v.shot(a,out,result,"import-accepted",(1672,941),"settings","#management-result")
        m.refresh(a,"#import-form button");m.fill(a,"#import-json",raw)
        a.click('#import-form button[value="only"]');m.outcome(a,"Import accepted")
        m.ensure(c,imp,"g6-browser-imported",4)
        req(a.js("document.querySelector('#management-result-text').textContent.includes('replayed')"),"Exact browser replay not disclosed.")
        m.refresh(a,"#import-form button")
        a.choose("#import-format","json-file");file_record=m.log_record();file_record["external_event_key"]="g6-file"
        file=tmp/"g6.json";file.write_text(json.dumps(m.envelope(imp,"file",[file_record])),encoding="utf-8")
        m.upload_file(a,file);a.click('#import-form button[value="only"]');m.outcome(a,"Import accepted")
        m.ensure(c,imp,"g6-browser-imported",5)
        m.refresh(a,"#import-form button");a.choose("#import-format","csv");a.choose("#csv-source","local")
        file=tmp/"g6.csv";file.write_text(m.CSV,encoding="utf-8")
        m.upload_file(a,file);a.click('#import-form button[value="analyze"]');m.outcome(a,"Import accepted · analysis succeeded",180)
        m.ensure(c,imp,"g6-browser-imported",6)
        req("9007199254740993" in json.dumps(api(c,base(imp)+"/metrics/observations")),"Byte-exact integer lost.")
        m.refresh(a,"#import-form button");m.fill(a,"#import-json","{ malformed")
        a.click('#import-form button[value="only"]');m.outcome(a,"Operation not confirmed")
        conflict=m.precision_record();conflict["external_event_key"]="conflicting-slot"
        m.fill(a,"#import-json",json.dumps(m.envelope(imp,"rejected",[conflict])))
        a.click('#import-form button[value="only"]');m.outcome(a,"Batch rejected")
        m.ensure(c,imp,"g6-browser-imported",6)
        v.shot(a,out,result,"import-rejected",(390,844),"settings","#management-result")
        a.viewport(1672,941)
        m.refresh(a,"#import-form button");m.nav(a,"/d/"+imp+"/logs",result)
        req(a.js(f"document.body.innerText.includes({json.dumps(LITERAL)}) && !window.g6LiteralExecuted && ![...document.scripts].some(e=>e.textContent.includes('window.g6LiteralExecuted'))"),"Imported XSS was not literal.")
        v.shot(a,out,result,"literal-log",(1672,941),"logs")
        m.nav(a,"/settings",result);m.select_ui(a,c,d)
        m.ready(a,"#reset-demo button")
        m.fill(a,"#reset-demo input[name=confirm_dataset_key]","wrong");a.click("#reset-demo input[name=confirm]");a.click("#reset-demo button");m.outcome(a,"Confirmation required")
        m.fill(a,"#reset-demo input[name=confirm_dataset_key]",dm["dataset_key"]);a.click("#reset-demo button");m.outcome(a,"Demo reset")
        req(m.selected(c) is None and c.get(p).status_code==404,"UI reset wrong.")
        m.ensure(c,imp,"g6-browser-imported",6)
        a.go(detail);req(a.js("!!document.querySelector('#fault-title') && !document.querySelector('#analyze')"),"Old actual browser link remapped.")
        v.shot(a,out,result,"stale-demo-link",(1672,941),"error")
        a.go("/settings");m.ready(a,"#create-dataset button");m.select_ui(a,c,imp)
        m.ensure(c,imp,"g6-browser-imported",6)
        result["fixture"]={"demo":d,"incident":i,"revision":rid,"run":row["id"],"imported":imp,"imported_events":6}
        check(result,"Actual browser mixed JSON, JSON file, CSV, precise integer, replay, rejection, literal XSS, confirmed reset, stale old link and imported preservation.")
        for tab in tabs: tab.js("document.readyState")
        requests=[x for t in tabs for x in t.requests];responses=[x for t in tabs for x in t.responses]
        req(all(x["url"].startswith(g.ORIGIN+"/") for x in requests),"External browser network.")
        req(all(x["cache_control"]=="no-store" and "frame-ancestors 'none'" in (x["csp"] or "") for x in responses),"Missing browser security headers.")
        allowed_errors={(g.ORIGIN+"/favicon.ico",404),(g.ORIGIN+detail,404),(g.ORIGIN+p+"/incidents/"+i+"/commands",409),
                        (g.ORIGIN+base(imp)+"/import-batches",400),(g.ORIGIN+base(imp)+"/import-batches",409),
                        (g.ORIGIN+empty_root+"/incidents/999999",404)}
        allowed_errors.update((g.ORIGIN+path,422) for path in fault_paths.values())
        req(all(x["status"]<400 or (x["url"],x["status"]) in allowed_errors for x in responses),"Unexpected Browser HTTP error.")
        allowed_urls={u for u,_ in allowed_errors}
        req(all(x["url"] in allowed_urls or (not x["url"] and any(code in x["text"] for code in ("400","404","409","422"))) for t in tabs for x in t.network_errors),"Unexpected resource log error.")
        req(not any(t.errors or t.dialogs for t in tabs),"Unexpected script error or dialog.")
        req(all(x["canceled"] or x["error"]=="net::ERR_ABORTED" for t in tabs for x in t.canceled),"Unexpected browser load failure.")
        expected=Counter({("POST",B+"/demo-datasets"):1,("POST",p+"/analysis-runs"):2,
                          ("POST",p+"/incidents/"+i+"/commands"):4,("POST",B+"/datasets"):1,
                          ("PATCH",B+"/settings"):4,("POST",base(imp)+"/sources"):1,("POST",base(imp)+"/services"):1,
                          ("POST",base(imp)+"/metric-streams"):2,("POST",base(imp)+"/import-batches"):6,
                          ("POST",base(imp)+"/analysis-runs"):1,("POST",p+"/demo-reset"):1})
        actual=Counter((x["method"],urlsplit(x["url"]).path) for x in requests if x["method"]!="GET")
        req(actual==expected,"Unexpected browser write ledger: "+str(actual))
        result["write_ledger"]=[{"method":method,"path":path,"count":n} for (method,path),n in actual.items()]
        check(result,"Real browser local network, exact explicit write ledger, CSP/no-store and no unexpected script error.")
    finally:
        result["browser_observation"]=[{"requests":t.requests,"responses":t.responses,"javascript_errors":t.errors,
               "resource_errors":t.network_errors,"loading_failures":t.canceled,"dialogs":t.dialogs} for t in tabs]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser");parser.add_argument("--http-only",action="store_true");parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    out=(args.output or ROOT.parent/("G6-V01-evidence-"+datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f"))).resolve()
    req(not out.exists(),"Choose a new output directory.");out.mkdir(parents=True)
    before=g.protected_hashes()
    result={"gate":"G6-V01","status":"BLOCKED_OR_FAILED","checks":[],"layouts":{},"protected_before":before,"mode":"http-only" if args.http_only else "browser"}
    code=1
    try:
        result["environment"]=g.environment_details()
        result["prior_frozen_evidence"]=v.prior_evidence()
        req(not result["environment"]["pin_mismatches"] and sys.version_info[:2]==(3,12),"Approved Python/pins mismatch.")
        # Resolve actual executable before launching server; do not fake browser.
        executable=None if args.http_only else g.browser_path(args.browser)
        result["temporary_cleanup"]={"required":True,"removed":False}
        with tempfile.TemporaryDirectory(prefix="opsintel-g6-") as raw:
            tmp=Path(raw)
            with Server(tmp,out,result) as server:
                if args.http_only: http_journey(server,result)
                else:
                    with g.launch_browser(executable,tmp) as (new_tab,info):
                        result["browser"]=info
                        v.native_keyboard_probe(new_tab,result)
                        browser_journey(server,new_tab,out,tmp,result)
                    result["final_db"]=inspect_db(server)
            # Logs are typed request metadata only; do not persist CSRF/body.
            for logfile in out.glob("normal-server-*.log"):
                content=logfile.read_text(encoding="utf-8",errors="replace")
                req("G6_DENIED_BODY_9b7e" not in content and LITERAL not in content,"Sensitive test body leaked to log.")
        # The context must finish successfully; deletion errors remain fatal.
        req(not tmp.exists(),"Disposable verification directory still exists after cleanup.")
        result["temporary_cleanup"]["removed"]=True
        result["status"]="HTTP_INTEGRATION_PASSED_BROWSER_NOT_RUN" if args.http_only else "BROWSER_CHECKS_PASSED_VISUAL_REVIEW_PENDING"
        code=0
    except (Exception,KeyboardInterrupt) as exc:
        result["failure"]=f"{type(exc).__name__}: {exc}"
        print("NOT PASSED:",result["failure"],flush=True)
    finally:
        result["protected_after"]=g.protected_hashes();result["protected_unchanged"]=before==result["protected_after"]
        if not result["protected_unchanged"]: result["status"]="PROTECTED_INPUT_CHANGED";code=1
        result["finished_at_utc"]=datetime.now(timezone.utc).isoformat()
        (out/"G6-V01-result.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        print("Status:",result["status"]);print("Evidence ZIP:",shutil.make_archive(str(out),"zip",root_dir=out))
        print("G6 requires review of all actual evidence including browser/visual and Windows clean setup. Do not start G7.")
    return code
if __name__=="__main__": raise SystemExit(main())
