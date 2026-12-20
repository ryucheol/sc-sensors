#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""플러그 연결 감시 테스트. 실행: cd notify && python3 -m unittest test_plug_watch"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import plug_watch as pw   # noqa: E402


class Decide(unittest.TestCase):
    def test_short_outage_is_quiet(self):
        st, msg = pw.decide("Fan", False, {}, 1000, 30)
        self.assertEqual(st["down_since"], 1000); self.assertIsNone(msg)
        st, msg = pw.decide("Fan", False, st, 1000 + 29 * 60, 30)
        self.assertIsNone(msg)                                   # 30분 전엔 조용
        st, msg = pw.decide("Fan", True, st, 1000 + 29 * 60, 30)
        self.assertIsNone(msg); self.assertIsNone(st["down_since"])   # 알림 전 복구 → 복구 알림도 없음

    def test_alert_once_then_recovery(self):
        st, _ = pw.decide("Fan", False, {}, 0, 30)
        st, msg = pw.decide("Fan", False, st, 30 * 60, 30, last="켬")
        self.assertIn("선풍기", msg); self.assertIn("켜진 채", msg); self.assertIn("30분", msg)
        st, msg = pw.decide("Fan", False, st, 3 * 3600, 30, last="켬")
        self.assertIsNone(msg)                                   # 한 번만
        st, msg = pw.decide("Fan", True, st, 3 * 3600 + 60, 30)
        self.assertIn("다시 연결", msg); self.assertIn("3시간 1분", msg)
        self.assertEqual(st, {"down_since": None, "alerted": False})

    def test_aux_message(self):
        st, _ = pw.decide("Secondary heater", False, {}, 0, 30)
        _, msg = pw.decide("Secondary heater", False, st, 3600, 30, last="끔")
        self.assertIn("보조 히터", msg); self.assertIn("동파", msg); self.assertNotIn("켜진 채", msg)


if __name__ == "__main__":
    unittest.main()
