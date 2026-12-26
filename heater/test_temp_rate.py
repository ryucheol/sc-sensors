#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""temp_rate 테스트. 실행: cd heater && python3 -m unittest test_temp_rate"""
import os, sys, time, unittest, datetime
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import temp_rate as r

T0 = time.mktime(datetime.datetime(2026, 12, 26, 9, 0, 0).timetuple())


def line(ts, t1):
    return "%s,comfort,1,1800,224,%.1f,40,24,35,-6,60,%.1f,1,1" % (
        datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), t1, t1)


class Rate(unittest.TestCase):
    def test_slope(self):
        pts = [(T0 + 60 * i, 20 + 0.05 * i) for i in range(31)]   # 0.05°C/분 = 3°C/h
        self.assertAlmostEqual(r.slope_per_h(pts), 3.0, places=6)
        self.assertIsNone(r.slope_per_h([(T0, 1.0)]))

    def test_parse_window_and_stale(self):
        lines = ["ts,mode"] + [line(T0 + 60 * i, 20 + 0.02 * i) for i in range(60)]
        now = T0 + 60 * 59
        pts = r.parse_tail(lines, now, 30)
        self.assertEqual(len(pts), 31)
        self.assertEqual(r.parse_tail(lines, now + 600, 30), [])   # 마지막 기록이 10분 전 → 없음

    def test_floor_rate_file(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("ts,mode\n" + "\n".join(line(T0 + 60 * i, 23 - 0.01 * i) for i in range(40)) + "\n")
        try:
            self.assertAlmostEqual(r.floor_rate(T0 + 60 * 39, path=f.name, aux_path=f.name + ".none"), -0.6, delta=0.15)   # 기록이 0.1°C 단위
        finally:
            os.remove(f.name)

    def test_fmt(self):
        self.assertEqual(r.fmt_rate(1.24), "+1.2°C/h")
        self.assertEqual(r.fmt_rate(-0.4), "−0.4°C/h")
        self.assertEqual(r.fmt_rate(0.01), "±0.0°C/h")
        self.assertEqual(r.fmt_rate(None), "--")



class Reset(unittest.TestCase):
    def rows(self, n, relay_from=None, slope=0.02):
        return [(T0 + 60 * i, 1.0 if (relay_from is not None and i >= relay_from) else 0.0, 20 + slope * i) for i in range(n)]

    def test_full_window_when_no_change(self):
        i = r.rate_info(self.rows(40), [], T0 + 60 * 39)
        self.assertTrue(i["full"]); self.assertEqual(i["minutes"], 12); self.assertAlmostEqual(i["rate"], 1.2, places=2)

    def test_warmup_after_heater_on(self):
        i = r.rate_info(self.rows(40, relay_from=35), [], T0 + 60 * 39)
        self.assertTrue(i["calc"]); self.assertEqual(i["phase"], "heat"); self.assertEqual(i["left"], 4)
        self.assertEqual(r.fmt_info(i), "🔥 가열 시작 · 반응까지 약 4분")

    def test_rest_after_heater_off(self):
        rows = [(T0 + 60 * k, 1.0 if k < 36 else 0.0, 22 + 0.01 * k) for k in range(40)]
        i = r.rate_info(rows, [], T0 + 60 * 39)
        self.assertEqual(i["phase"], "rest"); self.assertEqual(r.fmt_info(i), "⏸ 히터 쉼 · 1층 먼저 식는 중")
        rows = [(T0 + 60 * k, 1.0 if k < 33 else 0.0, 22 + 0.01 * k) for k in range(40)]
        self.assertFalse(r.rate_info(rows, [], T0 + 60 * 39)["calc"])        # 꺼짐은 5분 뒤 숫자

    def test_restart_from_change(self):
        rows = [(T0 + 60 * k, 0.0 if k < 20 else 1.0, 20 - 0.05 * k if k < 20 else 19 + 0.04 * (k - 20)) for k in range(40)]
        i = r.rate_info(rows, [], T0 + 60 * 39)          # 바뀐 지 19분 → 최근 12분만(꺾임 앞쪽 제외)
        self.assertTrue(i["full"]); self.assertEqual(i["minutes"], 12); self.assertAlmostEqual(i["rate"], 2.4, places=2)
        i = r.rate_info(rows, [], T0 + 60 * 29)          # 바뀐 지 9분 → 바뀐 때부터
        self.assertFalse(i["full"]); self.assertEqual(i["minutes"], 9); self.assertAlmostEqual(i["rate"], 2.4, places=2)

    def test_turn_after_off(self):                       # 12-26 10:07~10:22: 꺼진 뒤 오르다 내림 → 최근 12분은 하락
        v = [24.0, 24.1, 24.1, 24.1, 24.1, 24.2, 24.2, 24.2, 24.2, 24.2, 24.1, 24.1, 24.1, 24.1, 24.1, 24.1, 24.1]
        rows = [(T0 + 60 * k, 1.0, 23.8) for k in range(20)] + [(T0 + 60 * (20 + k), 0.0, x) for k, x in enumerate(v)]
        self.assertLess(r.rate_info(rows, [], T0 + 60 * 36)["rate"], -0.3)   # 예전(꺼진 뒤 전체)은 ≈0

    def test_aux_change_counts(self):
        aux = [(T0 + 60 * k, 0.0 if k < 36 else 1.0) for k in range(40)]
        self.assertTrue(r.rate_info(self.rows(40), aux, T0 + 60 * 39)["calc"])

    def test_fmt_info(self):
        self.assertEqual(r.fmt_info({"rate": 0.7, "minutes": 30, "full": True}), "↗ +0.7°/h · +0.12°/10분")
        self.assertEqual(r.fmt_info({"rate": -4.6, "minutes": 14, "full": False}, short=True), "↘ −4.6°/h · −0.77°/10분")
        self.assertEqual(r.fmt_info({"rate": 0.02, "minutes": 30, "full": True}), "→ ±0.0°/h · ±0.00°/10분")
        self.assertEqual(r.fmt_info(None), "--")


if __name__ == "__main__":
    unittest.main()
