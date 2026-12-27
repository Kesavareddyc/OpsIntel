"""B02 verification harness regressions, not substitutes for a real process/browser."""
import errno
import importlib.util
from pathlib import Path
import subprocess

import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("g6_restart_runner",ROOT/"docs/G6-V01-end-to-end-verification.py")
g6=importlib.util.module_from_spec(spec)
spec.loader.exec_module(g6)


class Clock:
    def __init__(self):
        self.now=0
        self.sleeps=[]
    def monotonic(self):
        return self.now
    def sleep(self,seconds):
        self.sleeps.append(seconds)
        self.now+=seconds


def install_clock(monkeypatch):
    clock=Clock()
    monkeypatch.setattr(g6,"time",clock)
    monkeypatch.setattr(g6,"PORT_RELEASE_TIMEOUT",1)
    return clock


def test_initial_occupied_port_refuses_immediately(monkeypatch):
    c=install_clock(monkeypatch)
    monkeypatch.setattr(g6,"probe_port",lambda: (_ for _ in ()).throw(OSError(errno.EADDRINUSE,"occupied")))
    evidence={}
    with pytest.raises(g6.g.CheckFailed,match="do not stop an unrelated instance"):
        g6.port_guard(False,evidence)
    assert not c.sleeps and evidence["attempts"]==1 and not evidence["available"]


@pytest.mark.parametrize("code",[errno.EADDRINUSE,10048,10013])
def test_owned_restart_waits_for_release_then_passes(monkeypatch,code):
    c=install_clock(monkeypatch)
    calls=[]
    def probe():
        calls.append(c.now)
        if len(calls)<3: raise OSError(code,"busy")
    monkeypatch.setattr(g6,"probe_port",probe)
    evidence={}
    g6.port_guard(True,evidence)
    assert calls==[0,.25,.5] and evidence["attempts"]==3
    assert evidence["available"] and evidence["first_bind_error"]["errno"]==code


def test_owned_restart_busy_deadline_blocks(monkeypatch):
    c=install_clock(monkeypatch)
    monkeypatch.setattr(g6,"probe_port",lambda: (_ for _ in ()).throw(OSError(errno.EADDRINUSE,"occupied")))
    evidence={}
    with pytest.raises(g6.g.CheckFailed,match="Bounded owned-restart guard"):
        g6.port_guard(True,evidence)
    assert c.now==1 and evidence["attempts"]==5 and not evidence["available"]


def test_nonbusy_socket_error_not_retried(monkeypatch):
    c=install_clock(monkeypatch)
    monkeypatch.setattr(g6,"probe_port",lambda: (_ for _ in ()).throw(OSError(errno.EBADF,"bad fd")))
    evidence={}
    with pytest.raises(g6.g.CheckFailed):g6.port_guard(True,evidence)
    assert not c.sleeps and evidence["attempts"]==1


@pytest.mark.parametrize("exclusive",[True,False])
def test_port_guard_does_not_apply_windows_reuse(monkeypatch,exclusive):
    calls=[]
    class S:
        AF_INET=2;SOCK_STREAM=1;SOL_SOCKET=1;SO_REUSEADDR=2
        def socket(self,*args):
            calls.append(("socket",args))
            return self
        def __enter__(self):return self
        def __exit__(self,*args):calls.append(("closed",))
        def setsockopt(self,*args):calls.append(("option",args))
        def bind(self,addr):calls.append(("bind",addr))
    sock=S()
    if exclusive:sock.SO_EXCLUSIVEADDRUSE=-5
    monkeypatch.setattr(g6,"socket",sock)
    g6.probe_port()
    assert calls==[("socket",(2,1)),("option",(1,-5 if exclusive else 2,1)),
                   ("bind",("127.0.0.1",8000)),("closed",)]


class Pipe:
    def __init__(self):self.closed=False;self.written=[]
    def write(self,data):self.written.append(data)
    def flush(self):pass
    def close(self):self.closed=True


class Child:
    pid=1234
    def __init__(self,timeout=False):
        self.stdin=Pipe();self.returncode=None;self.timeout=timeout
    def poll(self):return self.returncode
    def wait(self,timeout):
        if self.timeout:raise subprocess.TimeoutExpired("owned test child",timeout)
        self.returncode=0
        return 0


def make_server(tmp_path,child,marker=True):
    s=object.__new__(g6.Server)
    s.process=child;s.log=None;s.entry={"healthy":True};s.after_owned_exit=False
    s.stopped_path=tmp_path/"stopped"
    s.challenge="a"*64
    s.identity={"pid":child.pid,"parent_pid":111,"creation_id":None}
    s.worker=None
    if marker:g6.owner.write_marker(s.stopped_path,s.challenge,s.identity,"stopped")
    return s


def test_normal_stop_uses_private_pipe_and_proven_exit(monkeypatch,tmp_path):
    child=Child();s=make_server(tmp_path,child)
    monkeypatch.setattr(g6.g,"terminate",lambda p: pytest.fail("normal stop must not force"))
    s.stop()
    assert child.stdin.written==[b"q"] and child.stdin.closed
    assert s.process is None and s.after_owned_exit
    assert s.entry["shutdown"]["graceful"]


def test_forced_cleanup_only_own_handle_and_cannot_pass(monkeypatch,tmp_path):
    child=Child(timeout=True);s=make_server(tmp_path,child)
    forced=[]
    def terminate(p):
        assert p is child
        forced.append(p)
        p.returncode=1
    monkeypatch.setattr(g6.g,"terminate",terminate)
    with pytest.raises(g6.g.CheckFailed,match="graceful shutdown"):s.stop()
    assert forced==[child] and s.process is None and not s.after_owned_exit
    assert s.entry["shutdown"]["forced_owned_cleanup"] and not s.entry["shutdown"]["graceful"]


def test_unmarked_exit_cannot_unlock_restart(tmp_path):
    s=make_server(tmp_path,Child(),marker=False)
    with pytest.raises(g6.g.CheckFailed,match="graceful shutdown"):s.stop()
    assert s.process is None and not s.after_owned_exit


def test_wrong_pid_marker_rejected(tmp_path):
    marker=tmp_path/"marker"
    identity={"pid":9999,"parent_pid":111,"creation_id":None}
    g6.owner.write_marker(marker,"a"*64,identity,"ready")
    with pytest.raises(ValueError,match="not the launched"):
        g6.owner.relationship(g6.owner.read_marker(marker,"a"*64,"ready"),1234,111,windows=False)
