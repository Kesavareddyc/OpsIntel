"""G55-B01/B02 verification plumbing. These fakes are not browser acceptance."""
import importlib.util
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location(
    "g55_browser_runner",Path(__file__).resolve().parents[1]/"docs/G55-V01-browser-verification.py")
runner=importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class NavBrowser:
    """Records real-activation contract, without pretending to be Chrome."""
    def __init__(self, *, focus=True, wrong=False, missing_get=False, response=200, active=True):
        self.path="/settings"
        self.doc=10
        self.focus=focus
        self.wrong=wrong
        self.missing_get=missing_get
        self.status=response
        self.active=active
        self.requests=[]
        self.responses=[]
        self.keys=[]
        self.wait_expression=None
        self.calls=[]
    def call(self, method, **kw):
        assert method=="Page.bringToFront"
        self.calls.append(method)
    def ready(self): pass
    def js(self, expr):
        if expr=="performance.timeOrigin": return self.doc
        if expr=="location.pathname": return self.path
        if "e.focus({preventScroll:true})" in expr:
            assert "scrollIntoView" in expr and "document.activeElement===e" in expr
            return self.focus
        if "document.activeElement ===" in expr:
            return self.focus
        if "aria-current=page" in expr:
            return self.active
        raise AssertionError(expr)
    def key(self,key,code):
        self.keys.append((key,code))
        self.doc=11
        self.path="/d/1/incidents" if self.wrong else "/d/1/dashboard"
        if not self.missing_get:
            self.requests.append({"method":"GET","url":runner.g.ORIGIN+self.path,"request_id":"navigation"})
            self.responses.append({"url":runner.g.ORIGIN+self.path,"request_id":"navigation","status":self.status})
    def wait(self, expr, message, timeout=15):
        self.wait_expression=expr
        assert "performance.timeOrigin !== 10" in expr
        assert "document.readyState === 'complete'" in expr
        if 'location.pathname === "/d/1/dashboard"' in expr and self.path!="/d/1/dashboard":
            raise runner.g.CheckFailed(message)
        return True


def test_nav_requires_actual_keyboard_activation_and_get():
    a=NavBrowser(); result={}
    runner.nav(a,"/d/1/dashboard",result)
    assert a.keys==[("Enter",13)]
    assert result["navigation"]==[{"from":"/settings","expected":"/d/1/dashboard",
        "mode":"focused anchor + CDP Enter","before_document":10,"focused":True,
        "get_request_ids":["navigation"],"passed":True,"actual":"/d/1/dashboard","after_document":11}]

@pytest.mark.parametrize("options,message",[
    ({"focus":False},"could not be focused"),
    ({"wrong":True},"did not open"),
    ({"missing_get":True},"No actual navigation GET"),
    ({"response":404},"No successful navigation response"),
    ({"active":False},"Current navigation indicator wrong"),
])
def test_nav_rejects_unconfirmed_activation_and_never_falls_back(options,message):
    a=NavBrowser(**options); result={}
    with pytest.raises(runner.g.CheckFailed,match=message):
        runner.nav(a,"/d/1/dashboard",result)
    assert not result["navigation"][0].get("passed")
    assert len(a.keys)<=1
    assert a.calls==["Page.bringToFront"]
    if options.get("wrong"):
        assert result["navigation"][0]["actual"]=="/d/1/incidents"

def test_run_reload_wait_checks_authoritative_new_document():
    class Reload:
        def wait(self,expr,message,timeout):
            assert "performance.timeOrigin !== 10" in expr
            assert "location.pathname === '/settings'" in expr
            assert 'document.body.dataset.active === "1"' in expr
            assert "document.body.dataset.runId === ''" in expr
            assert "textContent === 'Succeeded'" in expr
            assert "!document.querySelector('#analyze').disabled" in expr
            assert "document.readyState === 'complete'" in expr
            assert timeout==120
            return True
        def js(self,expr):
            if expr=="performance.timeOrigin": return 11
            if expr=="location.pathname": return "/settings"
            raise AssertionError(expr)
    result={}
    runner.wait_demo_reload(Reload(),"1",10,result)
    assert result["analysis_reload"]=={"before":10,"after":11,"dataset_id":"1","path":"/settings"}


class CaptureBrowser:
    def __init__(self, *, bad=False):
        self.bad=bad
        self.width=0
        self.screens=[]
    def viewport(self,w,h): self.width=w;self.height=h
    def js(self,expr):
        if "buttonChecks=" not in expr: return True
        assert "contentBounds" in expr and "closest('.card')" in expr and "closest('.manage-actions')" in expr
        assert "e.scrollWidth>e.clientWidth+1" in expr
        bad=self.bad and self.width==1024
        checks=[{"text":"Create fresh demo & select","bad":bad}]
        return {"client":self.width-15,"scroll":self.width-15,"bad":[],
                "button_checks":checks,"bad_buttons":checks if bad else []}
    def screenshot(self,path,w,h): self.screens.append(path.name)

def test_capture_validates_buttons_at_all_viewports(tmp_path):
    a=CaptureBrowser();result={"layouts":{}}
    runner.capture(a,tmp_path,result,"empty-settings")
    assert list(result["layouts"])==["empty-settings-1672","empty-settings-1024","empty-settings-390"]
    assert len(a.screens)==3

def test_capture_rejects_card_button_overflow_even_without_page_overflow(tmp_path):
    a=CaptureBrowser(bad=True); result={"layouts":{}}
    with pytest.raises(runner.g.CheckFailed,match="Management button overflow: empty-settings-1024"):
        runner.capture(a,tmp_path,result,"empty-settings")
    assert result["layouts"]["empty-settings-1024"]["bad_buttons"]
    assert a.screens==["empty-settings-1672.png","empty-settings-1024.png"]
