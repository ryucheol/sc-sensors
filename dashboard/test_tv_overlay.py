#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tv_overlay.build_message 테스트. 실행: cd dashboard && python3 -m unittest test_tv_overlay"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import tv_overlay as o

N = 1_800_000_000


def L(f, a, out, age=60, hum=30.6):
    ms = (N - age) * 1000
    return {"내부1층": {"temp": f, "hum": hum, "time_ms": ms}, "다락": {"temp": a, "time_ms": ms}, "바닥외부": {"temp": out, "time_ms": ms}}


class Msg(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(o.build_message(L(23.3, 24.3, -6.6), N, {"rate": 0.7, "minutes": 30, "full": True}),
                         "1층 23.3° 31% (↗ +0.7°/h)  ·  다락 24.3°  ·  바깥 −6.6°")

    def test_calc_and_unknown(self):
        self.assertIn("(🔥 ≈+2.0°/h)", o.build_message(L(20.0, 22.0, -7.0), N, {"calc": True, "phase": "heat", "left": 3, "main": True}))
        self.assertIn("(--)", o.build_message(L(20.0, 22.0, -7.0), N, None))

    def test_stale(self):
        self.assertIn("1층 --° --%", o.build_message(L(23.3, 24.3, -6.6, age=3600), N, None))


class Hide(unittest.TestCase):
    def test_hide_only_when_dashboard_cast_in_front(self):
        M = "com.google.android.apps.mediashell"
        self.assertEqual(o.hide_for_dashboard(True, M), (True, True))
        self.assertEqual(o.hide_for_dashboard(True, M, "--clock --chime 30"), (True, True))    # 시계 화면 온도는 페이지 안 상자
        self.assertEqual(o.hide_for_dashboard(True, "com.google.android.youtube.tv"), (False, False))
        self.assertEqual(o.hide_for_dashboard(False, M), (False, False))
        self.assertEqual(o.hide_for_dashboard(True, None), (False, False))     # adb 실패 → 보임



class Clock(unittest.TestCase):
    def test_only_on_change(self):
        c = dict(o.DEFAULT, clock_visibility=80)
        self.assertEqual(o.clock_change(True, {}, c), 0)
        self.assertEqual(o.clock_change(True, {"clock_hidden": True}, c), 0)     # 숨길 땐 매번
        self.assertEqual(o.clock_change(False, {"clock_hidden": True}, c), 80)
        self.assertIsNone(o.clock_change(False, {}, c))


if __name__ == "__main__":
    unittest.main()
