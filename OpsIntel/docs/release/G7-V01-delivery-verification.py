"""G7 delivery smoke: new extracted release only, offline, no modification of product code.

Use installed CPython 3.12 x64: python docs/release/G7-V01-delivery-verification.py
This is not a full new G6 browser or 938-test run. It verifies the delivered files,
installs in a fresh venv, migrates, validates sample ingestion in disposable storage,
collects the unchanged suite and exercises actual normal launches. Linux also repeats
the accepted G6 HTTP integration; Windows normal launches use the proven G6 helper.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import re
import runpy
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
MANIFEST = ROOT / "RELEASE-MANIFEST.json"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dump(p, data):
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def verify_files():
    require(not (ROOT / ".venv").exists() and not (ROOT / "data").exists(),
            "Extract the untouched release into a new directory; existing runtime/data is not allowed.")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    entries = manifest["files"]
    require(all(not p.is_symlink() for p in ROOT.rglob("*")), "Unexpected symlink in delivered files")
    actual = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if p.is_file() and p != MANIFEST}
    require(actual == set(entries), "Delivered file inventory differs from manifest")
    for relative, expected in entries.items():
        p = ROOT / relative
        require(p.stat().st_size == expected["bytes"] and digest(p) == expected["sha256"],
                f"Delivered file differs: {relative}")
    return {"files_verified": len(entries), "manifest_sha256": digest(MANIFEST),
            "g6_baseline": manifest["approved_g6_commit"],
            "release_source_commit": manifest["release_source_commit"]}


def environment():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PIP_", "PYTHON", "PYTEST_"))}
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1",
               PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


def command(args, out, name):
    args = [str(a) for a in args]
    print("RUN:", subprocess.list2cmdline(args), flush=True)
    with (out / name).open("wb") as log:
        with subprocess.Popen(args, cwd=ROOT, env=environment(),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            for line in proc.stdout:
                log.write(line)
                log.flush()
                print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
            code = proc.wait()
    require(code == 0, f"Command failed ({code}): {name}")


def inspect_db():
    # Reuse the G6-verified explicit closing and read-only check.
    helper = runpy.run_path(str(HERE / "verify-windows-clean.py"))
    return json.loads(json.dumps(helper["db_check"](ROOT)))


def sample_check():
    # Run only in the fresh venv, against a disposable isolated DB.
    sys.path.insert(0, str(ROOT))
    from app.config import DatabaseTarget
    from app.persistence.database import Database
    from app.persistence.migrate import upgrade_head
    from app.persistence import schema as s
    from app.application.catalog import Catalog
    from app.application.ingestion import Ingestion
    from sqlalchemy import select, func
    with tempfile.TemporaryDirectory(prefix="opsintel-g7-samples-") as td:
        target = DatabaseTarget.temporary(Path(td).resolve())
        upgrade_head(target)
        with Database(target).open() as db:
            c = Catalog(db)
            d = c.create_dataset({"dataset_key":"sample-import","name":"Sample Import"}).row["id"]
            c.select_dataset({"active_dataset_id":str(d),"expected_revision":"0"})
            source = c.register_source(d, {"source_key":"local-import","name":"Local Import"}).row["id"]
            service = c.register_service(d, {"service_key":"order-service","display_name":"Order Service"}).row["id"]
            with db.transaction() as session:
                defs = dict(session.execute(select(s.metric_definitions.c.metric_key, s.metric_definitions.c.id)
                                           .where(s.metric_definitions.c.dataset_id == d)).all())
            for k, rep in (("cpu_usage","gauge"),("error_rate","count_ratio"),("response_time","sample_mean")):
                c.register_stream(d, {"service_id":str(service),"metric_definition_id":str(defs[k]),
                                      "source_id":str(source),"representation":rep})
            ingestion = Ingestion(db)
            raw = (ROOT / "examples/recorded-telemetry.json").read_bytes()
            require(json.loads(raw)["dataset_id"] == str(d), "Fresh sample dataset ID differs")
            csv = (ROOT / "examples/recorded-metrics.csv").read_bytes()
            a = ingestion.ingest_json(raw, dataset_id=d)
            b = ingestion.ingest_csv(csv, dataset_id=d, source_key="local-import", batch_key="example-csv-001")
            replay = ingestion.ingest_json(raw, dataset_id=d)
            require(a.status == b.status == "accepted" and a.accepted_count == 4 and b.accepted_count == 3,
                    f"Sample import acceptance differs: {a.status}/{b.status}")
            require(replay.replayed and replay.batch_id == a.batch_id, "Exact sample replay failed")
            with db.transaction() as session:
                count = session.scalar(select(func.count()).select_from(s.telemetry_events))
            require(count == 7, "Sample persisted event count differs")
        with closing(sqlite3.connect(target.path.as_uri()+"?mode=ro", uri=True)) as con:
            with closing(con.cursor()) as cur:
                require(cur.execute("pragma integrity_check").fetchall() == [("ok",)] and
                        not cur.execute("pragma foreign_key_check").fetchall(), "Sample DB integrity failed")
    require(not Path(td).exists(), "Sample storage not removed")
    print(json.dumps({"json_accepted":4,"csv_accepted":3,"persisted_events":7,
                      "exact_replay":True,"integrity":"ok","temporary_cleanup":True}))


def linux_launches(out):
    sys.path.insert(0, str(ROOT))
    ns = runpy.run_path(str(ROOT / "docs/G6-V01-end-to-end-verification.py"))
    g, v, api, port_guard = ns["g"], ns["v"], ns["api"], ns["port_guard"]
    import httpx
    records = []
    for i in (1, 2):
        item = {"launch":i,"port_guard":{}}
        records.append(item)
        port_guard(i == 2, item["port_guard"])
        logpath = out / f"normal-launch-{i}.log"
        with logpath.open("wb") as log:
            p = subprocess.Popen([sys.executable,"-m","app"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
            item["pid"] = p.pid
            try:
                deadline = time.monotonic()+30
                while time.monotonic()<deadline:
                    require(p.poll() is None,"Normal owned process exited before readiness")
                    contents = logpath.read_text(errors="replace")
                    if f"Started server process [{p.pid}]" in contents and "Application startup complete." in contents:
                        break
                    time.sleep(.15)
                else:raise RuntimeError("Normal owned server readiness not proved")
                with httpx.Client(base_url=g.ORIGIN, trust_env=False, timeout=10,
                                  limits=httpx.Limits(max_keepalive_connections=0)) as c:
                    health=c.get("/health")
                    require(health.status_code==200 and health.json()=={"status":"ok"},"Health differs")
                    item["health"]=health.json()
                    item["empty_dashboard"]=v.no_dataset(c)
                    require(api(c,g.API+"/datasets")["total"]=="0","Nonzero datasets")
                    require(api(c,g.API+"/settings")["active_dataset_id"] is None,"Unexpected dataset selection")
                    item["dataset_total"]="0"
            finally:
                if p.poll() is None:
                    # Signal only the retained owned child, never a port occupant.
                    p.send_signal(signal.SIGINT)
                    p.wait(timeout=40)
        contents=logpath.read_text(errors="replace")
        require("Application shutdown complete." in contents and f"Finished server process [{p.pid}]" in contents,
                "Graceful normal stop not proved")
        item["returncode"]=p.returncode
        item["shutdown"]="graceful"
        item["release_guard"]={}
        port_guard(True,item["release_guard"])
        dump(out/"normal-launches.json",records)
    require(records[0]["pid"]!=records[1]["pid"],"Distinct launch not established")
    print("PASS: two real normal launches, health, four unavailable KPIs, graceful stop and port release.")


def main():
    require(sys.version_info[:2]==(3,12) and struct.calcsize("P")==8 and
            platform.machine().lower() in ("amd64","x86_64") and sys.platform in ("win32","linux"),
            "Use supported installed x64 CPython 3.12 (Windows or Linux)")
    out=ROOT.parent/("G7-V01-evidence-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(exist_ok=False)
    result={"gate":"G7-V01","status":"BLOCKED_OR_FAILED","stages":[]}
    try:
        result["distribution"]=verify_files()
        result["stages"].append("manifest_all_files")
        windows=sys.platform=="win32"
        tag="windows" if windows else "linux"
        lock=ROOT/f"requirements-{tag}.lock"
        py=ROOT/(".venv/Scripts/python.exe" if windows else ".venv/bin/python")
        command([sys.executable,"-m","venv",".venv"],out,"venv.log")
        require("include-system-site-packages = false" in (ROOT/".venv/pyvenv.cfg").read_text(),"Venv not isolated")
        command([py,"-I","-m","pip","--isolated","--disable-pip-version-check","install","--no-index",
                 "--no-cache-dir","--only-binary=:all:","--require-hashes","--find-links",ROOT/"offline-wheels"/tag,"-r",lock],out,"offline-install.log")
        command([py,"-I","-m","pip","--isolated","check"],out,"pip-check.log")
        command([py,"-I","-c","import sys,sqlite3,platform,importlib.metadata as m,json;"
                 "print(json.dumps(dict(python=sys.version,sqlite=sqlite3.sqlite_version,machine=platform.machine(),"
                 "prefix=sys.prefix,base_prefix=sys.base_prefix,packages={d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()})))"],out,"runtime.json")
        runtime=json.loads((out/"runtime.json").read_text())
        pins=dict(line.split()[0].split("==") for line in lock.read_text().splitlines() if line.strip())
        require(runtime["prefix"]!=runtime["base_prefix"] and all(runtime["packages"].get(k)==v for k,v in pins.items())
                and not (set(runtime["packages"])-set(pins)-{"pip","setuptools"}),"Installed lock or isolation mismatch")
        result["pinned_packages"]=len(pins);result["stages"].append("fresh_offline_install_exact_pins")
        command([py,"-m","app.persistence.migrate"],out,"migrate.log")
        command([py,"-m","alembic","-c","alembic.ini","current"],out,"alembic.log")
        before=inspect_db()
        result["db_before"]=before;result["stages"].append("explicit_migration_empty_integrity")
        command([py,str(Path(__file__).resolve()),"--samples"],out,"sample-validation.json")
        result["stages"].append("actual_sample_import_and_exact_replay")
        command([py,"-m","pytest","--collect-only","-q"],out,"collect.log")
        require(re.search(r"\b938 tests collected\b",(out/"collect.log").read_text()),"Full 938-test collection differs")
        result["stages"].append("938_unchanged_tests_collected")
        # Selected evidence and runner regression checks. No re-run of all 938 tests
        # is claimed; no test is removed or weakened for delivery.
        command([py,"-m","pytest","-q","tests/test_g56_browser_runner.py",
                 "-k","evidence_remains_frozen"],out,"fixture-regression.log")
        command([py,"-m","pytest","-q","tests/test_g6_browser_runner.py",
                 "tests/test_g6_server_restart.py","tests/test_g6_process_identity.py","tests/test_g6_sqlite_lifetime.py"],out,"runner-regression.log")
        result["stages"].append("selected_frozen_fixture_and_runner_regression")
        if not windows:
            command([py,str(ROOT/"docs/G6-V01-end-to-end-verification.py"),"--http-only",
                     "--output",out/"g6-http"],out,"g6-http.log")
            result["stages"].append("actual_g6_http_integration_not_browser")
            command([py,str(Path(__file__).resolve()),"--linux-live",out],out,"normal-launches.log")
        else:
            # Known actual G6 Windows normal-launch helper. It uses manual owned Ctrl+C
            # in a SECOND normal terminal and validates the actual listener PID.
            code=subprocess.call([str(py),str(HERE/"verify-windows-clean.py"),"--live",str(ROOT),str(out)],cwd=ROOT)
            require(code==0,"Windows normal launcher verification did not pass")
        result["stages"].append("two_actual_normal_launches_and_port_release")
        after=inspect_db();result["db_after"]=after
        require(before==after,"Clean local database changed across G7 verification")
        result["stages"].append("unchanged_clean_database")
        result["status"]="DELIVERY_CHECKS_PASSED_EVIDENCE_REVIEW_PENDING"
    except (Exception,KeyboardInterrupt) as e:
        result["failure"]=f"{type(e).__name__}: {e}"
        (out/"error.log").write_text(traceback.format_exc(),encoding="utf-8")
        print("NOT PASSED:",result["failure"],flush=True)
    finally:
        dump(out/"G7-V01-result.json",result)
        print("Status:",result["status"])
        print("Evidence ZIP:",shutil.make_archive(str(out),"zip",root_dir=out))
        print("Do not approve G7 without reviewing actual delivery evidence.")
    return 0 if result["status"].startswith("DELIVERY_CHECKS_PASSED") else 1


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples",action="store_true")
    parser.add_argument("--linux-live",type=Path)
    args=parser.parse_args()
    if args.samples:sample_check()
    elif args.linux_live is not None:linux_launches(args.linux_live)
    else:sys.exit(main())
