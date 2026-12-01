"""What changed: the same rules evaluated on today, yesterday and a week ago.

A status is a named condition (e.g. "short_sleep_streak") that is either on or off on a
given day, computed only from data up to that day. Comparing today with yesterday gives
  new        -- on today, off yesterday
  resolved   -- off today, on yesterday
  persisting -- on both; `days` says how long it has been on (up to 30)
No stored history is needed: past days are recomputed from the raw data with the same
rules, so the comparison is always like for like.
"""
from __future__ import annotations

import datetime as dt
import statistics as st

from . import metrics as m

LOOKBACK = 30


def _iso(d: dt.date) -> str:
    return d.isoformat()


def _nights_upto(rows: list[dict], day: dt.date, n: int = 7) -> list[dict]:
    lo = _iso(day - dt.timedelta(days=n - 1))
    return [r for r in rows if lo <= r["date"] <= _iso(day)]


def statuses(rows: list[dict], s: dict[str, dict], day: dt.date) -> dict[str, dict]:
    """Conditions that hold on `day` (data up to and including that day only).
    s: date->value dicts for hrv, rhr, nrem, rr, temp, steps."""
    out: dict[str, dict] = {}
    target = m.SLEEP_TARGET_H * 60
    upto = [r for r in rows if r["date"] <= _iso(day)]
    last7 = _nights_upto(upto, day)
    prev7 = [r for r in upto if _iso(day - dt.timedelta(days=13)) <= r["date"] <= _iso(day - dt.timedelta(days=7))]

    streak, expect = 0, day          # only truly consecutive nights ending on `day` count
    for r in reversed(upto):
        if r["date"] != _iso(expect) or r["tst_min"] >= target:
            break
        streak += 1
        expect -= dt.timedelta(days=1)
    if streak >= 3:
        out["short_sleep_streak"] = {"label": "连续睡不够 7 小时", "detail": f"连续 {streak} 晚"}

    debt = sum(target - r["tst_min"] for r in last7 if r["tst_min"] < target)
    if debt >= 180:
        out["sleep_debt"] = {"label": "一周累计少睡", "detail": f"最近 7 晚累计少睡 {m.fmt_dur(debt)}"}

    clock = lambda x: ((x + 720) % 1440) - 720
    if len(last7) >= 3 and len(prev7) >= 3:
        shift = st.median(clock(r["bed_min"]) for r in last7) - st.median(clock(r["bed_min"]) for r in prev7)
        if shift >= 45:
            out["bedtime_later"] = {"label": "入睡时间推迟", "detail": f"比前一周晚 {m.fmt_dur(shift)}"}

    if len(last7) >= 3:
        tot = lambda r: max(r["deep"] + r["rem"] + r["light"], 1)
        deep = st.mean(100 * r["deep"] / tot(r) for r in last7)
        if deep < 13:
            out["deep_low"] = {"label": "深睡偏少", "detail": f"最近 7 晚平均 {deep:.0f}%"}
    lazy = sum(r["tail"] >= 30 for r in last7)
    if lazy >= 3:
        out["lazy_mornings"] = {"label": "醒后久躺", "detail": f"最近 7 晚有 {lazy} 晚醒后躺 30 分钟以上"}

    hs = m.hrv_status(s["hrv"], day)
    if hs.get("state") == "below":
        out["hrv_below_range"] = {"label": "HRV 低于正常范围", "detail": f"7 天基线 {hs['baseline']} ms"}

    ill = m.illness_check(s["rhr"], s["nrem"], s["hrv"], s["rr"], s["temp"], day)
    names = {"rhr": "静息心率偏高", "nrem": "睡眠心率偏高", "rr": "呼吸频率偏高", "hrv": "HRV 偏低", "temp": "体温偏高"}
    for sig in ill["signals"]:
        out[f"signal_{sig['key']}"] = {"label": names[sig["key"]], "detail": sig["text"]}
    if ill["level"] >= 2:
        out["illness_warning"] = {"label": "生病早期信号", "detail": f"{ill['level']} 项指标同时偏离基线"}

    worn = [(d, v) for d, v in sorted(s["steps"].items()) if d < day and v >= m.LOW_STEPS_NO_DEVICE]
    below = 0
    for _, v in reversed(worn):
        if v >= m.STEP_GOAL:
            break
        below += 1
    if below >= 3:
        out["steps_below_goal"] = {"label": "步数连续未达标", "detail": f"带着设备的日子里连续 {below} 天不到 1 万步"}
    return out


def compute(rows: list[dict], s: dict[str, dict], today: dt.date) -> dict:
    memo: dict[dt.date, dict] = {}

    def at(d: dt.date) -> dict:
        if d not in memo:
            memo[d] = statuses(rows, s, d)
        return memo[d]
    now, yday = at(today), at(today - dt.timedelta(days=1))
    out = {"new": [], "resolved": [], "persisting": []}
    for k, v in now.items():
        if k in yday:
            days = 1
            for i in range(1, LOOKBACK):
                if k not in at(today - dt.timedelta(days=i)):
                    break
                days += 1
            out["persisting"].append({"key": k, **v, "days": days})
        else:
            out["new"].append({"key": k, **v})
    for k, v in yday.items():
        if k not in now:
            out["resolved"].append({"key": k, **v})
    return out
