#!/usr/bin/env python3
"""
Run ONCE (and again whenever the token expires -- ~7 days in OAuth "Testing"
mode) to mint a Google refresh token for the server.

Works anywhere, including Google Cloud Shell (no local browser needed):
  1. The script prints a Google sign-in link. Open it in your browser.
  2. Approve access. Your browser then tries to open http://localhost:8085/...
     and shows "This site can't be reached". That is expected.
  3. Copy the FULL address from the browser's address bar and paste it here.

Prereq: client_secret.json (your Desktop OAuth client) in this folder.

    pip install google-auth-oauthlib
    python3 get_refresh_token.py

Keep the printed values secret: never paste them into a chat, an issue or a commit.
"""
import json
import os
import secrets
from pathlib import Path

from google_auth_oauthlib.flow import Flow

# oauthlib refuses http:// redirects unless told this is a local loopback flow.
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

# MUST match SCOPES in google_health_mcp.py exactly.
SCOPES = [
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
    "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
    "https://www.googleapis.com/auth/googlehealth.nutrition.readonly",
]
REDIRECT_URI = "http://localhost:8085/"


def main() -> None:
    flow = Flow.from_client_secrets_file("client_secret.json", SCOPES, redirect_uri=REDIRECT_URI)
    # access_type=offline + prompt=consent guarantee a refresh token comes back.
    auth_url, _ = flow.authorization_url(access_type="offline", prompt="consent")

    print("\n1) Open this link in your browser and approve access:\n")
    print(auth_url)
    print("\n2) After approving, the browser shows 'site can't be reached'.")
    print("   Copy the FULL address from the address bar (starts with http://localhost:8085/)")
    redirected = input("\n3) Paste it here and press Enter:\n> ").strip()

    flow.fetch_token(authorization_response=redirected)
    creds = flow.credentials
    if not creds.refresh_token:
        raise SystemExit("No refresh token returned. Remove the app's access at "
                         "https://myaccount.google.com/permissions and run this again.")

    write_env_file(creds.client_id, creds.client_secret, creds.refresh_token)


def write_env_file(client_id: str, client_secret: str, refresh_token: str) -> None:
    """Write env.yaml for `gcloud run deploy --env-vars-file env.yaml`.
    Keeps an existing MCP_PATH_SECRET (so the connector URL stays the same on
    re-auth); generates one on first run. env.yaml is gitignored + gcloudignored."""
    path = Path(__file__).resolve().parent / "env.yaml"
    # Keep every existing setting (MCP_PATH_SECRET, INSIGHTS_BUCKET, ...): `--env-vars-file`
    # REPLACES all of the service's variables, so anything missing here would be wiped.
    existing: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                existing[k.strip()] = json.loads(v.strip())
    secret = existing.get("MCP_PATH_SECRET") or secrets.token_urlsafe(32)
    values = existing | {
        "GOOGLE_CLIENT_ID": client_id,
        "GOOGLE_CLIENT_SECRET": client_secret,
        "GOOGLE_REFRESH_TOKEN": refresh_token,
        "MCP_PATH_SECRET": secret,
    }
    # JSON strings are valid YAML scalars, so this quotes safely.
    path.write_text("".join(f"{k}: {json.dumps(v)}\n" for k, v in values.items()))
    path.chmod(0o600)
    print(f"\nSaved to {path.name} (keep it private; it is excluded from git and from the deploy upload).")
    print("Your connector URL will be:  https://<your-service-url>/" + secret + "/mcp")


if __name__ == "__main__":
    main()
