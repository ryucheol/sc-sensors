#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""방송별 음량 맞추기·타이머 메뉴 테스트. 실행: cd dashboard && ~/cast-venv/bin/python -m unittest test_radio_gain"""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import radio_gain as rg      # noqa: E402
import remote_menu as rm     # noqa: E402


class Gain(unittest.TestCase):
    def test_volume(self):
        self.assertEqual(rg.volume(-24.0, 0), 1.0)                       # 기준과 같으면 그대로
        self.assertAlmostEqual(rg.volume(-12.0, 0), 0.251, places=3)     # 12 dB 큰 방송은 1/4로
        self.assertEqual(rg.volume(-21.3, 6), 1.0)                       # 1을 넘지 못함
        self.assertEqual(rg.volume(None, 0), 1.0)                        # 측정 없음
        self.assertEqual(rg.volume(-5.0, -9), 0.05)                      # 너무 작아지지 않게

    def test_measured_average_and_user(self):
        data = {"kbs": [{"lufs": -15.0}, {"lufs": -17.0}]}
        self.assertEqual(rg.measured_lufs("kbs", data), -16.0)
        self.assertIsNone(rg.measured_lufs("ytn", data))
        old = rg.USER
        rg.USER = os.path.join(tempfile.mkdtemp(), "g.json")
        try:
            self.assertEqual(rg.set_user_db("kbs", 9), rg.USER_MAX)     # 범위 제한
            self.assertEqual(rg.user_db("kbs"), rg.USER_MAX)
            self.assertEqual(rg.user_db("ytn"), 0.0)
        finally:
            rg.USER = old


class Menu(unittest.TestCase):
    def test_radio_vol_item(self):
        ctx = {"radio": "kbs", "now": 0}
        c, why = rm.command("radio_vol", "2", ctx)
        self.assertEqual(c, "라디오 음량 2")
        self.assertIsNone(rm.command("radio_vol", "off", {"radio": None, "now": 0})[0])   # 라디오 꺼짐
        self.assertIsNone(rm.command("radio_vol", "20", ctx)[0])                          # 목록 밖

    def test_timer_item(self):
        self.assertEqual(rm.command("timer", "20", {"now": 0})[0], "타이머 20 설거지")
        self.assertEqual(rm.command("timer", "off", {"now": 0})[0], "타이머 끔")
        ctx = {"now": 100, "timer": {"due": 400, "what": "설거지"}}
        d = [i for i in rm.describe(ctx) if i["id"] == "timer"][0]
        self.assertEqual(d["cur"], "run"); self.assertIn("5분 00초 남음", d["options"][0]["t"])
        self.assertIsNone(rm.command("timer", "run", ctx)[0])                              # 그대로 = 실행 없음


class RadioHere(unittest.TestCase):
    def test_tv_only(self):
        import tv_dash as td
        self.assertTrue(td.radio_here("10.42.0.14"))
        self.assertFalse(td.radio_here("100.80.1.2"))                 # 휴대폰(Tailscale)
        self.assertFalse(td.radio_here("10.42.0.85", "vis=visible"))
        self.assertTrue(td.radio_here("100.80.1.2", "x-1&radio=1"))     # ?radio=1 로 강제


if __name__ == "__main__":
    unittest.main()
