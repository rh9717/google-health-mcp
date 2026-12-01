"""HTML report page. The layout, colours and the "怎么看" texts are fixed here, so every
report looks the same; the "数据" sentences are generated from the numbers in metrics.py."""
from __future__ import annotations

import datetime as dt
import html
import json

from .metrics import fmt_dur

WEEKDAY = "一二三四五六日"


def _f(x, nd=1, unit=""):
    return "—" if x is None else f"{x:.{nd}f}{unit}" if isinstance(x, float) else f"{x}{unit}"


def _md(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.month}/{d.day}"


def _hm(hours: float | None) -> str:
    if hours is None:
        return "—"
    m = round(hours * 60) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


# ── "数据" sentences (deterministic) ──────────────────────────────────────────
def insights(rep: dict) -> dict[str, str]:
    s, nights, c = rep["summary"], rep["nights"], rep["constants"]
    tgt = c["sleep_target_h"]
    out = {}
    if nights:
        short = min(nights, key=lambda r: r["tst_h"])
        diff = None
        if s["early_tst"] is not None and s["late_tst"] is not None:
            diff = round((s["early_tst"] - s["late_tst"]) * 60)
        h2m = lambda h: None if h is None else h * 60
        out["duration"] = (f"平均 {fmt_dur(h2m(s['tst_mean_h']))}；{len(nights)} 晚中有 {s['nights_under_target']} 晚低于 {tgt:g} 小时，"
                           f"最短是 {_md(short['date'])}（{fmt_dur(short['tst_min'])}）。"
                           + (f"零点后入睡的 {s['late_n']} 晚平均 {fmt_dur(h2m(s['late_tst']))}，零点前入睡的 {s['early_n']} 晚平均 "
                              f"{fmt_dur(h2m(s['early_tst']))}（相差约 {fmt_dur(abs(diff))}）。" if diff is not None else ""))
        out["window"] = (f"SRI {_f(s['sri'])}（{s['sri_pairs']} 组相邻夜晚；英国生物库人群中位数约 81）；最近 7 晚 "
                         f"{_f(s['sri_last7'])}。入睡时间标准差 {fmt_dur(s['bed_sd_min'])}。"
                         + (f"工作日睡眠中点 {_hm(s['msw'])}，周末 {_hm(s['msf'])}，社会时差 {fmt_dur(s['sjl_h'] * 60)}。"
                            if s["sjl_h"] is not None else "周末数据不足，暂不计算社会时差。"))
        big = sorted([r for r in nights if r["tail"] >= 30], key=lambda r: -r["tail"])[:4]
        share = round(100 * s["awake_tail_total"] / s["awake_total"]) if s["awake_total"] else 0
        out["stages"] = (f"深睡平均占 {_f(s['deep_pct'])}%，REM 平均 {_f(s['rem_pct'])}%（常见范围约 13–23% / 20–25%）。"
                         f"全部清醒时间中 {share}% 发生在最后一次醒来之后（醒了还躺着）"
                         + ("，最多的几晚：" + "、".join(f"{_md(r['date'])} {fmt_dur(r['tail'])}" for r in big) if big else "")
                         + "。")
    ser = rep["series"]
    if ser["hrv"]:
        v = [x for _, x in ser["hrv"]]
        lo, hi = min(ser["hrv"], key=lambda x: x[1]), max(ser["hrv"], key=lambda x: x[1])
        hs = rep["hrv_status"] or {}
        state = {"within": "在你的正常范围内", "above": "高于你的正常范围", "below": "低于你的正常范围",
                 "building_range": "正常范围还在建立中（需要约 2 周以上的数据）",
                 "insufficient_recent": "最近 7 天数据不足 3 晚，暂不计算基线"}.get(hs.get("state"), "")
        rng = f"（正常范围 {hs['range'][0]}–{hs['range'][1]} ms）" if hs.get("range") else ""
        out["hrv"] = (f"期间平均 {round(sum(v) / len(v), 1)} ms，最低 {_md(lo[0])} {lo[1]:g}，最高 {_md(hi[0])} {hi[1]:g}。"
                      + (f"7 天基线 {hs['baseline']} ms，{state}{rng}。" if hs.get("baseline") else f"{state}。"))
    if ser["rhr"]:
        v = ser["rhr"]
        first, last = round(sum(x for _, x in v[:7]) / len(v[:7])), round(sum(x for _, x in v[-7:]) / len(v[-7:]))
        out["rhr"] = (f"静息心率（Fitbit 每日估算）期间最早 7 次平均 {first} bpm，最近 7 次平均 {last} bpm"
                      f"（{'下降' if last < first else '上升' if last > first else '持平'} {abs(first - last)} bpm）。")
        if ser.get("nrem"):
            nv = [x for _, x in ser["nrem"][-7:]]
            out["rhr"] += f"睡眠心率（非 REM 平均）最近 {len(nv)} 晚平均 {round(sum(nv) / len(nv))} bpm。"
    if ser["rr"]:
        v = [x for _, x in ser["rr"]]
        out["rr"] = f"范围 {min(v):g}–{max(v):g} 次/分，平均 {round(sum(v) / len(v), 1)}。" + ("全部在 12–20 的常见范围内。" if min(v) >= 12 and max(v) <= 20 else "有超出 12–20 常见范围的夜晚。")
    if ser["temp"]:
        big = [(d, x) for d, x in ser["temp"] if abs(x) > c["temp_flag_c"]]
        out["temp"] = (f"{len(ser['temp'])} 晚中有 {len(big)} 晚偏离平常值超过 ±{c['temp_flag_c']}°C"
                       + ("：" + "、".join(f"{_md(d)}（{x:+.2f}°C）" for d, x in big) if big else "") + "。")
    if ser["steps"]:
        nd = s["steps_no_device_days"]
        out["steps"] = ((f"有 {len(nd)} 天不到 500 步（{'、'.join(_md(d) for d in nd)}），多半是没带手机和手环。排除后" if nd else "")
                        + f"平均 {s['steps_mean_carried']:,} 步，{s['steps_days_carried']} 天中有 {s['steps_days_ge_target']} 天达到你的目标 {c['steps_targets'][0]:,} 步。")
    return out


HOW = {
    "hyp": "越往下睡得越深。正常一晚有 4–5 个约 90 分钟的循环：前半夜深睡多（身体修复），后半夜 REM 多（记忆、情绪处理）。",
    "duration": "真正睡着的时间，不含醒着躺在床上的时间。美国睡眠医学会建议成年人每晚 ≥ 7 小时。",
    "window": "每根柱子从入睡画到起床，越整齐越规律。睡眠规律性（SRI）对健康的预测力甚至强于睡眠时长。",
    "stages": "每根柱子是一晚，按阶段分色；橙色越长，在床上醒着越久。",
    "hrv": "心跳间隔的微小变化。越高通常越放松、恢复越好；压力、生病、饮酒、睡得差时下降。只和自己的过去比。",
    "rhr": ("红线是静息心率（Fitbit 每日估算）：Fitbit 综合清醒静止时和睡眠时的心率估算出的一天的值，不是纯睡眠心率，所以通常高于睡眠心率。"
            "蓝色虚线是睡眠心率（非 REM 平均）：浅睡和深睡期间的平均心率。两条线都是越低通常越好；短期升高常见于压力、睡眠不足、饮酒、生病前后。"),
    "rr": "睡眠时每分钟呼吸次数，健康成年人通常 12–20。平时很稳定，连续几晚升高比单晚更值得注意。",
    "temp": "当晚手腕皮肤温度减去你过去约 30 天的平常值（基线）。0 = 跟平常一样；虚线是 ±0.7°C。受被子、室温、手环松紧影响，不是体温计体温。",
    "steps": "已合并手机和手环，不重复计算。你的目标是每天 10,000 步；研究显示 60 岁以下的人每天 8,000–10,000 步之前健康收益会持续增加。",
    "today": "从今天 0 点到现在的累计步数，每 30 分钟一个点；虚线是 10,000 步目标。",
    "hr3": "三个数分开看：静息心率是 Fitbit 的每日估算（含清醒时数据）；睡眠心率和睡眠最低心率只看睡着的时间。睡眠最低心率由服务器用原始心率数据计算。",
    "vo2": "最大摄氧量（VO2 max），衡量心肺耐力，单位 ml/kg/min。Fitbit 需要一段时间的佩戴和活动数据才会给出估算。",
}

SOURCES = ("方法与出处：SRI 公式来自 sleepreg（Windred 等，Sleep 2021）；睡眠分数与 HRV 韧性来自 Open Wearables（MIT）；"
           "社会时差按 MCTQ 定义；HRV 正常范围参照 HRV4Training 方法；7 小时建议来自 AASM/SRS 2015；"
           "步数参考来自 Paluch 等，Lancet Public Health 2022。手环数据为消费级估算，不是医疗诊断。")


def _card(key: str, data: dict[str, str]) -> str:
    rows = f'<p><span class="tg how">怎么看</span>{html.escape(HOW[key])}</p>'
    if data.get(key):
        rows += f'<p><span class="tg fact">数据</span>{html.escape(data[key])}</p>'
    return f'<div class="ins">{rows}</div>'


def render_html(rep: dict) -> str:
    ins = insights(rep)
    s, ln = rep["summary"], rep["last_night"]
    today = dt.date.fromisoformat(rep["generated_for"])
    head = f"{today.month} 月 {today.day} 日（周{WEEKDAY[today.weekday()]}）"
    td = rep["today"]
    kpis = [
        ("昨晚睡眠", fmt_dur(ln["tst_min"]) if ln else "—", f"效率 {ln['eff']}% · 分数 {ln['score']['overall']}" if ln else "没有记录"),
        ("HRV 7 天基线", f"{(rep['hrv_status'] or {}).get('baseline') or '—'} ms",
         {"within": "在正常范围内", "above": "高于正常范围", "below": "低于正常范围"}.get((rep['hrv_status'] or {}).get('state'), "范围建立中")),
        ("睡眠规律性 SRI", _f(s["sri"]), f"最近 7 晚 {_f(s['sri_last7'])}"),
        ("今天步数（到现在）", f"{round(td['steps']):,}" if td["steps"] is not None else "—",
         "已达成 1 万步" if td["steps"] and td["remaining"] == 0 else f"离 {td['goal']:,} 还差 {round(td['remaining']):,}"),
    ]
    shr = rep.get("sleep_hr") or {}
    hr3 = [
        ("静息心率（Fitbit 每日估算）", f"{_f(ln['rhr'], 0)} bpm" if ln and ln.get("rhr") else "—", "含清醒静止时数据"),
        ("睡眠心率（非 REM 平均）", f"{_f(ln['nrem'], 0)} bpm" if ln and ln.get("nrem") else "—", "浅睡 + 深睡期间平均"),
        ("睡眠最低心率", f"{shr['min']} bpm" if shr.get("min") else "—",
         f"睡着期间平均 {shr['avg']:.0f} bpm" if shr.get("avg") else "暂无原始心率数据"),
    ]
    hr3_html = "".join(f'<div class="kpi"><div class="l">{a}</div><div class="v">{html.escape(str(b))}</div>'
                       f'<div class="s">{html.escape(str(c))}</div></div>' for a, b, c in hr3)
    vo2 = rep["series"].get("vo2") or []
    vo2_html = (f'<div class="grid3"><div class="kpi"><div class="l">VO2 max（Fitbit 估算）</div><div class="v">{vo2[-1][1]:.1f}</div>'
                f'<div class="s">ml/kg/min · {_md(vo2[-1][0])}</div></div></div>' if vo2 else
                '<p class="note">还没有 VO2 max 数据；有数据后这里会自动出现。</p>')
    kpi_html = "".join(f'<div class="kpi"><div class="l">{a}</div><div class="v">{html.escape(str(b))}</div>'
                       f'<div class="s">{html.escape(str(c))}</div></div>' for a, b, c in kpis)
    flags = "".join(f"<p>· {html.escape(f)}</p>" for f in rep["flags"]) or "<p>· 没有需要特别留意的提示。</p>"
    data = json.dumps({"n": [{k: r[k] for k in ("date", "bed", "up", "bed_min", "tst_h", "tst_min", "eff", "awake", "deep", "rem",
                                                 "light", "tail", "stages", "hrv", "rhr")} | {"score": r["score"]["overall"]}
                             for r in rep["nights"]], "series": rep["series"], "today": td}, ensure_ascii=False).replace("</", "<\\/")
    return (TEMPLATE.replace("__HEAD__", html.escape(head))
            .replace("__COVER__", html.escape(f"最近 {rep['window_days']} 天 · {rep['coverage']['nights']} 晚有睡眠记录 · 生成于打开页面的这一刻"))
            .replace("__KPIS__", kpi_html).replace("__FLAGS__", flags).replace("__HR3__", hr3_html)
            .replace("__I_HR3__", _card("hr3", ins)).replace("__I_TODAY__", _card("today", ins))
            .replace("__VO2__", vo2_html).replace("__I_VO2__", _card("vo2", ins))
            .replace("__I_HYP__", _card("hyp", ins)).replace("__I_DUR__", _card("duration", ins))
            .replace("__I_WIN__", _card("window", ins)).replace("__I_STG__", _card("stages", ins))
            .replace("__I_HRV__", _card("hrv", ins)).replace("__I_RHR__", _card("rhr", ins))
            .replace("__I_RR__", _card("rr", ins)).replace("__I_TMP__", _card("temp", ins))
            .replace("__I_STP__", _card("steps", ins)).replace("__SOURCES__", html.escape(SOURCES))
            .replace("__DATA__", data))


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>每日健康报告</title>
<style>
:root{--bg:#fcfcfb;--card:#fff;--neutral:#f1efe8;--ink:#1f1f1e;--ink2:#52514e;--muted:#898781;--line:#e1e0d9;--acc-bg:#e6f1fb;--acc:#0c447c;--warn-bg:#faeeda;--warn:#633806}
@media (prefers-color-scheme:dark){:root{--bg:#151515;--card:#1f1f1f;--neutral:#262624;--ink:#f0efec;--ink2:#c3c2b7;--muted:#898781;--line:#2c2c2a;--acc-bg:#0c447c;--acc:#b5d4f4;--warn-bg:#633806;--warn:#fac775}}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif;line-height:1.6}
main{max-width:720px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:22px;font-weight:500;margin:0}.cover{font-size:12px;color:var(--muted);margin:2px 0 14px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.grid3{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}.note{font-size:13px;color:var(--muted)}
.kpi{background:var(--neutral);border-radius:8px;padding:12px 14px}.kpi .l{font-size:12px;color:var(--ink2)}.kpi .v{font-size:22px;font-weight:500}.kpi .s{font-size:12px;color:var(--muted)}
.sec{font-size:16px;font-weight:500;margin:28px 0 6px}
.lg{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;color:var(--ink2);margin:4px 0 6px}.lg span{display:flex;align-items:center;gap:4px}.sw{width:10px;height:10px;border-radius:2px;display:inline-block}
.cw{position:relative;width:100%}
.ins{border:0.5px solid var(--line);border-radius:12px;padding:10px 12px;margin-top:8px;font-size:13px;line-height:1.7}.ins p{margin:0 0 6px}.ins p:last-child{margin:0}
.tg{display:inline-block;font-size:11px;padding:1px 6px;border-radius:4px;margin-right:6px}.how{background:var(--neutral);color:var(--ink2)}.fact{background:var(--acc-bg);color:var(--acc)}
.flags{background:var(--warn-bg);color:var(--warn);border-radius:12px;padding:10px 14px;margin-top:12px;font-size:13px}.flags p{margin:0}
select{font:inherit;padding:6px 8px;border-radius:8px;border:0.5px solid var(--line);background:var(--card);color:var(--ink);flex:1}
.src{font-size:11px;color:var(--muted);margin-top:32px}
</style></head><body><main>
<h1>每日健康报告 · __HEAD__</h1><div class="cover">__COVER__</div>
<div class="grid">__KPIS__</div>
<div class="flags">__FLAGS__</div>

<div class="sec">昨晚心率</div>
<div class="grid3">__HR3__</div>__I_HR3__

<div class="sec">睡眠分期图（hypnogram）</div>
<div style="display:flex;align-items:center;gap:8px"><label for="nsel" style="font-size:13px;color:var(--ink2)">起床日期</label><select id="nsel"></select></div>
<svg id="hyp" viewBox="0 0 340 150" width="100%" role="img" aria-label="所选夜晚的睡眠分期阶梯图"></svg>
<div class="lg" id="hlg"></div>
__I_HYP__<div class="ins" id="hins"></div>

<div class="sec">每晚睡眠时长</div>
<div class="lg"><span><i class="sw" style="background:#2a78d6"></i>≥ 7 小时</span><span><i class="sw" style="background:#eb6834"></i>&lt; 7 小时</span><span>虚线 = 7 小时</span></div>
<div class="cw" style="height:200px"><canvas id="c1" role="img" aria-label="每晚睡眠时长"></canvas></div>__I_DUR__

<div class="sec">作息窗口（入睡 → 起床）</div>
<div class="lg"><span><i class="sw" style="background:#6250d6"></i>工作日</span><span><i class="sw" style="background:#eb6834"></i>周末</span></div>
<div class="cw" style="height:220px"><canvas id="c2" role="img" aria-label="作息窗口"></canvas></div>__I_WIN__

<div class="sec">睡眠阶段构成（分钟）</div>
<div class="lg"><span><i class="sw" style="background:#2a78d6"></i>深睡</span><span><i class="sw" style="background:#85B7EB"></i>浅睡</span><span><i class="sw" style="background:#6250d6"></i>REM</span><span><i class="sw" style="background:#eb6834"></i>清醒</span></div>
<div class="cw" style="height:220px"><canvas id="c3" role="img" aria-label="睡眠阶段构成"></canvas></div>__I_STG__

<div class="sec">夜间 HRV（ms）</div><div class="cw" style="height:180px"><canvas id="c4" role="img" aria-label="HRV 趋势"></canvas></div>__I_HRV__
<div class="sec">静息心率与睡眠心率（bpm）</div>
<div class="lg"><span><i class="sw" style="background:#e34948"></i>静息心率（Fitbit 每日估算）</span><span><i class="sw" style="background:#2a78d6"></i>睡眠心率（非 REM 平均，虚线）</span></div>
<div class="cw" style="height:180px"><canvas id="c5" role="img" aria-label="静息心率与睡眠心率趋势"></canvas></div>__I_RHR__
<div class="sec">夜间呼吸频率（次/分）</div><div class="cw" style="height:160px"><canvas id="c6" role="img" aria-label="呼吸频率"></canvas></div>__I_RR__
<div class="sec">夜间体温偏差（°C）</div>
<div class="lg"><span><i class="sw" style="background:#e34948"></i>高于平常值</span><span><i class="sw" style="background:#2a78d6"></i>低于平常值</span></div>
<div class="cw" style="height:170px"><canvas id="c7" role="img" aria-label="体温偏差"></canvas></div>__I_TMP__
<div class="sec">今天的累计步数</div>
<div class="cw" style="height:180px"><canvas id="c9" role="img" aria-label="今天累计步数与一万步目标"></canvas></div>__I_TODAY__
<div class="sec">每日步数</div>
<div class="lg"><span><i class="sw" style="background:#1baf7a"></i>≥ 10,000（你的目标）</span><span><i class="sw" style="background:#b4b2a9"></i>&lt; 10,000</span><span>虚线 = 10,000 / 8,000</span></div>
<div class="cw" style="height:220px"><canvas id="c8" role="img" aria-label="每日步数"></canvas></div>__I_STP__
<div class="sec">心肺耐力（VO2 max）</div>__VO2__
<div class="cw" id="vo2w" style="height:160px"><canvas id="c10" role="img" aria-label="VO2 max 趋势"></canvas></div>__I_VO2__
<p class="src">__SOURCES__</p>
</main>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<script>
const D=__DATA__;
const N=D.n,L=N.map(n=>n.date.slice(5).replace('-','/')),md=s=>s.slice(5).replace('-','/');
const dark=matchMedia('(prefers-color-scheme: dark)').matches,grid=dark?'#2c2c2a':'#e1e0d9',tick='#898781',ink=dark?'#c3c2b7':'#52514e';
const SC=['#eb6834','#6250d6','#85B7EB','#2a78d6'],SN=['清醒','REM','浅睡','深睡'];
const HAS=typeof Chart!=='undefined';if(HAS){Chart.defaults.font.size=11;Chart.defaults.color=tick;}
const base=(e={})=>({responsive:true,maintainAspectRatio:false,animation:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{maxRotation:0,autoSkip:true,maxTicksLimit:7}},y:Object.assign({grid:{color:grid},border:{display:false}},e.y||{})},...(e.o||{})});
const ref=(v,n)=>({type:'line',data:Array(n).fill(v),borderColor:'#898781',borderDash:[4,4],borderWidth:1.5,pointRadius:0,fill:false});
const fd=m=>{m=Math.round(m);return m>=60?Math.floor(m/60)+'小时'+(m%60)+'分钟':m+'分钟'};
const clk=m=>{m=((m%1440)+1440)%1440;return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0')};
const sel=document.getElementById('nsel');
N.forEach((n,i)=>{const o=document.createElement('option');o.value=i;o.textContent=md(n.date)+'  ('+n.bed+' → '+n.up+')';sel.appendChild(o)});
function hyp(i){const n=N[i];if(!n)return;const segs=n.stages;if(!segs.length)return;
 const T=segs[segs.length-1][1],X0=44,W=290,Y0=8,RH=26,xf=m=>X0+W*m/T,yf=s=>Y0+s*RH;let h='',p='';
 SN.forEach((nm,k)=>{h+=`<text x="38" y="${yf(k)+RH/2+4}" text-anchor="end" style="font-size:11px;fill:${ink}">${nm}</text><line x1="${X0}" x2="${X0+W}" y1="${yf(k)+RH}" y2="${yf(k)+RH}" stroke="${grid}" stroke-width="0.5"/>`});
 segs.forEach(([a,b,s])=>{if(b<=a)return;h+=`<rect x="${xf(a).toFixed(1)}" y="${yf(s)+4}" width="${Math.max(xf(b)-xf(a),0.8).toFixed(1)}" height="${RH-8}" rx="2" fill="${SC[s]}"/>`;p+=(p?'L':'M')+xf(a).toFixed(1)+' '+(yf(s)+RH/2)+'L'+xf(b).toFixed(1)+' '+(yf(s)+RH/2)});
 h+=`<path d="${p}" fill="none" stroke="${ink}" stroke-width="0.6" opacity="0.6"/>`;
 for(let m=0;m<=T;m+=120)h+=`<text x="${xf(m).toFixed(1)}" y="${Y0+4*RH+14}" text-anchor="middle" style="font-size:10px;fill:${tick}">${clk(n.bed_min+m)}</text>`;
 document.getElementById('hyp').innerHTML=h;
 const tot=[0,0,0,0];segs.forEach(([a,b,s])=>{if(b>a)tot[s]+=b-a});const all=tot.reduce((x,y)=>x+y,0)||1;
 document.getElementById('hlg').innerHTML=SN.map((nm,k)=>`<span><i class="sw" style="background:${SC[k]}"></i>${nm} ${Math.round(100*tot[k]/all)}% · ${fd(tot[k])}</span>`).join('');
 const last=T-n.tail,wk=segs.filter(([a,b,s])=>s===0&&a>=segs[0][1]&&b<=last&&b-a>=5);
 const dA=segs.filter(x=>x[2]===3).reduce((t,[a,b])=>t+b-a,0),dH=segs.filter(x=>x[2]===3).reduce((t,[a,b])=>t+Math.max(0,Math.min(b,T/2)-a),0);
 let t=`<p><span class="tg fact">这一晚</span>睡着 ${fd(n.tst_min)}，效率 ${n.eff}%，睡眠分数 ${n.score??'—'}。深睡 ${fd(n.deep)}，其中 ${dA?Math.round(100*dH/dA):0}% 在前半夜。`;
 t+=wk.length?` 半夜醒来超过 5 分钟 ${wk.length} 次（${wk.map(([a,b])=>clk(n.bed_min+a)+' 起 '+fd(b-a)).join('、')}）。`:' 半夜没有超过 5 分钟的清醒。';
 if(n.tail>=20)t+=` 最后一次醒来是 ${clk(n.bed_min+last)}，之后在床上躺了 ${fd(n.tail)}。`;
 document.getElementById('hins').innerHTML=t+'</p>';}
sel.addEventListener('change',e=>hyp(+e.target.value));sel.value=N.length-1;hyp(N.length-1);
if(!HAS){document.querySelectorAll('.cw').forEach(e=>{e.outerHTML='<p class="note">趋势图没有加载出来（图表库需要联网），刷新一下试试。</p>'})}else{
const hr=s=>{const[h,m]=s.split(':').map(Number);let v=h+m/60;if(v<12)v+=24;return v},wkend=d=>[0,6].includes(new Date(d+'T12:00:00').getDay());
new Chart(c1,{data:{labels:L,datasets:[{type:'bar',data:N.map(n=>n.tst_h),backgroundColor:N.map(n=>n.tst_h>=7?'#2a78d6':'#eb6834'),borderRadius:4,maxBarThickness:14},ref(7,N.length)]},options:base({y:{min:3,max:10,ticks:{callback:v=>v+'小时'}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.datasetIndex?'7小时':fd(N[c.dataIndex].tst_min)}}}}})});
new Chart(c2,{type:'bar',data:{labels:L,datasets:[{data:N.map(n=>[hr(n.bed),hr(n.up)]),backgroundColor:N.map(n=>wkend(n.date)?'#eb6834':'#6250d6'),borderRadius:4,maxBarThickness:14,borderSkipped:false}]},options:base({y:{reverse:true,min:20,max:36,ticks:{stepSize:2,callback:v=>String(Math.floor(v%24)).padStart(2,'0')+':00'}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>N[c.dataIndex].bed+' → '+N[c.dataIndex].up}}}}})});
const st=(k,c,lb)=>({label:lb,data:N.map(n=>n[k]),backgroundColor:c,borderColor:dark?'#151515':'#fcfcfb',borderWidth:1,maxBarThickness:14});
new Chart(c3,{type:'bar',data:{labels:L,datasets:[st('deep','#2a78d6','深睡'),st('light','#85B7EB','浅睡'),st('rem','#6250d6','REM'),st('awake','#eb6834','清醒')]},options:base({o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.dataset.label+' '+fd(c.raw)}}},scales:{x:{stacked:true,grid:{display:false},ticks:{maxRotation:0,maxTicksLimit:7}},y:{stacked:true,grid:{color:grid},border:{display:false},ticks:{callback:v=>v>=60&&v%60===0?(v/60)+'小时':v+'分钟'}}}}})});
const line=(id,ser,color)=>new Chart(id,{type:'line',data:{labels:ser.map(d=>md(d[0])),datasets:[{data:ser.map(d=>d[1]),borderColor:color,backgroundColor:color+'1a',fill:true,borderWidth:2,pointRadius:3,pointBackgroundColor:color,tension:0.25}]},options:base({})});
line(c4,D.series.hrv,'#1baf7a');line(c6,D.series.rr,'#6250d6');
{const R=D.series.rhr,M=new Map((D.series.nrem||[]).map(d=>[d[0],d[1]])),ds=[...new Set([...R.map(d=>d[0]),...M.keys()])].sort(),RM=new Map(R.map(d=>[d[0],d[1]]));
 new Chart(c5,{type:'line',data:{labels:ds.map(md),datasets:[{label:'静息心率（Fitbit 每日估算）',data:ds.map(d=>RM.get(d)??null),borderColor:'#e34948',borderWidth:2,pointRadius:3,pointBackgroundColor:'#e34948',tension:0.25,spanGaps:true},{label:'睡眠心率（非 REM 平均）',data:ds.map(d=>M.get(d)??null),borderColor:'#2a78d6',borderDash:[5,4],borderWidth:2,pointRadius:3,pointStyle:'rectRot',pointBackgroundColor:'#2a78d6',tension:0.25,spanGaps:true}]},options:base({o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.dataset.label+' '+c.raw+' bpm'}}}}})});}
const T=D.series.temp;new Chart(c7,{data:{labels:T.map(d=>md(d[0])),datasets:[{type:'bar',data:T.map(d=>d[1]),backgroundColor:T.map(d=>d[1]>=0?'#e34948':'#2a78d6'),borderRadius:4,maxBarThickness:14},ref(0.7,T.length),ref(-0.7,T.length)]},options:base({y:{suggestedMin:-1.5,suggestedMax:1.5,ticks:{callback:v=>(v>0?'+':'')+v+'°'}}})});
const S=D.series.steps;new Chart(c8,{data:{labels:S.map(d=>md(d[0])),datasets:[{type:'bar',data:S.map(d=>d[1]),backgroundColor:S.map(d=>d[1]>=10000?'#1baf7a':'#b4b2a9'),borderRadius:3,maxBarThickness:10},ref(10000,S.length),ref(8000,S.length)]},options:base({y:{min:0,ticks:{callback:v=>v>=1000?(v/1000)+'k':v}}})});
{const C=D.today.cumulative||[];if(C.length){new Chart(c9,{data:{labels:C.map(d=>d[0]),datasets:[{type:'line',data:C.map(d=>d[1]),borderColor:'#1baf7a',backgroundColor:'#1baf7a1a',fill:true,borderWidth:2,pointRadius:0,tension:0.2},ref(D.today.goal,C.length)]},options:base({y:{min:0,suggestedMax:D.today.goal*1.05,ticks:{callback:v=>v>=1000?(v/1000)+'k':v}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.datasetIndex?'目标 10,000 步':c.raw.toLocaleString()+' 步'}}}}})})}else{c9.parentElement.outerHTML='<p class="note">今天还没有步数数据。</p>'}}
{const V=D.series.vo2||[];if(V.length){line(c10,V,'#6250d6')}else{document.getElementById('vo2w').remove()}}
}
</script></body></html>"""
