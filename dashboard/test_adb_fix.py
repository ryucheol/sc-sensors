#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ADB 허용 안 됨 자동 복구 테스트. 실행: cd dashboard && python3 -m unittest test_adb_fix"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import adb_fix as af   # noqa: E402

TV = "10.42.0.14:5555"


class AdbFix(unittest.TestCase):
    def test_state_of(self):
        out = "List of devices attached\n10.42.0.14:5555\tunauthorized\n\n"
        self.assertEqual(af.state_of(out, TV), "unauthorized")
        self.assertEqual(af.state_of("List of devices attached\n%s\tdevice\n" % TV, TV), "device")
        self.assertEqual(af.state_of("List of devices attached\n%s\toffline\n" % TV, TV), "offline")
        self.assertIsNone(af.state_of("List of devices attached\n\n", TV))
        self.assertIsNone(af.state_of("List of devices attached\n10.42.0.15:5555\tunauthorized\n", TV))

    def test_due(self):
        self.assertTrue(af.due(None, 1000))
        self.assertFalse(af.due(1000, 1000 + 299))
        self.assertTrue(af.due(1000, 1000 + 300))


if __name__ == "__main__":
    unittest.main()
