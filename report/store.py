"""Where saved AI insights live: a private Google Cloud Storage bucket in the user's own
project (never the public GitHub repo). Uses the Cloud Run service account through the
JSON API, so no extra library is needed. A MemoryStore stands in for tests."""
from __future__ import annotations

import time
import urllib.parse


class MemoryStore:
    def __init__(self):
        self.data: dict[str, bytes] = {}

    def put(self, name: str, body: bytes) -> None:
        self.data[name] = body

    def get(self, name: str) -> bytes | None:
        return self.data.get(name)


class GCSStore:
    SCOPE = "https://www.googleapis.com/auth/devstorage.read_write"

    def __init__(self, bucket: str):
        self.bucket = bucket
        self._creds = None
        self._exp = 0.0

    def _token(self) -> str:
        import google.auth
        from google.auth.transport.requests import Request
        if self._creds is None:
            self._creds, _ = google.auth.default(scopes=[self.SCOPE])
        if not self._creds.valid or time.time() > self._exp:
            self._creds.refresh(Request())
            self._exp = time.time() + 1800
        return self._creds.token

    def put(self, name: str, body: bytes) -> None:
        import httpx
        r = httpx.post(f"https://storage.googleapis.com/upload/storage/v1/b/{self.bucket}/o",
                       params={"uploadType": "media", "name": name},
                       headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"},
                       content=body, timeout=20)
        if r.status_code >= 400:
            raise RuntimeError(f"storage write failed {r.status_code}: {r.text[:300]}")

    def get(self, name: str) -> bytes | None:
        import httpx
        r = httpx.get(f"https://storage.googleapis.com/storage/v1/b/{self.bucket}/o/{urllib.parse.quote(name, safe='')}",
                      params={"alt": "media"}, headers={"Authorization": f"Bearer {self._token()}"}, timeout=20)
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise RuntimeError(f"storage read failed {r.status_code}: {r.text[:300]}")
        return r.content
