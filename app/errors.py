"""The one error type every tool raises. main.py turns it into the response shape."""

HTTP_STATUS = {
    "invalid_request": 400,
    "forbidden": 403,
    "not_found": 404,
    "needs_clarification": 409,
}


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        assert code in HTTP_STATUS, code
        super().__init__(message)
        self.code = code
        self.message = message

    def body(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}
