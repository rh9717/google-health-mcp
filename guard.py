"""
Secret-path guard for the MCP endpoint.

The upstream server is authless: anyone who learns the URL can read your health
data. This wrapper requires a long random secret as the first path segment:

    https://<service>.run.app/<MCP_PATH_SECRET>/mcp   -> served
    anything else                                     -> 404

The secret lives only in the MCP_PATH_SECRET environment variable (never in the
code or the repo). It is a stop-gap, not full OAuth: whoever has the full URL
still has access, so treat the URL like a password and rotate the secret if it
leaks (change the env var and re-add the connector).

Fails closed: the server refuses to start without a secret of >= 32 characters.
"""
from __future__ import annotations

import hmac
import os

MIN_SECRET_LEN = 32


def load_secret() -> str:
    secret = os.environ.get("MCP_PATH_SECRET", "")
    if len(secret) < MIN_SECRET_LEN or "/" in secret:
        raise SystemExit(
            "MCP_PATH_SECRET is missing or too short (need >= 32 chars, no '/'). "
            "Generate one with: python3 -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )
    return secret


async def _not_found(send) -> None:
    await send({"type": "http.response.start", "status": 404,
                "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"Not Found"})


def secret_path_guard(app, secret: str):
    """Wrap an ASGI app: only /<secret>/... is forwarded (with the prefix stripped)."""
    expected = secret.encode()

    async def guarded(scope, receive, send):
        if scope["type"] != "http":           # lifespan etc. pass straight through
            await app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        parts = path.split("/", 2)            # ["", "<secret>", "rest..."]
        if len(parts) < 3 or not hmac.compare_digest(parts[1].encode(), expected):
            await _not_found(send)
            return
        inner = "/" + parts[2]
        scope = dict(scope, path=inner, raw_path=inner.encode())
        await app(scope, receive, send)

    return guarded
