"""Independent Windows clean-setup evidence; never changes the accepted source."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

SOURCE_HASH = "2083401ef8eb5b90d0e34bf48f67613e412226dd90d4f8d9d17cf71f1cb36a1b"
WHEEL_HASH = "bb50ee9c459d0feed91fbffa4b9ad9727020de50ef44934185827bb591c2ff90"
LOCK_HASH = "98716d5fcabe0b7d98f74b38ef1c117a46c8d593245aa40774215d09475acf8f"
HERE = Path(__file__).resolve().parent
LOCK = HERE / "requirements-windows.lock"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def command(args, cwd, log):
    print("\nRUN:", subprocess.list2cmdline([str(a) for a in args]), flush=True)
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PIP_", "PYTHON", "PYTEST_"))}
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", PIP_NO_INDEX="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1")
    with log.open("wb") as stream:
        with subprocess.Popen([str(a) for a in args], cwd=cwd, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            for line in proc.stdout:
                stream.write(line)
                stream.flush()
                print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
            code = proc.wait()
    require(code == 0, f"Command returned {code}; see {log.name}")


def extract(archive, dest):
    dest.mkdir(exist_ok=True)
    with ZipFile(archive) as z:
        require(z.testzip() is None, f"Invalid ZIP: {archive.name}")
        for name in z.namelist():
            target = (dest / name).resolve()
            require(target.is_relative_to(dest.resolve()), "Unsafe ZIP path")
        z.extractall(dest)


def db_check(root):
    db = root / "data" / "opsintel.sqlite3"
    require(db.is_file(), "Missing explicitly migrated database")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        with closing(con.cursor()) as cursor:
            integrity = cursor.execute("pragma integrity_check").fetchall()
            fk = cursor.execute("pragma foreign_key_check").fetchall()
            head = cursor.execute("select version_num from alembic_version").fetchall()
            count = cursor.execute("select count(*) from datasets").fetchone()[0]
            settings = cursor.execute("select active_dataset_id from local_settings").fetchall()
    require(integrity == [("ok",)] and fk == [], "SQLite integrity/FK check failed")
    require(head == [("0001_foundation",)], "Unexpected schema head")
    require(count == 0 and settings == [(None,)], "Clean database not empty/unselected")
    return {"integrity": integrity, "foreign_key_check": fk, "head": head,
            "datasets": count, "active_dataset": settings, "sha256": sha(db)}


def quote(path):
    return "'" + str(path).replace("'", "''") + "'"


def launch(root, log):
    # Run from a dedicated, user-controlled terminal. Ctrl+C only in this
    # terminal signals the normal app, not a selected PID or arbitrary port owner.
    require(os.path.samefile(sys.executable, root / ".venv" / "Scripts" / "python.exe"),
            "Use the fresh project's Python executable")
    with log.open("xb") as handle:
        child = subprocess.Popen([sys.executable, "-m", "app"], cwd=root,
                                 stdout=handle, stderr=subprocess.STDOUT)
        print("Normal app launched. Leave this window open. Press Ctrl+C ONCE here"
              " only when the verification terminal asks you to stop.", flush=True)
        try:
            code = child.wait()
        except KeyboardInterrupt:
            # No kill, no process enumeration for termination.
            code = child.wait(timeout=40)
    dump(log.with_suffix(".exit.json"), {"launcher_pid": child.pid, "returncode": code})
    print("Normal launcher exited. Check the verification terminal.")


def wait_for(test, seconds, message):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = test()
        if value:
            return value
        time.sleep(.25)
    raise RuntimeError(message)


def log_text(log):
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


def live_pid(log):
    content = log_text(log)
    if "Application startup complete." not in content:
        return None
    matches = re.findall(r"Started server process \[(\d+)\]", content)
    return int(matches[0]) if len(matches) == 1 else None


def port_owner():
    # Read-only Windows listener ownership, not process termination.
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object {"
         " Write-Output ($_.LocalAddress + '|' + $_.OwningProcess) }"],
        capture_output=True, text=True, check=True, timeout=15)
    return [s.strip() for s in result.stdout.splitlines() if s.strip()]


def live_checks(root, evidence):
    # Reuse the accepted G6/G56 assertions for fixed port and honest empty UI.
    require(os.path.samefile(sys.executable, root / ".venv" / "Scripts" / "python.exe"),
            "Live checks require the clean venv")
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("accepted_g6", root / "docs" / "G6-V01-end-to-end-verification.py")
    g6 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g6)
    import httpx
    records = []
    for index in (1, 2):
        item = {"launch": index, "port_guard": {}}
        records.append(item)
        dump(evidence / "normal-launches.json", records)
        g6.port_guard(index == 2, item["port_guard"])
        log = evidence / f"normal-launch-{index}.log"
        print("\nOpen a SECOND PowerShell window (or reuse the second window for launch 2)."
              "\nRun EXACTLY this command there:\n"
              f"& {quote(sys.executable)} {quote(Path(__file__).resolve())} --launch {quote(root)} {quote(log)}",
              flush=True)
        input("After the second terminal says Normal app launched, press Enter HERE: ")
        pid = wait_for(lambda: live_pid(log), 30, "Normal launcher did not prove startup")
        observed = port_owner()
        require(observed == [f"127.0.0.1|{pid}"], f"Port owner differs from normal launcher: {observed}")
        if index == 2:
            require(pid != records[0]["worker_pid"], "Distinct server restart not established")
        item.update(worker_pid=pid, port_owner=observed)
        dump(evidence / "normal-launches.json", records)
        with httpx.Client(base_url=g6.g.ORIGIN, trust_env=False, timeout=10,
                          limits=httpx.Limits(max_keepalive_connections=0)) as client:
            response = client.get("/health")
            require(response.status_code == 200 and response.json() == {"status": "ok"}, "Health not ok")
            item["health"] = response.json()
            item["no_dataset"] = g6.v.no_dataset(client)
            count = g6.api(client, g6.B + "/datasets")["total"]
            require(count == "0", "Nonzero datasets")
            item["dataset_total"] = count
            require(g6.api(client, g6.B + "/settings")["active_dataset_id"] is None, "Unexpected selection")
        require(port_owner() == observed, "Listener changed during verification")
        dump(evidence / "normal-launches.json", records)
        print("PASS: actual normal launcher, health, empty dashboard, four unavailable KPIs, zero datasets.")
        print("In the SECOND PowerShell window press Ctrl+C once to stop ONLY that server.")
        input("After the second window says Normal launcher exited, press Enter HERE: ")
        exit_file = log.with_suffix(".exit.json")
        wait_for(lambda: exit_file.exists(), 40, "Normal launcher exit not recorded")
        content = log_text(log)
        require("Application shutdown complete." in content and
                f"Finished server process [{pid}]" in content, "Normal graceful shutdown not proved")
        item["exit"] = json.loads(exit_file.read_text(encoding="utf-8"))
        item["shutdown"] = "graceful"
        item["release_guard"] = {}
        g6.port_guard(True, item["release_guard"])
        dump(evidence / "normal-launches.json", records)
    print("PASS: two actual normal launches, graceful stops and exclusive port release.")


def main(source, wheel_zip, output):
    evidence = output / "evidence"
    evidence.mkdir(parents=True, exist_ok=False)
    result = {"status": "BLOCKED_OR_FAILED", "stages": []}
    root = output / "OpsIntel"
    wheels = output / "wheelhouse"
    try:
        require(sys.platform == "win32" and sys.version_info[:2] == (3,12) and
                struct.calcsize("P") == 8 and platform.machine().lower() in ("amd64", "x86_64"),
                "Requires Windows x64 Python 3.12")
        for path, expected in [(source, SOURCE_HASH), (wheel_zip, WHEEL_HASH), (LOCK, LOCK_HASH)]:
            require(path.is_file() and sha(path) == expected, f"Missing or hash mismatch: {path}")
        shutil.copyfile(LOCK, evidence / LOCK.name)
        shutil.copyfile(HERE / "wheelhouse-review.json", evidence / "wheelhouse-review.json")
        result["inputs"] = {"source": SOURCE_HASH, "wheelhouse": WHEEL_HASH, "lock": LOCK_HASH}
        extract(source, output)
        extract(wheel_zip, wheels)
        require(not (root / ".venv").exists() and not (root / "data" / "opsintel.sqlite3").exists(),
                "Source is not a fresh extraction")
        require(len(list(wheels.glob("*.whl"))) == 30, "Expected 30 reviewed wheels")
        command([sys.executable, "-m", "venv", ".venv"], root, evidence / "venv.log")
        py = root / ".venv" / "Scripts" / "python.exe"
        require("include-system-site-packages = false" in (root / ".venv" / "pyvenv.cfg").read_text(),
                "Fresh venv not isolated")
        command([py, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                 "--no-index", "--no-cache-dir", "--only-binary=:all:", "--require-hashes",
                 "--find-links", wheels, "-r", LOCK], root, evidence / "offline-install.log")
        command([py, "-I", "-m", "pip", "--isolated", "check"], root, evidence / "pip-check.log")
        command([py, "-I", "-c", "import sys,sqlite3,platform,importlib.metadata as m,json;"
                 "print(json.dumps(dict(python=sys.version,sqlite=sqlite3.sqlite_version,"
                 "machine=platform.machine(),prefix=sys.prefix,base_prefix=sys.base_prefix,"
                 "packages={d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()})))"],
                root, evidence / "runtime.json")
        runtime = json.loads((evidence / "runtime.json").read_text())
        pins = dict(line.split()[0].split("==") for line in LOCK.read_text().splitlines() if line.strip())
        installed = runtime["packages"]
        require(runtime["prefix"] != runtime["base_prefix"] and
                all(installed.get(k) == v for k, v in pins.items()) and
                not (set(installed) - set(pins) - {"pip", "setuptools"}), "Installed pins or isolation differ")
        result["stages"].append("fresh_offline_install_and_exact_pins")
        command([py, "-m", "app.persistence.migrate"], root, evidence / "migration.log")
        command([py, "-m", "alembic", "-c", "alembic.ini", "current"], root, evidence / "alembic-current.log")
        before = db_check(root)
        result["before"] = before
        result["stages"].append("explicit_migration_and_empty_db")
        command([py, "-m", "pytest", "-q", "--junitxml", evidence / "pytest.xml"],
                root, evidence / "pytest.log")
        suites = ET.parse(evidence / "pytest.xml").getroot()
        cases = list(suites.iter("testcase"))
        require(len(cases) == 938 and all(not any(c.find(x) is not None for x in ("failure", "error", "skipped")) for c in cases),
                "Expected 938 passing tests without skips/failures")
        require(db_check(root) == before, "Cumulative tests changed clean database")
        result["stages"].append("938_cumulative_tests")
        # Inherit stdin so user can respond to the two operator-controlled launches.
        rc = subprocess.call([str(py), str(Path(__file__).resolve()), "--live", str(root), str(evidence)], cwd=root)
        require(rc == 0, "Normal-launch verification did not pass")
        result["after"] = db_check(root)
        require(result["after"] == before, "Clean DB changed across repeated normal launch")
        result["stages"].append("two_normal_launches_and_unchanged_database")
        result["status"] = "WINDOWS_CLEAN_SETUP_PASSED_EVIDENCE_REVIEW_PENDING"
    except (Exception, KeyboardInterrupt) as failure:
        result["error"] = f"{type(failure).__name__}: {failure}"
        (evidence / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        print("NOT PASSED:", result["error"])
    finally:
        dump(evidence / "windows-clean-result.json", result)
        print("Status:", result["status"])
        print("Evidence directory:", evidence)
        print("Do not approve G6 or start G7 before evidence review.")
    return 0 if result["status"].startswith("WINDOWS_CLEAN_SETUP_PASSED") else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--setup", nargs=3, type=Path, metavar=("SOURCE", "WHEELHOUSE", "OUTPUT"))
    modes.add_argument("--live", nargs=2, type=Path, metavar=("ROOT","EVIDENCE"))
    modes.add_argument("--launch", nargs=2, type=Path, metavar=("ROOT","LOG"))
    args = parser.parse_args()
    if args.setup:
        sys.exit(main(*[p.resolve() for p in args.setup]))
    elif args.live:
        live_checks(*[p.resolve() for p in args.live])
    else:
        launch(*[p.resolve() for p in args.launch])
