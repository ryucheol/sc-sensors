#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11-29 코드 점검 고침 — 감시(보조 히터·과열 유지)·텔레그램(라디오 버튼판·TV 목록). 실행: cd notify && python3 -m unittest -v test_review_fixes"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import cabin_watch as cw        # noqa: E402
import telegram_bot as bot      # noqa: E402
from test_cabin_watch import NOW, CFG, status, latest, on   # noqa: E402


def ev(st, lt, prev=None, aux=None):
    return cw.evaluate(NOW, CFG, {}, st, lt, None, NOW, prev=prev, aux=aux)


class Watch(unittest.TestCase):
    def test_aux_on_is_overheat_not_warm(self):
        d = ev(status(mode="comfort", relay=False, watt=0), latest(floor=28.1), aux={"on": True, "watt": 470})
        self.assertIn("overheat", on(d)); self.assertNotIn("warm", on(d))
        self.assertIn("보조 히터 켜짐", d["overheat"][1])

    def test_overheat_kept_when_heater_turns_off_still_hot(self):
        d = ev(status(mode="comfort", relay=False, watt=0), latest(floor=28.1), prev={"overheat": {"on": True}})
        self.assertIn("overheat", on(d)); self.assertNotIn("warm", on(d))      # '✅ 과열 해소' 안 보냄
        d = ev(status(mode="comfort", relay=False, watt=0), latest(floor=24.0), prev={"overheat": {"on": True}})
        self.assertNotIn("overheat", on(d))                                     # 식으면 해소

    def test_warm_to_overheat_silent_off(self):
        d = ev(status(mode="comfort", relay=True, watt=1800), latest(floor=28.1), prev={"warm": {"on": True}})
        self.assertIn("overheat", on(d)); self.assertFalse(d["warm"][0]); self.assertEqual(d["warm"][2], "")

    def test_warm_plain(self):
        d = ev(status(mode="comfort", relay=False, watt=0), latest(floor=28.1), aux={"on": False})
        self.assertIn("warm", on(d)); self.assertNotIn("overheat", on(d))


class Bot(unittest.TestCase):
    def test_radio_bare_opens_keyboard_only(self):
        called = []
        old = bot.tv_cast
        bot.tv_cast = lambda *a, **k: called.append(a) or "x"
        try:
            r = bot.execute("라디오")
        finally:
            bot.tv_cast = old
        self.assertEqual(called, [])                       # 켜거나 캐스트하지 않음
        self.assertTrue(getattr(r, "markup", None))
        self.assertIn("라디오", str(r))

    def test_radio_number_still_casts(self):
        self.assertEqual(bot.tv_args("TV 라디오 3"), ["--radio", "3"])
        self.assertEqual(bot.tv_args("TV 라디오"), ["--radio", "on"])

    def test_tv_list(self):
        self.assertEqual(bot.tv_args("TV 목록"), ["--list"])
        self.assertEqual(bot.tv_args("TV"), [])
        self.assertEqual(bot.tv_args("TV 끔"), ["--stop"])


if __name__ == "__main__":
    unittest.main()
