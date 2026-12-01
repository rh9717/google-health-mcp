"""Report metrics computed from Google Health API JSON (pure functions, no network).

Sources of each method (also cited in the report page):
- Sleep Regularity Index: formula from the `sleepreg` R package (Windred et al., Sleep 2021,
  Phillips lab), SRI_from_binary:  SRI = -100 + 200 * (1 - mean(|s(t) - s(t + 24 h)|)),
  days defined noon-to-noon as in GGIR. 100 = identical days, 0 = random.
- Sleep score and HRV resilience: Open Wearables algorithms (MIT), vendored in vendor_ow/.
- Social jetlag: MCTQ definition (Roenneberg), as in rOpenSci `mctq::sjl`: |MSF - MSW|.
- HRV baseline / normal range: HRV4Training-style (Altini): 7-day baseline of ln(HRV)
  compared with a personal normal range built from up to 60 earlier days.
- Reference values: >= 7 h sleep (AASM/SRS 2015); 8,000-10,000 steps/day for adults
  under 60 (Paluch et al., Lancet Public Health 2022). The user's own goal is 10,000.
- Durations are always written "X小时Y分钟" (or "Y分钟" under one hour): fmt_dur().
"""
from __future__ import annotations

import datetime as dt
import math
import statistics as st
from typing import Any

from .vendor_ow import sleep as ow_sleep
from .vendor_ow.config_algorithms import resilience_config
from .vendor_ow.resilience import calculate_hrv_cv

# Tunable constants (documented in the report so the numbers are explainable)
SLEEP_TARGET_H = 7.0
STEP_GOAL = 10000                # the user's own daily goal
STEPS_TARGETS = (STEP_GOAL, 8000)  # goal first; 8,000 = lower end of the research range
LOW_STEPS_NO_DEVICE = 500        # below this, the phone/band was most likely not carried
HRV_BASELINE_DAYS = 7
HRV_BASELINE_MIN = 3
HRV_RANGE_DAYS = 60
HRV_RANGE_MIN = 14               # fewer earlier nights -> no normal range yet
HRV_RANGE_SD = 0.75              # normal range = mean(ln HRV) +/- 0.75 SD (HRV4Training-style)
TEMP_FLAG_C = 0.7                # deviation from the band's own baseline worth noting
MIDNIGHT_WAKE_MIN = 5            # awakenings shorter than this are ignored
HISTORY_DAYS = 90                # charts keep this much history (scroll left to see it)

# Early-illness check (a transparent heuristic, NOT a validated diagnostic): studies of
# consumer wearables found infections often raise resting / sleeping heart rate and
# respiratory rate and lower HRV, sometimes before symptoms (Natarajan et al. npj Digit
# Med 2020; Grzesiak et al. JAMA Netw Open 2021; Mishra et al. Nat Biomed Eng 2020).
# Each metric is compared with the user's own baseline: the 28 days ending 3 days before.
ILL_BASE_DAYS = 28
ILL_SKIP_DAYS = 2
ILL_MIN_POINTS = 7
ILL_SD = 1.5                     # deviation must also exceed 1.5 x the baseline's SD
ILL_MIN = {"rhr": 3.0, "nrem": 3.0, "rr": 1.0, "hrv_ln": math.log(1 / 0.85)}   # >= 3 bpm, >= 1 brpm, >= 15 % lower
ILL_TEMP_C = 0.5                 # Fitbit's own temperature deviation

STAGE_CODE = {"AWAKE": 0, "REM": 1, "LIGHT": 2, "DEEP": 3}
_OW_STAGE = {0: "awake", 1: "rem", 2: "light", 3: "deep"}


def fmt_dur(minutes: float | None) -> str:
    """Display rule: "X小时Y分钟", or "Y分钟" when under one hour."""
    if minutes is None:
        return "—"
    m = int(round(minutes))
    return f"{m // 60}小时{m % 60}分钟" if m >= 60 else f"{m}分钟"


# ── parsing ──────────────────────────────────────────────────────────────────
def _ts(ts: str, offset: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return t.astimezone(dt.timezone(dt.timedelta(seconds=int(offset.rstrip("s")))))


def _date(d: dict) -> dt.date:
    return dt.date(d["year"], d["month"], d["day"])


def parse_nights(sleep_points: list[dict]) -> list[dict]:
    """Main sleep sessions, oldest first. Each night is keyed by its wake-up date."""
    nights = []
    for p in sleep_points:
        s = p.get("sleep") or {}
        if not s or not (s.get("metadata") or {}).get("mainSleep", True):
            continue
        iv = s["interval"]
        start, end = _ts(iv["startTime"], iv["startUtcOffset"]), _ts(iv["endTime"], iv["endUtcOffset"])
        stages = []
        for x in sorted(s.get("stages", []), key=lambda x: x["startTime"]):
            if x.get("type") not in STAGE_CODE:
                continue
            a = _ts(x["startTime"], x["startUtcOffset"])
            b = _ts(x["endTime"], x["endUtcOffset"])
            stages.append((round((a - start).total_seconds() / 60), round((b - start).total_seconds() / 60),
                           STAGE_CODE[x["type"]], a, b))
        summ = s.get("summary", {})
        by = {x["type"]: int(x["minutes"]) for x in summ.get("stagesSummary", [])}
        tst = int(summ.get("minutesAsleep", 0))
        period = int(summ.get("minutesInSleepPeriod", 0)) or round((end - start).total_seconds() / 60)
        nights.append(dict(
            wake=end.date(), start=start, end=end, stages=stages, tst=tst, period=period,
            awake=int(summ.get("minutesAwake", 0)), deep=by.get("DEEP", 0), rem=by.get("REM", 0),
            light=by.get("LIGHT", 0), eff=round(100 * tst / period) if period else None,
            mid=start + (end - start) / 2,
        ))
    nights.sort(key=lambda n: n["start"])
    return nights


def daily_values(points: list[dict], wrapper: str, field: str) -> dict[dt.date, float]:
    """Daily-record series, e.g. ('dailyHeartRateVariability', 'averageHeartRateVariabilityMilliseconds')."""
    out = {}
    for p in points:
        rec = p.get(wrapper)
        if rec and field in rec:
            out[_date(rec["date"])] = float(rec[field])
    return out


def daily_any(points: list[dict]) -> dict[dt.date, float]:
    """Daily records whose value field is not pinned down (e.g. daily-vo2-max): first number."""
    out = {}
    for p in points:
        for rec in p.values():
            if isinstance(rec, dict) and "date" in rec:
                for k, v in rec.items():
                    try:
                        out[_date(rec["date"])] = float(v)
                        break
                    except (TypeError, ValueError):
                        continue
    return out


def heart_rate_samples(points: list[dict]) -> list[tuple[dt.datetime, float]]:
    """(UTC time, bpm) from raw heart-rate data points."""
    out = []
    for p in points:
        rec = p.get("heartRate") or next((v for v in p.values() if isinstance(v, dict) and "sampleTime" in v), None)
        if not rec or "sampleTime" not in rec:
            continue
        t = rec["sampleTime"].get("physicalTime")
        try:
            bpm = float(rec.get("beatsPerMinute"))
        except (TypeError, ValueError):
            continue
        if t:
            out.append((dt.datetime.fromisoformat(t.replace("Z", "+00:00")), bpm))
    return out


def sleep_heart_rate(samples: list[tuple[dt.datetime, float]], start: dt.datetime, end: dt.datetime) -> dict | None:
    """Lowest and average heart rate between sleep start and end (aware datetimes)."""
    inside = [b for t, b in samples if start <= t <= end]
    if not inside:
        return None
    return {"min": round(min(inside)), "avg": round(st.mean(inside), 1), "count": len(inside)}


def cumulative_steps(timeline: list[dict]) -> list[list]:
    """Today's 30-minute step windows -> [["HH:MM", running total], ...]."""
    out, total = [], 0.0
    # rollUp returns the newest window first; accumulate in time order.
    for w in sorted(timeline, key=lambda w: w.get("start", "")):
        v = (w.get("steps") or {}).get("countSum")
        if v is None or "start" not in w:
            continue
        total += float(v)
        out.append([w["start"][-5:], round(total)])
    return out


def rollup_values(points: list[dict], wrapper: str, field: str) -> dict[dt.date, float]:
    """dailyRollUp series, e.g. ('steps', 'countSum')."""
    out = {}
    for p in points:
        rec = p.get(wrapper)
        if rec and field in rec and "civilStartTime" in p:
            out[_date(p["civilStartTime"]["date"])] = float(rec[field])
    return out


# ── sleep metrics ────────────────────────────────────────────────────────────
def morning_tail(n: dict) -> int:
    """Minutes awake after the final awakening (lying in bed after waking up)."""
    tail = 0
    for a, b, code, *_ in reversed(n["stages"]):
        if code != 0:
            break
        tail += b - a
    return tail


def midnight_wakes(n: dict) -> list[tuple[int, int]]:
    """(start_min, minutes) of awakenings >= MIDNIGHT_WAKE_MIN between first sleep and final wake."""
    st_ = n["stages"]
    asleep = [i for i, s in enumerate(st_) if s[2] != 0]
    if not asleep:
        return []
    out = []
    for a, b, code, *_ in st_[asleep[0]:asleep[-1] + 1]:
        if code == 0 and b - a >= MIDNIGHT_WAKE_MIN:
            out.append((a, b - a))
    return out


def ow_sleep_score(nights: list[dict], i: int) -> dict:
    """Open Wearables sleep score for night i, with the previous 14 bedtimes as history."""
    n = nights[i]
    hist = [m["start"].isoformat() for m in nights[max(0, i - ow_sleep.sleep_config.rolling_window_nights):i]]
    stages = [ow_sleep.SleepStage(stage=_OW_STAGE[c], start_time=a, end_time=b) for _, _, c, a, b in n["stages"]]
    aw = ow_sleep.awakenings(stages) or []
    if n["tst"] <= 0:
        return {"overall": None}
    r = ow_sleep.calculate_overall_sleep_score(n["tst"], n["deep"], n["rem"], n["start"].isoformat(), hist,
                                               n["awake"], aw)
    parts = {k: v.score for k, v in r.breakdown}
    # Consistency needs history: with < 3 earlier bedtimes it is not meaningful, flag it.
    return {"overall": r.overall_score, **parts, "consistency_valid": len(hist) >= 3}


def _sleep_vector(n: dict) -> tuple[dt.date, list[int]]:
    """1440-minute asleep(1)/awake(0) vector for the noon-to-noon window holding this night."""
    noon = dt.datetime.combine((n["start"] - dt.timedelta(hours=12)).date(), dt.time(12), tzinfo=n["start"].tzinfo)
    v = [0] * 1440
    for _, _, code, a, b in n["stages"]:
        if code == 0:
            continue
        i0 = max(int((a - noon).total_seconds() // 60), 0)
        i1 = min(int((b - noon).total_seconds() // 60), 1440)
        for k in range(i0, i1):
            v[k] = 1
    return noon.date(), v


def sri(nights: list[dict]) -> tuple[float | None, int]:
    """Sleep Regularity Index over consecutive pairs of recorded days. Returns (SRI, pairs)."""
    windows = dict(_sleep_vector(n) for n in nights)
    diffs, pairs = 0, 0
    for d, v in windows.items():
        w = windows.get(d + dt.timedelta(days=1))
        if w is None:
            continue
        diffs += sum(abs(x - y) for x, y in zip(v, w))
        pairs += 1
    if not pairs:
        return None, 0
    return round(-100 + 200 * (1 - diffs / (1440 * pairs)), 1), pairs


def _clock_hours(t: dt.datetime) -> float:
    """Hours after midnight on a continuous scale (23:30 -> -0.5, 01:30 -> 1.5)."""
    h = t.hour + t.minute / 60
    return h - 24 if h >= 12 else h


def social_jetlag(nights: list[dict]) -> dict:
    """MCTQ: free days = nights before Saturday/Sunday (wake-up on Sat/Sun)."""
    msw = [_clock_hours(n["mid"]) for n in nights if n["wake"].weekday() < 5]
    msf = [_clock_hours(n["mid"]) for n in nights if n["wake"].weekday() >= 5]
    if not msw or not msf:
        return {"sjl_h": None, "msw": None, "msf": None, "n_work": len(msw), "n_free": len(msf)}
    return {"sjl_h": round(abs(st.mean(msf) - st.mean(msw)), 2), "msw": round(st.mean(msw), 2),
            "msf": round(st.mean(msf), 2), "n_work": len(msw), "n_free": len(msf)}


# ── recovery metrics ─────────────────────────────────────────────────────────
def hrv_status(hrv: dict[dt.date, float], day: dt.date) -> dict:
    """7-day baseline vs personal normal range (both on ln HRV, shown back in ms)."""
    lo_day = day - dt.timedelta(days=HRV_BASELINE_DAYS - 1)
    win = [math.log(v) for d, v in hrv.items() if lo_day <= d <= day and v > 0]
    prior = [math.log(v) for d, v in hrv.items()
             if day - dt.timedelta(days=HRV_RANGE_DAYS + HRV_BASELINE_DAYS) <= d < lo_day and v > 0]
    out = {"baseline": None, "range": None, "state": "insufficient_recent", "n_recent": len(win), "n_prior": len(prior)}
    if len(win) < HRV_BASELINE_MIN:
        return out
    out["baseline"] = round(math.exp(st.mean(win)), 1)
    if len(prior) < HRV_RANGE_MIN:
        out["state"] = "building_range"
        return out
    m, sd = st.mean(prior), st.stdev(prior)
    lo, hi = math.exp(m - HRV_RANGE_SD * sd), math.exp(m + HRV_RANGE_SD * sd)
    out["range"] = [round(lo, 1), round(hi, 1)]
    out["state"] = "below" if out["baseline"] < lo else "above" if out["baseline"] > hi else "within"
    return out


def resilience(hrv: dict[dt.date, float], day: dt.date) -> dict:
    """Open Wearables HRV resilience: coefficient of variation over the lookback window."""
    vals = [v for d, v in hrv.items() if day - dt.timedelta(days=resilience_config.lookback_days - 1) <= d <= day]
    if len(vals) < resilience_config.min_days_required:
        return {"cv_pct": None, "score": None, "n": len(vals)}
    cv = calculate_hrv_cv(vals) * 100
    c, f = resilience_config.cv_ceiling, resilience_config.cv_floor
    score = 100 if cv <= c else 0 if cv >= f else round(100 * (f - cv) / (f - c))
    return {"cv_pct": round(cv, 1), "score": score, "n": len(vals)}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(st.mean(xs), 2) if xs else None


def _ill_base(series: dict[dt.date, float], day: dt.date) -> list[float]:
    lo = day - dt.timedelta(days=ILL_BASE_DAYS + ILL_SKIP_DAYS)
    hi = day - dt.timedelta(days=ILL_SKIP_DAYS)
    return [v for d, v in series.items() if lo <= d < hi]


def illness_check(rhr: dict, nrem: dict, hrv: dict, rr: dict, temp: dict, day: dt.date) -> dict:
    """Which recovery metrics on `day` deviate from the personal baseline in the direction
    infections usually push them. level = number of such signals."""
    signals, checked = [], []

    def up(key, label, series, unit):
        v, base = series.get(day), _ill_base(series, day)
        if v is None or len(base) < ILL_MIN_POINTS:
            return
        checked.append(key)
        m, sd = st.mean(base), st.pstdev(base)
        if v - m >= max(ILL_MIN[key], ILL_SD * sd):
            signals.append({"key": key, "text": f"{label} {v:g}{unit}，比你的基线 {m:.1f}{unit} 高 {v - m:.1f}{unit}"})

    up("rhr", "静息心率（Fitbit 每日估算）", rhr, " bpm")
    up("nrem", "睡眠心率（非 REM 平均）", nrem, " bpm")
    up("rr", "呼吸频率", rr, " 次/分")
    v, base = hrv.get(day), [x for x in _ill_base(hrv, day) if x > 0]
    if v and len(base) >= ILL_MIN_POINTS:
        checked.append("hrv")
        lb = [math.log(x) for x in base]
        m, sd = st.mean(lb), st.pstdev(lb)
        if m - math.log(v) >= max(ILL_MIN["hrv_ln"], ILL_SD * sd):
            signals.append({"key": "hrv", "text": f"HRV {v:g} ms，比你的基线 {math.exp(m):.1f} ms 低 {100 * (1 - v / math.exp(m)):.0f}%"})
    t = temp.get(day)
    if t is not None:
        checked.append("temp")
        if t >= ILL_TEMP_C:
            signals.append({"key": "temp", "text": f"夜间体温比平常高 {t:+.2f}°C"})
    return {"day": day.isoformat(), "level": len(signals), "signals": signals, "checked": checked}


# ── weekly / monthly summaries ───────────────────────────────────────────────
def _period_stats(nights: list[dict], rows: list[dict], ser: dict[str, dict], a: dt.date, b: dt.date) -> dict:
    """Averages over wake-up / calendar dates a..b (inclusive)."""
    rs = [r for r in rows if a.isoformat() <= r["date"] <= b.isoformat()]
    ns = [n for n in nights if a <= n["wake"] <= b]
    pick = lambda k: [v for d, v in ser[k].items() if a <= d <= b]
    steps = [v for v in pick("steps") if v >= LOW_STEPS_NO_DEVICE]
    tot = [r["deep"] + r["rem"] + r["light"] for r in rs]
    clock = lambda m: ((m + 720) % 1440) - 720            # minutes from midnight, -720..720
    return {
        "from": a.isoformat(), "to": b.isoformat(), "days": (b - a).days + 1, "nights": len(rs),
        "tst_mean_min": _mean([r["tst_min"] for r in rs]),
        "nights_under_target": sum(r["tst_min"] < SLEEP_TARGET_H * 60 for r in rs),
        "bed_median_min": st.median([clock(r["bed_min"]) for r in rs]) if rs else None,
        "sri": sri(ns)[0] if len(ns) > 1 else None,
        "deep_pct": _mean([100 * r["deep"] / t for r, t in zip(rs, tot) if t]),
        "rem_pct": _mean([100 * r["rem"] / t for r, t in zip(rs, tot) if t]),
        "tail_mean_min": _mean([r["tail"] for r in rs]),
        "hrv_mean": _mean(pick("hrv")), "rhr_mean": _mean(pick("rhr")), "nrem_mean": _mean(pick("nrem")),
        "rr_mean": _mean(pick("rr")), "temp_mean": _mean(pick("temp")),
        "steps_mean": round(st.mean(steps)) if steps else None, "steps_days": len(steps),
        "steps_days_ge_goal": sum(v >= STEP_GOAL for v in steps),
    }


def period_summaries(nights: list[dict], rows: list[dict], ser: dict[str, dict], today: dt.date) -> dict:
    mon = today - dt.timedelta(days=today.weekday())
    weeks_before = [_period_stats(nights, rows, ser, mon - dt.timedelta(days=7 * k), mon - dt.timedelta(days=7 * k - 6))
                    for k in range(1, 5)]
    first = today.replace(day=1)
    prev_last = first - dt.timedelta(days=1)

    def avg4(key):
        return _mean([w[key] for w in weeks_before])
    return {
        "week": {"current": _period_stats(nights, rows, ser, mon, today), "previous": weeks_before[0],
                 "previous_4_weeks_avg": {k: avg4(k) for k in ("tst_mean_min", "nights_under_target", "sri", "deep_pct",
                                                               "rem_pct", "hrv_mean", "rhr_mean", "nrem_mean", "rr_mean",
                                                               "steps_mean", "steps_days_ge_goal")},
                 "week_starts_on": "Monday"},
        "month": {"current": _period_stats(nights, rows, ser, first, today),
                  "previous": _period_stats(nights, rows, ser, prev_last.replace(day=1), prev_last)},
    }


def _changes(rows, series, today):
    from . import changes            # imported here: changes.py imports this module
    return changes.compute(rows, series, today)


# ── report assembly ──────────────────────────────────────────────────────────
def build_report(raw: dict[str, Any], today: dt.date, window_days: int = 30,
                 history_days: int = HISTORY_DAYS) -> dict:
    """raw: API JSON lists keyed sleep / hrv / rhr / rr / temp / spo2 / steps (+ timeline,
    sleep_hr, vo2). Summary numbers cover window_days; charts keep history_days."""
    nights_all = parse_nights(raw.get("sleep", []))
    start = today - dt.timedelta(days=window_days)
    hist_start = today - dt.timedelta(days=max(history_days, window_days))
    nights = [n for n in nights_all if n["wake"] > start]
    hrv = daily_values(raw.get("hrv", []), "dailyHeartRateVariability", "averageHeartRateVariabilityMilliseconds")
    rhr = daily_values(raw.get("rhr", []), "dailyRestingHeartRate", "beatsPerMinute")
    nrem = daily_values(raw.get("hrv", []), "dailyHeartRateVariability", "nonRemHeartRateBeatsPerMinute")
    vo2 = daily_any(raw.get("vo2", []))
    rr = daily_values(raw.get("rr", []), "dailyRespiratoryRate", "breathsPerMinute")
    tnight = daily_values(raw.get("temp", []), "dailySleepTemperatureDerivations", "nightlyTemperatureCelsius")
    tbase = daily_values(raw.get("temp", []), "dailySleepTemperatureDerivations", "baselineTemperatureCelsius")
    spo2 = daily_values(raw.get("spo2", []), "dailyOxygenSaturation", "averagePercentage")
    steps = rollup_values(raw.get("steps", []), "steps", "countSum")
    temp = {d: round(tnight[d] - tbase[d], 2) for d in tnight if d in tbase}

    rows_all = []
    for i, n in enumerate(nights_all):
        if n["wake"] <= hist_start:
            continue
        sc = ow_sleep_score(nights_all, i)
        rows_all.append(dict(
            date=n["wake"].isoformat(), dow=n["wake"].weekday(), bed=n["start"].strftime("%H:%M"),
            up=n["end"].strftime("%H:%M"), bed_min=n["start"].hour * 60 + n["start"].minute,
            tst_h=round(n["tst"] / 60, 2), tst_min=n["tst"], eff=n["eff"], awake=n["awake"], deep=n["deep"], rem=n["rem"],
            light=n["light"], tail=morning_tail(n), wakes=midnight_wakes(n), score=sc,
            stages=[[a, b, c] for a, b, c, _, _ in n["stages"]],
            hrv=hrv.get(n["wake"]), rhr=rhr.get(n["wake"]), nrem=nrem.get(n["wake"]),
        ))

    rows = [r for r in rows_all if r["date"] > start.isoformat()]
    last = rows[-1] if rows else None
    last_date = nights[-1]["wake"] if nights else None
    sri_all, sri_pairs = sri(nights)
    sri_7, sri7_pairs = sri(nights[-7:])
    late = [r for r in rows if r["bed_min"] < 12 * 60]          # bedtime after midnight
    early = [r for r in rows if r["bed_min"] >= 12 * 60]
    stage_tot = [r["deep"] + r["rem"] + r["light"] for r in rows]
    step_days = {d: v for d, v in steps.items() if start < d <= today}
    carried = [v for v in step_days.values() if v >= LOW_STEPS_NO_DEVICE]

    def series(m: dict) -> list:
        return [[d.isoformat(), v] for d, v in sorted(m.items()) if hist_start < d <= today]

    report = {
        "generated_for": today.isoformat(), "window_days": window_days,
        "coverage": {"nights": len(rows), "last_night": last_date.isoformat() if last_date else None,
                     "last_night_is_today": last_date == today if last_date else False},
        "last_night": last,
        "hrv_status": hrv_status(hrv, last_date) if last_date else None,
        "hrv_status_week_ago": hrv_status(hrv, last_date - dt.timedelta(days=7)) if last_date else None,
        "illness": illness_check(rhr, nrem, hrv, rr, temp, last_date) if last_date else None,
        "illness_prev": illness_check(rhr, nrem, hrv, rr, temp, last_date - dt.timedelta(days=1)) if last_date else None,
        "changes": _changes(rows_all, {"hrv": hrv, "rhr": rhr, "nrem": nrem, "rr": rr, "temp": temp, "steps": steps}, today),
        "periods": period_summaries(nights_all, rows_all, {"hrv": hrv, "rhr": rhr, "nrem": nrem, "rr": rr, "temp": temp,
                                                           "steps": steps}, today),
        "resilience": resilience(hrv, last_date) if last_date else None,
        "summary": {
            "tst_mean_h": _mean([r["tst_h"] for r in rows]),
            "nights_under_target": sum(r["tst_h"] < SLEEP_TARGET_H for r in rows),
            "sri": sri_all, "sri_pairs": sri_pairs, "sri_last7": sri_7, "sri_last7_pairs": sri7_pairs,
            **social_jetlag(nights),
            "score_mean": _mean([r["score"]["overall"] for r in rows]),
            "deep_pct": _mean([100 * r["deep"] / t for r, t in zip(rows, stage_tot) if t]),
            "rem_pct": _mean([100 * r["rem"] / t for r, t in zip(rows, stage_tot) if t]),
            "awake_total": sum(r["awake"] for r in rows), "awake_tail_total": sum(r["tail"] for r in rows),
            "late_n": len(late), "late_tst": _mean([r["tst_h"] for r in late]), "late_awake": _mean([r["awake"] for r in late]),
            "early_n": len(early), "early_tst": _mean([r["tst_h"] for r in early]), "early_awake": _mean([r["awake"] for r in early]),
            "bed_sd_min": round(st.pstdev([((r["bed_min"] + 720) % 1440) for r in rows])) if len(rows) > 1 else None,
            "steps_mean_carried": round(st.mean(carried)) if carried else None,
            "steps_days_carried": len(carried), "steps_days_ge_target": sum(v >= STEPS_TARGETS[0] for v in carried),
            "steps_no_device_days": sorted(d.isoformat() for d, v in step_days.items() if v < LOW_STEPS_NO_DEVICE),
            "hrv_mean": _mean([v for d, v in hrv.items() if start < d <= today]),
            "rhr_mean": _mean([v for d, v in rhr.items() if start < d <= today]),
            "spo2_mean": _mean([v for d, v in spo2.items() if start < d <= today]),
        },
        "series": {"hrv": series(hrv), "rhr": series(rhr), "nrem": series(nrem), "rr": series(rr),
                   "temp": series(temp), "steps": series(steps), "spo2": series(spo2), "vo2": series(vo2)},
        "today": {"steps": steps.get(today), "goal": STEP_GOAL,
                  "remaining": max(STEP_GOAL - steps.get(today, 0), 0),
                  "cumulative": cumulative_steps(raw.get("timeline", []))},
        "sleep_hr": raw.get("sleep_hr"),
        "nights": rows_all,
        "constants": {"sleep_target_h": SLEEP_TARGET_H, "steps_targets": list(STEPS_TARGETS),
                      "temp_flag_c": TEMP_FLAG_C, "hrv_range_sd": HRV_RANGE_SD, "hrv_range_days": HRV_RANGE_DAYS},
    }
    report["flags"] = _flags(report, temp, rhr)
    return report


def _flags(rep: dict, temp: dict, rhr: dict) -> list[str]:
    """Rule-based notices (deterministic). Interpretation beyond these is left to the chat."""
    out = []
    ln = rep["last_night"]
    if ln is None:
        return ["这段时间没有睡眠记录：手环可能没戴，或者手机 app 还没同步。"]
    if not rep["coverage"]["last_night_is_today"]:
        out.append(f"最新一晚的记录是 {ln['date']}，不是今天早上，昨晚可能没戴手环或者还没同步。")
    if ln["tst_h"] < SLEEP_TARGET_H:
        out.append(f"昨晚睡着 {fmt_dur(ln['tst_min'])}，低于 {SLEEP_TARGET_H:g} 小时。")
    if ln["tail"] >= 30:
        out.append(f"醒来后在床上躺了 {fmt_dur(ln['tail'])}，这是效率偏低的主要原因。")
    recent = sorted(temp.items())[-3:]
    if len(recent) == 3 and all(v >= TEMP_FLAG_C for _, v in recent):
        out.append("夜间体温已连续 3 晚高于平常值 0.7°C 以上，如果同时心率偏高，留意是不是快生病了。")
    ill, prev = rep.get("illness") or {}, rep.get("illness_prev") or {}
    if ill.get("level", 0) >= 2:
        again = "，前一晚也有类似情况" if prev.get("level", 0) >= 2 else ""
        out.insert(0, "【可能的生病早期信号】" + "；".join(x["text"] for x in ill["signals"]) + again +
                   "。手环研究发现，感冒、流感等感染常在出现症状前就让心率、呼吸频率升高、HRV 下降。"
                   "饮酒、睡前吃得晚、剧烈运动、压力大或月经周期也会造成类似变化。今天可以多休息、多喝水，"
                   "留意喉咙痛、发烧、乏力等症状。这只是提示，不是诊断。")
    hs = rep["hrv_status"] or {}
    if hs.get("state") == "below":
        out.append("HRV 7 天基线低于你的正常范围：最近恢复不足，压力、睡眠不足、饮酒或生病都可能导致。")
    return out
