"""Request limits, applied before the request reaches any handler.

The rate limit is a sliding one-minute window per client address, held in memory:
each server process counts separately, and a restart clears it. Behind a proxy
every client shares the proxy's address, so limit at the proxy there.
"""
import time
from collections import deque

from fastapi.responses import JSONResponse

from .errors import ToolError

WINDOW = 60.0
MAX_CLIENTS = 10_000  # idle clients are forgotten past this many


class Limits:
    def __init__(self, app, per_minute: int, max_body: int):
        self.app = app
        self.per_minute = per_minute  # 0 switches the rate limit off
        self.max_body = max_body
        self.hits: dict[str, deque] = {}

    def _wait(self, client: str) -> int:
        """Seconds until this client may call again, or 0 after counting this call."""
        now = time.monotonic()
        if len(self.hits) > MAX_CLIENTS:
            self.hits = {c: h for c, h in self.hits.items() if h and h[-1] > now - WINDOW}
        hits = self.hits.setdefault(client, deque())
        while hits and hits[0] <= now - WINDOW:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return int(hits[0] + WINDOW - now) + 1
        hits.append(now)
        return 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def refuse(code, message, status, headers=None):
            response = JSONResponse(ToolError(code, message).body(), status_code=status, headers=headers)
            await response(scope, receive, send)

        if self.per_minute and scope["path"] != "/health":
            wait = self._wait((scope.get("client") or ("unknown",))[0])
            if wait:
                return await refuse("rate_limited", f"Too many requests. Try again in {wait} seconds.",
                                    429, {"Retry-After": str(wait)})

        too_large = f"The request body is larger than {self.max_body} bytes."
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and int(length) > self.max_body:
            return await refuse("invalid_request", too_large, 413)

        # Count what actually arrives too: a chunked request has no length header.
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return  # the client went away
            body += message.get("body", b"")
            if len(body) > self.max_body:
                return await refuse("invalid_request", too_large, 413)
            more = message.get("more_body", False)

        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
