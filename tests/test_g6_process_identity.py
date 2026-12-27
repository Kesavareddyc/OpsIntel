"""B03: keep the real ownership proof, including Windows launcher separation."""
import importlib.util
import os
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g6_identity_runner",ROOT/"docs/G6-V01-end-to-end-verification.py")
g6=importlib.util.module_from_spec(spec);spec.loader.exec_module(g6)
owner=g6.owner
CHALLENGE="a"*64

def identity(pid=123, parent=12, creation=None):
    return {"pid":pid,"parent_pid":parent,"creation_id":creation}

def test_direct_identity_with_actual_parent():
    assert owner.relationship(identity(),123,12,windows=False)=="direct"

def test_windows_direct_with_creation_timestamp():
    assert owner.relationship(identity(creation=456),123,12,windows=True)=="direct"

def test_windows_redirector_is_direct_parent_of_actual_worker():
    assert owner.relationship(identity(456,123,789),123,12,windows=True)=="windows_redirector"

@pytest.mark.parametrize("i,windows",[
    (identity(456,12,789),True), # sibling
    (identity(456,999,789),True), # unrelated process
    (identity(12,123,789),True), # runner itself
    (identity(123,999,789),True), # same PID but wrong parent
    (identity(456,123),False), # not a supported Windows launcher
    (identity(456,123),True), # missing Windows instance creation id
    (identity(123,12,789),False), # wrong platform
])
def test_reject_wrong_relationship(i,windows):
    with pytest.raises(ValueError):
        owner.relationship(i,123,12,windows=windows)

def test_marker_absent_roundtrip_and_strict_phase(tmp_path):
    f=tmp_path/"marker"
    assert owner.read_marker(f,CHALLENGE,"ready") is None
    owner.write_marker(f,CHALLENGE,identity(),"ready")
    assert owner.read_marker(f,CHALLENGE,"ready")==identity()
    with pytest.raises(ValueError):
        owner.read_marker(f,CHALLENGE,"stopped")

def test_stale_challenge_fails_without_disclosing_token(tmp_path):
    f=tmp_path/"marker"
    owner.write_marker(f,CHALLENGE,identity(),"ready")
    with pytest.raises(ValueError) as exc:
        owner.read_marker(f,"b"*64,"ready")
    assert CHALLENGE not in str(exc.value)

@pytest.mark.parametrize("bad",["123","{}","not-json",'{"pid": false}',"x"*1025])
def test_malformed_marker_fails_closed(tmp_path,bad):
    f=tmp_path/"marker";f.write_text(bad)
    with pytest.raises(ValueError):
        owner.read_marker(f,CHALLENGE,"ready")

def test_pipe_read_does_not_consume_shutdown(monkeypatch):
    read,write=os.pipe()
    with os.fdopen(read,"rb",buffering=0) as r, os.fdopen(write,"wb",buffering=0) as w:
        w.write(CHALLENGE.encode()+b"q")
        monkeypatch.setattr(owner.sys,"stdin",r)
        assert owner.read_challenge()==CHALLENGE
        assert os.read(r.fileno(),1)==b"q"

class Pipe:
    closed=False
    def write(self,v): assert v==b"q"
    def flush(self): pass
    def close(self): self.closed=True

class Launcher:
    pid=123
    def __init__(self):self.stdin=Pipe();self.code=None
    def poll(self):return self.code
    def wait(self,timeout):self.code=0;return 0

class Worker:
    def __init__(self,code):self.code=code;self.closed=False
    def poll(self):return self.code
    def close(self):self.closed=True

@pytest.mark.parametrize("code,marker_i,expected",[
    (0,identity(456,123,789),True),
    (None,identity(456,123,789),False),
    (5,identity(456,123,789),False),
    (0,identity(456,123,790),False),
    (0,identity(457,123,789),False),
])
def test_windows_shutdown_requires_same_authenticated_worker_exit(tmp_path,code,marker_i,expected):
    s=object.__new__(g6.Server)
    s.process=Launcher();worker=Worker(code);s.worker=worker;s.log=None
    s.entry={"healthy":True};s.after_owned_exit=False
    s.challenge=CHALLENGE;s.identity=identity(456,123,789)
    s.stopped_path=tmp_path/"stopped"
    owner.write_marker(s.stopped_path,CHALLENGE,marker_i,"stopped")
    if expected:s.stop()
    else:
        with pytest.raises(g6.g.CheckFailed,match="graceful shutdown"):s.stop()
    assert s.after_owned_exit is expected
    assert s.entry["shutdown"]["graceful"] is expected
    assert worker.closed and s.worker is None

def test_windows_handle_uses_query_wait_only_and_checks_instance(monkeypatch):
    class Kernel:
        closed=[]
        def OpenProcess(self,access,inherit,pid):
            assert access==0x101000 and not inherit and pid==456
            return 999
        def GetProcessId(self,h):assert h==999;return 456
        def WaitForSingleObject(self,h,timeout):assert h==999 and timeout==0;return 258
        def CloseHandle(self,h):self.closed.append(h)
    k=Kernel()
    monkeypatch.setattr(owner,"_kernel",lambda:k)
    monkeypatch.setattr(owner,"_creation_id",lambda k,h:789)
    w=owner.WindowsWorker(identity(456,123,789))
    assert w.poll() is None
    w.close();assert k.closed==[999]
    with pytest.raises(ValueError,match="instance changed"):
        owner.WindowsWorker(identity(456,123,790))
    assert k.closed==[999,999]
