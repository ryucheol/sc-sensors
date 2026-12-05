# -*- coding: utf-8 -*-
"""home_keep.py 판단(순수 함수). pychromecast 없이 돌게 가짜 모듈을 넣는다."""
import os, sys, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for m in ("pychromecast", "pychromecast.controllers", "pychromecast.controllers.dashcast"):
    sys.modules.setdefault(m, types.ModuleType(m))
sys.modules["pychromecast.controllers.dashcast"].DashCastController = object
import home_keep as hk  # noqa: E402


def vis(v, hid_idle=0, hid_ts=1000, age=5, ts=1000):
    return {"vis": v, "hid_idle": hid_idle, "hid_ts": hid_ts, "age": age, "ts": ts}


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

    def test_visible_from_before_clock_does_not_resume(self):
        # 시계를 띄운 뒤(cast_ts=시계 시각) 옛 대시보드의 '보임' 보고로 쉼을 풀면 안 됨
        self.assertEqual(hk.decide("dash", vis("visible", ts=1005), True, cast_ts=1000), "ok")
        self.assertEqual(hk.decide("dash", vis("visible", ts=1100), True, cast_ts=1000), "resume")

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



class Away(unittest.TestCase):
    """쉼 중 화면보호기(12-03 22:09 유튜브를 켜 둔 채 화면보호기) → 10분 지나면 대시보드."""
    def test_idle_kind(self):
        self.assertTrue(hk.idle_kind("ambient", None))
        self.assertTrue(hk.idle_kind("other", "PAUSED"))
        self.assertTrue(hk.idle_kind("other", "IDLE"))
        self.assertFalse(hk.idle_kind("other", "PLAYING"))
        self.assertFalse(hk.idle_kind("other", None))      # 모르면 보는 중일 수 있음
        self.assertFalse(hk.idle_kind("other", "UNKNOWN"))
        self.assertFalse(hk.idle_kind("none", None))       # 홈 화면은 건드리지 않음

    def test_away_after_ten_minutes(self):
        self.assertFalse(hk.away("app", 1000, 1000 + hk.AWAY_MIN - 1))
        self.assertTrue(hk.away("app", 1000, 1000 + hk.AWAY_MIN))
        self.assertFalse(hk.away("app", 0, 99999))

    def test_clock_pause_kept(self):
        self.assertFalse(hk.away("clock", 1000, 99999))


class ClockHidden(unittest.TestCase):
    """시계 위 화면보호기(12-03 23:38) — 캐스트 상태는 DashCast 그대로라 페이지 보고로 판단."""
    def cv(self, vis="hidden", hid_idle=800, hid_ts=2000, ts=2000):
        return {"vis": vis, "hid_idle": hid_idle, "hid_ts": hid_ts, "ts": ts}

    def test_screensaver_over_clock_recasts(self):
        self.assertTrue(hk.clock_hidden(self.cv(), 1000, 2010))

    def test_hidden_right_after_input_left_alone(self):
        self.assertFalse(hk.clock_hidden(self.cv(hid_idle=3), 1000, 2010))

    def test_visible_stale_or_own_recast_ignored(self):
        self.assertFalse(hk.clock_hidden(self.cv(vis="visible"), 1000, 2010))
        self.assertFalse(hk.clock_hidden(self.cv(), 1000, 2200))          # 보고가 오래됨
        self.assertFalse(hk.clock_hidden(self.cv(hid_ts=1010), 1000, 1020))  # 우리가 다시 띄우며 옛 페이지가 닫힘
        self.assertFalse(hk.clock_hidden(None, 0, 2010))

    def test_clock_page_reports(self):
        import home_dash
        page = home_dash.clock_page(b"<html><head></head></html>").decode()
        self.assertIn("/api/clockvis", page)
        self.assertIn("data:video/mp4;base64,AAAA", page)       # 화면보호기 막는 무음 영상
        self.assertIn("/api/radio?t=", page)                     # 시계에서도 라디오(12-03)
        self.assertIn("/radio.aac?", page)


class HomeIdle(unittest.TestCase):
    """홈 화면에 오래 두면 대시보드(12-05 00:09 유튜브를 닫고 홈 화면)."""
    def test_home_screen_ten_minutes(self):
        self.assertFalse(hk.home_idle("none", 1000, 1000 + hk.HOME_MIN - 1))
        self.assertTrue(hk.home_idle("none", 1000, 1000 + hk.HOME_MIN))

    def test_other_states_left_alone(self):
        self.assertFalse(hk.home_idle("other", 1000, 99999))
        self.assertFalse(hk.home_idle("dash", 1000, 99999))
        self.assertFalse(hk.home_idle("none", 0, 99999))

    def test_settings_screen_is_not_home(self):
        self.assertTrue(hk.is_home("com.google.android.apps.tv.launcherx"))
        self.assertTrue(hk.is_home(None))                          # ADB 안 됨 → 예전처럼
        self.assertFalse(hk.is_home("com.android.tv.settings"))    # 설정 보는 중(12-05 10:12 덮음)


class InputAgo(unittest.TestCase):
    def test_latest_of_dash_and_clock(self):
        v = {"ts": 1000, "idle": 100, "clock": {"ts": 2000, "idle": 600}}   # 900, 1400 → 1400
        self.assertEqual(hk.input_ago(v, 1400 + 29 * 60), ", 마지막 입력 29분 전")
        self.assertEqual(hk.input_ago(None, 5000), "")


class WakeDue(unittest.TestCase):
    """화면보호기 막기 — 입력 없이 14분이면 다시 캐스트(12-05 09:00 대시보드 위 화면보호기, 페이지는 visible)."""
    def test_idle_long_recasts(self):
        self.assertTrue(hk.wake_due({"ts": 5000, "idle": hk.WAKE_IDLE}, 0, 5010))
        self.assertFalse(hk.wake_due({"ts": 5000, "idle": hk.WAKE_IDLE - 1}, 0, 5010))

    def test_stale_or_just_cast(self):
        self.assertFalse(hk.wake_due({"ts": 5000, "idle": 9999}, 0, 5200))          # 보고가 오래됨
        self.assertFalse(hk.wake_due({"ts": 5000, "idle": 9999}, 4900, 5010))       # 방금 다시 띄움
        self.assertFalse(hk.wake_due(None, 0, 5010))


class Frozen(unittest.TestCase):
    """화면보호기 = 페이지가 그리기를 멈춤(12-05 09:53 시계 fps 59.9 → 0.0, 사용자 확인)."""
    def test_screensaver_detected(self):
        self.assertTrue(hk.frozen({"ts": 5000, "fps": "0.0", "idle": 630}, 0, 5010))

    def test_normal_or_unknown(self):
        self.assertFalse(hk.frozen({"ts": 5000, "fps": "59.9"}, 0, 5010))
        self.assertFalse(hk.frozen({"ts": 5000, "fps": ""}, 0, 5010))          # 뜨자마자(안 셈)
        self.assertFalse(hk.frozen({"ts": 5000, "fps": None}, 0, 5010))
        self.assertFalse(hk.frozen({"ts": 5000, "fps": "0.0"}, 0, 5200))       # 보고가 오래됨
        self.assertFalse(hk.frozen({"ts": 5000, "fps": "0.0"}, 4990, 5010))    # 방금 다시 띄움


class CheckSwitch(unittest.TestCase):
    """리모컨으로 화면을 바꾼 뒤 지켜보기(12-03 08:41 시계로 넘어가다 앱이 닫힘)."""
    def test_app_closed_while_switching_recasts(self):
        self.assertEqual(hk.check_switch("none", 1004, 1000, 1020), "recast")

    def test_app_briefly_gone_waits(self):
        self.assertEqual(hk.check_switch("none", 0, 1000, 1005), "wait")

    def test_never_loaded_recasts(self):
        self.assertEqual(hk.check_switch("dash", 0, 1000, 1010), "wait")
        self.assertEqual(hk.check_switch("dash", 900, 1000, 1030), "recast")

    def test_loaded_and_alive(self):
        self.assertEqual(hk.check_switch("dash", 1004, 1000, 1030), "wait")
        self.assertEqual(hk.check_switch("dash", 1004, 1000, 1100), "done")

    def test_other_app_is_left_alone(self):
        self.assertEqual(hk.check_switch("other", 0, 1000, 1030), "done")


class ClockProbe(unittest.TestCase):
    def test_long_ok_goes_to_dashboard(self):
        import home_dash
        page = home_dash.clock_page(b"<html><head></head></html>").decode()
        self.assertIn("/api/screen?to=dash", page)
        self.assertIn("n-t>=2000", page)
        self.assertIn("theme_mode", page)


class TurnedOn(unittest.TestCase):
    def test_on_after_off(self):
        self.assertTrue(hk.turned_on(False, False))

    def test_still_on(self):
        self.assertFalse(hk.turned_on(True, False))

    def test_standby_is_not_on(self):
        self.assertFalse(hk.turned_on(False, True))


class DashRefresh(unittest.TestCase):
    """home_dash.should_fetch — 아무도 안 볼 때 농막 LTE를 쓰지 않음(12-03)."""
    def setUp(self):
        import home_dash
        self.f = home_dash.should_fetch

    def test_watching_and_due(self):
        self.assertTrue(self.f(1000, asked=990, ts=960))

    def test_watching_but_fresh(self):
        self.assertFalse(self.f(1000, asked=990, ts=980))

    def test_nobody_watching(self):
        self.assertFalse(self.f(1000, asked=600, ts=0))


if __name__ == "__main__":
    unittest.main()
