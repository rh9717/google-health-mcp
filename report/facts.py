"""Fact list for the AI-written insights.

For every section of the report page this gives the numbers the writer may use (as
short Chinese fact lines produced by code), the code-template insight used as fallback,
and a version hash. The page shows an AI insight only while its section's facts are
unchanged; when new data arrives the section falls back to the template until the next
AI run.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import statistics as st

from . import insights as tmpl
from .metrics import SLEEP_TARGET_H, STEP_GOAL, fmt_dur

SECTIONS = {
    "top": "今日重点", "hr3": "昨晚心率", "hyp": "睡眠分期图", "duration": "每晚睡眠时长",
    "window": "作息窗口", "stages": "睡眠阶段构成", "hrv": "夜间 HRV", "rhr": "静息心率与睡眠心率",
    "rr": "夜间呼吸频率", "temp": "夜间体温偏差", "today": "今天的累计步数", "steps": "每日步数",
    "vo2": "心肺耐力（VO2 max）",
}


def _md(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.month}/{d.day}"


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _last(points: list[list], n: int) -> list[list]:
    return points[-n:]


def _series_line(name: str, points: list[list], fmt) -> str:
    if not points:
        return f"{name}：没有数据"
    gap = max(((dt.date.fromisoformat(b[0]) - dt.date.fromisoformat(a[0])).days for a, b in zip(points, points[1:])), default=0)
    note = f"（中间最长间隔 {gap} 天，不连续）" if gap > 3 else ""
    return f"{name}（最近 {len(points)} 个数据{note}）：" + "，".join(f"{_md(d)} {fmt(v)}" for d, v in points)


def build(rep: dict) -> dict:
    ln, rows, ser, s = rep["last_night"], rep["nights"], rep["series"], rep["summary"]
    templ = tmpl.build(rep)
    f: dict[str, list[str]] = {k: [] for k in SECTIONS}

    # ── top: what changed, flags ──
    ch = rep.get("changes") or {"new": [], "resolved": [], "persisting": []}
    for kind, word in (("new", "新出现"), ("resolved", "已恢复"), ("persisting", "持续中")):
        for c in ch[kind]:
            f["top"].append(f"{word}：{c['label']}（{c['detail']}）" + (f"，已持续 {c['days']} 天" if kind == "persisting" else ""))
    if not any(ch.values()):
        f["top"].append("和昨天相比没有新出现或已恢复的情况")
    f["top"] += [f"代码提示：{x}" for x in rep["flags"]]
    cov = rep["coverage"]
    f["top"].append(f"最近 {rep['window_days']} 天有 {cov['nights']} 晚睡眠记录；最新一晚 {cov['last_night'] or '无'}"
                    + ("" if cov["last_night_is_today"] else "（不是今天早上）"))

    if ln:
        last = dt.date.fromisoformat(ln["date"])
        r7 = [r for r in rows if dt.date.fromisoformat(r["date"]) > last - dt.timedelta(days=7)]
        tot = lambda r: max(r["deep"] + r["rem"] + r["light"], 1)

        # ── sleep ──
        f["duration"] += [f"昨晚睡着 {fmt_dur(ln['tst_min'])}（目标 {SLEEP_TARGET_H:g} 小时），效率 {ln['eff']}%",
                          "最近 7 晚每晚时长：" + "，".join(f"{_md(r['date'])} {fmt_dur(r['tst_min'])}" for r in r7)]
        f["window"] += [f"昨晚 {ln['bed']} 入睡，{ln['up']} 起床",
                        "最近 7 晚入睡/起床：" + "，".join(f"{_md(r['date'])} {r['bed']}→{r['up']}" for r in r7),
                        f"SRI：{rep['window_days']} 天 {s['sri'] if s['sri'] is not None else '数据不足'}，"
                        f"最近 7 晚 {s['sri_last7'] if s['sri_last7'] is not None else '数据不足'}；"
                        f"入睡时间标准差 {fmt_dur(s['bed_sd_min']) if s['bed_sd_min'] is not None else '数据不足'}；"
                        f"社会时差 {fmt_dur(s['sjl_h'] * 60) if s['sjl_h'] is not None else '数据不足'}"]
        f["stages"] += [f"昨晚深睡 {fmt_dur(ln['deep'])}（{100 * ln['deep'] / tot(ln):.0f}%），REM {fmt_dur(ln['rem'])}（{100 * ln['rem'] / tot(ln):.0f}%），"
                        f"浅睡 {fmt_dur(ln['light'])}，清醒 {fmt_dur(ln['awake'])}，醒后在床 {fmt_dur(ln['tail'])}",
                        "最近 7 晚深睡占比：" + "，".join(f"{_md(r['date'])} {100 * r['deep'] / tot(r):.0f}%" for r in r7),
                        "最近 7 晚 REM 占比：" + "，".join(f"{_md(r['date'])} {100 * r['rem'] / tot(r):.0f}%" for r in r7),
                        "常见范围：深睡 13–23%，REM 20–25%"]
        f["hyp"] += [f"昨晚半夜醒来超过 5 分钟 {len(ln['wakes'])} 次"
                     + ("：" + "、".join(fmt_dur(w) for _, w in ln["wakes"]) if ln["wakes"] else ""),
                     f"睡眠分数 {ln['score'].get('overall')}"]

        # ── recovery ──
        hs, hw = rep.get("hrv_status") or {}, rep.get("hrv_status_week_ago") or {}
        na = lambda v, unit="": f"{v}{unit}" if v is not None else "数据不足"
        state = {"within": "在正常范围内", "above": "高于正常范围", "below": "低于正常范围",
                 "building_range": "正常范围建立中", "insufficient_recent": "最近 7 天不足 3 晚，不计算基线"}.get(hs.get("state"), "—")
        f["hrv"] += [f"昨晚 HRV {na(ln.get('hrv'), ' ms')}；7 天基线 {na(hs.get('baseline'), ' ms')}（一周前 {na(hw.get('baseline'), ' ms')}）；"
                     f"正常范围 {na(hs.get('range'))}；状态：{state}",
                     _series_line("HRV", _last(ser["hrv"], 7), lambda v: f"{v:g} ms")]
        shr = rep.get("sleep_hr") or {}
        low = (f"睡眠最低心率 {shr['min']} bpm，睡着期间平均 {shr['avg']} bpm" if shr.get("min") is not None
               else "睡眠最低心率暂时没读到（原始心率数据读取失败，稍后会重试）")
        f["rhr"] += [f"静息心率（Fitbit 每日估算）{ln.get('rhr')} bpm；睡眠心率（非 REM 平均）{ln.get('nrem')} bpm；{low}",
                     _series_line("静息心率", _last(ser["rhr"], 7), lambda v: f"{v:g}"),
                     _series_line("睡眠心率", _last(ser.get("nrem", []), 7), lambda v: f"{v:g}")]
        f["hr3"] += f["rhr"][:1]
        ill = rep.get("illness") or {}
        f["hr3"].append(f"生病早期信号检查：检查了 {len(ill.get('checked', []))} 项，{ill.get('level', 0)} 项偏离"
                        + ("：" + "；".join(x["text"] for x in ill.get("signals", [])) if ill.get("signals") else ""))
        f["rr"].append(_series_line("呼吸频率（次/分）", _last(ser["rr"], 7), lambda v: f"{v:g}"))
        f["temp"].append(_series_line("体温偏差（°C）", _last(ser["temp"], 7), lambda v: f"{v:+.2f}"))

    # ── activity ──
    td = rep["today"]
    if td.get("steps") is not None:
        f["today"] += [f"今天到现在 {round(td['steps']):,} 步，目标 {STEP_GOAL:,}，还差 {round(td['remaining']):,}",
                       "今天累计（时间：累计步数）：" + "，".join(f"{t} {v:,}" for t, v in td.get("cumulative", [])[-8:])]
    past = [[d, v] for d, v in ser["steps"] if d < rep["generated_for"]]
    worn = [[d, v] for d, v in past if v >= 500]
    if past:
        f["steps"] += [_series_line("每日步数", _last(past, 7), lambda v: f"{round(v):,}"),
                       f"带着设备的日子最近 7 个平均 {round(st.mean(v for _, v in worn[-7:])):,} 步" if worn else "最近没有带设备的日子",
                       f"不到 500 步（多半没带设备）的日子：{'、'.join(_md(d) for d, v in past[-7:] if v < 500) or '无'}"]
    vo2 = ser.get("vo2") or []
    f["vo2"].append(_series_line("VO2 max", _last(vo2, 5), lambda v: f"{v:.1f}") if vo2 else "还没有 VO2 max 数据")

    sections = {}
    for key, title in SECTIONS.items():
        t = templ.get(key, {})
        sections[key] = {"title": title, "facts": f[key], "template": t,
                         "version": _hash({"facts": f[key], "template": t})}
    return {"generated_for": rep["generated_for"], "data_version": _hash({k: v["version"] for k, v in sections.items()}),
            "sections": sections}


def allowed_numbers(fx: dict, key: str) -> set[str]:
    """Numbers the writer may use in a section: anything in that section's facts or
    template, plus the 'top' facts (shared context)."""
    from .validate import numbers_in
    text = " ".join(fx["sections"][key]["facts"] + list(fx["sections"][key]["template"].values())
                    + fx["sections"]["top"]["facts"])
    return numbers_in(text)
