"""Offline tests for the daily report. Synthetic data only -- no real health data in the repo.
Run: python3 -m unittest discover -s tests"""
import asyncio
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from report import metrics  # noqa: E402
from report import insights  # noqa: E402
from report.render import render_html  # noqa: E402
from report.web import with_report  # noqa: E402

TZ = "39600s"  # UTC+11


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def night(wake: dt.date, bed_h: float, hours: float, stages=None) -> dict:
    """Synthetic sleep point: bed at bed_h (24.5 = 00:30 after midnight) the night before `wake`."""
    tz = dt.timezone(dt.timedelta(hours=11))
    start = dt.datetime.combine(wake - dt.timedelta(days=1), dt.time(0), tzinfo=tz) + dt.timedelta(hours=bed_h)
    end = start + dt.timedelta(hours=hours)
    if stages is None:   # wake 5 min, light, deep, rem, light, final awake 10 min
        total = int(hours * 60)
        stages = [("AWAKE", 0, 5), ("LIGHT", 5, 60), ("DEEP", 60, 150), ("REM", 150, 240),
                  ("LIGHT", 240, total - 10), ("AWAKE", total - 10, total)]
    st = [{"type": t, "startTime": _iso(start + dt.timedelta(minutes=a)), "startUtcOffset": TZ,
           "endTime": _iso(start + dt.timedelta(minutes=b)), "endUtcOffset": TZ} for t, a, b in stages]
    mins = {t: sum(b - a for tt, a, b in stages if tt == t) for t in ("AWAKE", "LIGHT", "DEEP", "REM")}
    asleep = mins["LIGHT"] + mins["DEEP"] + mins["REM"]
    return {"sleep": {
        "interval": {"startTime": _iso(start), "startUtcOffset": TZ, "endTime": _iso(end), "endUtcOffset": TZ},
        "type": "STAGES", "stages": st, "metadata": {"mainSleep": True},
        "summary": {"minutesInSleepPeriod": str(int(hours * 60)), "minutesAsleep": str(asleep),
                    "minutesAwake": str(mins["AWAKE"]),
                    "stagesSummary": [{"type": t, "minutes": str(m)} for t, m in mins.items()]}}}


def daily(wrapper, field, values: dict):
    return [{wrapper: {"date": {"year": d.year, "month": d.month, "day": d.day}, field: v}} for d, v in values.items()]


TODAY = dt.date(2026, 12, 14)  # a Monday
DAYS = [TODAY - dt.timedelta(days=i) for i in range(14, -1, -1)]


class SleepMetrics(unittest.TestCase):
    def test_sri_identical_days_is_100(self):
        nights = metrics.parse_nights([night(d, 23, 8) for d in DAYS])
        score, pairs = metrics.sri(nights)
        self.assertEqual((score, pairs), (100.0, 14))

    def test_sri_drops_when_schedule_shifts(self):
        # 23:00-06:00 vs 02:00-09:00 on alternate nights: the two schedules disagree on 6 of
        # every 24 hours, so mean |s(t) - s(t+24h)| = 0.25 and SRI = -100 + 200 * 0.75 = 50.
        pts = [night(d, 23 if i % 2 else 26, 7) for i, d in enumerate(DAYS)]
        score, _ = metrics.sri(metrics.parse_nights(pts))
        self.assertEqual(score, 50.0)

    def test_social_jetlag_two_hours(self):
        pts = [night(d, 25 if d.weekday() >= 5 else 23, 8) for d in DAYS]     # weekend +2 h
        sj = metrics.social_jetlag(metrics.parse_nights(pts))
        self.assertAlmostEqual(sj["sjl_h"], 2.0, places=2)

    def test_morning_tail_and_wakes(self):
        st = [("AWAKE", 0, 5), ("LIGHT", 5, 100), ("AWAKE", 100, 112), ("DEEP", 112, 300), ("AWAKE", 300, 360)]
        n = metrics.parse_nights([night(DAYS[-1], 23, 6, st)])[0]
        self.assertEqual(metrics.morning_tail(n), 60)
        self.assertEqual(metrics.midnight_wakes(n), [(100, 12)])

    def test_ow_sleep_score_runs(self):
        nights = metrics.parse_nights([night(d, 23, 8) for d in DAYS])
        sc = metrics.ow_sleep_score(nights, len(nights) - 1)
        self.assertTrue(0 <= sc["overall"] <= 100)
        self.assertTrue(sc["consistency_valid"])


class RecoveryMetrics(unittest.TestCase):
    def test_hrv_below_range(self):
        hrv = {TODAY - dt.timedelta(days=i): 40.0 + (i % 3) for i in range(7, 40)}
        hrv |= {TODAY - dt.timedelta(days=i): 25.0 for i in range(0, 7)}
        self.assertEqual(metrics.hrv_status(hrv, TODAY)["state"], "below")

    def test_hrv_needs_history(self):
        hrv = {TODAY - dt.timedelta(days=i): 30.0 for i in range(0, 7)}
        self.assertEqual(metrics.hrv_status(hrv, TODAY)["state"], "building_range")

    def test_resilience_stable_hrv_scores_high(self):
        hrv = {TODAY - dt.timedelta(days=i): 30.0 + (i % 2) for i in range(7)}
        self.assertGreaterEqual(metrics.resilience(hrv, TODAY)["score"], 95)


class ReportAndPage(unittest.TestCase):
    def raw(self):
        return {
            "sleep": [night(d, 23.5, 7.5) for d in DAYS],
            "hrv": daily("dailyHeartRateVariability", "averageHeartRateVariabilityMilliseconds", {d: 30.0 for d in DAYS}),
            "rhr": daily("dailyRestingHeartRate", "beatsPerMinute", {d: "62" for d in DAYS}),
            "rr": daily("dailyRespiratoryRate", "breathsPerMinute", {d: 14.0 for d in DAYS}),
            "temp": [{"dailySleepTemperatureDerivations": {"date": {"year": d.year, "month": d.month, "day": d.day},
                      "nightlyTemperatureCelsius": 34.0, "baselineTemperatureCelsius": 34.1}} for d in DAYS],
            "spo2": [],
            "steps": [{"civilStartTime": {"date": {"year": d.year, "month": d.month, "day": d.day}},
                       "steps": {"countSum": "9000"}} for d in DAYS],
        }

    def test_report_and_page(self):
        rep = metrics.build_report(self.raw(), TODAY, 14)
        self.assertEqual(rep["coverage"]["nights"], 14)
        self.assertTrue(rep["coverage"]["last_night_is_today"])
        self.assertEqual(rep["summary"]["steps_mean_carried"], 9000)
        page = render_html(rep)
        self.assertIn("每日健康报告", page)
        self.assertNotRegex(page, r"__[A-Z_]+__")          # every placeholder filled
        self.assertNotIn("</script><", page.split("const D=")[1].split(";\n")[0])
        json.dumps(rep, default=str)                          # serialisable for the tool

    def test_empty_data_does_not_crash(self):
        rep = metrics.build_report({}, TODAY, 30)
        self.assertIn("没有睡眠记录", rep["flags"][0])
        render_html(rep)


class DisplayRules(unittest.TestCase):
    """Rules the user set on 2026-12-01: durations as X小时Y分钟, three separate heart-rate
    numbers, 10,000-step goal with today's progress."""

    def test_fmt_dur(self):
        self.assertEqual(metrics.fmt_dur(8), "8分钟")
        self.assertEqual(metrics.fmt_dur(60), "1小时0分钟")
        self.assertEqual(metrics.fmt_dur(511), "8小时31分钟")
        self.assertEqual(metrics.fmt_dur(None), "—")

    def test_sleep_heart_rate_only_counts_sleep_window(self):
        n = metrics.parse_nights([night(TODAY, 23, 8)])[0]
        utc = lambda t: _iso(t)
        pts = [{"heartRate": {"sampleTime": {"physicalTime": utc(n["start"] + dt.timedelta(minutes=m))}, "beatsPerMinute": b}}
               for m, b in [(-30, "80"), (60, "58"), (200, "52"), (600, "90")]]
        hr = metrics.sleep_heart_rate(metrics.heart_rate_samples(pts), n["start"], n["end"])
        self.assertEqual((hr["min"], hr["avg"], hr["count"]), (52, 55.0, 2))

    def test_cumulative_steps(self):
        tl = [{"start": "2026-12-14 08:00", "steps": {"countSum": "1200"}},
              {"start": "2026-12-14 08:30", "steps": {"countSum": "800"}}]
        self.assertEqual(metrics.cumulative_steps(tl), [["08:00", 1200], ["08:30", 2000]])
        self.assertEqual(metrics.cumulative_steps(tl[::-1]), [["08:00", 1200], ["08:30", 2000]])   # API order is newest first

    def test_page_follows_display_rules(self):
        raw = ReportAndPage().raw()
        raw["hrv"] = [{"dailyHeartRateVariability": {"date": {"year": d.year, "month": d.month, "day": d.day},
                                                     "averageHeartRateVariabilityMilliseconds": 30.0,
                                                     "nonRemHeartRateBeatsPerMinute": "55"}} for d in DAYS]
        raw["sleep_hr"] = {"min": 49, "avg": 54.2, "count": 480}
        raw["timeline"] = [{"start": "2026-12-14 08:00", "steps": {"countSum": "3000"}}]
        rep = metrics.build_report(raw, TODAY, 14)
        self.assertEqual(rep["today"]["remaining"], 1000)
        page = render_html(rep)
        for text in ("7小时15分钟", "≥ 7 小时", "静息心率（Fitbit 每日估算）", "睡眠心率（非 REM 平均）", "55 bpm",
                     "睡眠最低心率", "49 bpm", "离 10,000 还差 1,000", "≥ 10,000（你的目标）"):
            self.assertIn(text, page)
        self.assertNotRegex(page, r"__[A-Z0-9_]+__")
        self.assertNotRegex(page.split("<script>")[0], r"\d h[；，。（）]")   # no "7.5 h" style durations


class IllnessAndSummaries(unittest.TestCase):
    def series(self, base, last, n=20):
        out = {TODAY - dt.timedelta(days=i): base + (0.5 if i % 2 else -0.5) for i in range(3, 3 + n)}
        out[TODAY] = last
        return out

    def test_two_signals_raise_level(self):
        ill = metrics.illness_check(self.series(62, 68), self.series(56, 57), self.series(35, 26),
                                    self.series(14, 15.5), {TODAY: 0.2}, TODAY)
        self.assertEqual({s["key"] for s in ill["signals"]}, {"rhr", "hrv", "rr"})
        self.assertEqual(ill["level"], 3)

    def test_normal_night_has_no_signal(self):
        ill = metrics.illness_check(self.series(62, 62.5), self.series(56, 56), self.series(35, 34),
                                    self.series(14, 14.2), {TODAY: 0.1}, TODAY)
        self.assertEqual(ill["level"], 0)
        self.assertEqual(len(ill["checked"]), 5)

    def test_short_baseline_is_not_checked(self):
        ill = metrics.illness_check(self.series(62, 80, n=3), {}, {}, {}, {}, TODAY)
        self.assertEqual((ill["level"], ill["checked"]), (0, []))

    def test_alert_flag_and_page(self):
        raw = ReportAndPage().raw()
        raw["rhr"] = daily("dailyRestingHeartRate", "beatsPerMinute",
                           {d: str(62 + (i % 2) - (0 if d != TODAY else -8)) for i, d in enumerate(DAYS)})
        raw["rr"] = daily("dailyRespiratoryRate", "breathsPerMinute",
                          {d: (14.0 + (i % 2) * 0.2 if d != TODAY else 16.0) for i, d in enumerate(DAYS)})
        rep = metrics.build_report(raw, TODAY, 14)
        self.assertGreaterEqual(rep["illness"]["level"], 2)
        self.assertTrue(rep["flags"][0].startswith("【可能的生病早期信号】"))
        self.assertIn('class="flags alert"', render_html(rep))

    def test_period_summaries(self):
        rep = metrics.build_report(ReportAndPage().raw(), TODAY, 14)
        wk = rep["periods"]["week"]
        self.assertEqual(wk["current"]["from"], "2026-12-14")          # TODAY is a Monday
        self.assertEqual(wk["previous"]["nights"], 7)
        self.assertEqual(wk["previous"]["steps_mean"], 9000)
        self.assertEqual(rep["periods"]["month"]["previous"]["from"], "2026-11-01")

    def test_every_chart_gets_three_part_insights(self):
        rep = metrics.build_report(ReportAndPage().raw(), TODAY, 14)
        ins = insights.build(rep)
        for key in ("duration", "window", "stages", "hrv", "rhr", "rr", "temp", "steps"):
            self.assertTrue(ins[key]["today"] and ins[key]["trend"] and ins[key]["watch"], key)
        page = render_html(rep)
        for tag in ("昨晚</span>", "趋势</span>", "留意</span>", 'class="sx"'):
            self.assertIn(tag, page)


class ReportRoute(unittest.TestCase):
    def call(self, path, method="GET", make=lambda: "<html>ok</html>"):
        async def inner(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"mcp"})
        app = with_report(inner, make)
        sent = []

        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": b""}
        asyncio.run(app({"type": "http", "path": path, "method": method}, receive, send))
        return sent[0]["status"], dict(sent[0]["headers"]), sent[1]["body"]

    def test_report_served_with_no_referrer(self):
        status, headers, body = self.call("/report")
        self.assertEqual((status, body), (200, b"<html>ok</html>"))
        self.assertEqual(headers[b"referrer-policy"], b"no-referrer")
        self.assertEqual(headers[b"cache-control"], b"no-store")

    def test_other_paths_go_to_mcp(self):
        self.assertEqual(self.call("/mcp")[2], b"mcp")

    def test_post_rejected(self):
        self.assertEqual(self.call("/report", "POST")[0], 405)

    def test_error_hides_details(self):
        def boom():
            raise RuntimeError("secret detail")
        status, _, body = self.call("/report", make=boom)
        self.assertEqual(status, 500)
        self.assertNotIn(b"secret detail", body)


if __name__ == "__main__":
    unittest.main()


class ServerChain(unittest.TestCase):
    """Import the real server with its network libraries stubbed, feed synthetic API
    responses into the fetch helpers, and run the report tools end to end."""

    @classmethod
    def setUpClass(cls):
        import types

        def mod(name, **attrs):
            m = types.ModuleType(name)
            m.__dict__.update(attrs)
            sys.modules.setdefault(name, m)

        class FastMCP:
            def __init__(self, *a, **k):
                pass

            def tool(self):
                return lambda f: f
        mod("httpx", Client=object)
        for name in ("google", "google.auth", "google.auth.transport", "google.oauth2", "mcp", "mcp.server"):
            mod(name)
        mod("google.auth.transport.requests", Request=object)
        mod("google.oauth2.credentials", Credentials=object)
        mod("mcp.server.fastmcp", FastMCP=FastMCP)
        mod("mcp.server.transport_security", TransportSecuritySettings=lambda **k: None)
        import google_health_mcp as srv
        cls.srv = srv
        raw = ReportAndPage().raw()
        by_type = {"sleep": raw["sleep"], "daily-heart-rate-variability": raw["hrv"],
                   "daily-resting-heart-rate": raw["rhr"], "daily-respiratory-rate": raw["rr"],
                   "daily-sleep-temperature-derivations": raw["temp"]}
        srv._points = lambda t, days: by_type.get(t, [])
        srv._daily_rollup = lambda t, a, b: raw["steps"] if t == "steps" else []
        srv._timeline = lambda t, a, b, w: [{"start": "2026-12-14 08:00", "steps": {"countSum": "500"}}]
        n = metrics.parse_nights(raw["sleep"])[-1]
        srv._heart_rate_between = lambda a, b: [
            {"heartRate": {"sampleTime": {"physicalTime": _iso(n["start"] + dt.timedelta(minutes=m))}, "beatsPerMinute": v}}
            for m, v in ((30, "58"), (200, "51"))]
        srv._today = lambda: TODAY
        srv._report_cache.clear()

    def test_insight_round_trip(self):
        fx = json.loads(self.srv.get_insight_facts())
        self.assertIn("writer_rules", fx)
        draft = {"data_version": fx["data_version"], "top": {"summary": "和最近一样，没有新变化。"},
                 "sections": {"duration": {"today": "昨晚睡了 7小时15分钟。"}, "hrv": {"today": "HRV 99.9 ms"}}}
        chk = json.loads(self.srv.check_insights(json.dumps(draft, ensure_ascii=False)))
        self.assertIn("hrv", chk["errors"])
        saved = json.loads(self.srv.save_insights(json.dumps(draft, ensure_ascii=False), "reviewer: ok"))
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["sections_saved"], ["duration", "top"])
        page = self.srv.report_page_html()
        self.assertIn("昨晚睡了 7小时15分钟。", page)
        got = json.loads(self.srv.get_insights())
        self.assertEqual(got["insights"]["review_notes"], "reviewer: ok")
        stale = json.loads(self.srv.save_insights(json.dumps(draft | {"data_version": "nope"})))
        self.assertFalse(stale["saved"])

    def test_tools_and_page(self):
        rep = json.loads(self.srv.get_daily_report(30))
        self.assertEqual(rep["sleep_hr"]["min"], 51)
        self.assertIn("watch", rep["insights"]["duration"])
        week = json.loads(self.srv.get_period_summary("week"))
        self.assertIn("previous_4_weeks_avg", week)
        self.assertIn("error", json.loads(self.srv.get_period_summary("year")))
        hr = json.loads(self.srv.get_sleep_heart_rate())
        self.assertEqual((hr["min"], hr["count"]), (51, 2))
        self.assertIn("睡眠最低心率", self.srv.report_page_html())


class AIInsights(unittest.TestCase):
    """Facts -> code checks -> save -> page, plus the change engine."""

    def rep(self, short_last=False):
        raw = ReportAndPage().raw()
        if short_last:   # last 3 nights only 5 h -> a new 'short sleep streak'
            raw["sleep"] = [night(d, 23.5, 5 if d > TODAY - dt.timedelta(days=3) else 7.5) for d in DAYS]
        return metrics.build_report(raw, TODAY, 14)

    def test_changes_new_and_persisting(self):
        from report import changes
        rep = self.rep(short_last=True)
        new = {c["key"] for c in rep["changes"]["new"]}
        self.assertIn("short_sleep_streak", new)
        base = self.rep()["changes"]          # 9,000 steps every day -> only the step streak persists
        self.assertEqual((base["new"], base["resolved"]), ([], []))
        self.assertEqual([c["key"] for c in base["persisting"]], ["steps_below_goal"])

    def test_streak_needs_consecutive_nights(self):
        from report import changes
        gap = [d for d in DAYS if d < TODAY - dt.timedelta(days=5) or d == TODAY]
        raw = ReportAndPage().raw()
        raw["sleep"] = [night(d, 23.5, 5) for d in gap]          # short nights, but with a 5-day hole
        rep = metrics.build_report(raw, TODAY, 14)
        keys = {c["key"] for c in rep["changes"]["new"] + rep["changes"]["persisting"] + rep["changes"]["resolved"]}
        self.assertNotIn("short_sleep_streak", keys)

    def test_facts_versions_follow_data(self):
        from report import facts
        a, b = facts.build(self.rep()), facts.build(self.rep(short_last=True))
        self.assertNotEqual(a["sections"]["duration"]["version"], b["sections"]["duration"]["version"])
        self.assertEqual(a["sections"]["steps"]["version"], b["sections"]["steps"]["version"])
        self.assertIn("7小时15分钟", " ".join(a["sections"]["duration"]["facts"]))

    def test_validate_numbers_length_wording(self):
        from report import facts, validate
        fx = facts.build(self.rep())
        good = {"data_version": fx["data_version"], "top": {"summary": "和最近一样，没有新变化。"},
                "sections": {"duration": {"today": "昨晚睡了 7小时15分钟，达到 7 小时目标。"}}}
        self.assertEqual(validate.check(good, fx), {"errors": {}, "ok": ["duration", "top"]})
        bad = {"data_version": fx["data_version"],
               "sections": {"duration": {"today": "昨晚睡了 9小时47分钟。"},
                            "hrv": {"watch": "你患有焦虑症。"},
                            "steps": {"trend": "很长" * 60}}}
        errs = validate.check(bad, fx)["errors"]
        self.assertIn("47", errs["duration"][0])
        self.assertIn("forbidden", errs["hrv"][0])
        self.assertIn("limit", errs["steps"][0])
        self.assertIn("_", validate.check({"data_version": "old"}, fx)["errors"])

    def test_page_uses_ai_only_while_facts_unchanged(self):
        from report import facts
        from report.render import pick_insights
        rep = self.rep()
        fx = facts.build(rep)
        ai = {"saved_at": "2026-12-14T08:31:00", "section_versions": {"duration": fx["sections"]["duration"]["version"],
                                                                       "steps": "outdated"},
              "sections": {"duration": {"today": "AI 写的时长洞察"}, "steps": {"today": "AI 写的步数"}}}
        chosen = pick_insights(fx, ai)
        self.assertEqual(chosen["duration"][1], "ai")
        self.assertEqual(chosen["steps"][1], "stale")
        self.assertEqual(chosen["hrv"][1], "template")
        page = render_html(rep, ai)
        self.assertIn("AI 写的时长洞察", page)
        self.assertNotIn("AI 写的步数", page)
        self.assertIn("AI 洞察更新于 08:31", page)
        self.assertIn("今日重点", page)

    def test_ai_text_is_escaped(self):
        from report import facts
        rep = self.rep()
        fx = facts.build(rep)
        ai = {"saved_at": "2026-12-14T08:31:00", "section_versions": {"duration": fx["sections"]["duration"]["version"]},
              "sections": {"duration": {"today": "<script>alert(1)</script>"}}}
        self.assertNotIn("<script>alert(1)", render_html(rep, ai))
