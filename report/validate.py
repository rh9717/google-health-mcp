"""Code checks on AI-written insights before they are stored (and again when saved).

  * shape: only known sections and parts, plain text
  * length: short parts stay short; longer analysis goes into the collapsed 'detail'
  * numbers: every number in the text must appear in that section's facts (or be a
    small count / a published reference value)
  * wording: no diagnosis-style phrases
"""
from __future__ import annotations

import re

from .facts import SECTIONS, allowed_numbers

PARTS = ("today", "trend", "watch", "detail")
MAX_LEN = {"today": 90, "trend": 90, "watch": 90, "detail": 400, "summary": 120}
# Counts and reference values that may appear without being in the facts
# (days, nights, 7 h target, 10,000 steps, 12–20 breaths, 13–23 % / 20–25 % stage ranges…).
FREE_NUMBERS = {str(i) for i in range(0, 32)} | {"60", "81", "90", "100", "500", "1000", "8000", "10000"}
FORBIDDEN = ("确诊", "诊断为", "你患有", "你得了", "肯定是", "一定是", "<", ">")
_NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def _norm(n: str) -> str:
    n = n.replace(",", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n


def numbers_in(text: str) -> set[str]:
    return {_norm(x) for x in _NUM.findall(text)}


def check(payload: dict, fx: dict) -> dict:
    """Returns {"errors": {section: [messages]}, "ok": [sections that passed]}.
    'top' carries {"summary", "detail"}; other sections carry today/trend/watch/detail."""
    errors: dict[str, list[str]] = {}
    ok = []
    if payload.get("data_version") != fx["data_version"]:
        errors["_"] = [f"facts changed since they were fetched (got {payload.get('data_version')}, "
                       f"current {fx['data_version']}): fetch the facts again"]
        return {"errors": errors, "ok": ok}
    sections = dict(payload.get("sections") or {})
    if payload.get("top"):
        sections["top"] = payload["top"]
    for key, parts in sections.items():
        errs = []
        if key not in SECTIONS:
            errors[key] = ["unknown section"]
            continue
        if not isinstance(parts, dict):
            errors[key] = ["must be an object of text parts"]
            continue
        allowed_parts = ("summary", "detail") if key == "top" else PARTS
        allowed = allowed_numbers(fx, key) | FREE_NUMBERS
        for part, text in parts.items():
            if part not in allowed_parts:
                errs.append(f"unknown part '{part}'")
                continue
            if not isinstance(text, str):
                errs.append(f"{part}: must be text")
                continue
            if len(text) > MAX_LEN[part]:
                errs.append(f"{part}: {len(text)} characters, limit {MAX_LEN[part]} (move analysis into 'detail')")
            bad = [w for w in FORBIDDEN if w in text]
            if bad:
                errs.append(f"{part}: forbidden wording {bad}")
            extra = sorted(numbers_in(text) - allowed)
            if extra:
                errs.append(f"{part}: numbers not found in the facts: {extra}")
        if errs:
            errors[key] = errs
        else:
            ok.append(key)
    return {"errors": errors, "ok": ok}
