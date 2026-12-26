#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""aux_control.decide 단위 테스트. 실행: cd heater && python3 -m unittest test_aux_control"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import aux_control as ac

C = dict(ac.DEFAULTS)
N = 1_800_000_000
FROST = {"mode": "frost", "on": 3, "off": 5, "source": "cmd"}
COMFORT = {"mode": "comfort", "on": 25, "off": 25.5, "source": "cmd"}
ARRIVAL = {"mode": "comfort", "on": 23.5, "off": 24, "source": "arrival"}
OK = {"relay": True, "heater_ok": True, "status_fail_streak": 0}


class Decide(unittest.TestCase):
    def test_frost_danger_band(self):
        self.assertTrue(ac.decide(N, C, FROST, OK, 2.5, {}, False)[0])
        self.assertFalse(ac.decide(N, C, FROST, OK, 2.8, {}, False)[0])
        self.assertTrue(ac.decide(N, C, FROST, OK, 3.5, {}, True)[0])       # 켜진 뒤 4.0까지 유지
        self.assertFalse(ac.decide(N, C, FROST, OK, 4.0, {}, True)[0])

    def test_frost_danger_beats_manual_off(self):
        self.assertTrue(ac.decide(N, C, COMFORT, OK, 2.0, {"mode": "off", "ts": N - 60}, False)[0])

    def test_attended_off_and_manual(self):
        self.assertFalse(ac.decide(N, C, COMFORT, OK, 24.8, {}, False)[0])      # 재실 난방: 기준−0.5 위·가동 시간 모르면 안 켬
        self.assertFalse(ac.decide(N, C, {"mode": "sleep", "on": 22, "source": "cmd"}, OK, 17.0, {}, False)[0])
        self.assertTrue(ac.decide(N, C, COMFORT, OK, 18.0, {"mode": "on", "ts": N - 60}, False)[0])
        self.assertFalse(ac.decide(N, C, COMFORT, OK, 24.8, {"mode": "on", "ts": N - 3 * 3600}, True)[0])   # 2시간 지나면 자동

    def test_arrival_boost_band(self):
        self.assertTrue(ac.decide(N, C, ARRIVAL, OK, 20.0, {}, False)[0])
        self.assertFalse(ac.decide(N, C, ARRIVAL, OK, 22.8, {}, False)[0])     # 목표−1 이상이면 안 켬
        self.assertTrue(ac.decide(N, C, ARRIVAL, OK, 22.8, {}, True)[0])       # 켜진 뒤 목표까지(11-22: 목표−0.3에서 끄면 꼬리가 몇 시간)
        self.assertTrue(ac.decide(N, C, ARRIVAL, OK, 23.3, {}, True)[0])
        self.assertFalse(ac.decide(N, C, ARRIVAL, OK, 23.5, {}, True)[0])

    def test_attended_assist(self):
        import time as _t
        upd = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(N - 60))
        st = {"mode": "comfort", "on": 23.5, "off": 24, "source": "cmd"}
        run = lambda m, relay=True, u=upd: {"relay": relay, "on_minutes": m, "updated": u}
        self.assertTrue(ac.decide(N, C, st, run(12), 23.4, {}, False, 0.0)[0])   # 12분, 정체 → 보강
        self.assertTrue(ac.decide(N, C, st, run(40), 23.3, {}, False, -0.3)[0])  # 하락
        self.assertFalse(ac.decide(N, C, st, run(11), 23.3, {}, False, -0.3)[0]) # 아직 12분 전
        self.assertFalse(ac.decide(N, C, st, run(15), 23.4, {}, False, 0.4)[0])  # 오르는 중(기준 가까이) → 메인에 맡김
        self.assertTrue(ac.decide(N, C, st, run(15), 22.4, {}, False, 0.6)[0])   # 기준−0.5 이하 → 무조건
        self.assertTrue(ac.decide(N, C, st, run(1), 23.0, {}, False)[0])         # 가동 직후·추세 없어도
        self.assertFalse(ac.decide(N, C, st, run(1), 23.1, {}, False)[0])        # 기준−0.5 위, 1분 → 아직
        self.assertFalse(ac.decide(N, C, st, run(29), 23.2, {}, False)[0])       # 추세 없음: 30분 전
        self.assertTrue(ac.decide(N, C, st, run(30), 23.4, {}, False)[0])        # 추세 없음: 30분 + 기준 아래
        self.assertFalse(ac.decide(N, C, st, run(90), 23.6, {}, False, -0.2)[0]) # 기준 위(메인 혼자 유지) → 안 켬
        self.assertTrue(ac.decide(N, C, st, run(40), 23.9, {}, True)[0])         # 켜진 뒤 끔 기준까지 유지
        self.assertFalse(ac.decide(N, C, st, run(40), 24.0, {}, True)[0])        # 끔 기준 도달 → 보조만 끔(메인은 계속)
        self.assertFalse(ac.decide(N, C, dict(st, on=25, off=25.5), run(40), 25.5, {}, True)[0])   # 설정값 따라감
        self.assertFalse(ac.decide(N, C, st, run(0, relay=False), 24.0, {}, True)[0])   # 메인 꺼짐 → 끔
        self.assertFalse(ac.decide(N, C, st, run(60, u="2000-01-01 00:00:00"), 23.2, {}, False)[0])   # 상태 낡음
        self.assertFalse(ac.decide(N, dict(C, assist=False), st, run(60), 22.0, {}, False)[0])
        self.assertFalse(ac.decide(N, C, {"mode": "sleep", "on": 22, "source": "cmd"}, run(60), 20.0, {}, False)[0])
        self.assertFalse(ac.decide(N, C, st, run(60), 22.0, {"mode": "off", "ts": N - 60}, False)[0])   # 수동 끄기 우선

    def test_main_fault_backup_in_frost(self):
        bad = {"relay": True, "heater_ok": False}
        self.assertTrue(ac.decide(N, C, FROST, bad, 4.5, {}, False)[0])
        self.assertTrue(ac.decide(N, C, FROST, {"status_fail_streak": 5}, 4.5, {}, False)[0])
        self.assertFalse(ac.decide(N, C, FROST, bad, 8.0, {}, False)[0])       # 아직 따뜻하면 안 켬
        self.assertFalse(ac.decide(N, C, FROST, OK, 4.5, {}, False)[0])        # 메인 정상 → 평시

    def test_stale_sensor(self):
        self.assertFalse(ac.decide(N, C, FROST, OK, None, {}, False)[0])
        self.assertIsNone(ac.floor_temp({"내부1층": {"temp": 2.0, "time_ms": (N - 3600) * 1000}}, N, 15))


class SelfTest(unittest.TestCase):
    def st(self, h_ahead, mode="frost"):
        return {"mode": mode, "arrival": {"ts": N + h_ahead * 3600, "target": 23.5}}

    def test_due_within_window_once(self):
        self.assertTrue(ac.selftest_due(N, C, self.st(8), {}, False, {}))
        self.assertFalse(ac.selftest_due(N, C, self.st(8), {}, False, {"selftest_for": N + 8 * 3600}))   # 이 예약은 이미

    def test_not_due(self):
        self.assertFalse(ac.selftest_due(N, C, self.st(30), {}, False, {}))            # 아직 멂
        self.assertFalse(ac.selftest_due(N, C, self.st(-1), {}, False, {}))            # 지난 예약
        self.assertFalse(ac.selftest_due(N, C, self.st(8, "comfort"), {}, False, {}))  # 이미 예열 중
        self.assertFalse(ac.selftest_due(N, C, self.st(8), {}, True, {}))              # 사람이 있음
        self.assertFalse(ac.selftest_due(N, C, self.st(8), {"mode": "off", "ts": N - 60}, False, {}))   # 수동 끄기
        self.assertFalse(ac.selftest_due(N, C, {"mode": "frost"}, {}, False, {}))      # 예약 없음

    def test_observe(self):
        m = ac.observe(N, C, True, 470, {})
        self.assertTrue(m["heat_ok"])
        m = ac.observe(N, C, True, 0, m)                      # 막 0 W: 아직 판정 안 함
        self.assertTrue(m["heat_ok"])
        m = ac.observe(N + C["bad_after_s"], C, True, 0, m)   # 2분 이어짐 → 안 됨
        self.assertFalse(m["heat_ok"])
        m = ac.observe(N + 999, C, False, 0, m)               # 꺼져 있으면 판정 유지
        self.assertFalse(m["heat_ok"])


if __name__ == "__main__":
    unittest.main()
