#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tv_overlay.build_message 테스트. 실행: cd dashboard && python3 -m unittest test_tv_overlay"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import tv_overlay as o

N = 1_800_000_000


def L(f, a, out, age=60):
    ms = (N - age) * 1000
    return {"내부1층": {"temp": f, "time_ms": ms}, "다락": {"temp": a, "time_ms": ms}, "바닥외부": {"temp": out, "time_ms": ms}}


class Msg(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(o.build_message(L(23.3, 24.3, -6.6), N, 0.4), "1층 23.3° (+0.4°C/h)  ·  다락 24.3°")

    def test_falling_and_unknown_rate(self):
        self.assertIn("(−1.2°C/h)", o.build_message(L(20.0, 22.0, -7.0), N, -1.2))
        self.assertIn("(--)", o.build_message(L(20.0, 22.0, -7.0), N, None))

    def test_stale(self):
        self.assertIn("1층 --°", o.build_message(L(23.3, 24.3, -6.6, age=3600), N, 0.0))


class Hide(unittest.TestCase):
    def test_hide_only_when_dashboard_cast_in_front(self):
        self.assertTrue(o.hide_for_dashboard(True, "com.google.android.apps.mediashell"))
        self.assertFalse(o.hide_for_dashboard(True, "com.google.android.youtube.tv"))
        self.assertFalse(o.hide_for_dashboard(False, "com.google.android.apps.mediashell"))
        self.assertFalse(o.hide_for_dashboard(True, None))     # adb 실패 → 보임


if __name__ == "__main__":
    unittest.main()
