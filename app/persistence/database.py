"""Local process ownership and explicit SQLite units of work.

No web endpoints, scheduler, ingestion, analysis or lifecycle commands yet.
"""
from contextlib import contextmanager
from pathlib import Path
import os

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.config import DatabaseTarget


class DatabaseInUse(RuntimeError):
    pass


@contextmanager
def process_lock(target: DatabaseTarget):
    """Nonblocking OS advisory lock for the lifetime of the local operator.

    Keep the lock file in place when releasing (unlinking permits lock races).
    OS releases locks on exit/crash. Only cooperating OpsIntel processes are
    covered; other actors with OS file access are outside the trust boundary.
    """
    target.__post_init__()
    lock_path = Path(str(target.path) + ".lock.local")
    if lock_path.is_symlink() or lock_path.resolve() != lock_path:
        raise ValueError("unsafe lock path")
    if lock_path.exists() and (not lock_path.is_file() or lock_path.stat().st_nlink != 1):
        raise ValueError("unsafe lock file")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(lock_path, flags, 0o600), "r+b", buffering=0) as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise DatabaseInUse("another process owns this OpsIntel database") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _engine(target: DatabaseTarget):
    target.__post_init__()
    engine = create_engine(URL.create("sqlite", database=str(target.path)),
                           connect_args={"timeout": 2.0})
    @event.listens_for(engine, "connect")
    def configure(dbapi_connection, _):
        # Own BEGIN ourselves; the legacy sqlite driver does not start
        # transactions for SELECT/DDL automatically.
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA foreign_keys")
            if cursor.fetchone() != (1,):
                raise RuntimeError("SQLite foreign keys could not be enabled")
            cursor.execute("PRAGMA busy_timeout=2000")
            cursor.execute("PRAGMA journal_mode=WAL")
            if cursor.fetchone()[0].lower() != "wal":
                raise RuntimeError("SQLite WAL mode unavailable")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def explicit_begin(connection):
        read_only = connection.get_execution_options().get("opsintel_read_only", False)
        connection.exec_driver_sql("PRAGMA query_only=" + ("ON" if read_only else "OFF"))
        connection.exec_driver_sql("BEGIN" if read_only else "BEGIN IMMEDIATE")
    return engine


class Database:
    """One live owner, independent sessions and short transaction boundaries."""
    def __init__(self, target: DatabaseTarget):
        self.target = target
        self._engine = None

    @contextmanager
    def open(self):
        if self._engine is not None:
            raise RuntimeError("database already open")
        with process_lock(self.target):
            if not self.target.path.is_file():
                raise RuntimeError("database not initialized; run the approved migration")
            engine = _engine(self.target)
            self._engine = engine
            try:
                from alembic.script import ScriptDirectory
                from .migrate import migration_config
                expected = ScriptDirectory.from_config(migration_config(self.target)).get_heads()
                with engine.connect().execution_options(opsintel_read_only=True) as connection:
                    with connection.begin():
                        if not inspect(connection).has_table("alembic_version"):
                            raise RuntimeError("database not initialized; run the approved migration")
                        actual = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
                        if sorted(actual) != sorted(expected):
                            raise RuntimeError("database migration does not match app head")
                yield self
            finally:
                self._engine = None
                engine.dispose()

    @contextmanager
    def transaction(self, *, write: bool = False):
        if self._engine is None:
            raise RuntimeError("open the database before starting transactions")
        with self._engine.connect().execution_options(opsintel_read_only=not write) as connection:
            with connection.begin():
                with Session(bind=connection, join_transaction_mode="rollback_only",
                             autoflush=False, expire_on_commit=False) as session:
                    yield session
                    if write:
                        session.flush()
                    if not connection.in_transaction():
                        raise RuntimeError("transaction ended inside unit of work")
