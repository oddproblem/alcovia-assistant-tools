"""Signed identity tokens (JWT, HS256), used when ALCOVIA_AUTH_SECRET is set.

In a real deployment the app's login service issues these. For local use:

    python -m app.auth P001 parent          issue a one-hour token
    python -m app.auth ops admin            (admin may call POST /reset)
    python -m app.auth revoke <token>       refuse that token from now on
    python -m app.auth revoke-user P001     refuse every token issued to P001 so far

All but revoke-user read ALCOVIA_AUTH_SECRET. Revocations are written to the
database (ALCOVIA_DB). Expiry uses the system clock, not the data's fixed "now".
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from pathlib import Path

MIN_SECRET = 32
HEADER = {"alg": "HS256", "typ": "JWT"}


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: str, message: str) -> str:
    return _encode(hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest())


def issue(secret: str, user_id: str, role: str, ttl_seconds: int = 3600) -> str:
    now = time.time()
    claims = {"sub": user_id, "role": role, "iat": now, "exp": int(now) + ttl_seconds,
              "jti": secrets.token_urlsafe(12)}
    message = ".".join(_encode(json.dumps(part).encode()) for part in (HEADER, claims))
    return f"{message}.{_sign(secret, message)}"


def verify(secret: str, token: str) -> dict:
    """Return the claims, or raise ValueError. The algorithm is fixed, never read from the token."""
    try:
        header, claims, signature = token.split(".")
        if not hmac.compare_digest(signature.encode(), _sign(secret, f"{header}.{claims}").encode()):
            raise ValueError("bad signature")
        data = json.loads(_decode(claims))
        if data["exp"] < time.time():
            raise ValueError("expired")
        return {"sub": str(data["sub"]), "role": str(data["role"]), "jti": str(data["jti"]),
                "iat": float(data["iat"]), "exp": float(data["exp"])}
    except (KeyError, TypeError, UnicodeError) as exc:
        raise ValueError("malformed token") from exc


def main(argv: list[str]) -> str:
    """Run one command and return what to print."""
    from .db import Database

    usage = "usage: python -m app.auth <user_id> <role> | revoke <token> | revoke-user <user_id>"
    if len(argv) != 2:
        sys.exit(usage)
    command, value = argv
    root = Path(__file__).resolve().parent.parent

    def database():
        return Database(os.environ.get("ALCOVIA_DATA_DIR", root / "data"),
                        os.environ.get("ALCOVIA_DB", root / "alcovia.db"))

    if command == "revoke-user":
        database().revoke_user(value)
        return f"Revoked every token issued to {value} until now."

    secret = os.environ.get("ALCOVIA_AUTH_SECRET", "")
    if len(secret) < MIN_SECRET:
        sys.exit(f"Set ALCOVIA_AUTH_SECRET to at least {MIN_SECRET} characters.")
    if command == "revoke":
        try:
            claims = verify(secret, value)
        except ValueError as exc:
            sys.exit(f"Nothing to revoke: {exc}.")
        database().revoke_token(claims["jti"], claims["exp"])
        return f"Revoked the token for {claims['sub']}."
    return issue(secret, command, value)


if __name__ == "__main__":
    print(main(sys.argv[1:]))
