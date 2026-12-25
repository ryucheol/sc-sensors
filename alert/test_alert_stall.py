#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""정체 경고 기준 센서·문구 테스트. 실행: cd alert && python3 -m unittest test_alert_stall"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import alert_sound as a

D = {"내부1층": {"temp": 19.2}, "다락": {"temp": 21.9}}


class Stall(unittest.TestCase):
    def test_ref_follows_fan(self):
        self.assertEqual(a.stall_ref(D, True), ("내부1층", 19.2))
        self.assertEqual(a.stall_ref(D, False), ("다락", 21.9))
        self.assertEqual(a.stall_ref({}, True), ("내부1층", None))

    def test_text_max_stage(self):
        m, at_max = a.stall_text({"stage": 3, "watt": 1880})
        self.assertTrue(at_max); self.assertIn("보조", m)
        m, at_max = a.stall_text({"stage": 2, "watt": 1100})
        self.assertFalse(at_max); self.assertIn("다이얼", m)
        m, at_max = a.stall_text({"stage": 3, "watt": 0})
        self.assertFalse(at_max)


if __name__ == "__main__":
    unittest.main()
