#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11-29 코드 점검 고침 — TV 자동·지키기·캐스트·대시보드 서버·메뉴. 실행: cd dashboard && ~/cast-venv/bin/python -m unittest -v test_review_fixes"""
import os, sys, tempfile, time, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import tv_autostart as ta    # noqa: E402
import tv_keep as tk         # noqa: E402
import tv_cast as tc         # noqa: E402
import tv_dash as td         # noqa: E402
import remote_menu as rm     # noqa: E402
import radio_stations as rs  # noqa: E402


class Autostart(unittest.TestCase):
    def test_adb_silence_counts_as_off(self):
        prev, f = "Awake", 0
        for _ in range(ta.FAIL_AS_OFF - 1):
            prev, f = ta.next_prev(prev, None, f)
        self.assertEqual(prev, "Awake")                       # 잠깐 끊긴 건 그대로
        prev, f = ta.next_prev(prev, None, f)
        self.assertEqual(prev, "Asleep")                      # 1분 넘게 응답 없음 → 꺼짐
        self.assertTrue(ta.turned_on(prev, "Awake"))          # 다시 켜면 감지
        self.assertEqual(ta.next_prev(prev, "Awake", f), ("Awake", 0))

    def test_home_return_recasts_after_wait(self):
        H, YT = ta.HOME_PKG, "com.google.android.youtube.tv"
        st, fire = ta.home_tick(None, "Awake", H, 0)
        self.assertEqual((st, fire), (None, False))           # 처음부터 홈이면 안 띄움
        st, _ = ta.home_tick(st, "Awake", YT, 10)
        self.assertEqual(st, "app")
        st, fire = ta.home_tick(st, "Awake", H, 100)          # 홈 복귀 → 시계 시작
        self.assertEqual((st, fire), (100, False))
        st, fire = ta.home_tick(st, None, None, 130)           # ADB 끊김은 그대로
        self.assertEqual((st, fire), (100, False))
        st, fire = ta.home_tick(st, "Awake", "com.android.systemui", 140)
        self.assertEqual((st, fire), (100, False))            # 볼륨 막 등은 무시
        st, fire = ta.home_tick(st, "Awake", H, 159)
        self.assertFalse(fire)
        st, fire = ta.home_tick(st, "Awake", H, 160)          # 1분 → 캐스트 한 번
        self.assertTrue(fire)
        st, fire = ta.home_tick(st, "Awake", H, 300)
        self.assertFalse(fire)                                # 다시는 안 띄움

    def test_home_return_cancelled(self):
        H, YT = ta.HOME_PKG, "com.google.android.youtube.tv"
        st, _ = ta.home_tick("app", "Awake", H, 0)
        st, _ = ta.home_tick(st, "Awake", YT, 30)             # 1분 안에 다른 앱 → 취소
        self.assertEqual(st, "app")
        st, _ = ta.home_tick(st, "Asleep", None, 40)          # TV 끄면 초기화
        self.assertIsNone(st)


class Keep(unittest.TestCase):
    def test_unknown_foreground_is_skip(self):
        self.assertEqual(tk.decide(None, "Awake"), "skip")
        self.assertEqual(tk.decide(tk.CAST_PKG, "Awake"), "poke")
        self.assertEqual(tk.decide("com.google.android.youtube.tv", "Awake"), "pause")
        dream = "com.google.android.apps.tv.dreamx"
        self.assertEqual(tk.decide(dream, "Dreaming"), "poke")                 # 대시보드 위 화면보호기 → 깨움
        self.assertEqual(tk.decide(dream, "Dreaming", paused=True), "skip")    # 유튜브 등 보던 중이면 그대로
        self.assertEqual(tk.decide(tk.CAST_PKG, "Awake", paused=True), "poke") # 돌아오면 다시 지킴


class Cast(unittest.TestCase):
    def test_page_memory(self):
        old = tc.WANT
        tc.WANT = os.path.join(tempfile.mkdtemp(), "want")
        try:
            tc.want(True, "--clock beta --chime 30")
            self.assertEqual(tc.page_argv(tc.wanted_page()), ["--clock", "beta", "--chime", "30"])
            tc.want(True)
            self.assertEqual(tc.page_argv(tc.wanted_page()), [])
            self.assertEqual(tc.page_argv("rm -rf"), [])          # 시계 인자만
            tc.want(False); self.assertFalse(os.path.exists(tc.WANT))
        finally:
            tc.WANT = old

    def test_atomic_write(self):
        p = os.path.join(tempfile.mkdtemp(), "f")
        tc.write_atomic(p, "kbs1\n"); self.assertEqual(open(p).read(), "kbs1\n")
        self.assertEqual([n for n in os.listdir(os.path.dirname(p)) if n.endswith(".tmp")], [])


class Dash(unittest.TestCase):
    def test_same_origin(self):
        ok = {"X-TV-Dash": "1", "Host": "10.42.0.1:8080", "Origin": "http://10.42.0.1:8080"}
        self.assertTrue(td.same_origin(ok))
        self.assertTrue(td.same_origin({"X-TV-Dash": "1", "Host": "10.42.0.1:8080"}))     # Origin 없음(GET)
        self.assertFalse(td.same_origin({"Host": "10.42.0.1:8080"}))                     # 헤더 없음
        self.assertFalse(td.same_origin({"X-TV-Dash": "1", "Host": "10.42.0.1:8080", "Origin": "https://evil.example"}))

    def test_prog_backoff(self):
        now = time.time()
        self.assertTrue(td.prog_fresh({"ts": now - 30, "v": None}, now, "10:00"))       # 실패 직후엔 다시 안 물음
        self.assertFalse(td.prog_fresh({"ts": now - 90, "v": None}, now, "10:00"))
        v = {"start": "09:00", "end": "11:00"}
        self.assertTrue(td.prog_fresh({"ts": now - 100, "v": v}, now, "10:00"))
        self.assertFalse(td.prog_fresh({"ts": now - 100, "v": v}, now, "11:05"))        # 프로그램 끝남
        self.assertFalse(td.prog_fresh({"ts": now - 400, "v": v}, now, "10:00"))

    def test_bg_refresh_does_not_block(self):
        t0 = time.time()
        td.bg_refresh("slow-test", lambda: time.sleep(3), wait=0.3)
        self.assertLess(time.time() - t0, 1.0)
        td.bg_refresh("slow-test", lambda: self.fail("두 번 돌면 안 됨"), wait=0.1)


class Menu(unittest.TestCase):
    def test_inf_nan_rejected(self):
        for bad in ("inf", "-inf", "nan", "x"):
            self.assertIsNone(rm.command("temp", bad, {"heater_state": {"mode": "comfort"}})[0])
        self.assertEqual(rm.command("temp", "22", {"heater_state": {"mode": "comfort"}})[0], "난방 22")

    def test_alias(self):
        self.assertEqual(rs.resolve("미국"), "wnyc")
        self.assertEqual(rs.resolve("뉴욕"), "wqxr")


if __name__ == "__main__":
    unittest.main()
