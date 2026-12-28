# -*- coding: utf-8 -*-
"""실행: python3 weather/test_kma_now.py  (인터넷 없이)"""
import os, sys, unittest
from datetime import datetime
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kma_now as k


class T(unittest.TestCase):
    def test_bases(self):
        f = lambda n, *a: [b.strftime("%d %H%M") for b in k.bases(n, *a)]
        self.assertEqual(f(datetime(2026, 12, 28, 9, 9), 0, 10), ["28 0800", "28 0700"])
        self.assertEqual(f(datetime(2026, 12, 28, 9, 10), 0, 10), ["28 0900", "28 0800"])
        self.assertEqual(f(datetime(2026, 12, 28, 0, 44), 30, 15), ["27 2330", "27 2230"])
        self.assertEqual(f(datetime(2026, 12, 28, 0, 45), 30, 15), ["28 0030", "27 2330"])

    def test_fetch_falls_back_and_joins_sky(self):
        now = datetime(2026, 12, 28, 9, 20)
        def get(op, key, base, rows):
            if op == "getUltraSrtNcst":
                return [] if base.hour == 9 else [{"category": c, "obsrValue": v} for c, v in
                        (("T1H", "-1.2"), ("PTY", "3"), ("RN1", "1.5"), ("REH", "-998"), ("UUU", "1"))]
            return [{"category": "SKY", "fcstDate": "20261228", "fcstTime": t, "fcstValue": v}
                    for t, v in (("0900", "4"), ("1000", "1"))]
        with mock.patch.object(k, "get", side_effect=get):
            r = k.fetch("x", now)
        self.assertEqual((r["t"], r["pty"], r["rn1"], r["rh"], r["sky"]), (-1.2, 3, 1.5, None, 4))
        self.assertEqual(datetime.fromtimestamp(r["ms"] / 1000), datetime(2026, 12, 28, 8))


if __name__ == "__main__":
    unittest.main()
