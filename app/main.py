"""HTTP layer only: identify the request, call the tool, shape the response.

Environment:
  ALCOVIA_AUTH_SECRET          if set, /tools/<name> and /reset need a signed Bearer token
  ALCOVIA_CONFIRM_RESCHEDULE   if "1", reschedule_session needs a preview then a confirmation
  ALCOVIA_RATE_LIMIT           requests a minute per client address (default 120, 0 for no limit)
  ALCOVIA_MAX_BODY_BYTES       largest request body (default 65536)
  ALCOVIA_DB, ALCOVIA_DATA_DIR, ALCOVIA_POLICY   file locations
"""
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import auth
from .access import resolve_caller
from .db import Database, norm_id
from .errors import HTTP_STATUS, ToolError
from .limits import Limits
from .policy import load_rules
from .tools import build_registry, check_args

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("alcovia")


def create_app(data_dir=None, db_path=None, policy_path=None, auth_secret=None, confirm=None,
               rate_limit=None, max_body=None) -> FastAPI:
    env = os.environ.get
    rate_limit = int(env("ALCOVIA_RATE_LIMIT", "120")) if rate_limit is None else rate_limit
    max_body = int(env("ALCOVIA_MAX_BODY_BYTES", "65536")) if max_body is None else max_body
    if rate_limit < 0 or max_body <= 0:
        raise RuntimeError("ALCOVIA_RATE_LIMIT must be 0 or more and ALCOVIA_MAX_BODY_BYTES positive.")
    secret = env("ALCOVIA_AUTH_SECRET") if auth_secret is None else auth_secret
    if secret is not None and len(secret) < auth.MIN_SECRET:
        # Set but too short or empty: stop, rather than run without authentication by mistake.
        raise RuntimeError(f"ALCOVIA_AUTH_SECRET must be at least {auth.MIN_SECRET} characters.")
    if confirm is None:
        confirm = env("ALCOVIA_CONFIRM_RESCHEDULE") == "1"
    db = Database(data_dir or env("ALCOVIA_DATA_DIR", ROOT / "data"),
                  db_path or env("ALCOVIA_DB", ROOT / "alcovia.db"))
    registry = build_registry(load_rules(policy_path or env("ALCOVIA_POLICY", ROOT / "config" / "policy.json")),
                              confirm)
    app = FastAPI(title="Alcovia assistant tools")
    app.state.db = db
    app.add_middleware(Limits, per_minute=rate_limit, max_body=max_body)

    def error(err: ToolError, status: int | None = None) -> JSONResponse:
        return JSONResponse(err.body(), status_code=status or HTTP_STATUS[err.code])

    # Even a wrong path or an unexpected crash answers in the brief's error shape.
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = "not_found" if exc.status_code == 404 else "invalid_request"
        return error(ToolError(code, f"{request.method} {request.url.path}: {exc.detail}. "
                                     "Use POST /tools/<name>, GET /tools or POST /reset."), exc.status_code)

    @app.exception_handler(Exception)
    async def crash(request: Request, exc: Exception):
        log.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return error(ToolError("internal_error", "The service failed. This is not a problem with the request."))

    def identity(request: Request):
        """The verified token claims, or None when authentication is off."""
        if secret is None:
            return None
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise ValueError("no bearer token")
            claims = auth.verify(secret, token.strip())
            if db.is_revoked(claims["jti"], claims["sub"], claims["iat"]):
                raise ValueError("revoked")
            return claims
        except ValueError:
            raise ToolError("forbidden", "A valid Bearer token is required.") from None

    def run(tool, caller_id, role, args):
        with db.transaction(write=tool.writes) as tx:
            caller = resolve_caller(tx, caller_id, role)
            return tool.handler(tx, caller, check_args(tool.schema, args))

    @app.get("/tools")
    def list_tools():
        tools = [{"name": t.name, "description": t.description, "input_schema": t.schema}
                 for t in registry.values()]
        # 'tools' at the top level for readers that expect a plain list; ok/data like every other reply.
        return {"ok": True, "data": {"tools": tools}, "tools": tools}

    @app.post("/tools/{name}")
    async def call_tool(name: str, request: Request):
        try:
            claims = await run_in_threadpool(identity, request)
        except ToolError as err:
            return error(err, 401)
        try:
            try:
                body = json.loads(await request.body() or b"null")
            except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
                raise ToolError("invalid_request", "The request body is not valid JSON.") from None
            if not isinstance(body, dict):
                raise ToolError("invalid_request", "The request body must be a JSON object with "
                                "caller_id, role and args.")
            tool = registry.get(name)
            if tool is None:
                raise ToolError("not_found", f"No tool called '{name}'. GET /tools lists them.")
            caller_id, role = body.get("caller_id"), body.get("role")
            if claims:
                # The token decides who is calling. A body that says otherwise is refused.
                if (caller_id is not None and norm_id(caller_id) != norm_id(claims["sub"])) or (
                        role is not None and role != claims["role"]):
                    raise ToolError("forbidden", "caller_id and role do not match the token.")
                caller_id, role = claims["sub"], claims["role"]
            args = body.get("args") if body.get("args") is not None else {}
            # Database work runs off the event loop, so waiting for a lock does not stall other requests.
            data = await run_in_threadpool(run, tool, caller_id, role, args)
            return {"ok": True, "data": data}
        except ToolError as err:
            return error(err)

    @app.post("/reset")
    def reset(request: Request):
        try:
            claims = identity(request)
        except ToolError as err:
            return error(err, 401)
        if claims and claims["role"] != "admin":
            return error(ToolError("forbidden", "Only an admin token may reset the data."))
        db.reset()
        return {"ok": True, "data": {"reset": True}}

    @app.get("/health")
    def health():
        with db.transaction() as tx:
            return {"ok": True, "data": {"now": tx.now.isoformat()}}

    return app


def __getattr__(name):
    """Build the app when uvicorn asks for app.main:app, not on every import (tests use create_app)."""
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
