# -*- coding: utf-8 -*-
"""여러 컴퓨터가 같은 시계를 갱신할 때의 겹침 방지·글꼴 테스트.  실행: cd smartclock && python3 -m unittest test_smartclock"""
import os, sys, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import smartclock_push as sp

NOW = datetime(2026, 11, 25, 21, 30)


def info(*names):
    return {"files": [{"name": n, "size": 1, "enabled": True} for n in names] + [{"name": "girl.jpg", "size": 1}]}


class Coordination(unittest.TestCase):
    def test_parse_names_old_and_new(self):
        f = sp.clock_files(info("sc_1125_2127_abcdef.jpg", "sc_1125_2100.jpg"), NOW)
        self.assertEqual([(n, h) for n, _, h in f], [("sc_1125_2127_abcdef.jpg", "abcdef"), ("sc_1125_2100.jpg", None)])
        self.assertEqual(f[0][1], datetime(2026, 11, 25, 21, 27))

    def test_year_rollover(self):
        f = sp.clock_files(info("sc_1231_2358_abcdef.jpg"), datetime(2027, 1, 1, 0, 1))
        self.assertEqual(f[0][1].year, 2026)

    def test_recent_upload_by_other_machine_skips(self):
        f = sp.clock_files(info("sc_1125_2127_abcdef.jpg"), NOW)
        self.assertIn("분 전", sp.skip_reason(f, "123456", NOW))

    def test_same_picture_skips_even_if_old(self):
        f = sp.clock_files(info("sc_1125_1900_123456.jpg"), NOW)
        self.assertIn("같은 그림", sp.skip_reason(f, "123456", NOW))

    def test_old_different_picture_uploads(self):
        f = sp.clock_files(info("sc_1125_2120_abcdef.jpg"), NOW)
        self.assertIsNone(sp.skip_reason(f, "123456", NOW))

    def test_unreachable_clock_is_quiet(self):
        state = sp.STATE.read_text(encoding="utf-8") if sp.STATE.exists() else None
        try:
            img = sp.render_text("시험", ["한글"])
            sp.push("127.0.0.1:9", img, force=True)   # 닫힌 포트 → 예외 없이 한 줄만
        finally:
            if state is None and sp.STATE.exists():
                sp.STATE.unlink()


class Fonts(unittest.TestCase):
    def test_korean_font_found(self):
        f = sp.font(20)
        self.assertGreater(f.getlength("농막"), 10)


class Backfill(unittest.TestCase):
    """꺼져 있던 동안의 그래프 빈 곳을 농막 Pi 기록으로 채우기."""
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.old, sp.HIST = sp.HIST, Path(self.tmp.name) / "hist.json"
        self.d = {"updated": NOW, "rooms": [("다락", 5.0, 50), ("1층", 4.0, 50), ("바깥", 1.0, 60)]}
        self.calls = 0

    def tearDown(self):
        sp.HIST = self.old
        self.tmp.cleanup()

    def series(self):
        self.calls += 1
        pts = [[(NOW - timedelta(minutes=5 * i)).isoformat(), 9.0] for i in range(288, 0, -1)]
        return {k: list(pts) for k in ("1층", "다락", "바깥")}

    def test_fills_gap_once_and_keeps_own_values(self):
        h = sp.local_hist(self.d, now=NOW, fetch=self.series)
        self.assertEqual(len(h["다락"]), 289)
        self.assertEqual(h["다락"][-1], (NOW, 5.0))
        sp.local_hist(self.d, now=NOW + timedelta(hours=2), fetch=self.series)   # 다시 비면 또 가져옴
        self.assertEqual(self.calls, 2)

    def test_no_fetch_without_gap(self):
        sp.local_hist(self.d, now=NOW, fetch=self.series)
        sp.local_hist(self.d, now=NOW + timedelta(minutes=5), fetch=self.series)
        self.assertEqual(self.calls, 1)
        self.assertFalse(sp.has_gap(self.series()["다락"], NOW))

    def test_failure_keeps_going_and_waits_an_hour(self):
        def bad():
            self.calls += 1
            raise OSError("닿지 않음")
        for m in (0, 5, 61):
            h = sp.local_hist(self.d, now=NOW + timedelta(minutes=m), fetch=bad)
        self.assertEqual(self.calls, 2)
        self.assertEqual(h["1층"], [(NOW, 4.0)])


class Weather(unittest.TestCase):
    """날씨 그림: 자료 고르기와 함께 올리기."""
    def status(self, now=NOW, temp=1.5, age_min=1):
        ms = lambda t: int(t.timestamp() * 1000)
        h0 = now.replace(minute=0)
        return {"sensors": {"바닥외부": {"temp": temp, "hum": 70, "time_ms": ms(now - timedelta(minutes=age_min))}},
                "forecast": {"base": (now - timedelta(hours=2)).strftime("%Y%m%d %H00"), "daily": {},
                             "hourly": [{"dt": (h0 + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M"), "tmp": float(i),
                                         "sky": 1, "pty": 0, "pop": 0, "reh": 50, "wsd": 1.0} for i in range(13)]}}

    def test_sources(self):
        import weather_screen as w
        st = self.status()
        d = w.parse(st, NOW)
        self.assertEqual((d["t"], d["src"], d["stale"]), (1.5, "실측", False))
        self.assertEqual([t.hour for t, _ in d["next"]], [0, 3, 6, 9])
        old = self.status(age_min=60)
        self.assertEqual(w.parse(old, NOW)["src"], "예보")
        old["kma_now"] = {"t": -2.0, "pty": 3, "ms": int(NOW.timestamp() * 1000)}
        d = w.parse(old, NOW)
        self.assertEqual((d["t"], d["src"], d["pty"], d["sky"]), (-2.0, "기상청", 3, 1))
        self.assertTrue(w.parse(st, NOW + timedelta(hours=8))["stale"])

    def test_same_outside_value_as_farm_screen(self):
        import weather_screen as w
        at = NOW - timedelta(minutes=3)
        d = w.parse(self.status(), NOW, (0.4, 77, at))
        self.assertEqual((d["t"], d["rh"], d["at"], d["src"]), (0.4, 77, at, "실측"))
        self.assertEqual(w.parse(self.status(), NOW, (0.4, 77, NOW - timedelta(hours=1)))["t"], 1.5)   # 오래된 값은 안 씀

    def test_render_with_missing_data(self):
        import weather_screen as w
        for st in ({}, {"forecast": {}, "sensors": {}}, self.status()):
            self.assertEqual(w.render(w.parse(st, NOW), NOW).size, (240, 240))

    def test_no_dashboard_means_farm_only(self):
        with self.cache():
            self.assertEqual(sp.weather_extras(url="http://127.0.0.1:9", now=NOW), [])

    def cache(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return mock.patch.object(sp, "WEATHER", Path(td.name) / "w.json")

    def test_kma_now_cached_and_optional(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "weather"))
        import kma_now as kma
        with tempfile.TemporaryDirectory() as td, mock.patch.object(sp, "KMA_NOW", Path(td) / "k.json"), \
                mock.patch.object(kma, "fetch", return_value={"t": 1.0}) as f, mock.patch.object(kma, "auth_key") as key:
            key.return_value = None
            self.assertIsNone(sp.kma_now(NOW))
            key.return_value = "x"
            for m in (0, 5, 14):
                self.assertEqual(sp.kma_now(NOW + timedelta(minutes=m)), {"t": 1.0})
            self.assertEqual(f.call_count, 1)
            f.side_effect = OSError("끊김")
            self.assertEqual(sp.kma_now(NOW + timedelta(minutes=20)), {"t": 1.0})

    def test_cabin_asked_once_per_half_hour_and_old_copy_kept(self):
        import io, json
        from unittest import mock
        body = json.dumps(dict(self.status(), series=[1])).encode()
        with self.cache(), mock.patch.object(sp.urllib.request, "urlopen", side_effect=lambda *a, **k: io.BytesIO(body)) as u:
            for m in (0, 5, 29):
                self.assertNotIn("series", sp.weather_status(now=NOW + timedelta(minutes=m)))
            self.assertEqual(u.call_count, 1)
            u.side_effect = OSError("끊김")
            self.assertIn("forecast", sp.weather_status(now=NOW + timedelta(minutes=31)))
            self.assertEqual(u.call_count, 2)

    def test_push_uploads_both_and_removes_old(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        ups, calls = [], []
        inf = dict(info("sc_1125_1900_123456.jpg", "sc_b_1125_1900_123456.jpg", "sc_w_1125_1900_123456.jpg"), total=10**6, used=0)
        img = sp.render_text("시험", ["가"])
        with tempfile.TemporaryDirectory() as td, mock.patch.object(sp, "STATE", Path(td) / "s.json"), \
                mock.patch.object(sp, "list_files", return_value=inf), \
                mock.patch.object(sp, "upload", side_effect=lambda h, n, b: ups.append(n)), \
                mock.patch.object(sp, "api", side_effect=lambda h, p, q=None: calls.append((p, q["name"]))):
            sp.push("x", img, force=True, extras=[("w", img)])
        self.assertEqual([n[:5] for n in ups[1:]], ["sc_w_"])
        self.assertEqual({n for p, n in calls if p == "/photo/delete"},
                         {"sc_1125_1900_123456.jpg", "sc_b_1125_1900_123456.jpg", "sc_w_1125_1900_123456.jpg"})
        self.assertEqual([n for p, n in calls if p == "/photo/toggle"], ups)


if __name__ == "__main__":
    unittest.main()
