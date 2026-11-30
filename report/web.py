"""ASGI wrapper that serves the report page at /report next to the MCP app.

It sits INSIDE the secret-path guard, so the page lives at /<MCP_PATH_SECRET>/report and
is protected exactly like the MCP endpoint (no secret -> 404).
"""
from __future__ import annotations

import anyio

# The page loads Chart.js from cdnjs; no-referrer stops the browser from sending the
# secret URL to that CDN in the Referer header. no-store keeps health data out of caches.
_HEADERS = [
    (b"content-type", b"text/html; charset=utf-8"),
    (b"cache-control", b"no-store"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-robots-tag", b"noindex, nofollow"),
    (b"x-content-type-options", b"nosniff"),
]


async def _respond(send, status: int, body: bytes, headers=None) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": headers or [(b"content-type", b"text/plain; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body})


def with_report(app, make_html):
    """Serve make_html() (a blocking callable returning str) at /report; pass everything else on."""

    async def wrapped(scope, receive, send):
        if scope["type"] != "http" or scope.get("path") not in ("/report", "/report/"):
            await app(scope, receive, send)
            return
        if scope.get("method", "GET") not in ("GET", "HEAD"):
            await _respond(send, 405, b"Method Not Allowed")
            return
        try:
            page = await anyio.to_thread.run_sync(make_html)
        except Exception as exc:  # never leak details (or the URL) in the page
            print(f"report page failed: {exc!r}", flush=True)
            await _respond(send, 500, "报告生成失败，请稍后再试。".encode())
            return
        await _respond(send, 200, page.encode() if scope.get("method") != "HEAD" else b"", _HEADERS)

    return wrapped
