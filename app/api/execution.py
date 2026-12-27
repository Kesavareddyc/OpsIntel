"""Single app-owned immediate execution slot, durable admission and recovery."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from app.application.analysis import Analysis
from app.domain.ingestion import validation as v

class DispatchFailed(v.ContractError):
    def __init__(self,run_id,dataset_id):
        super().__init__("storage_unavailable","analysis","Local dispatch failed; the failed run is retained.")
        self.run_id,self.dataset_id=run_id,dataset_id

class Execution:
    def __init__(self,database):
        self.analysis=Analysis(database)
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="opsintel-analysis")
        self.guard=Lock()
        self.future=None
        self.stopped=False
    def admit(self,d,revision,service=None):
        with self.guard:
            if self.stopped: v.fail("analysis","Local execution is shutting down.","storage_unavailable")
            a=self.analysis.admit(d,expected_input_revision=revision,service_id=service)
            if not a.replayed:
                try: self.future=self.pool.submit(self._execute,d,a)
                except Exception:
                    self.analysis.fail(a.run_id,"dispatch_failed")
                    raise DispatchFailed(a.run_id,d)
            return a
    def _execute(self,d,a):
        try: self.analysis.execute(a)
        except Exception:
            # Claim/start failure is outside Analysis.execute's publication
            # boundary; persist failure too. If storage is unavailable, leave
            # the durable admitted row blocking further admission until recovery.
            try:
                if self.analysis.get(d,a.run_id)["status"] in ("queued","running"):
                    self.analysis.fail(a.run_id,"analysis_failed")
            except Exception: pass
    def close(self):
        with self.guard: self.stopped=True
        self.pool.shutdown(wait=True,cancel_futures=False)
