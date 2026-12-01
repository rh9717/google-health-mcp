"""Guard for a public repo: fail if any tracked file looks like a secret or personal data.

Runs with the other tests (python -m unittest). It checks what git would publish:
file names (env.yaml, client_secret.json, ...) and file contents (Google OAuth client
secrets, refresh/access tokens, API keys, private keys, real Cloud Run URLs).
Placeholders such as `<密钥>` or `xxxx` are fine.
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_NAMES = re.compile(
    r"(^|/)(client_secret[^/]*\.json|env[^/]*\.ya?ml|\.env[^/]*|token[^/]*\.json|"
    r"credentials[^/]*\.json|service-account[^/]*\.json)$|\.(pem|key|sqlite|db)$",
    re.I,
)

PATTERNS = {
    "Google OAuth client secret": r"GOCSPX-[A-Za-z0-9_-]{10,}",
    "Google refresh token": r"\b1//0[A-Za-z0-9_-]{20,}",
    "Google access token": r"\bya29\.[A-Za-z0-9_-]{20,}",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{30,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "service-account JSON": r'"private_key_id"\s*:',
    "GitHub token": r"\b(ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    # A real Cloud Run URL with a long path segment = the secret connector URL.
    "secret connector URL": r"https://[a-z0-9-]+\.[a-z0-9.-]*run\.app/[A-Za-z0-9_-]{32,}",
    # A real OAuth client id (numbers + random suffix).
    "OAuth client id": r"\b\d{10,}-[a-z0-9]{32}\.apps\.googleusercontent\.com",
    # A literal Google Cloud project number in a resource name.
    "project number": r"\b\d{10,13}-compute@developer\.gserviceaccount\.com|health-insights-\d{6,}",
}


def tracked_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [f for f in out.stdout.splitlines() if f]


class NoSecrets(unittest.TestCase):
    def test_no_secret_file_names(self):
        bad = [f for f in tracked_files() if FORBIDDEN_NAMES.search(f)]
        self.assertEqual(bad, [], f"secret-looking files are tracked: {bad}")

    def test_no_secret_contents(self):
        hits = []
        for f in tracked_files():
            if f == "tests/test_no_secrets.py":
                continue
            try:
                text = (ROOT / f).read_text(encoding="utf-8")
            except (UnicodeDecodeError, FileNotFoundError):
                continue
            for name, pat in PATTERNS.items():
                for m in re.finditer(pat, text):
                    line = text.count("\n", 0, m.start()) + 1
                    hits.append(f"{f}:{line} {name}")
        self.assertEqual(hits, [], "possible secrets:\n" + "\n".join(hits))

    def test_patterns_catch_examples(self):
        # Self-check with obviously fake values, built at runtime so this file stays clean.
        fake = {
            "Google OAuth client secret": "GOCSPX-" + "a" * 24,
            "Google refresh token": "1//0" + "b" * 40,
            "secret connector URL": "https://svc-abc.a.run.app/" + "c" * 43 + "/mcp",
            "project number": "12345678901" + "-compute@developer.gserviceaccount.com",
        }
        for name, sample in fake.items():
            self.assertRegex(sample, PATTERNS[name], name)


if __name__ == "__main__":
    unittest.main()
