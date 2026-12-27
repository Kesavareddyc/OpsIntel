from datetime import timezone, timedelta
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy import select, text, update, func
from sqlalchemy.exc import IntegrityError, OperationalError
from app.config import DatabaseTarget, PROJECT_ROOT
from app.persistence import schema as s
from app.persistence.database import Database, DatabaseInUse
from app.persistence.migrate import upgrade_head
from conftest import NOW, add, graph


def test_rollback_all_domain_writes_on_failure(db):
    with pytest.raises(RuntimeError, match="injected"):
        with db.transaction(write=True) as session:
            graph(session)
            raise RuntimeError("injected")
    with db.transaction() as session:
        for table in s.metadata.tables.values():
            if table is not s.local_settings:
                assert session.scalar(select(func.count()).select_from(table)) == 0


def test_constraint_error_rolls_back_earlier_rows(db):
    with pytest.raises(IntegrityError):
        with db.transaction(write=True) as session:
            add(session,s.datasets,dataset_key="x",name="x",kind="imported",created_at=NOW)
            add(session,s.datasets,dataset_key="x",name="duplicate",kind="imported",created_at=NOW)
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(s.datasets))==0


def test_read_only_and_writes_restored_after_reuse(db):
    with db.transaction() as session:
        assert session.scalar(text("PRAGMA query_only"))==1
        assert session.scalar(text("PRAGMA foreign_keys"))==1
        with pytest.raises(OperationalError, match="readonly"):
            add(session,s.datasets,dataset_key="x",name="x",kind="imported",created_at=NOW)
    with db.transaction(write=True) as session:
        assert session.scalar(text("PRAGMA query_only"))==0
        assert session.scalar(text("PRAGMA foreign_keys"))==1
        add(session,s.datasets,dataset_key="x",name="x",kind="imported",created_at=NOW)
    with db.transaction() as a, db.transaction() as b:
        assert a.connection().connection.driver_connection is not b.connection().connection.driver_connection
        assert a.scalar(text("PRAGMA foreign_keys"))==b.scalar(text("PRAGMA foreign_keys"))==1
        assert a.scalar(text("PRAGMA journal_mode"))=="wal"


def test_coherent_snapshot_with_concurrent_writer(db):
    with db.transaction() as read:
        assert read.scalar(select(func.count()).select_from(s.datasets))==0
        with db.transaction(write=True) as write:
            add(write,s.datasets,dataset_key="x",name="x",kind="imported",created_at=NOW)
        assert read.scalar(select(func.count()).select_from(s.datasets))==0
    with db.transaction() as fresh:
        assert fresh.scalar(select(func.count()).select_from(s.datasets))==1


def test_serialized_writes_busy_timeout_and_recovery(db):
    with db.transaction(write=True) as one:
        add(one,s.datasets,dataset_key="a",name="a",kind="imported",created_at=NOW)
        with pytest.raises(OperationalError, match="locked"):
            with db.transaction(write=True) as two:
                add(two,s.datasets,dataset_key="b",name="b",kind="imported",created_at=NOW)
    with db.transaction(write=True) as session:
        add(session,s.datasets,dataset_key="b",name="b",kind="imported",created_at=NOW)
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(s.datasets))==2


def test_process_lock_actual_second_process_and_release(target):
    program = """
from pathlib import Path
import sys
from app.config import DatabaseTarget
from app.persistence.database import Database, DatabaseInUse
try:
    with Database(DatabaseTarget.temporary(Path(sys.argv[1]))).open():
        print('ACQUIRED')
except DatabaseInUse:
    print('BLOCKED')
"""
    def other():
        return subprocess.run([sys.executable,"-c",program,str(target.root)], cwd=PROJECT_ROOT,
                              capture_output=True,text=True,check=True,timeout=10).stdout.strip()
    with Database(target).open():
        assert other()=="BLOCKED"
        with pytest.raises(DatabaseInUse):
            with Database(target).open():
                pytest.fail("second operator obtained lock")
        with pytest.raises(DatabaseInUse):
            upgrade_head(target)
    assert other()=="ACQUIRED"


def test_reopen_preserves_data_and_utc(target):
    from datetime import datetime
    aware=datetime(2026,1,1,17,30,0,123456,tzinfo=timezone(timedelta(hours=5,minutes=30)))
    with Database(target).open() as db, db.transaction(write=True) as session:
        ident=add(session,s.datasets,dataset_key="x",name="x",kind="imported",created_at=aware)
        session.execute(update(s.local_settings).where(s.local_settings.c.id==1).values(active_dataset_id=ident,revision=1))
    with Database(target).open() as db, db.transaction() as session:
        timestamp=session.scalar(select(s.datasets.c.created_at))
        assert timestamp==aware.astimezone(timezone.utc)
        assert timestamp.tzinfo==timezone.utc and timestamp.microsecond==123456
        raw=session.scalar(text("SELECT created_at FROM datasets"))
        assert raw=="2026-01-01 12:00:00.123456"
        assert session.scalar(select(s.local_settings.c.active_dataset_id))==ident


def test_invalid_target_paths_and_unmigrated(tmp_path):
    target=DatabaseTarget.temporary(tmp_path)
    with pytest.raises(RuntimeError,match="not initialized"):
        with Database(target).open():
            pytest.fail("unmigrated DB accepted")
    assert not target.path.exists()
    with pytest.raises(ValueError):
        DatabaseTarget(tmp_path/"wrong.sqlite3",tmp_path,testing=True)
    with pytest.raises(ValueError):
        DatabaseTarget(Path("test.sqlite3"),tmp_path,testing=True)
    with pytest.raises(ValueError):
        DatabaseTarget(tmp_path/"opsintel.sqlite3",tmp_path)
    another=tmp_path/"real"
    another.mkdir()
    symlink=tmp_path/"alias"
    symlink.symlink_to(another,target_is_directory=True)
    with pytest.raises(ValueError):
        DatabaseTarget.temporary(symlink)


def test_settings_restrict_and_singleton(db):
    with pytest.raises(IntegrityError):
        with db.transaction(write=True) as session:
            session.execute(s.local_settings.insert().values(id=2,updated_at=NOW,revision=0))
    with pytest.raises(IntegrityError,match="FOREIGN KEY"):
        with db.transaction(write=True) as session:
            session.execute(update(s.local_settings).values(active_dataset_id=999999))


def test_two_incidents_same_service_and_repeat_revision_fingerprint(db):
    # G1 deliberately rejects the old one-active-per-service/metric policy.
    from test_constraints import copy_row
    with db.transaction(write=True) as session:
        a=graph(session)
        sibling=copy_row(session,s.incidents,a["incident"],episode_key="different-episode")
        r2=copy_row(session,s.incident_revisions,a["revision"],revision_no=2,content_fingerprint="f"*64)
        r3=copy_row(session,s.incident_revisions,a["revision"],revision_no=3)
        assert sibling!=a["incident"] and r2!=r3
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(s.incidents))==2
        assert session.scalar(select(func.count()).select_from(s.incident_revisions))==3


def test_process_lock_released_after_abrupt_exit(target):
    program = """
from pathlib import Path
import os,sys
from app.config import DatabaseTarget
from app.persistence.database import process_lock
with process_lock(DatabaseTarget.temporary(Path(sys.argv[1]))):
    os._exit(0)
"""
    subprocess.run([sys.executable,"-c",program,str(target.root)],cwd=PROJECT_ROOT,
                   check=True,timeout=10)
    with Database(target).open() as db, db.transaction() as session:
        assert session.scalar(text("PRAGMA integrity_check"))=="ok"
