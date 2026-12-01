"""HTML report page. The layout, colours and the "怎么看" texts are fixed here, so every
report looks the same; the "数据" sentences are generated from the numbers in metrics.py."""
from __future__ import annotations

import datetime as dt
import html
import json

from . import facts as facts_mod
from .metrics import fmt_dur

WEEKDAY = "一二三四五六日"


def _f(x, nd=1, unit=""):
    return "—" if x is None else f"{x:.{nd}f}{unit}" if isinstance(x, float) else f"{x}{unit}"


def _md(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.month}/{d.day}"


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


TODAY_TAG = {"today": "今天", "steps": "最近一天", "vo2": "最新", "hr3": "昨晚"}


SRC_BADGE = {"ai": "AI 洞察 · 已审核", "template": "规则模板", "stale": "数据在 AI 洞察生成后有更新，先显示规则模板"}


def pick_insights(fx: dict, ai: dict | None) -> dict[str, tuple[dict, str]]:
    """For each section: the parts to show and where they came from. An AI section is
    used only while that section's facts are unchanged since it was written."""
    out = {}
    ai_secs = dict((ai or {}).get("sections") or {})
    if (ai or {}).get("top"):
        ai_secs["top"] = ai["top"]
    versions = (ai or {}).get("section_versions") or {}
    for key, sec in fx["sections"].items():
        if key in ai_secs and versions.get(key) == sec["version"]:
            out[key] = (ai_secs[key], "ai")
        elif key in ai_secs:
            out[key] = (sec["template"], "stale")
        else:
            out[key] = (sec["template"], "template")
    return out


def _card(key: str, chosen: dict) -> str:
    """怎么看 (collapsed) + 昨晚/今天 · 趋势 · 留意 + optional 详细 (collapsed) + source."""
    parts, src = chosen[key]
    rows = f'<details><summary><span class="tg how">怎么看</span>点开看这张图怎么读</summary><p>{html.escape(HOW[key])}</p></details>'
    for k, tag, cls in (("today", TODAY_TAG.get(key, "昨晚"), "fact"), ("trend", "趋势", "trend"), ("watch", "留意", "watch")):
        if parts.get(k):
            rows += f'<p><span class="tg {cls}">{tag}</span>{html.escape(parts[k])}</p>'
    if parts.get("detail"):
        rows += f'<details class="more"><summary>详细分析</summary><p>{html.escape(parts["detail"])}</p></details>'
    rows += f'<div class="src-tag {src}">{SRC_BADGE[src]}</div>'
    return f'<div class="ins">{rows}</div>'


def _top(rep: dict, chosen: dict) -> str:
    parts, src = chosen["top"]
    if src != "ai":
        ch = rep.get("changes") or {}
        lines = ([f"新出现：{c['label']}（{c['detail']}）" for c in ch.get("new", [])]
                 + [f"已恢复：{c['label']}" for c in ch.get("resolved", [])]
                 + [f"持续中：{c['label']}（第 {c['days']} 天）" for c in ch.get("persisting", [])])
        parts = {"summary": "；".join(lines) + "。" if lines else "和最近一样，没有新变化。"}
    body = f'<p>{html.escape(parts.get("summary", ""))}</p>'
    if parts.get("detail"):
        body += f'<details class="more"><summary>详细分析</summary><p>{html.escape(parts["detail"])}</p></details>'
    return f'<div class="top"><div class="top-h">今日重点</div>{body}<div class="src-tag {src}">{SRC_BADGE[src]}</div></div>'


def render_html(rep: dict, ai: dict | None = None) -> str:
    """ai: today's stored AI insights (written via save_insights), or None."""
    fx = facts_mod.build(rep)
    ins = pick_insights(fx, ai)
    if ai and ai.get("saved_at"):
        t = dt.datetime.fromisoformat(ai["saved_at"])
        n_ai = sum(src == "ai" for _, src in ins.values())
        who = ""
        if ai.get("writer_model"):
            who = f"；{ai['writer_model']} 撰写" + (f"，{ai['reviewer_model']} 审核" if ai.get("reviewer_model") else "")
        ai_line = f"AI 洞察更新于 {t:%H:%M}（{n_ai}/{len(ins)} 段由 AI 撰写并通过审核，其余为规则模板{who}）"
    else:
        ai_line = "今天的 AI 洞察还没有生成，下面暂时显示规则模板"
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
    alert = (rep.get("illness") or {}).get("level", 0) >= 2
    data = json.dumps({"n": [{k: r[k] for k in ("date", "bed", "up", "bed_min", "tst_h", "tst_min", "eff", "awake", "deep", "rem",
                                                 "light", "tail", "stages", "hrv", "rhr")} | {"score": r["score"]["overall"]}
                             for r in rep["nights"]], "series": rep["series"], "today": td}, ensure_ascii=False).replace("</", "<\\/")
    return (TEMPLATE.replace("__HEAD__", html.escape(head))
            .replace("__COVER__", html.escape(f"统计最近 {rep['window_days']} 天 · {rep['coverage']['nights']} 晚有睡眠记录 · 数字和图表打开时实时生成 · 趋势图可左右滑动看更早的数据"))
            .replace("__AILINE__", html.escape(ai_line)).replace("__TOP__", _top(rep, ins))
            .replace("__KPIS__", kpi_html).replace("__FLAGS__", flags).replace("__ALERT__", " alert" if alert else "").replace("__HR3__", hr3_html)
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
.sx{overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:thin}
.trend{background:#eeedfe;color:#3c3489}.watch{background:var(--warn-bg);color:var(--warn)}
@media (prefers-color-scheme:dark){.trend{background:#3c3489;color:#cecbf6}}
details summary{cursor:pointer;color:var(--muted);list-style:none;margin-bottom:4px}details summary::-webkit-details-marker{display:none}
.flags.alert{background:#fcebeb;color:#791f1f;border:1px solid #e24b4a}
@media (prefers-color-scheme:dark){.flags.alert{background:#501313;color:#f7c1c1}}
.ailine{font-size:12px;color:var(--muted);margin:10px 0 0}
.top{border:0.5px solid var(--line);border-radius:12px;padding:10px 14px;margin-top:10px;font-size:14px}.top p{margin:4px 0}
.top-h{font-size:13px;font-weight:500;color:var(--ink2)}
.src-tag{font-size:11px;color:var(--muted);margin-top:6px}.src-tag.stale{color:var(--warn)}
details.more summary{font-size:12px;color:var(--acc);margin-top:4px}
.flags{background:var(--warn-bg);color:var(--warn);border-radius:12px;padding:10px 14px;margin-top:12px;font-size:13px}.flags p{margin:0}
select{font:inherit;padding:6px 8px;border-radius:8px;border:0.5px solid var(--line);background:var(--card);color:var(--ink);flex:1}
.src{font-size:11px;color:var(--muted);margin-top:32px}
</style></head><body><main>
<h1>每日健康报告 · __HEAD__</h1><div class="cover">__COVER__</div>
<div class="grid">__KPIS__</div>
<div class="ailine">__AILINE__</div>
<div class="flags__ALERT__">__FLAGS__</div>
__TOP__

<div class="sec">昨晚心率</div>
<div class="grid3">__HR3__</div>__I_HR3__

<div class="sec">睡眠分期图（hypnogram）</div>
<div style="display:flex;align-items:center;gap:8px"><label for="nsel" style="font-size:13px;color:var(--ink2)">起床日期</label><select id="nsel"></select></div>
<svg id="hyp" viewBox="0 0 340 150" width="100%" role="img" aria-label="所选夜晚的睡眠分期阶梯图"></svg>
<div class="lg" id="hlg"></div>
__I_HYP__<div class="ins" id="hins"></div>

<div class="sec">每晚睡眠时长</div>
<div class="lg"><span><i class="sw" style="background:#2a78d6"></i>≥ 7 小时</span><span><i class="sw" style="background:#eb6834"></i>&lt; 7 小时</span><span>虚线 = 7 小时</span></div>
<div class="sx"><div class="cw" style="height:200px"><canvas id="c1" role="img" aria-label="每晚睡眠时长"></canvas></div></div>__I_DUR__

<div class="sec">作息窗口（入睡 → 起床）</div>
<div class="lg"><span><i class="sw" style="background:#6250d6"></i>工作日</span><span><i class="sw" style="background:#eb6834"></i>周末</span></div>
<div class="sx"><div class="cw" style="height:220px"><canvas id="c2" role="img" aria-label="作息窗口"></canvas></div></div>__I_WIN__

<div class="sec">睡眠阶段构成（分钟）</div>
<div class="lg"><span><i class="sw" style="background:#2a78d6"></i>深睡</span><span><i class="sw" style="background:#85B7EB"></i>浅睡</span><span><i class="sw" style="background:#6250d6"></i>REM</span><span><i class="sw" style="background:#eb6834"></i>清醒</span></div>
<div class="sx"><div class="cw" style="height:220px"><canvas id="c3" role="img" aria-label="睡眠阶段构成"></canvas></div></div>__I_STG__

<div class="sec">夜间 HRV（ms）</div><div class="sx"><div class="cw" style="height:180px"><canvas id="c4" role="img" aria-label="HRV 趋势"></canvas></div></div>__I_HRV__
<div class="sec">静息心率与睡眠心率（bpm）</div>
<div class="lg"><span><i class="sw" style="background:#e34948"></i>静息心率（Fitbit 每日估算）</span><span><i class="sw" style="background:#2a78d6"></i>睡眠心率（非 REM 平均，虚线）</span></div>
<div class="sx"><div class="cw" style="height:180px"><canvas id="c5" role="img" aria-label="静息心率与睡眠心率趋势"></canvas></div></div>__I_RHR__
<div class="sec">夜间呼吸频率（次/分）</div><div class="sx"><div class="cw" style="height:160px"><canvas id="c6" role="img" aria-label="呼吸频率"></canvas></div></div>__I_RR__
<div class="sec">夜间体温偏差（°C）</div>
<div class="lg"><span><i class="sw" style="background:#e34948"></i>高于平常值</span><span><i class="sw" style="background:#2a78d6"></i>低于平常值</span></div>
<div class="sx"><div class="cw" style="height:170px"><canvas id="c7" role="img" aria-label="体温偏差"></canvas></div></div>__I_TMP__
<div class="sec">今天的累计步数</div>
<div class="cw" style="height:180px"><canvas id="c9" role="img" aria-label="今天累计步数与一万步目标"></canvas></div>__I_TODAY__
<div class="sec">每日步数</div>
<div class="lg"><span><i class="sw" style="background:#1baf7a"></i>≥ 10,000（你的目标）</span><span><i class="sw" style="background:#b4b2a9"></i>&lt; 10,000</span><span>虚线 = 10,000 / 8,000</span></div>
<div class="sx"><div class="cw" style="height:220px"><canvas id="c8" role="img" aria-label="每日步数"></canvas></div></div>__I_STP__
<div class="sec">心肺耐力（VO2 max）</div>__VO2__
<div class="sx"><div class="cw" id="vo2w" style="height:160px"><canvas id="c10" role="img" aria-label="VO2 max 趋势"></canvas></div></div>__I_VO2__
<p class="src">__SOURCES__</p>
</main>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<script>
const D=__DATA__;
const N=D.n,L=N.map(n=>n.date.slice(5).replace('-','/')),md=s=>s.slice(5).replace('-','/');
const dark=matchMedia('(prefers-color-scheme: dark)').matches,grid=dark?'#2c2c2a':'#e1e0d9',tick='#898781',ink=dark?'#c3c2b7':'#52514e';
const SC=['#eb6834','#6250d6','#85B7EB','#2a78d6'],SN=['清醒','REM','浅睡','深睡'];
const HAS=typeof Chart!=='undefined';if(HAS){Chart.defaults.font.size=11;Chart.defaults.color=tick;}
const base=(e={})=>({responsive:true,maintainAspectRatio:false,animation:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{maxRotation:0,autoSkip:true}},y:Object.assign({grid:{color:grid},border:{display:false}},e.y||{})},...(e.o||{})});
const PX=26,fit=(c,n)=>{const w=c.parentElement,b=w.parentElement;if(b&&b.classList.contains('sx'))w.style.width=Math.max(b.clientWidth,n*PX)+'px'};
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
fit(c1,N.length);new Chart(c1,{data:{labels:L,datasets:[{type:'bar',data:N.map(n=>n.tst_h),backgroundColor:N.map(n=>n.tst_h>=7?'#2a78d6':'#eb6834'),borderRadius:4,maxBarThickness:14},ref(7,N.length)]},options:base({y:{min:3,max:10,ticks:{callback:v=>v+'小时'}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.datasetIndex?'7小时':fd(N[c.dataIndex].tst_min)}}}}})});
fit(c2,N.length);new Chart(c2,{type:'bar',data:{labels:L,datasets:[{data:N.map(n=>[hr(n.bed),hr(n.up)]),backgroundColor:N.map(n=>wkend(n.date)?'#eb6834':'#6250d6'),borderRadius:4,maxBarThickness:14,borderSkipped:false}]},options:base({y:{reverse:true,min:20,max:36,ticks:{stepSize:2,callback:v=>String(Math.floor(v%24)).padStart(2,'0')+':00'}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>N[c.dataIndex].bed+' → '+N[c.dataIndex].up}}}}})});
const st=(k,c,lb)=>({label:lb,data:N.map(n=>n[k]),backgroundColor:c,borderColor:dark?'#151515':'#fcfcfb',borderWidth:1,maxBarThickness:14});
fit(c3,N.length);new Chart(c3,{type:'bar',data:{labels:L,datasets:[st('deep','#2a78d6','深睡'),st('light','#85B7EB','浅睡'),st('rem','#6250d6','REM'),st('awake','#eb6834','清醒')]},options:base({o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.dataset.label+' '+fd(c.raw)}}},scales:{x:{stacked:true,grid:{display:false},ticks:{maxRotation:0,maxTicksLimit:7}},y:{stacked:true,grid:{color:grid},border:{display:false},ticks:{callback:v=>v>=60&&v%60===0?(v/60)+'小时':v+'分钟'}}}}})});
const line=(id,ser,color)=>(fit(id,ser.length),new Chart(id,{type:'line',data:{labels:ser.map(d=>md(d[0])),datasets:[{data:ser.map(d=>d[1]),borderColor:color,backgroundColor:color+'1a',fill:true,borderWidth:2,pointRadius:3,pointBackgroundColor:color,tension:0.25}]},options:base({})}));
line(c4,D.series.hrv,'#1baf7a');line(c6,D.series.rr,'#6250d6');
{const R=D.series.rhr,M=new Map((D.series.nrem||[]).map(d=>[d[0],d[1]])),ds=[...new Set([...R.map(d=>d[0]),...M.keys()])].sort(),RM=new Map(R.map(d=>[d[0],d[1]]));
 fit(c5,ds.length);new Chart(c5,{type:'line',data:{labels:ds.map(md),datasets:[{label:'静息心率（Fitbit 每日估算）',data:ds.map(d=>RM.get(d)??null),borderColor:'#e34948',borderWidth:2,pointRadius:3,pointBackgroundColor:'#e34948',tension:0.25,spanGaps:true},{label:'睡眠心率（非 REM 平均）',data:ds.map(d=>M.get(d)??null),borderColor:'#2a78d6',borderDash:[5,4],borderWidth:2,pointRadius:3,pointStyle:'rectRot',pointBackgroundColor:'#2a78d6',tension:0.25,spanGaps:true}]},options:base({o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.dataset.label+' '+c.raw+' bpm'}}}}})});}
const T=D.series.temp;fit(c7,D.series.temp.length);new Chart(c7,{data:{labels:T.map(d=>md(d[0])),datasets:[{type:'bar',data:T.map(d=>d[1]),backgroundColor:T.map(d=>d[1]>=0?'#e34948':'#2a78d6'),borderRadius:4,maxBarThickness:14},ref(0.7,T.length),ref(-0.7,T.length)]},options:base({y:{suggestedMin:-1.5,suggestedMax:1.5,ticks:{callback:v=>(v>0?'+':'')+v+'°'}}})});
const S=D.series.steps;fit(c8,D.series.steps.length);new Chart(c8,{data:{labels:S.map(d=>md(d[0])),datasets:[{type:'bar',data:S.map(d=>d[1]),backgroundColor:S.map(d=>d[1]>=10000?'#1baf7a':'#b4b2a9'),borderRadius:3,maxBarThickness:10},ref(10000,S.length),ref(8000,S.length)]},options:base({y:{min:0,ticks:{callback:v=>v>=1000?(v/1000)+'k':v}}})});
{const C=D.today.cumulative||[];if(C.length){new Chart(c9,{data:{labels:C.map(d=>d[0]),datasets:[{type:'line',data:C.map(d=>d[1]),borderColor:'#1baf7a',backgroundColor:'#1baf7a1a',fill:true,borderWidth:2,pointRadius:0,tension:0.2},ref(D.today.goal,C.length)]},options:base({y:{min:0,suggestedMax:D.today.goal*1.05,ticks:{callback:v=>v>=1000?(v/1000)+'k':v}},o:{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>c.datasetIndex?'目标 10,000 步':c.raw.toLocaleString()+' 步'}}}}})})}else{c9.parentElement.outerHTML='<p class="note">今天还没有步数数据。</p>'}}
{const V=D.series.vo2||[];if(V.length){line(c10,V,'#6250d6')}else{document.getElementById('vo2w').parentElement.remove()}}
document.querySelectorAll('.sx').forEach(b=>{b.scrollLeft=b.scrollWidth});
}
</script></body></html>"""
