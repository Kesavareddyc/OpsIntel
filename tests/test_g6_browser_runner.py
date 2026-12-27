"""Runner-only regression checks; no simulated browser result is acceptance."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("g6_runner", ROOT / "docs/G6-V01-end-to-end-verification.py")
g6 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(g6)


class RecordingTab:
    """Test double for orchestration order, not browser or application proof."""
    def __init__(self, path):
        self.path = path
        self.document = 1
        self.calls = []
        self.requests = []
        self.responses = []

    def viewport(self, width, height):
        self.calls.append(("viewport", width, height))

    def ready(self):
        self.calls.append(("ready",))

    def js(self, expr):
        if expr == "performance.timeOrigin":
            return self.document
        if expr.startswith("({document:"):
            return dict(document=self.document, path=self.path, ready="complete",
                        focused=True, active={"tag": "BODY", "id": "", "css": None})
        if expr.startswith("({active:"):
            return dict(document=self.document, path=self.path,
                        active={"tag": "MAIN", "id": "workspace", "css": None})
        if expr == g6.v.TRACE_INSTALL:
            self.calls.append(("trace-install",))
            return True
        if expr == "window.__g56KeyTrace.slice()":
            return []
        if expr == g6.v.TRACE_REMOVE:
            self.calls.append(("trace-remove",))
            return True
        raise AssertionError(expr)

    def navigate(self, path, *, fresh=True, status=200):
        self.calls.append(("navigate", path))
        self.path = path
        self.document += int(fresh)
        q = dict(request_id="new", method="GET", url=g6.g.ORIGIN+path)
        self.requests.append(q)
        self.responses.append(dict(q, status=status))


@pytest.mark.parametrize("screen", g6.v.SCREENS)
def test_every_screen_including_already_open_dashboard_navigates_before_skip(monkeypatch, screen):
    path = g6.v.routes("1", "7")[screen]
    detail = "/d/1/incidents/7"
    tab = RecordingTab(path)
    def nav(a, u, result):
        assert screen != "detail"
        a.navigate(u)
    def link(a, selector, result):
        assert screen == "detail" and selector == f'a[href="{detail}"]'
        a.navigate(detail)
    def skip(a):
        assert a.document == 2
        a.calls.append(("original-skip",))
    monkeypatch.setattr(g6.m, "nav", nav)
    monkeypatch.setattr(g6, "follow_link", link)
    monkeypatch.setattr(g6.v, "skip_keyboard", skip)
    result = {}
    g6.fresh_skip_keyboard(tab, screen, path, detail, result)
    assert tab.calls == [("viewport",1672,941), ("navigate",path), ("ready",),
                         ("trace-install",), ("original-skip",), ("trace-remove",)]
    entry = result["skip_keyboard"][screen]
    assert entry["passed"] and entry["before_document"] == 1
    assert entry["before_tab"]["document"] == 2 and entry["get_request_ids"] == ["new"]


@pytest.mark.parametrize("fresh,status", [(False,200), (True,422)])
def test_rejects_old_document_or_unsuccessful_navigation(monkeypatch, fresh, status):
    path = "/d/1/dashboard"
    tab = RecordingTab(path)
    monkeypatch.setattr(g6.m,"nav",lambda a,u,r:a.navigate(u,fresh=fresh,status=status))
    monkeypatch.setattr(g6.v,"skip_keyboard",lambda a:pytest.fail("Must not test a stale/failed document"))
    result = {}
    with pytest.raises(g6.g.CheckFailed, match="Skip-link audit requires"):
        g6.fresh_skip_keyboard(tab,"dashboard",path,"/d/1/incidents/7",result)
    assert not result["skip_keyboard"]["dashboard"]["passed"]


def test_original_keyboard_failure_remains_failure_and_is_recorded(monkeypatch):
    path = "/d/1/dashboard"
    tab = RecordingTab(path)
    monkeypatch.setattr(g6.m,"nav",lambda a,u,r:a.navigate(u))
    def fail(a):
        raise g6.g.CheckFailed("Keyboard skip link not first focus.")
    monkeypatch.setattr(g6.v,"skip_keyboard",fail)
    result = {}
    with pytest.raises(g6.g.CheckFailed, match="Keyboard skip link not first focus"):
        g6.fresh_skip_keyboard(tab,"dashboard",path,"/d/1/incidents/7",result)
    entry=result["skip_keyboard"]["dashboard"]
    assert not entry["passed"] and "trace" in entry and "after" in entry
