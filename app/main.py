"""HTTP layer only: parse the request, call the tool, shape the response."""
import json
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .access import resolve_caller
from .errors import HTTP_STATUS, ToolError
from .store import Store
from .tools import REGISTRY, check_args

ROOT = Path(__file__).resolve().parent.parent


def create_app(data_dir=None, log_path=None) -> FastAPI:
    store = Store(
        data_dir or os.environ.get("ALCOVIA_DATA_DIR", ROOT / "data"),
        log_path or os.environ.get("ALCOVIA_ACTIONS_LOG", ROOT / "actions_log.jsonl"),
    )
    app = FastAPI(title="Alcovia assistant tools")
    app.state.store = store

    def error(err: ToolError) -> JSONResponse:
        return JSONResponse(err.body(), status_code=HTTP_STATUS[err.code])

    # Even a wrong path or an unexpected crash answers in the brief's error shape.
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = "not_found" if exc.status_code == 404 else "invalid_request"
        body = ToolError(code, f"{request.method} {request.url.path}: {exc.detail}. "
                               "Use POST /tools/<name>, GET /tools or POST /reset.").body()
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def crash(request: Request, exc: Exception):
        body = ToolError("invalid_request", "The service could not handle this request.").body()
        return JSONResponse(body, status_code=500)

    @app.get("/tools")
    def list_tools():
        tools = [{"name": t.name, "description": t.description, "input_schema": t.schema}
                 for t in REGISTRY.values()]
        # 'tools' at the top level for readers that expect a plain list; ok/data like every other reply.
        return {"ok": True, "data": {"tools": tools}, "tools": tools}

    @app.post("/tools/{name}")
    async def call_tool(name: str, request: Request):
        try:
            try:
                body = json.loads(await request.body() or b"null")
            except ValueError:
                raise ToolError("invalid_request", "The request body is not valid JSON.")
            if not isinstance(body, dict):
                raise ToolError("invalid_request", "The request body must be a JSON object with "
                                "caller_id, role and args.")
            tool = REGISTRY.get(name)
            if tool is None:
                raise ToolError("not_found", f"No tool called '{name}'. GET /tools lists them.")
            with store.lock:
                caller = resolve_caller(store, body.get("caller_id"), body.get("role"))
                args = check_args(tool.schema, body.get("args") if body.get("args") is not None else {})
                data = tool.handler(store, caller, args)
            return {"ok": True, "data": data}
        except ToolError as err:
            return error(err)

    @app.post("/reset")
    def reset():
        with store.lock:
            store.reset()
        return {"ok": True, "data": {"reset": True}}

    @app.get("/health")
    def health():
        return {"ok": True, "data": {"now": store.now.isoformat()}}

    return app


app = create_app()
