#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fan_control.decide 단위 테스트. 실행: cd heater && python3 -m unittest test_fan_control"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import fan_control as fc

C = dict(fc.DEFAULTS)
N = 1_800_000_000


def T(f, a):
    return {"floor": f, "attic": a}


class Decide(unittest.TestCase):
    def test_on_when_heating_and_stratified(self):
        on, why, _ = fc.decide(N, C, {"mode": "comfort", "relay": True}, T(24.0, 26.0), {}, {}, False)
        self.assertTrue(on)

    def test_band_hysteresis(self):
        s = {"mode": "comfort", "relay": True}
        self.assertFalse(fc.decide(N, C, s, T(24.0, 24.8), {}, {}, False)[0])   # 0.8 < 1.0 → 안 켬
        self.assertTrue(fc.decide(N, C, s, T(24.0, 25.0), {}, {}, False)[0])    # 1.0 → 켬
        self.assertTrue(fc.decide(N, C, s, T(24.0, 24.5), {}, {}, True)[0])     # 켜진 상태면 0.3 초과라 유지
        self.assertFalse(fc.decide(N, C, s, T(24.0, 24.3), {}, {}, True)[0])    # 0.3 이하 → 끔

    def test_runs_while_heater_off_by_default(self):
        self.assertTrue(fc.decide(N, C, {"mode": "comfort", "relay": False}, T(24, 25.5), {}, {}, False)[0])

    def test_require_heater_option(self):
        c = dict(C, require_heater=True)
        _, _, st = fc.decide(N, c, {"mode": "comfort", "relay": True}, T(24, 26), {}, {}, False)
        self.assertTrue(fc.decide(N + 240, c, {"mode": "comfort", "relay": False}, T(24, 26), {}, st, True)[0])
        self.assertFalse(fc.decide(N + 400, c, {"mode": "comfort", "relay": False}, T(24, 26), {}, st, True)[0])

    def test_frost_off_and_sleep_legacy_off(self):
        on, why, _ = fc.decide(N, C, {"mode": "frost", "relay": True}, T(20, 24), {}, {}, True)
        self.assertFalse(on); self.assertIn("동파 섞기", why)          # 1층 8°C 이상이면 동파 섞기도 끔
        on, why, _ = fc.decide(N, dict(C, frost_mix_floor_c=None), {"mode": "frost", "relay": True}, T(5, 9), {}, {}, False)
        self.assertFalse(on); self.assertIn("frost", why)             # 끈 설정이면 예전처럼 동파에선 끔
        c = dict(C, sleep_on_delta=None)                 # 예전 동작: 취침에선 끔
        on, why, _ = fc.decide(N, c, {"mode": "sleep", "relay": True}, T(20, 24), {}, {}, True)
        self.assertFalse(on); self.assertIn("sleep", why)

    def test_frost_mix(self):
        s = {"mode": "frost", "relay": False}
        on, why, _ = fc.decide(N, C, s, T(7.9, 11.2), {}, {}, False)        # 12-22 00시: 1층<8, 차 3.3 → 켬
        self.assertTrue(on); self.assertIn("동파 섞기", why)
        self.assertFalse(fc.decide(N, C, s, T(7.0, 8.4), {}, {}, False)[0])  # 차 1.4 < 1.5 → 안 켬
        self.assertTrue(fc.decide(N, C, s, T(5.0, 6.0), {}, {}, True)[0])    # 켜져 있으면 차 0.5 초과 유지
        self.assertFalse(fc.decide(N, C, s, T(5.0, 5.5), {}, {}, True)[0])   # 0.5 이하 → 끔
        self.assertFalse(fc.decide(N, C, s, T(8.0, 12.0), {}, {}, True)[0])  # 1층 8°C 이상 → 끔
        self.assertFalse(fc.decide(N, C, s, T(None, 12.0), {}, {}, True)[0]) # 센서 없음 → 끔

    def test_sleep_only_large_delta(self):
        s = {"mode": "sleep", "relay": False}
        self.assertFalse(fc.decide(N, C, s, T(21.0, 22.5), {}, {}, False)[0])   # 1.5 < 2.0 → 안 켬
        on, why, _ = fc.decide(N, C, s, T(21.0, 23.0), {}, {}, False)          # 2.0 → 켬
        self.assertTrue(on); self.assertIn("취침", why)
        self.assertTrue(fc.decide(N, C, s, T(21.0, 22.2), {}, {}, True)[0])     # 켜져 있으면 1.0 초과 유지
        self.assertFalse(fc.decide(N, C, s, T(21.0, 22.0), {}, {}, True)[0])    # 1.0 이하 → 끔

    def test_stale_sensor_off(self):
        self.assertFalse(fc.decide(N, C, {"mode": "comfort", "relay": True}, T(None, 26), {}, {}, True)[0])

    def test_manual_overrides_then_expires(self):
        s = {"mode": "frost", "relay": False}
        self.assertTrue(fc.decide(N, C, s, T(4, 4), {"mode": "on", "ts": N - 60}, {}, False)[0])
        self.assertFalse(fc.decide(N, C, s, T(4, 4), {"mode": "on", "ts": N - 5 * 3600}, {}, True)[0])
        s2 = {"mode": "comfort", "relay": True}
        self.assertFalse(fc.decide(N, C, s2, T(20, 25), {"mode": "off", "ts": N - 60}, {}, True)[0])
        self.assertTrue(fc.decide(N, C, s2, T(20, 25), {"mode": "auto", "ts": N - 60}, {}, False)[0])

    def test_manual_custom_hold(self):
        s = {"mode": "frost", "relay": False}
        cmd = {"mode": "on", "ts": N - 50 * 60, "hold_s": 3600}
        self.assertTrue(fc.decide(N, C, s, T(4, 4), cmd, {}, False)[0])          # 50분 지남 → 아직 켬
        cmd["ts"] = N - 61 * 60
        self.assertFalse(fc.decide(N, C, s, T(4, 4), cmd, {}, True)[0])          # 1시간 지남 → 자동(끔)

    def test_hot_with_presence_any_mode(self):
        for m in ("frost", "sleep", "comfort"):
            on, why, st = fc.decide(N, C, {"mode": m, "relay": False}, T(28.5, 29.0), {}, {}, False, present=True)
            self.assertTrue(on, m); self.assertIn("더위", why)

    def test_hot_band_and_presence(self):
        s = {"mode": "frost", "relay": False}
        self.assertFalse(fc.decide(N, C, s, T(28.5, 29), {}, {}, False, present=False)[0])   # 무인 → 안 켬
        self.assertFalse(fc.decide(N, C, s, T(27.5, 28), {}, {}, False, present=True)[0])    # 28 미만 → 안 켬
        _, _, st = fc.decide(N, C, s, T(28.0, 28), {}, {}, False, present=True)
        self.assertTrue(fc.decide(N, C, s, T(27.5, 28), {}, st, True, present=True)[0])      # 켜진 뒤 27 초과면 유지
        self.assertFalse(fc.decide(N, C, s, T(27.0, 28), {}, st, True, present=True)[0])     # 27 이하 → 끔

    def test_hot_not_while_heating_and_manual_wins(self):
        self.assertFalse(fc.decide(N, C, {"mode": "sleep", "relay": True}, T(28.5, 28.6), {}, {}, False, present=True)[0])
        self.assertFalse(fc.decide(N, C, {"mode": "frost", "relay": False}, T(30, 30), {"mode": "off", "ts": N}, {}, True,
                                   present=True)[0])

    def test_summer_ac_mixing_any_mode(self):
        t = {"floor": 24.0, "attic": 27.0, "out": 30.0}       # 에어컨으로 1층 24, 다락 27, 바깥 30
        on, why, _ = fc.decide(N, C, {"mode": "sleep", "relay": False}, t, {}, {}, False, present=True)
        self.assertTrue(on); self.assertIn("여름", why)
        L = dict(C, sleep_on_delta=None)                       # 취침 큰 온도차 규칙을 끈 예전 동작 기준
        self.assertFalse(fc.decide(N, L, {"mode": "sleep", "relay": False}, t, {}, {}, False, present=False)[0])
        cold = dict(t, out=7.0)                                # 겨울 밤 취침(예전 동작)은 끔
        self.assertFalse(fc.decide(N, L, {"mode": "sleep", "relay": False}, cold, {}, {}, False, present=True)[0])
        on, why, _ = fc.decide(N, C, {"mode": "sleep", "relay": False}, cold, {}, {}, False, present=True)
        self.assertTrue(on); self.assertIn("취침", why)        # 지금 기본: 차 3.0 >= 2.0 이면 취침에도 켬

    def test_countdown_plan(self):
        c = dict(fc.DEFAULTS)
        self.assertEqual(fc.countdown_plan(True, 0, None, N, c), 1800)          # 켰는데 타이머 없음 → 30분
        self.assertIsNone(fc.countdown_plan(True, 1800, N - 300, N, c))         # 5분 전에 걸었음 → 그대로
        self.assertEqual(fc.countdown_plan(True, 1800, N - 600, N, c), 1800)    # 10분 지남 → 다시 걸기
        self.assertEqual(fc.countdown_plan(False, 1800, N - 60, N, c), 0)       # 꺼졌는데 남아 있음 → 지움
        self.assertIsNone(fc.countdown_plan(False, 0, None, N, c))
        self.assertIsNone(fc.countdown_plan(True, 0, None, N, dict(c, countdown_min=0)))   # 끔 설정

    def test_temps_from_staleness(self):
        lat = {"내부1층": {"temp": 24.0, "time_ms": (N - 60) * 1000}, "다락": {"temp": 26.0, "time_ms": (N - 3600) * 1000}}
        self.assertEqual(fc.temps_from(lat, N, 10), {"floor": 24.0, "attic": None, "out": None})


class Idle(unittest.TestCase):
    def test_alert_once_after_idle_min_then_recover(self):
        st, m, idle = fc.idle_check({}, True, 0.0, N, C)
        self.assertIsNone(m); self.assertFalse(idle)
        st, m, idle = fc.idle_check(st, True, 0.0, N + 179, C)
        self.assertIsNone(m); self.assertFalse(idle)
        st, m, idle = fc.idle_check(st, True, 0.0, N + 180, C)
        self.assertIn("버튼", m); self.assertTrue(idle)
        st, m, idle = fc.idle_check(st, True, 0.0, N + 240, C)
        self.assertIsNone(m); self.assertTrue(idle)               # 한 번만
        st, m, idle = fc.idle_check(st, False, 0.0, N + 300, C)  # 자동으로 꺼져도 알림 표시는 유지
        st, m, idle = fc.idle_check(st, True, 0.0, N + 600, C)
        st, m, idle = fc.idle_check(st, True, 0.0, N + 800, C)
        self.assertIsNone(m); self.assertTrue(idle)               # 다시 켜도 또 알리지 않음
        st, m, idle = fc.idle_check(st, True, 48.2, N + 900, C)
        self.assertIn("다시", m); self.assertFalse(idle)

    def test_running_fan_never_idle(self):
        st = {}
        for i in range(10):
            st, m, idle = fc.idle_check(st, True, 41.0, N + 60 * i, C)
            self.assertIsNone(m); self.assertFalse(idle)

    def test_just_turned_on_or_unknown_resets(self):
        st, _, _ = fc.idle_check({}, True, 0.0, N, C)
        st, _, _ = fc.idle_check(st, False, 0.0, N + 60, C)   # 방금 켠 분
        st, m, idle = fc.idle_check(st, True, 0.0, N + 200, C)
        self.assertFalse(idle)                                  # 저전력 시작 시각이 다시 잡힘
        st, m, idle = fc.idle_check(st, True, None, N + 500, C)
        self.assertFalse(idle)


class SleepFloor(unittest.TestCase):
    S = {"mode": "sleep", "relay": False}

    def test_on_below_18_even_if_manual_off(self):
        cmd = {"mode": "off", "ts": N - 60}
        on, why, st = fc.decide(N, C, self.S, T(17.9, 22.5), cmd, {}, False)
        self.assertTrue(on); self.assertIn("1층 하한", why)

    def test_hysteresis_until_19(self):
        cmd = {"mode": "off", "ts": N - 60}
        on, _, st = fc.decide(N, C, self.S, T(17.5, 22.0), cmd, {}, False)
        on, _, st = fc.decide(N + 60, C, self.S, T(18.5, 21.0), cmd, st, True)
        self.assertTrue(on)                                   # 18~19 사이는 유지
        on, why, st = fc.decide(N + 120, C, self.S, T(19.0, 20.5), cmd, st, True)
        self.assertFalse(on); self.assertIn("수동", why)       # 풀리면 수동 끄기로 돌아감

    def test_not_when_attic_not_warmer(self):
        on, _, _ = fc.decide(N, C, self.S, T(17.0, 17.5), {"mode": "off", "ts": N - 60}, {}, False)
        self.assertFalse(on)

    def test_only_sleep_mode(self):
        on, _, _ = fc.decide(N, C, {"mode": "frost", "relay": False}, T(17.0, 22.0), {"mode": "off", "ts": N - 60}, {}, False)
        self.assertFalse(on)

    def test_disabled_with_null(self):
        c = dict(C, sleep_floor_on_c=None)
        on, _, _ = fc.decide(N, c, self.S, T(15.0, 22.0), {"mode": "off", "ts": N - 60}, {}, False)
        self.assertFalse(on)


if __name__ == "__main__":
    unittest.main()
