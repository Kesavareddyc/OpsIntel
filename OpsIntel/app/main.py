"""OpsIntel factory: guarded versioned API and approved shared browser shell."""
from contextlib import asynccontextmanager
import secrets
import sqlite3
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse
from sqlalchemy import select
from app.persistence import schema as s
from sqlalchemy.exc import OperationalError, IntegrityError, StatementError
from app.config import DatabaseTarget, PROJECT_ROOT
from app.persistence.database import Database
from app.application.analysis import Analysis
from app.application.local_settings import Local
from app.domain.ingestion import validation as v
from app.api.contracts import error_response,query
from app.api.security import Perimeter
from app.api.execution import Execution
from app.api.routes import router

def create_app(target=None):
    token=secrets.token_urlsafe(32)
    @asynccontextmanager
    async def lifespan(app):
        actual=target if target is not None else DatabaseTarget.local()
        with Database(actual).open() as database:
            Analysis(database).recover_interrupted()
            execution=Execution(database)
            app.state.database=database; app.state.execution=execution
            try: yield
            finally: execution.close()
    app=FastAPI(title="OpsIntel",version="0.1.0",docs_url=None,redoc_url=None,openapi_url=None,
                redirect_slashes=False,lifespan=lifespan)
    app.add_middleware(Perimeter,token=token)
    app.include_router(router)

    @app.exception_handler(v.ContractError)
    async def contract_error(request,exc):
        extra={}
        if hasattr(exc,"current_snapshot"): extra["current_snapshot"]=exc.current_snapshot
        if exc.code in ("settings_conflict","active_dataset_changed"):
            try: extra["current_settings"]=Local(request.app.state.database).get_settings()[0]
            except Exception: pass
        if hasattr(exc,"run_id") and hasattr(exc,"dataset_id"):
            try: extra["run"]=Analysis(request.app.state.database).get(exc.dataset_id,exc.run_id)
            except Exception: pass
        if exc.code=="analysis_busy":
            try:
                d=v.decimal_id(request.path_params["dataset_id"],"dataset_id")
                t=s.analysis_runs
                with request.app.state.database.transaction() as session:
                    active=session.execute(select(t.c.id,t.c.status,t.c.service_id,t.c.input_revision).where(
                        t.c.dataset_id==d,t.c.status.in_(("queued","running"))).limit(1)).mappings().one_or_none()
                    if active is not None: extra["active_run"]=dict(active)
            except Exception: pass
        if exc.code=="analysis_state_changed":
            try:
                d=v.decimal_id(request.path_params["dataset_id"],"dataset_id")
                extra["current_dataset"]=Local(request.app.state.database).dataset(d)[0]
            except Exception: pass
        return error_response(request.state.request_id,exc.code,exc.message,details=exc.details,extra=extra)

    @app.exception_handler(RequestValidationError)
    async def invalid(request,exc):
        return error_response(request.state.request_id,"invalid_input","Invalid request shape.",field="request")

    @app.exception_handler(HTTPException)
    async def http_error(request,exc):
        return error_response(request.state.request_id,"not_found_in_scope" if exc.status_code==404 else "forbidden_operation",
                              "Route not found." if exc.status_code==404 else "Request method not allowed.",status=exc.status_code)

    @app.exception_handler(OperationalError)
    async def operational(request,exc):
        code=getattr(exc.orig,"sqlite_errorcode",0) or 0
        busy=(code&255) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED)
        return error_response(request.state.request_id,"storage_busy" if busy else "storage_unavailable","Local storage temporarily unavailable.")

    @app.exception_handler(IntegrityError)
    @app.exception_handler(StatementError)
    async def storage(request,exc):
        return error_response(request.state.request_id,"storage_conflict","Local storage integrity conflict.")

    @app.get("/health")
    def process_health(request:Request):
        query(request)
        return JSONResponse({"status":"ok"})

    from app.web.pages import register_pages
    register_pages(app,token)

    # Exact local approved vendor file, not a general filesystem mount.
    @app.get("/static/vendor/chart.umd.min.js")
    def chart(request:Request):
        query(request)
        return FileResponse(PROJECT_ROOT/"app"/"static"/"vendor"/"chart.umd.min.js",media_type="application/javascript")
    return app
