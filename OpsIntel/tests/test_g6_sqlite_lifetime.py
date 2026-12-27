"""B04 real SQLite runner-resource regression (not Windows/browser acceptance)."""
from contextlib import closing
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("g6_sqlite_runner", ROOT / "docs/G6-V01-end-to-end-verification.py")
g6 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(g6)

TABLES = ("telemetry_events", "detected_signals", "incidents", "incident_revisions",
          "incident_evidence", "cause_hypotheses", "recommendations", "lifecycle_events")


def create_db(directory, *, broken_fk=False, missing_table=False):
    """Real SQLite files, including WAL; keep all fixture handles closed too."""
    with closing(sqlite3.connect(directory / "test.sqlite3")) as sql:
        with closing(sql.cursor()) as cursor:
            cursor.execute("pragma journal_mode=wal").fetchall()
            for table in TABLES:
                if missing_table and table == TABLES[-1]:
                    continue
                cursor.execute(f"create table {table} (dataset_id integer)")
                cursor.executemany(f"insert into {table} values (?)", [(1,), (1,), (2,)])
            cursor.execute("create table analysis_runs (id integer, status text)")
            cursor.execute("insert into analysis_runs values (1, 'queued')")
            if broken_fk:
                cursor.execute("pragma foreign_keys=off")
                cursor.execute("create table parent (id integer primary key)")
                cursor.execute("create table child (id integer references parent(id))")
                cursor.execute("insert into child values (123)")
            sql.commit()


@pytest.fixture
def tracked_sqlite(monkeypatch):
    """Retain strong references so garbage collection cannot hide a leak."""
    real_connect = sqlite3.connect
    connections, cursors, events = [], [], []

    class Cursor(sqlite3.Cursor):
        def close(self):
            super().close()
            events.append("cursor")

    class Connection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            c = super().cursor(factory=Cursor)
            cursors.append(c)
            return c

        def close(self):
            super().close()
            events.append("connection")

    def connect(database, *args, **kwargs):
        # Actual runner must keep the same independently read-only URI.
        assert str(database).endswith("/test.sqlite3?mode=ro")
        assert kwargs["uri"] is True
        conn = real_connect(database, *args, factory=Connection, **kwargs)
        connections.append(conn)
        return conn

    def assert_closed(count):
        assert len(connections) == len(cursors) == count
        assert events == ["cursor", "connection"] * count
        for cursor in cursors:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                cursor.execute("select 1")
        for conn in connections:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                conn.execute("select 1")

    return connect, assert_closed


def test_repeated_inspection_and_status_close_before_real_temporary_cleanup(monkeypatch, tracked_sqlite):
    connect, assert_closed = tracked_sqlite
    with tempfile.TemporaryDirectory(prefix="g6-b04-sqlite-") as raw:
        directory = Path(raw)
        create_db(directory)
        monkeypatch.setattr(g6.sqlite3, "connect", connect)
        s = SimpleNamespace(db=directory)
        assert g6.inspect_db(s) == {"integrity": "ok", "foreign_key_violations": 0,
                                   "count": dict.fromkeys(TABLES, 3)}
        assert g6.inspect_db(s, "1")["count"] == dict.fromkeys(TABLES, 2)
        assert g6.read_run_status(s, "1") == "queued"
        assert_closed(3)
    assert not directory.exists()
    # Strong references are still retained at the point of real removal.
    assert_closed(3)


@pytest.mark.parametrize("kind", ["foreign_key", "missing_table", "missing_run", "write_refused"])
def test_exception_closes_cursor_and_connection_and_allows_cleanup(monkeypatch, tracked_sqlite, kind):
    connect, assert_closed = tracked_sqlite
    with tempfile.TemporaryDirectory(prefix="g6-b04-sqlite-error-") as raw:
        directory = Path(raw)
        create_db(directory, broken_fk=kind == "foreign_key", missing_table=kind == "missing_table")
        monkeypatch.setattr(g6.sqlite3, "connect", connect)
        s = SimpleNamespace(db=directory)
        if kind == "foreign_key":
            with pytest.raises(g6.g.CheckFailed, match="SQLite integrity/FK violation"):
                g6.inspect_db(s)
        elif kind == "missing_table":
            with pytest.raises(sqlite3.OperationalError, match="no such table"):
                g6.inspect_db(s)
        elif kind == "missing_run":
            with pytest.raises(TypeError):
                g6.read_run_status(s, "99")
        else:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                with g6.readonly_cursor(s) as cursor:
                    cursor.execute("insert into analysis_runs values (2, 'running')")
        assert_closed(1)
    assert not directory.exists()
    assert_closed(1)


def test_connection_is_closed_when_cursor_creation_fails(monkeypatch, tmp_path):
    create_db(tmp_path)
    real_connect = sqlite3.connect
    connections = []

    class FailedCursorConnection(sqlite3.Connection):
        def cursor(self, *args, **kwargs):
            raise sqlite3.OperationalError("injected cursor acquisition failure")

    def connect(*args, **kwargs):
        conn = real_connect(*args, factory=FailedCursorConnection, **kwargs)
        connections.append(conn)
        return conn

    monkeypatch.setattr(g6.sqlite3, "connect", connect)
    with pytest.raises(sqlite3.OperationalError, match="injected cursor acquisition failure"):
        g6.inspect_db(SimpleNamespace(db=tmp_path))
    assert len(connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connections[0].execute("select 1")
