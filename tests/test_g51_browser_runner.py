"""Test-only verification runner infrastructure; not actual browser evidence."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import socket
import struct
import threading

import pytest

spec = importlib.util.spec_from_file_location(
    "g51_browser_runner", Path(__file__).resolve().parents[1] / "docs/G51-V01-browser-verification.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def make_frame(payload, opcode=1, final=True):
    b = bytes([(128 if final else 0) | opcode])
    size = len(payload)
    if size < 126:
        return b + bytes([size]) + payload
    return b + b"\x7e" + struct.pack("!H", size) + payload


def read_client_message(stream):
    opcode, n = stream.read(2)
    assert n & 128
    n &= 127
    if n == 126:
        n = struct.unpack("!H", stream.read(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", stream.read(8))[0]
    key = stream.read(4)
    body = stream.read(n)
    return opcode & 15, bytes(v ^ key[i % 4] for i, v in enumerate(body))


def test_debugger_transport_handshake_masked_command_fragmented_response_and_ping():
    observed = {}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        port = listener.getsockname()[1]
        def fake():
            try:
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as stream:
                    conn.settimeout(3)
                    assert stream.readline().startswith(b"GET /devtools/page/test HTTP/1.1")
                    headers = {}
                    while (line := stream.readline()) != b"\r\n":
                        k, v = line.split(b":", 1)
                        headers[k.lower()] = v.strip()
                    key = headers[b"sec-websocket-key"]
                    accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
                    conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
                    op, msg = read_client_message(stream)
                    assert op == 1
                    command = json.loads(msg)
                    assert command["method"] == "Runtime.evaluate"
                    event = {"method": "Network.requestWillBeSent", "params": {
                        "requestId": "safe", "request": {"url":runner.ORIGIN+"/", "method":"GET",
                        "headers":{"X-OpsIntel-CSRF":"test-token"}}}}
                    conn.sendall(make_frame(json.dumps(event).encode()))
                    conn.sendall(make_frame(b"ping", opcode=9))
                    response = json.dumps({"id": command["id"], "result": {"result": {"value": "x"*250}}}).encode()
                    conn.sendall(make_frame(response[:180], final=False) + make_frame(response[180:], opcode=0))
                    op, pong = read_client_message(stream)
                    assert op == 10 and pong == b"ping"
                    observed["ok"] = True
            except BaseException as exc:
                observed["error"] = exc
        worker = threading.Thread(target=fake, daemon=True)
        worker.start()
        client = runner.CDP(f"ws://127.0.0.1:{port}/devtools/page/test", port)
        try:
            assert client.js("'x'.repeat(250)") == "x"*250
            assert client.requests == [{"method":"GET", "url":runner.ORIGIN+"/", "request_id":"safe"}]
            assert "test-token" not in json.dumps(client.requests)
        finally:
            client.close()
        worker.join(timeout=4)
        assert not worker.is_alive()
        assert observed == {"ok": True}


@pytest.mark.parametrize("endpoint", [
    "ws://10.0.0.1:1234/devtools/page/test",
    "ws://127.0.0.1:1235/devtools/page/test",
    "ws://127.0.0.1:1234/unexpected",
    "wss://127.0.0.1:1234/devtools/page/test",
])
def test_debugger_refuses_noncanonical_local_endpoint(endpoint):
    with pytest.raises(runner.CheckFailed):
        runner.LocalWebSocket(endpoint, 1234)


def test_browser_missing_explicit_path_is_not_false_success(tmp_path):
    with pytest.raises(runner.CheckFailed, match="No usable installed"):
        runner.browser_path(tmp_path / "missing-chrome")
