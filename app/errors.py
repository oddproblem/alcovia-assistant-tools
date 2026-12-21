"""The one error type every tool raises. main.py turns it into the response shape."""

HTTP_STATUS = {
    "invalid_request": 400,
    "forbidden": 403,
    "not_found": 404,
    "needs_clarification": 409,
    "rate_limited": 429,
    "internal_error": 500,
}


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        if code not in HTTP_STATUS:
            raise ValueError(f"unknown error code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message

    def body(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}
