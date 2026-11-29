#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""timer.py 테스트(음성·텔레그램 없음). 실행: cd notify && python3 -m unittest test_timer"""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import timer as tm   # noqa: E402

T0 = 1_800_000_000


class Timer(unittest.TestCase):
    def setUp(self):
        self.p = os.path.join(tempfile.mkdtemp(), "timer.json")

    def test_set_status_cancel(self):
        r = tm.command("타이머 20 설거지", now=T0, path=self.p)
        self.assertIn("20분", r); self.assertIn("설거지", r)
        t = tm.load(self.p)
        self.assertEqual(t["due"], T0 + 1200)
        self.assertIn("남음", tm.status_text(t, T0 + 60))
        self.assertIn("끔", tm.command("타이머 끔", path=self.p))
        self.assertIn("없음", tm.command("타이머", now=T0, path=self.p))

    def test_default_what_and_bad(self):
        tm.command("타이머 10분", now=T0, path=self.p)
        self.assertEqual(tm.load(self.p)["what"], "설거지")
        self.assertIn("예:", tm.command("타이머 abc", path=self.p))
        self.assertIn("예:", tm.command("타이머 999", path=self.p))

    def test_decide(self):
        t = {"due": T0 + 100, "minutes": 20, "what": "설거지"}
        self.assertIsNone(tm.decide(t, T0))                      # 1분 넘게 남음
        self.assertEqual(tm.decide(t, T0 + 70), ("fire", 30))     # 1분 안 → 그 초까지 기다림
        self.assertEqual(tm.decide(t, T0 + 200), ("fire", 0.0))
        t["fired"] = T0 + 100
        self.assertIsNone(tm.decide(t, T0 + 200))
        self.assertEqual(tm.decide(t, T0 + 100 + tm.AGAIN_S), ("again", 0))   # 확인 안 하면 5분 뒤 한 번 더
        t["again"] = T0 + 400
        self.assertIsNone(tm.decide(t, T0 + 1000))
        t2 = {"due": T0, "fired": T0, "acked": T0 + 10}
        self.assertIsNone(tm.decide(t2, T0 + 400))               # 확인했으면 다시 안 말함

    def test_phrase(self):
        t = {"minutes": 20, "what": "설거지"}
        self.assertEqual(tm.phrase(t), "20분 지났습니다. 일어나서 설거지 하세요.")
        self.assertTrue(tm.phrase(t, again=True).startswith("다시 알려 드립니다."))


if __name__ == "__main__":
    unittest.main()
