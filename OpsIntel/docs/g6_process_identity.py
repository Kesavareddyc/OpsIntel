"""G6 verification-only process identity. No product imports or process termination.

The Windows venv executable can be a launcher, not the interpreter. Prove the
server's identity through the inherited private pipe and retain a read-only OS
handle to the actual Windows process instance (PID plus creation FILETIME).
"""
import ctypes
from ctypes import wintypes
import hmac
import json
import os
import re
import sys


def read_challenge():
    # Exactly 64 ASCII characters; never buffer/read past the challenge into
    # the subsequent shutdown command. The parent sends this before startup.
    raw = b""
    while len(raw) < 64:
        part = os.read(sys.stdin.fileno(), 64-len(raw))
        if not part:
            raise RuntimeError("Owner challenge pipe closed before startup.")
        raw += part
    value = raw.decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise RuntimeError("Invalid owner challenge.")
    return value


def _kernel():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    prototypes = {
        "GetCurrentProcess": ([], wintypes.HANDLE),
        "GetProcessTimes": ([wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)]*4, wintypes.BOOL),
        "OpenProcess": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
        "GetProcessId": ([wintypes.HANDLE], wintypes.DWORD),
        "WaitForSingleObject": ([wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
        "GetExitCodeProcess": ([wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
        "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
    }
    for name, (argtypes, restype) in prototypes.items():
        f = getattr(k, name)
        f.argtypes, f.restype = argtypes, restype
    return k


def _creation_id(k, handle):
    times = [wintypes.FILETIME() for _ in range(4)]
    if not k.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime


def current_identity():
    creation = None
    if sys.platform == "win32":
        k = _kernel()
        creation = _creation_id(k, k.GetCurrentProcess())
    return {"pid": os.getpid(), "parent_pid": os.getppid(), "creation_id": creation}


def write_marker(path, challenge, identity, phase):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"challenge": challenge, "phase": phase, **identity}),
                    encoding="ascii")
    temp.replace(path)


def read_marker(path, challenge, phase):
    """Absent is not ready; present but invalid fails closed. No secrets in errors."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        if len(raw) > 1024:
            raise ValueError
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) !=
                {"challenge", "phase", "pid", "parent_pid", "creation_id"}
                or not isinstance(value["challenge"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", value["challenge"])
                or not hmac.compare_digest(value["challenge"], challenge)
                or value["phase"] != phase
                or any(type(value[k]) is not int or not 0 < value[k] < 2**32
                       for k in ("pid", "parent_pid"))
                or (value["creation_id"] is not None and
                    (type(value["creation_id"]) is not int or
                     not 0 < value["creation_id"] < 2**64))):
            raise ValueError
        return {k: value[k] for k in ("pid", "parent_pid", "creation_id")}
    except (ValueError, TypeError, UnicodeError):
        raise ValueError("Invalid private server identity marker.") from None


def relationship(identity, launcher_pid, runner_pid, *, windows):
    """A different PID is allowed only as a direct child of our Windows launcher."""
    pid, ppid = identity["pid"], identity["parent_pid"]
    if pid == launcher_pid and ppid == runner_pid:
        kind = "direct"
    elif windows and pid not in (runner_pid, launcher_pid) and ppid == launcher_pid:
        kind = "windows_redirector"
    else:
        raise ValueError("Server is not the launched process or its Windows redirector child.")
    if windows != (identity["creation_id"] is not None):
        raise ValueError("Server platform identity does not match the runner.")
    return kind


class WindowsWorker:
    """A retained exact-process handle, with query/wait rights only; never kill by PID."""
    def __init__(self, identity):
        self.k = _kernel()
        # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE (no terminate right).
        self.handle = self.k.OpenProcess(0x1000 | 0x100000, False, identity["pid"])
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if (self.k.GetProcessId(self.handle) != identity["pid"]
                    or _creation_id(self.k, self.handle) != identity["creation_id"]):
                raise ValueError("Windows worker process instance changed.")
            if self.poll() is not None:
                raise ValueError("Windows worker already exited.")
        except BaseException:
            self.close()
            raise

    def poll(self):
        state = self.k.WaitForSingleObject(self.handle, 0)
        if state == 258:  # WAIT_TIMEOUT: still running
            return None
        if state != 0:  # WAIT_OBJECT_0: actual process exit
            raise ctypes.WinError(ctypes.get_last_error())
        code = wintypes.DWORD()
        if not self.k.GetExitCodeProcess(self.handle, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value

    def close(self):
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle = None
