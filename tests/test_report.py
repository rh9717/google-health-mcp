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
