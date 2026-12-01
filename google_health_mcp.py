#!/usr/bin/env python3
"""
Google Health API -> MCP server (remote / claude.ai web edition).

Exposes your Fitbit Air metrics -- via the Google Health API, the successor to
the retired Fitbit Web API -- to Claude as MCP tools, over a public HTTPS
endpoint that claude.ai can reach as a custom connector.

  Transport : Streamable HTTP (stateless), served at /mcp
  Auth      : Google OAuth 2.0, HEADLESS. The server holds a long-lived refresh
              token (an env var) and mints access tokens itself -- no browser on
              the server. Mint the refresh token once with get_refresh_token.py.

Environment variables the server needs (set on your host):
  GOOGLE_CLIENT_ID       from your Desktop OAuth client
  GOOGLE_CLIENT_SECRET   from your Desktop OAuth client
  GOOGLE_REFRESH_TOKEN   printed by get_refresh_token.py
  PORT                   injected by the host (Cloud Run sets 8080)

Verified against the live API: host https://health.googleapis.com/v4, the
googlehealth.* read scopes, and AIP-160 filter expressions (see _filter_field).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from report import facts as facts_mod
from report import insights
from report import metrics
from report import prompts
from report import validate
from report.render import render_html
from report.store import GCSStore, MemoryStore
from report.web import with_report

# ─────────────────────────── CONFIG (confirm these) ──────────────────────────
API_BASE = os.environ.get("HEALTH_API_BASE", "https://health.googleapis.com/v4")
# The user's clock: decides where "today" starts and ends. Civil-time queries
# (list filters, dailyRollUp) are already in the user's local time; this keeps
# our own date arithmetic on the same clock instead of UTC.
USER_TZ = ZoneInfo(os.environ.get("USER_TIMEZONE", "Australia/Sydney"))

_SCOPE_PREFIX = "https://www.googleapis.com/auth/googlehealth"
SCOPES = [
    f"{_SCOPE_PREFIX}.activity_and_fitness.readonly",
    f"{_SCOPE_PREFIX}.health_metrics_and_measurements.readonly",
    f"{_SCOPE_PREFIX}.sleep.readonly",
    f"{_SCOPE_PREFIX}.nutrition.readonly",
]

# Google Health list() uses AIP-160 filter expressions, NOT startTime/endTime.
# The time field depends on the data type's record type, and multi-word types use
# UNDERSCORES in the filter (the URL path uses hyphens). Sample-type data types:
SAMPLE_TYPES = {
    "heart-rate", "heart-rate-variability", "oxygen-saturation", "blood-glucose",
    "core-body-temperature", "respiratory-rate-sleep-summary", "weight", "body-fat",
    # vo2-max / run-vo2-max reject interval.civil_start_time ("not supported for
    # filtering"), i.e. they are not interval types; treat them as samples.
    "vo2-max", "run-vo2-max",
}
# Data types that do NOT support list(); Google only allows rollUp / dailyRollUp
# for them ("List is not supported for data type total-calories").
LIST_UNSUPPORTED = {"total-calories"}
# rollUp / dailyRollUp cap the range per request for some types (in days);
# every other type allows 90.
ROLLUP_MAX_DAYS = {
    "total-calories": 14, "active-minutes": 14,
    "heart-rate": 14, "calories-in-heart-rate-zone": 14,
}
# rollUp and dailyRollUp return values computed from data RECONCILED across all
# sources (phone + band are not double counted), whereas list() returns each
# source's raw points. So totals come from rollups, not from summing list().
# Response envelope key varies by endpoint; grab the first list-shaped field.
LIST_KEYS = ("dataPoints", "dailyRollupDataPoints", "rollupDataPoints", "sessions")
# ──────────────────────────────────────────────────────────────────────────────

# stateless_http + json_response => robust on scale-to-zero / multi-instance
# hosts like Cloud Run (no server-side session to lose on a cold start).
# The transport's DNS-rebinding guard only accepts localhost Host headers by
# default and 421s Cloud Run's *.run.app host. That guard protects LOCAL servers
# from browser-driven attacks; this endpoint is public + authless behind HTTPS,
# so it isn't the relevant control here. Disable it so the run.app host is served.
mcp = FastMCP(
    "google-health",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    instructions=prompts.SERVER_INSTRUCTIONS,
)


# ── Google auth (headless, refresh-token only) ────────────────────────────────
_CREDS: Credentials | None = None


def _credentials() -> Credentials:
    global _CREDS
    if _CREDS is None:
        _CREDS = Credentials(
            token=None,
            refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ["GOOGLE_CLIENT_ID"],
            client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
            scopes=SCOPES,
        )
    if not _CREDS.valid:
        # Raises if the refresh token was revoked/expired. In OAuth "testing" mode
        # these last ~7 days -> re-run get_refresh_token.py and update the env var.
        _CREDS.refresh(Request())
    return _CREDS


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=API_BASE,
        headers={"Authorization": f"Bearer {_credentials().token}"},
        timeout=30.0,
    )


# ── HTTP: pagination + exponential backoff ────────────────────────────────────
def _extract(body: dict) -> tuple[list, str | None]:
    for key in LIST_KEYS:
        if key in body:
            return body[key], body.get("nextPageToken")
    # An empty result comes back as {} (proto3 JSON omits empty lists) -> no data.
    if not body:
        return [], None
    return [body], body.get("nextPageToken")  # unknown shape -> surface it


def _fetch_all(method: str, path: str, *, params: dict[str, Any] | None = None,
               body: dict[str, Any] | None = None) -> list[dict]:
    """GET (query params) or POST (JSON body) with pagination + backoff.
    The page token goes wherever the request's other fields live."""
    out: list[dict] = []
    params = dict(params or {})
    body = dict(body) if body is not None else None
    with _client() as client:
        while True:
            for attempt in range(5):
                if method == "POST":
                    resp = client.post(path, params=params, json=body)
                else:
                    resp = client.get(path, params=params)
                if resp.status_code in (429, 504):
                    time.sleep(2 ** attempt)
                    continue
                if resp.status_code >= 400:
                    # Surface Google's error body (e.g. INVALID_DATA_POINT_FILTER),
                    # not just the bare status line.
                    raise RuntimeError(f"{resp.status_code} on {path}: {resp.text}")
                break
            else:
                raise RuntimeError(f"Persistent rate limiting on {path}")
            items, next_token = _extract(resp.json())
            out.extend(items)
            if not next_token:
                return out
            if body is not None:
                body["pageToken"] = next_token
            else:
                params["pageToken"] = next_token


def _get(path: str, params: dict[str, Any]) -> list[dict]:
    return _fetch_all("GET", path, params=params)


# ── filter construction (AIP-160) ─────────────────────────────────────────────
def _filter_field(data_type: str) -> str:
    """The filter time field for a data type, keyed on its record type.
    Uses civil (calendar-date) fields, which accept a plain YYYY-MM-DD literal."""
    u = data_type.replace("-", "_")            # filter identifiers use underscores
    if data_type.startswith("daily-"):
        return f"{u}.date"                     # Daily record type
    if data_type in SAMPLE_TYPES:
        return f"{u}.sample_time.civil_time"    # Sample record type
    if data_type == "sleep":
        # Sleep does NOT support civil_start_time; only end_time / civil_end_time.
        return f"{u}.interval.civil_end_time"
    return f"{u}.interval.civil_start_time"     # Interval + session (exercise)


def _civil_date(d: dt.date) -> dict:
    """CivilDateTime with the time omitted (= midnight at the start of that day)."""
    return {"date": {"year": d.year, "month": d.month, "day": d.day}}


def _daily_rollup(data_type: str, start: dt.date, end: dt.date) -> list[dict]:
    """One rolled-up value per civil day in [start, end), via dailyRollUp.
    Splits the range into chunks no longer than the type's maximum range."""
    max_days = ROLLUP_MAX_DAYS.get(data_type, 90)
    out: list[dict] = []
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + dt.timedelta(days=max_days), end)
        out.extend(_fetch_all(
            "POST",
            f"/users/me/dataTypes/{data_type}/dataPoints:dailyRollUp",
            body={
                "range": {"start": _civil_date(chunk_start), "end": _civil_date(chunk_end)},
                "windowSizeDays": 1,
            },
        ))
        chunk_start = chunk_end
    return out


def _today() -> dt.date:
    """Today's date on the user's clock (not UTC)."""
    return dt.datetime.now(USER_TZ).date()


def _rfc3339(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _timeline(data_type: str, start: dt.datetime, end: dt.datetime,
              window_minutes: int) -> list[dict]:
    """rollUp in fixed windows over [start, end) (aware datetimes), chunked to the
    type's max range. Empty windows are dropped; times shown on the user's clock."""
    max_span = dt.timedelta(days=ROLLUP_MAX_DAYS.get(data_type, 90))
    out: list[dict] = []
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + max_span, end)
        points = _fetch_all(
            "POST",
            f"/users/me/dataTypes/{data_type}/dataPoints:rollUp",
            body={
                "range": {"startTime": _rfc3339(chunk_start), "endTime": _rfc3339(chunk_end)},
                "windowSize": f"{window_minutes * 60}s",
            },
        )
        for p in points:
            values = {k: v for k, v in p.items() if k not in ("startTime", "endTime")}
            if not values:          # no data in this window
                continue
            local = dt.datetime.fromisoformat(p["startTime"].replace("Z", "+00:00")).astimezone(USER_TZ)
            out.append({"start": local.strftime("%Y-%m-%d %H:%M"), **values})
        chunk_start = chunk_end
    return out


def _points(data_type: str, days: int) -> list[dict]:
    today = _today()
    if data_type in LIST_UNSUPPORTED:
        # Same window as the list() path below: last N days, today included.
        return _daily_rollup(data_type, today - dt.timedelta(days=days),
                             today + dt.timedelta(days=1))
    start = (today - dt.timedelta(days=days)).isoformat()
    end = (today + dt.timedelta(days=1)).isoformat()          # exclusive; includes today
    field = _filter_field(data_type)
    flt = f'{field} >= "{start}" AND {field} < "{end}"'       # httpx URL-encodes this
    return _get(f"/users/me/dataTypes/{data_type}/dataPoints", {"filter": flt})


# ── MCP tools ─────────────────────────────────────────────────────────────────
# Fitbit Air data types (full list: /health/data-types):
#   steps · distance · active-minutes · active-zone-minutes · total-calories
#   active-energy-burned · heart-rate · daily-resting-heart-rate
#   daily-heart-rate-variability · oxygen-saturation · daily-oxygen-saturation
#   daily-respiratory-rate · vo2-max · sleep · exercise · sedentary-period

@mcp.tool()
def get_data_points(data_type: str, days: int = 7) -> str:
    """Raw data points for any Google Health data type over the last N days.
    data_type uses hyphens, e.g. 'heart-rate', 'sleep', 'daily-resting-heart-rate'."""
    return json.dumps(_points(data_type, days), indent=2)


@mcp.tool()
def get_daily_activity(days: int = 7) -> str:
    """Daily totals of steps, distance, active minutes and total calories, last N
    days (today included, so far). One value per day, reconciled across all
    sources (phone + band not double counted). Use get_activity_timeline for the
    time of day, get_data_points for raw records.
    If one data type fails, its entry is {"error": "..."} and the others still return."""
    today = _today()
    start, end = today - dt.timedelta(days=days), today + dt.timedelta(days=1)
    result: dict[str, Any] = {}
    for name in ("steps", "distance", "active-minutes", "total-calories"):
        try:
            result[name] = _daily_rollup(name, start, end)
        except Exception as exc:  # report per type instead of failing the whole tool
            result[name] = {"error": str(exc)}
    return json.dumps(
        result,
        indent=2,
    )


@mcp.tool()
def get_activity_timeline(days: int = 1, interval_minutes: int = 30) -> str:
    """Steps and distance in fixed time windows (default 30 min) on the user's
    clock, from midnight N-1 days ago up to now (days=1 means today so far).
    Reconciled across all sources. Windows with no data are left out.
    interval_minutes: 5 to 1440. days: 1 to 14."""
    if not 5 <= interval_minutes <= 1440:
        return json.dumps({"error": "interval_minutes must be between 5 and 1440"})
    if not 1 <= days <= 14:
        return json.dumps({"error": "days must be between 1 and 14"})
    start_day = _today() - dt.timedelta(days=days - 1)
    start = dt.datetime.combine(start_day, dt.time(0, 0), tzinfo=USER_TZ)
    end = dt.datetime.now(USER_TZ)
    result: dict[str, Any] = {"timezone": str(USER_TZ), "interval_minutes": interval_minutes}
    for name in ("steps", "distance"):
        try:
            result[name] = _timeline(name, start, end, interval_minutes)
        except Exception as exc:
            result[name] = {"error": str(exc)}
    return json.dumps(result)   # compact: windows add up quickly


@mcp.tool()
def get_sleep(days: int = 7) -> str:
    """Recent sleep sessions (stages, duration, efficiency), last N days."""
    return json.dumps(_points("sleep", days), indent=2)


@mcp.tool()
def get_resting_heart_rate(days: int = 14) -> str:
    """Daily resting heart rate, last N days."""
    return json.dumps(_points("daily-resting-heart-rate", days), indent=2)


@mcp.tool()
def get_hrv(days: int = 14) -> str:
    """Daily heart-rate variability, last N days."""
    return json.dumps(_points("daily-heart-rate-variability", days), indent=2)


@mcp.tool()
def get_workouts(days: int = 14) -> str:
    """Logged exercise / workout sessions, last N days."""
    return json.dumps(_points("exercise", days), indent=2)


# ── Sleeping heart rate from raw samples ─────────────────────────────────────
def _heart_rate_between(start: dt.datetime, end: dt.datetime) -> list[dict]:
    """Raw heart-rate samples covering [start, end]. Tries a narrow civil date-time
    filter first; if the API rejects that literal (400), falls back to whole dates."""
    field = _filter_field("heart-rate")
    lo, hi = start.astimezone(USER_TZ), end.astimezone(USER_TZ)
    path = "/users/me/dataTypes/heart-rate/dataPoints"
    try:
        return _get(path, {"filter": f'{field} >= "{lo:%Y-%m-%dT%H:%M:%S}" AND {field} <= "{hi:%Y-%m-%dT%H:%M:%S}"'})
    except RuntimeError as exc:
        if not str(exc).startswith("400 "):
            raise
    return _get(path, {"filter": f'{field} >= "{lo.date().isoformat()}" AND '
                                 f'{field} < "{(hi.date() + dt.timedelta(days=1)).isoformat()}"'})


def _last_night_heart_rate(sleep_points: list[dict] | None = None) -> dict:
    nights = metrics.parse_nights(sleep_points if sleep_points is not None else _points("sleep", 2))
    if not nights:
        return {"error": "no main sleep in the last 2 days"}
    n = nights[-1]
    # A finished night never changes, so compute it once and keep it in the bucket:
    # reading ~30k raw samples on every page view runs into Google's rate limit.
    key = f"sleep_hr/{n['wake'].isoformat()}_{n['start']:%H%M}.json"
    cached = _load_json(key)
    if cached:
        return cached
    recent_fail = _HR_FAILED.get(key)
    if recent_fail and time.time() - recent_fail < 600:
        return {"error": "heart-rate data was rate limited a few minutes ago; will retry later"}
    try:
        raw = _heart_rate_between(n["start"], n["end"])
    except RuntimeError as exc:
        _HR_FAILED[key] = time.time()
        return {"error": str(exc)[:300]}
    stats = metrics.sleep_heart_rate(metrics.heart_rate_samples(raw), n["start"], n["end"])
    out = {"night": n["wake"].isoformat(), "sleep_start": n["start"].strftime("%H:%M"),
           "sleep_end": n["end"].strftime("%H:%M"), "raw_points": len(raw)}
    if not stats:
        return out | {"error": "no heart-rate samples inside the sleep window",
                      "example_point": raw[0] if raw else None}
    out |= stats
    if dt.datetime.now(dt.timezone.utc) - n["end"] > dt.timedelta(minutes=30):   # night is complete
        try:
            _STORE.put(key, json.dumps(out).encode())
        except Exception as exc:
            print(f"sleep_hr cache write failed: {exc!r}", flush=True)
    return out


_HR_FAILED: dict[str, float] = {}


@mcp.tool()
def get_sleep_heart_rate() -> str:
    """Last night's sleeping heart rate computed from raw heart-rate samples: lowest
    and average bpm while asleep (main sleep), and how many samples were used."""
    return json.dumps(_last_night_heart_rate(), ensure_ascii=False, default=str)


# ── Daily report (shared by the /report page and the get_daily_report tool) ──
REPORT_WINDOW_DAYS = 30
REPORT_CACHE_SECONDS = 300          # opening the page twice within 5 min reuses the data
_report_cache: dict[int, tuple[float, dict]] = {}
_report_lock = threading.Lock()


def _report(window_days: int = REPORT_WINDOW_DAYS) -> dict:
    """Fetch everything the report needs and compute it (cached for a few minutes)."""
    with _report_lock:
        hit = _report_cache.get(window_days)
        if hit and time.time() - hit[0] < REPORT_CACHE_SECONDS:
            return hit[1]
        today = _today()
        hist = max(metrics.HISTORY_DAYS, window_days)          # charts scroll back this far
        hrv_days = max(hist, window_days + metrics.HRV_RANGE_DAYS + metrics.HRV_BASELINE_DAYS)
        raw: dict[str, Any] = {}
        for key, data_type, days in (("sleep", "sleep", hist + 1),
                                     ("hrv", "daily-heart-rate-variability", hrv_days),
                                     ("rhr", "daily-resting-heart-rate", hist),
                                     ("rr", "daily-respiratory-rate", hist),
                                     ("temp", "daily-sleep-temperature-derivations", hist),
                                     ("spo2", "daily-oxygen-saturation", hist),
                                     ("vo2", "daily-vo2-max", hist)):
            try:
                raw[key] = _points(data_type, days)
            except Exception as exc:          # one missing type must not break the report
                print(f"report: {data_type} failed: {exc!r}", flush=True)
                raw[key] = []
        try:
            raw["steps"] = _daily_rollup("steps", today - dt.timedelta(days=hist), today + dt.timedelta(days=1))
        except Exception as exc:
            print(f"report: steps failed: {exc!r}", flush=True)
            raw["steps"] = []
        try:
            raw["timeline"] = _timeline("steps", dt.datetime.combine(today, dt.time(0), tzinfo=USER_TZ),
                                        dt.datetime.now(USER_TZ), 30)
        except Exception as exc:
            print(f"report: steps timeline failed: {exc!r}", flush=True)
            raw["timeline"] = []
        try:
            hr = _last_night_heart_rate(raw["sleep"])
            raw["sleep_hr"] = hr if "min" in hr else None
        except Exception as exc:
            print(f"report: sleeping heart rate failed: {exc!r}", flush=True)
            raw["sleep_hr"] = None
        rep = metrics.build_report(raw, today, window_days)
        _report_cache[window_days] = (time.time(), rep)
        return rep


# ── AI insights: facts -> draft -> checks -> review -> save (see report/prompts.py) ──
# Saved insights and the facts they were written from live in a private Cloud Storage
# bucket (INSIGHTS_BUCKET). Without a bucket, an in-memory store keeps the feature usable
# until the instance restarts.
_STORE = GCSStore(os.environ["INSIGHTS_BUCKET"]) if os.environ.get("INSIGHTS_BUCKET") else MemoryStore()


def _snapshot_name(version: str) -> str:
    return f"facts/{version}.json"


def _load_json(name: str) -> dict | None:
    try:
        raw = _STORE.get(name)
    except Exception as exc:  # storage outage must not break the page
        print(f"insights: read {name} failed: {exc!r}", flush=True)
        return None
    return json.loads(raw) if raw else None


def _payload(payload: str | dict) -> dict:
    return json.loads(payload) if isinstance(payload, str) else payload


@mcp.tool()
def get_insight_facts() -> str:
    """Facts for writing the report page's AI insights: for every section the numbers the
    writer may use (fact lines made by code), the rule-based template, and version hashes;
    plus what changed since yesterday (new / resolved / persisting), the writer rules and
    the review rubric. Pass data_version back unchanged in check_insights / save_insights."""
    fx = facts_mod.build(_report())
    _STORE.put(_snapshot_name(fx["data_version"]), json.dumps(fx, ensure_ascii=False).encode())
    return json.dumps(fx | {"writer_rules": prompts.WRITER_RULES, "review_rubric": prompts.REVIEW_RUBRIC},
                      ensure_ascii=False, default=str)


def _check(payload: dict) -> tuple[dict | None, dict]:
    fx = _load_json(_snapshot_name(str(payload.get("data_version"))))
    if fx is None:
        return None, {"errors": {"_": ["facts snapshot not found: call get_insight_facts again"]}, "ok": []}
    return fx, validate.check(payload, fx)


@mcp.tool()
def check_insights(payload: str) -> str:
    """Code checks on a draft without saving it: known sections and parts, length limits,
    every number present in that section's facts, no diagnosis wording. payload is the
    JSON draft (see writer_rules)."""
    _, result = _check(_payload(payload))
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def save_insights(payload: str, review_notes: str = "", writer_model: str = "", reviewer_model: str = "") -> str:
    """Save reviewed AI insights for today's report page. Runs the same code checks again;
    sections that fail are left out (the page shows the template for them).
    review_notes: the independent reviewer's verdict, kept with the insights.
    writer_model / reviewer_model: the exact model names that wrote and reviewed (shown on the page)."""
    data = _payload(payload)
    fx, result = _check(data)
    if fx is None or "_" in result["errors"]:
        return json.dumps({"saved": False} | result, ensure_ascii=False)
    keep = set(result["ok"])
    now = dt.datetime.now(USER_TZ)
    doc = {
        "saved_at": now.replace(tzinfo=None).isoformat(timespec="seconds"),
        "generated_for": fx["generated_for"], "data_version": fx["data_version"],
        "section_versions": {k: fx["sections"][k]["version"] for k in keep},
        "top": data.get("top") if "top" in keep else None,
        "sections": {k: v for k, v in (data.get("sections") or {}).items() if k in keep},
        "rejected": result["errors"], "review_notes": review_notes[:4000],
        "writer_model": writer_model[:80], "reviewer_model": reviewer_model[:80],
    }
    body = json.dumps(doc, ensure_ascii=False).encode()
    day = fx["generated_for"]
    _STORE.put(f"insights/{day}/{now:%H%M%S}.json", body)
    _STORE.put(f"insights/{day}/latest.json", body)
    return json.dumps({"saved": True, "saved_at": doc["saved_at"], "sections_saved": sorted(keep),
                       "rejected": result["errors"]}, ensure_ascii=False)


@mcp.tool()
def get_insights(date: str = "") -> str:
    """The AI insights shown on the report page (latest save for the date, default today),
    with the facts they were written from. Use this before answering a follow-up about
    something the user read on the page."""
    day = date or _today().isoformat()
    doc = _load_json(f"insights/{day}/latest.json")
    if not doc:
        return json.dumps({"date": day, "insights": None, "note": "no AI insights saved for this date"}, ensure_ascii=False)
    fx = _load_json(_snapshot_name(doc["data_version"]))
    return json.dumps({"date": day, "insights": doc, "facts": fx and {k: v["facts"] for k, v in fx["sections"].items()}},
                      ensure_ascii=False)


def report_page_html() -> str:
    rep = _report()
    ai = _load_json(f"insights/{rep['generated_for']}/latest.json")
    return render_html(rep, ai)


@mcp.tool()
def get_daily_report(days: int = REPORT_WINDOW_DAYS) -> str:
    """The daily health report as numbers (durations in minutes; show them as "X小时Y分钟"):
    last night (duration, efficiency, bed/wake time,
    stages, morning time awake in bed, awakenings, Open Wearables sleep score), HRV 7-day
    baseline vs personal normal range, HRV resilience, sleep regularity (SRI), social
    jetlag, steps, rule-based flags, and the last 7 days of each series. Same numbers as
    the report web page (/report next to /mcp in the connector URL). days: 7 to 60."""
    days = max(7, min(int(days), 60))
    rep = _report(days)
    out = {k: rep[k] for k in ("generated_for", "coverage", "hrv_status", "resilience", "summary", "flags",
                               "constants", "today", "sleep_hr", "illness")}
    if rep["last_night"]:
        out["last_night"] = {k: v for k, v in rep["last_night"].items() if k != "stages"}
    out["last_7_nights"] = [{k: r[k] for k in ("date", "bed", "up", "tst_min", "eff", "awake", "tail", "deep", "rem",
                                               "hrv", "rhr", "nrem")}
                            | {"score": r["score"].get("overall")} for r in rep["nights"][-7:]]
    out["last_7_days"] = {k: v[-7:] for k, v in rep["series"].items()}
    out["insights"] = insights.build(rep)
    return json.dumps(out, ensure_ascii=False, default=str)


@mcp.tool()
def get_period_summary(period: str = "week") -> str:
    """Weekly or monthly health summary computed on the server. period="week": this week
    (Monday to today) vs last week vs the average of the 4 weeks before. period="month":
    this month so far vs last month. Includes sleep duration (minutes; show as X小时Y分钟),
    nights under 7 h, bedtime, sleep regularity (SRI), deep/REM share, HRV, resting HR
    (Fitbit daily estimate), sleeping HR (non-REM average), respiratory rate, skin
    temperature deviation, steps and days reaching 10,000."""
    if period not in ("week", "month"):
        return json.dumps({"error": 'period must be "week" or "month"'})
    rep = _report()
    return json.dumps(rep["periods"][period] | {"illness_today": rep["illness"]}, ensure_ascii=False, default=str)


if __name__ == "__main__":
    import uvicorn

    from guard import load_secret, secret_path_guard

    # Bind host/port explicitly via uvicorn rather than through FastMCP settings,
    # so it works the same across mcp versions. streamable_http_app() carries the
    # stateless_http / json_response settings set on the FastMCP instance above.
    # The endpoint is only reachable at /<MCP_PATH_SECRET>/mcp (see guard.py); the report
    # page sits behind the same guard at /<MCP_PATH_SECRET>/report.
    uvicorn.run(
        secret_path_guard(with_report(mcp.streamable_http_app(), report_page_html), load_secret()),
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
    )