"""Insights under every chart, in three fixed parts (rule set by the user on 2026-12-01):

    昨晚 / 今天 -- how the latest night or day went
    趋势        -- the last 7 days against the 7 days before
    留意        -- what deserves attention, including early-illness signals

Everything here is deterministic text built from the numbers in metrics.build_report();
thresholds are named constants so each sentence can be explained.
"""
from __future__ import annotations

import datetime as dt
import statistics as st

from .metrics import ILL_TEMP_C, LOW_STEPS_NO_DEVICE, SLEEP_TARGET_H, STEP_GOAL, fmt_dur

MIN_POINTS = 3            # fewer values in a 7-day window -> no average for it
SAME = {"min": 10, "pct": 1.5, "bpm": 1.0, "ms": 1.5, "rr": 0.3, "temp": 0.15, "steps": 500, "vo2": 0.5}
NOTHING = "没有需要特别留意的。"


def _d(iso: str) -> dt.date:
    return dt.date.fromisoformat(iso)


def _md(iso: str) -> str:
    d = _d(iso)
    return f"{d.month}/{d.day}"


def _clock(m: float) -> str:
    m = round(m) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _windows(points: list[list], last: dt.date) -> tuple[list[float], list[float]]:
    """Values in the 7 days ending `last`, and in the 7 days before that."""
    cur = [v for d, v in points if last - dt.timedelta(days=6) <= _d(d) <= last]
    prev = [v for d, v in points if last - dt.timedelta(days=13) <= _d(d) <= last - dt.timedelta(days=7)]
    return cur, prev


def _base(points: list[list], last: dt.date) -> list[float]:
    """Personal baseline: the 28 days ending 3 days before `last` (same as the illness check)."""
    return [v for d, v in points if last - dt.timedelta(days=30) <= _d(d) < last - dt.timedelta(days=2)]


def _trend(label: str, cur: list[float], prev: list[float], show, kind: str, higher_is: str = "") -> str:
    """'最近 7 天平均 X，比前 7 天高 Y（前 7 天 Z）' with a 'no real change' band."""
    if len(cur) < MIN_POINTS:
        return f"{label}最近 7 天只有 {len(cur)} 天有数据，暂时看不出趋势。"
    a = st.mean(cur)
    if len(prev) < MIN_POINTS:
        return f"{label}最近 7 天平均 {show(a)}；再积累一周就能和前一周对比。"
    b = st.mean(prev)
    if abs(a - b) < SAME[kind]:
        return f"{label}最近 7 天平均 {show(a)}，和前 7 天（{show(b)}）差不多。"
    word = "高" if a > b else "低"
    note = ""
    if higher_is:
        good = (a > b) == (higher_is == "good")
        note = "，这是好的方向" if good else "，往不好的方向走"
    return f"{label}最近 7 天平均 {show(a)}，比前 7 天（{show(b)}）{word} {show(abs(a - b))}{note}。"


def _ill_text(rep: dict, keys: set[str]) -> str:
    sig = [s for s in (rep.get("illness") or {}).get("signals", []) if s["key"] in keys]
    if not sig:
        return ""
    lvl = rep["illness"]["level"]
    tail = "，而且和其他指标同时出现，见页面顶部的提示。" if lvl >= 2 else "。单项偏离常见于饮酒、晚睡、运动或压力，明晚恢复就不必担心。"
    return "、".join(s["text"] for s in sig) + tail


def build(rep: dict) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    rows = rep["nights"]
    ser = rep["series"]
    ln = rep["last_night"]
    if ln is None or not rows:
        return out
    last = _d(ln["date"])
    late = "" if rep["coverage"]["last_night_is_today"] else f"（最新一晚是 {_md(ln['date'])}，昨晚可能没戴手环或还没同步）"
    r7 = [r for r in rows if last - dt.timedelta(days=6) <= _d(r["date"]) <= last]
    rp = [r for r in rows if last - dt.timedelta(days=13) <= _d(r["date"]) <= last - dt.timedelta(days=7)]
    target = SLEEP_TARGET_H * 60

    # ── sleep duration ──
    gap = target - ln["tst_min"]
    short = [r for r in r7 if r["tst_min"] < target]
    debt = sum(target - r["tst_min"] for r in short)
    streak, expect = 0, last         # consecutive calendar nights only (gaps break the streak)
    for r in reversed(rows):
        if _d(r["date"]) != expect or r["tst_min"] >= target:
            break
        streak += 1
        expect -= dt.timedelta(days=1)
    watch = []
    if short:
        watch.append(f"最近 7 晚有 {len(short)} 晚不到 7 小时，累计少睡 {fmt_dur(debt)}")
    if streak >= 3:
        watch.append(f"已经连续 {streak} 晚不到 7 小时，睡眠不足会累积，最好这两天早点睡")
    out["duration"] = {
        "today": f"昨晚睡了 {fmt_dur(ln['tst_min'])}{late}，"
                 + (f"达到 7 小时目标。" if gap <= 0 else f"比 7 小时目标少 {fmt_dur(gap)}。"),
        "trend": _trend("睡眠时长", [r["tst_min"] for r in r7], [r["tst_min"] for r in rp], fmt_dur, "min", "good"),
        "watch": "；".join(watch) + "。" if watch else NOTHING,
    }

    # ── sleep window / regularity ──
    clock = lambda m: ((m + 720) % 1440) - 720
    recent14 = [clock(r["bed_min"]) for r in rows if last - dt.timedelta(days=14) <= _d(r["date"]) < last]
    s = rep["summary"]
    today_txt = f"昨晚 {ln['bed']} 入睡、{ln['up']} 起床。"
    if len(recent14) >= MIN_POINTS:
        diff = clock(ln["bed_min"]) - st.median(recent14)
        if abs(diff) >= 30:
            today_txt += f"比你最近两周常见的入睡时间（{_clock(st.median(recent14))}）{'晚' if diff > 0 else '早'} {fmt_dur(abs(diff))}。"
        else:
            today_txt += f"和你最近两周常见的入睡时间（{_clock(st.median(recent14))}）差不多。"
    bed7 = [clock(r["bed_min"]) for r in r7]
    bedp = [clock(r["bed_min"]) for r in rp]
    trend = ""
    if s.get("sri_last7") is not None:
        trend = f"最近 7 晚的睡眠规律指数（SRI）是 {s['sri_last7']}，{rep['window_days']} 天整体是 {s['sri']}（人群中位数约 81，越高越规律）。"
    if len(bed7) >= MIN_POINTS and len(bedp) >= MIN_POINTS:
        shift = st.median(bed7) - st.median(bedp)
        trend += ("入睡时间和前一周基本一致。" if abs(shift) < 20 else
                  f"入睡时间比前一周{'推迟' if shift > 0 else '提前'}了 {fmt_dur(abs(shift))}。")
    watch = []
    if s.get("sjl_h") is not None and s["sjl_h"] >= 1:
        watch.append(f"周末和工作日的睡眠中点差 {fmt_dur(s['sjl_h'] * 60)}（社会时差），超过 1 小时会像每周倒一次时差")
    if s.get("bed_sd_min") is not None and s["bed_sd_min"] >= 60:
        watch.append(f"入睡时间的波动有 {fmt_dur(s['bed_sd_min'])}，固定上床时间是提高规律性最直接的办法")
    out["window"] = {"today": today_txt, "trend": trend or "数据还不够，暂时看不出趋势。",
                     "watch": "；".join(watch) + "。" if watch else NOTHING}

    # ── stages ──
    tot = ln["deep"] + ln["rem"] + ln["light"]
    pct = lambda r, k: 100 * r[k] / max(r["deep"] + r["rem"] + r["light"], 1)
    out["stages"] = {
        "today": (f"深睡 {fmt_dur(ln['deep'])}（{100 * ln['deep'] / tot:.0f}%），REM {fmt_dur(ln['rem'])}（{100 * ln['rem'] / tot:.0f}%）"
                  + (f"，醒来后在床上躺了 {fmt_dur(ln['tail'])}。" if ln["tail"] >= 10 else "。")) if tot else "昨晚没有分期数据。",
        "trend": _trend("深睡占比", [pct(r, "deep") for r in r7], [pct(r, "deep") for r in rp], lambda v: f"{v:.0f}%", "pct")
                 + _trend("REM 占比", [pct(r, "rem") for r in r7], [pct(r, "rem") for r in rp], lambda v: f"{v:.0f}%", "pct"),
    }
    watch = []
    if len(r7) >= MIN_POINTS:
        d7 = st.mean(pct(r, "deep") for r in r7)
        m7 = st.mean(pct(r, "rem") for r in r7)
        if d7 < 13:
            watch.append(f"最近 7 晚深睡平均只占 {d7:.0f}%，低于常见范围 13–23%")
        if m7 < 15:
            watch.append(f"最近 7 晚 REM 平均只占 {m7:.0f}%，低于常见范围 20–25%")
    lazy = [r for r in r7 if r["tail"] >= 30]
    if lazy:
        watch.append(f"最近 7 晚有 {len(lazy)} 晚醒来后在床上躺了 30 分钟以上，这部分会拉低睡眠效率")
    out["stages"]["watch"] = "；".join(watch) + "。" if watch else NOTHING

    # ── hypnogram (the selected night is described in the page itself) ──
    wk7 = [len(r["wakes"]) for r in r7]
    out["hyp"] = {
        "trend": (f"最近 {len(wk7)} 晚平均每晚半夜醒来（超过 5 分钟）{st.mean(wk7):.1f} 次。" if wk7 else ""),
        "watch": (f"最近 7 晚有 {sum(w >= 2 for w in wk7)} 晚半夜醒来 2 次以上，如果白天犯困，留意卧室温度、噪音、睡前饮水和咖啡因。"
                  if sum(w >= 2 for w in wk7) >= 3 else NOTHING),
    }

    # ── HRV ──
    hs, hw = rep.get("hrv_status") or {}, rep.get("hrv_status_week_ago") or {}
    state = {"within": "在你的正常范围内", "above": "高于你的正常范围（恢复得不错）", "below": "低于你的正常范围",
             "building_range": "正常范围还在建立中（需要约 2 周以上的数据）"}.get(hs.get("state"), "最近数据不足，暂不计算基线")
    hv = ln.get("hrv")
    trend = ""
    if hs.get("baseline") and hw.get("baseline"):
        dlt = hs["baseline"] - hw["baseline"]
        trend = (f"7 天基线从一周前的 {hw['baseline']} ms 变到 {hs['baseline']} ms，"
                 + ("基本稳定。" if abs(dlt) < SAME["ms"] else f"{'上升' if dlt > 0 else '下降'}了 {abs(dlt):.1f} ms。"))
    else:
        trend = _trend("HRV ", *_windows(ser["hrv"], last), lambda v: f"{v:.1f} ms", "ms", "good")
    watch = []
    if hs.get("state") == "below":
        watch.append("7 天基线低于你的正常范围，说明最近恢复不足：压力、睡眠不够、饮酒或生病都可能导致")
    ill = _ill_text(rep, {"hrv"})
    out["hrv"] = {"today": (f"昨晚 HRV {hv:g} ms；7 天基线 {hs['baseline']} ms，{state}。" if hv and hs.get("baseline")
                            else f"昨晚 HRV {hv:g} ms，{state}。" if hv else "昨晚没有 HRV 数据。"),
                  "trend": trend, "watch": "；".join(watch + ([ill] if ill else [])).rstrip("。") + "。" if (watch or ill) else NOTHING}

    # ── resting HR + sleeping HR ──
    def vs_base(points, v, unit):
        b = _base(points, last)
        if v is None:
            return "没有数据"
        if len(b) < 7:
            return f"{v:g}{unit}（基线还在积累，已有 {len(b)} 天）"
        dlt = v - st.mean(b)
        return f"{v:g}{unit}，" + ("和你的基线差不多" if abs(dlt) < SAME["bpm"] else
                                   f"比你的基线 {st.mean(b):.0f}{unit} {'高' if dlt > 0 else '低'} {abs(dlt):.0f}{unit}")
    nrem_pts = ser.get("nrem", [])
    nv = next((v for d, v in reversed(nrem_pts) if d == ln["date"]), None)
    out["rhr"] = {
        "today": f"静息心率（Fitbit 每日估算）{vs_base(ser['rhr'], ln.get('rhr'), ' bpm')}；睡眠心率（非 REM 平均）{vs_base(nrem_pts, nv, ' bpm')}。",
        "trend": _trend("静息心率", *_windows(ser["rhr"], last), lambda v: f"{v:.0f} bpm", "bpm", "bad")
                 + _trend("睡眠心率", *_windows(nrem_pts, last), lambda v: f"{v:.0f} bpm", "bpm", "bad"),
        "watch": (_ill_text(rep, {"rhr", "nrem"}) or NOTHING),
    }

    # ── respiratory rate ──
    rv = next((v for d, v in reversed(ser["rr"]) if d == ln["date"]), None)
    out["rr"] = {
        "today": f"昨晚呼吸频率 {vs_base(ser['rr'], rv, ' 次/分')}。" if rv is not None else "昨晚没有呼吸频率数据。",
        "trend": _trend("呼吸频率", *_windows(ser["rr"], last), lambda v: f"{v:.1f} 次/分", "rr"),
        "watch": (_ill_text(rep, {"rr"}) or ("有夜晚超出 12–20 的常见范围。" if any(not 12 <= v <= 20 for _, v in ser["rr"][-7:]) else NOTHING)),
    }

    # ── skin temperature ──
    tv = next((v for d, v in reversed(ser["temp"]) if d == ln["date"]), None)
    t7 = [v for v in _windows(ser["temp"], last)[0]]
    hot = sum(v >= ILL_TEMP_C for v in t7)
    out["temp"] = {
        "today": f"昨晚比平常 {tv:+.2f}°C。" if tv is not None else "昨晚没有体温数据。",
        "trend": f"最近 7 晚平均 {st.mean(t7):+.2f}°C。" if len(t7) >= MIN_POINTS else "数据还不够 7 晚，暂时看不出趋势。",
        "watch": (_ill_text(rep, {"temp"}) or (f"最近 7 晚有 {hot} 晚高于平常 {ILL_TEMP_C}°C 以上。" if hot >= 2 else NOTHING)),
    }

    # ── steps ──
    td = rep["today"]
    steps = ser["steps"]
    today_d = _d(rep["generated_for"])
    past = [[d, v] for d, v in steps if _d(d) < today_d]
    worn = [[d, v] for d, v in past if v >= LOW_STEPS_NO_DEVICE]   # days the phone/band was carried
    if td.get("steps") is not None:
        out["today"] = {
            "today": (f"今天到现在走了 {round(td['steps']):,} 步，" +
                      ("已经达成 1 万步目标。" if td["remaining"] == 0 else f"离 1 万步还差 {round(td['remaining']):,} 步。")),
            "trend": _trend("每日步数（不含没带设备的日子）", *_windows(worn, today_d - dt.timedelta(days=1)), lambda v: f"{round(v):,} 步", "steps", "good"),
            "watch": (f"还差 {round(td['remaining']):,} 步：按健走每分钟 100–120 步估算，大约还要走 "
                      f"{fmt_dur(td['remaining'] / 120)}–{fmt_dur(td['remaining'] / 100)}。" if td["remaining"] > 0 else NOTHING),
        }
    if past:
        yd, yv = past[-1]
        cur, _ = _windows(worn, _d(yd))
        streak = 0
        for _, v in reversed(worn):
            if v >= STEP_GOAL:
                break
            streak += 1
        nodev = [d for d, v in past[-7:] if v < 500]
        watch = []
        if nodev:
            watch.append(f"{'、'.join(_md(d) for d in nodev)} 不到 500 步，多半是没带手机和手环")
        if streak >= 3:
            watch.append(f"带着设备的日子里，已经连续 {streak} 天没到 1 万步")
        out["steps"] = {
            "today": f"{_md(yd)} 走了 {round(yv):,} 步，" + ("达到 1 万步目标。" if yv >= STEP_GOAL else f"离目标差 {round(STEP_GOAL - yv):,} 步。"),
            "trend": _trend("每日步数（不含没带设备的日子）", *_windows(worn, _d(yd)), lambda v: f"{round(v):,} 步", "steps", "good")
                     + f"最近 7 天有 {sum(v >= STEP_GOAL for v in cur)} 天达到 1 万步。",
            "watch": "；".join(watch) + "。" if watch else NOTHING,
        }

    # ── VO2 max ──
    vo2 = ser.get("vo2") or []
    if vo2:
        d, v = vo2[-1]
        old = [x for dd, x in vo2 if _d(dd) <= _d(d) - dt.timedelta(days=28)]
        out["vo2"] = {"today": f"最新估算 {v:.1f} ml/kg/min（{_md(d)}）。",
                      "trend": (f"比一个月前（{old[-1]:.1f}）{'高' if v > old[-1] else '低'} {abs(v - old[-1]):.1f}。" if old
                                else "数据还不到一个月，暂时看不出趋势。"),
                      "watch": NOTHING}

    # ── the three heart-rate cards ──
    ill = rep.get("illness") or {}
    checked = len(ill.get("checked", []))
    out["hr3"] = {"watch": (f"昨晚有 {ill['level']} 项恢复指标偏离你的基线：" + "；".join(x["text"] for x in ill["signals"]) + "。"
                            if ill.get("level") else
                            f"昨晚检查了 {checked} 项恢复指标（心率、HRV、呼吸、体温），都在你的基线范围内。" if checked >= 3
                            else "个人基线还在积累（大约需要连续戴 1 周），之后会自动检查生病早期信号。")}
    return out
