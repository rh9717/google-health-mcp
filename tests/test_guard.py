"""Offline tests for the secret-path guard. Run: python3 -m unittest discover -s tests"""
import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import guard  # noqa: E402

SECRET = "s" * 43


async def _echo_app(scope, receive, send):
    """Stand-in for the MCP app: returns 200 with the path it received."""
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": scope["path"].encode()})


def call(path: str, scope_type: str = "http"):
    app = guard.secret_path_guard(_echo_app, SECRET)
    sent = []

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request", "body": b""}

    asyncio.run(app({"type": scope_type, "path": path}, receive, send))
    return sent[0].get("status"), sent[1].get("body") if len(sent) > 1 else None


class GuardTests(unittest.TestCase):
    def test_correct_secret_forwards_and_strips_prefix(self):
        self.assertEqual(call(f"/{SECRET}/mcp"), (200, b"/mcp"))

    def test_bare_mcp_is_404(self):
        self.assertEqual(call("/mcp")[0], 404)

    def test_wrong_secret_is_404(self):
        self.assertEqual(call(f"/{'x' * 43}/mcp")[0], 404)

    def test_secret_without_trailing_path_is_404(self):
        self.assertEqual(call(f"/{SECRET}")[0], 404)

    def test_root_is_404(self):
        self.assertEqual(call("/")[0], 404)

    def test_lifespan_passes_through(self):
        seen = []

        async def app(scope, receive, send):
            seen.append(scope["type"])

        asyncio.run(guard.secret_path_guard(app, SECRET)({"type": "lifespan"}, None, None))
        self.assertEqual(seen, ["lifespan"])

    def test_load_secret_fails_closed(self):
        for bad in ("", "short", "a/" * 20):
            os.environ["MCP_PATH_SECRET"] = bad
            with self.assertRaises(SystemExit):
                guard.load_secret()
        os.environ["MCP_PATH_SECRET"] = SECRET
        self.assertEqual(guard.load_secret(), SECRET)


if __name__ == "__main__":
    unittest.main()
