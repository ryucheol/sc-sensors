# -*- coding: utf-8 -*-
"""home_keep.py 판단(순수 함수). pychromecast 없이 돌게 가짜 모듈을 넣는다."""
import os, sys, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for m in ("pychromecast", "pychromecast.controllers", "pychromecast.controllers.dashcast"):
    sys.modules.setdefault(m, types.ModuleType(m))
sys.modules["pychromecast.controllers.dashcast"].DashCastController = object
import home_keep as hk  # noqa: E402


def vis(v, hid_idle=0, hid_ts=1000, age=5):
    return {"vis": v, "hid_idle": hid_idle, "hid_ts": hid_ts, "age": age}


class Decide(unittest.TestCase):
    def test_screensaver_over_dashboard_recasts(self):
        self.assertEqual(hk.decide("dash", vis("hidden", hid_idle=700), False), "cast")

    def test_hidden_right_after_input_is_other_app(self):
        self.assertEqual(hk.decide("dash", vis("hidden", hid_idle=3), False), "pause")

    def test_paused_stays_until_visible(self):
        self.assertEqual(hk.decide("dash", vis("hidden", hid_idle=700), True), "ok")
        self.assertEqual(hk.decide("dash", vis("visible"), True), "resume")

    def test_hidden_from_our_own_recast_ignored(self):
        self.assertEqual(hk.decide("dash", vis("hidden", hid_idle=3, hid_ts=1005), False, cast_ts=1000), "ok")

    def test_stale_report_ignored(self):
        self.assertEqual(hk.decide("dash", vis("hidden", hid_idle=700, age=500), False), "ok")
        self.assertEqual(hk.decide("dash", None, False), "ok")

    def test_ambient_and_other_apps(self):
        self.assertEqual(hk.decide("ambient", None, False), "cast")
        self.assertEqual(hk.decide("ambient", None, True), "ok")
        self.assertEqual(hk.decide("other", None, False), "pause")
        self.assertEqual(hk.decide("none", None, False), "ok")

    def test_classify(self):
        self.assertEqual(hk.classify("84912283", "DashCast"), "dash")
        self.assertEqual(hk.classify("E8C28D3C", "Backdrop"), "ambient")
        self.assertEqual(hk.classify("233637DE", "YouTube"), "other")
        self.assertEqual(hk.classify(None, None), "none")



class TurnedOn(unittest.TestCase):
    def test_on_after_off(self):
        self.assertTrue(hk.turned_on(False, "1.1.1.5", "1.1.1.5", False))

    def test_reboot_new_address(self):
        self.assertTrue(hk.turned_on(True, "1.1.1.5", "1.1.1.9", False))

    def test_same_address_still_on(self):
        self.assertFalse(hk.turned_on(True, "1.1.1.5", "1.1.1.5", False))

    def test_standby_is_not_on(self):
        self.assertFalse(hk.turned_on(False, None, "1.1.1.5", True))


if __name__ == "__main__":
    unittest.main()
