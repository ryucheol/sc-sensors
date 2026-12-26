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
            self.assertEqual(r.floor_rate(T0 + 60 * 39, path=f.name), -0.6)
        finally:
            os.remove(f.name)

    def test_fmt(self):
        self.assertEqual(r.fmt_rate(1.24), "+1.2°C/h")
        self.assertEqual(r.fmt_rate(-0.4), "−0.4°C/h")
        self.assertEqual(r.fmt_rate(0.01), "±0.0°C/h")
        self.assertEqual(r.fmt_rate(None), "--")


if __name__ == "__main__":
    unittest.main()
