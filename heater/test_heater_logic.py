#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heater_control 순수 판단 로직 테스트 (tinytuya·하드웨어 불필요).  실행: python3 -m unittest -v test_heater_logic"""
import json, os, datetime, unittest
import heater_control as hc

CFG = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "heater_config.json"), encoding="utf-8"))
# 운영 설정에서 금요일 예열을 꺼도(11-14) 예열 로직 자체는 시험한다 → 테스트는 켠 상태로 고정
CFG["preheat"]["enabled"] = True
CFG["preheat"]["model"] = "1node"   # 이 파일은 1노드 로직을 시험(2노드는 test_preheat2)
CFG["preheat"]["ua_w_per_k"] = 47     # 로직 시험용 고정값(운영 설정은 11-28 재피팅 뒤 60)
FRI = datetime.datetime(2026, 11, 6)   # 금요일(weekday 4)
assert FRI.weekday() == 4

def st(mode="frost", source="default", last_cmd_ts=0, **kw):
    c = CFG[mode]
    d = {"mode": mode, "on": c["on"], "off": c["off"], "source": source, "since": 0, "last_cmd_ts": last_cmd_ts, "relay": False}
    d.update(kw); return d

def at(h, m=0, base=FRI): return base.replace(hour=h, minute=m)

class Hysteresis(unittest.TestCase):
    def test_assist_hold(self):
        f = hc.assist_hold_decide
        self.assertEqual(f("comfort", 24, 24.0, False, True, False, False, True), (True, True))    # 보조 합세 → 메인 유지
        self.assertEqual(f("comfort", 24, 24.0, False, True, False, False, False), (False, False)) # 메인 혼자 도달 → 평소대로 끔
        self.assertEqual(f("comfort", 24, 24.3, False, True, False, True, False), (True, True))    # 유지 중
        self.assertEqual(f("comfort", 24, 23.6, False, True, True, True, False), (True, True))     # 내려가도 유지
        self.assertEqual(f("comfort", 24, 24.5, False, True, False, True, True), (False, False))   # 상한 → 끔
        self.assertEqual(f("sleep", 23, 23.2, False, True, False, True, True), (False, False))     # 취침 → 원래 규칙
        self.assertEqual(f("comfort", 24, 24.1, True, True, True, True, True), (True, False))      # 센서 낡음 → 해제
        self.assertEqual(f("comfort", 24, 23.0, False, False, True, True, False), (True, False))   # 메인 꺼져 있으면 해제
        self.assertEqual(f("comfort", 24, 24.0, False, True, False, False, True, 0.5, "arrival"), (False, False))  # 무인 예열 제외

    def test_on_below(self):   self.assertTrue(hc.decide_relay("frost", 3, 5, 2.9, False, False))
    def test_off_above(self):  self.assertFalse(hc.decide_relay("frost", 3, 5, 5.1, False, True))
    def test_band_holds_on(self):  self.assertTrue(hc.decide_relay("frost", 3, 5, 4.0, False, True))
    def test_band_holds_off(self): self.assertFalse(hc.decide_relay("frost", 3, 5, 4.0, False, False))
    def test_boundaries_hold(self):   # 경계값(==on, ==off)은 현상유지
        self.assertTrue(hc.decide_relay("frost", 3, 5, 3.0, False, True))
        self.assertFalse(hc.decide_relay("frost", 3, 5, 5.0, False, False))
    def test_stale_frost_forces_on(self):
        self.assertTrue(hc.decide_relay("frost", 3, 5, None, True, False))
    def test_stale_comfort_holds(self):
        self.assertTrue(hc.decide_relay("comfort", 23, 24, None, True, True))
        self.assertFalse(hc.decide_relay("comfort", 23, 24, None, True, False))
    def test_stale_sleep_holds(self):
        self.assertFalse(hc.decide_relay("sleep", 20, 21, None, True, False))

class ControlSensor(unittest.TestCase):
    def test_sleep_uses_attic(self):  self.assertEqual(hc.control_sensor(CFG, "sleep"), "다락")
    def test_others_use_main(self):
        for m in ("frost", "comfort"): self.assertEqual(hc.control_sensor(CFG, m), "내부1층")
    def test_sleep_without_sensor_falls_back(self):
        cfg = dict(CFG); cfg["sleep"] = {"on": 20, "off": 21}
        self.assertEqual(hc.control_sensor(cfg, "sleep"), "내부1층")

class PreheatLead(unittest.TestCase):
    def test_already_warm(self):     self.assertEqual(hc.preheat_lead_hours(CFG, 23.5, 0), 0.0)
    def test_unknown_inside_max(self): self.assertEqual(hc.preheat_lead_hours(CFG, None, 0), CFG["preheat"]["max_lead_hours"])
    def test_cold_outdoor_capped(self):
        self.assertEqual(hc.preheat_lead_hours(CFG, 3, -40), CFG["preheat"]["max_lead_hours"])
    def test_monotonic_colder_outside_longer(self):
        self.assertGreater(hc.preheat_lead_hours(CFG, 15, 5), hc.preheat_lead_hours(CFG, 15, 10))
    def test_within_bounds(self):
        v = hc.preheat_lead_hours(CFG, 5, 0)
        self.assertTrue(0 < v <= CFG["preheat"]["max_lead_hours"])

class Schedule(unittest.TestCase):
    def test_preheat_starts_when_lead_reached(self):
        s = st(); lead = hc.preheat_lead_hours(CFG, 5, 0)
        now = at(20) - datetime.timedelta(hours=lead) + datetime.timedelta(minutes=1)
        changed, logs = hc.schedule_step(CFG, s, 5, 0, now, now.timestamp())
        self.assertTrue(changed); self.assertEqual((s["mode"], s["source"], s["on"], s["off"]), ("comfort", "preheat", 23, 23.5))
        self.assertEqual(len(logs), 1)
    def test_preheat_not_before_lead(self):
        s = st(); lead = hc.preheat_lead_hours(CFG, 5, 0)
        now = at(20) - datetime.timedelta(hours=lead) - datetime.timedelta(minutes=5)
        changed, _ = hc.schedule_step(CFG, s, 5, 0, now, now.timestamp())
        self.assertFalse(changed); self.assertEqual(s["mode"], "frost")
    def test_no_preheat_other_weekday(self):
        s = st(); mon = datetime.datetime(2026, 11, 2, 19)
        self.assertFalse(hc.schedule_step(CFG, s, 5, 0, mon, 1000.0)[0])
    def test_preheat_disabled(self):
        cfg = json.loads(json.dumps(CFG)); cfg["preheat"]["enabled"] = False
        s = st(); self.assertFalse(hc.schedule_step(cfg, s, 5, 0, at(19, 59), 1000.0)[0])
    def test_no_preheat_after_target(self):
        s = st(); self.assertFalse(hc.schedule_step(CFG, s, 5, 0, at(21), 1000.0)[0])
    def test_no_preheat_when_already_comfort(self):
        s = st("comfort", "cmd", last_cmd_ts=900.0)
        self.assertFalse(hc.schedule_step(CFG, s, 5, 0, at(19), 1000.0)[0])
    def test_noshow_keeps_preheat_before_midnight(self):
        s = st("comfort", "preheat", since=FRI.replace(hour=17).timestamp())
        self.assertFalse(hc.schedule_step(CFG, s, 20, 0, FRI.replace(hour=23, minute=59), 1000.0)[0])
        self.assertEqual(s["mode"], "comfort")
    def test_noshow_reverts_preheat_after_midnight(self):   # 토요일 00:00 이후(금요일 블록 밖)에도 복귀해야 함
        s = st("comfort", "preheat", since=FRI.replace(hour=17).timestamp())
        for when in (datetime.datetime(2026, 11, 7, 0, 0), datetime.datetime(2026, 11, 7, 9), datetime.datetime(2026, 11, 9, 12)):
            s2 = dict(s); changed, _ = hc.schedule_step(CFG, s2, 20, 0, when, 1000.0)
            self.assertTrue(changed, when); self.assertEqual((s2["mode"], s2["source"], s2["on"], s2["off"]), ("frost", "noshow", 3, 5))
    def test_cmd_comfort_not_reverted_by_noshow(self):
        s = st("comfort", "cmd", last_cmd_ts=999.0)
        self.assertFalse(hc.schedule_step(CFG, s, 23, 0, at(23, 59), 1000.0)[0])
    def test_backstop_comfort(self):
        s = st("comfort", "cmd", last_cmd_ts=1000.0); h = CFG["backstop_comfort_hours"] * 3600
        changed, _ = hc.schedule_step(CFG, s, 23, 0, datetime.datetime(2026, 11, 3, 12), 1000.0 + h + 1)
        self.assertTrue(changed); self.assertEqual((s["mode"], s["source"], s["on"], s["off"]), ("frost", "backstop", 3, 5))
    def test_backstop_sleep_returns_to_main_sensor(self):
        s = st("sleep", "cmd", last_cmd_ts=1000.0); h = CFG["backstop_comfort_hours"] * 3600
        hc.schedule_step(CFG, s, 22, 0, datetime.datetime(2026, 11, 3, 12), 1000.0 + h + 1)
        self.assertEqual(s["mode"], "frost"); self.assertEqual(hc.control_sensor(CFG, s["mode"]), "내부1층")
    def test_backstop_not_yet(self):
        s = st("comfort", "cmd", last_cmd_ts=1000.0); h = CFG["backstop_comfort_hours"] * 3600
        self.assertFalse(hc.schedule_step(CFG, s, 23, 0, datetime.datetime(2026, 11, 3, 12), 1000.0 + h - 1)[0])
    def test_backstop_ignored_without_cmd_timestamp(self):
        s = st("comfort", "cmd", last_cmd_ts=0)
        self.assertFalse(hc.schedule_step(CFG, s, 23, 0, datetime.datetime(2026, 11, 3, 12), 9e9)[0])
    def test_frost_default_never_backstopped(self):
        s = st("frost", "default"); self.assertFalse(hc.schedule_step(CFG, s, 4, 0, datetime.datetime(2026, 11, 3, 12), 9e9)[0])


class ManualOverride(unittest.TestCase):
    """수동 우선 시간: 버튼·앱으로 바꾼 상태를 hold_min 동안 존중, 동파 위험·상한 온도는 예외."""
    C = {"frost": {"on": 3, "off": 5}, "manual_override": {"enabled": True, "hold_min": 120, "max_temp": 27}}
    def m(self, state, left=3600): return {"state": state, "ts": 0, "until": 1000 + left}
    def test_none(self):
        self.assertEqual(hc.manual_decide(None, 1000, "comfort", 22, False, self.C), (None, False, ""))
    def test_hold_on_in_comfort(self):   # 23.5 넘어도(띠 밖) 수동 켬 유지
        w, a, _ = hc.manual_decide(self.m(True), 1000, "comfort", 24.5, False, self.C); self.assertEqual((w, a), (None, True))
    def test_hold_off_in_comfort(self):  # 23 밑이어도 수동 끔 유지
        w, a, _ = hc.manual_decide(self.m(False), 1000, "comfort", 21.0, False, self.C); self.assertEqual((w, a), (None, True))
    def test_frost_danger_overrides_off(self):
        w, a, _ = hc.manual_decide(self.m(False), 1000, "comfort", 2.9, False, self.C); self.assertEqual((w, a), (True, False))
    def test_frost_danger_keeps_on(self):   # 수동 켬이면 추워도 그대로(이미 켬)
        w, a, _ = hc.manual_decide(self.m(True), 1000, "frost", 2.0, False, self.C); self.assertEqual((w, a), (None, True))
    def test_max_temp_turns_off(self):
        w, a, _ = hc.manual_decide(self.m(True), 1000, "comfort", 27.0, False, self.C); self.assertEqual((w, a), (False, False))
    def test_expired(self):
        self.assertEqual(hc.manual_decide(self.m(True, left=-1), 1000, "comfort", 24.5, False, self.C)[:2], (None, False))
    def test_stale_frost_manual_off_forces_on(self):
        w, a, _ = hc.manual_decide(self.m(False), 1000, "frost", None, True, self.C); self.assertEqual((w, a), (True, False))
    def test_stale_comfort_holds(self):
        w, a, _ = hc.manual_decide(self.m(False), 1000, "comfort", None, True, self.C); self.assertEqual((w, a), (None, True))
    def test_disabled(self):
        c = dict(self.C, manual_override={"enabled": False})
        self.assertEqual(hc.manual_decide(self.m(True), 1000, "comfort", 24.5, False, c)[:2], (None, False))
    def test_config_has_block(self):
        self.assertIn("manual_override", CFG); self.assertGreater(CFG["manual_override"]["hold_min"], 0)


class GuardActDetect(unittest.TestCase):
    def test_recent_real_act(self):
        self.assertTrue(hc.guard_recent_act("OFF in=25 pred=23 @1000", 1100))

    def test_old_dry_or_empty(self):
        self.assertFalse(hc.guard_recent_act("OFF in=25 @1000", 1500))
        self.assertFalse(hc.guard_recent_act("DRY OFF in=25 @1000", 1050))
        self.assertFalse(hc.guard_recent_act("", 1000))
        self.assertFalse(hc.guard_recent_act("ON x @null", 1000))



class PredictArrival(unittest.TestCase):
    """며칠 뒤 도착: 지금 따뜻해도 예보대로 식는 것을 반영해 시작 시각을 예고(11-16: 27°C라 '선행 0h'로 나오던 문제)."""
    NOW = datetime.datetime(2026, 11, 16, 14, 0).timestamp()
    ARR = datetime.datetime(2026, 11, 20, 19, 0).timestamp()
    def series(self, temp):   # 3일치 시간별 예보
        return [(self.NOW + h * 3600, temp) for h in range(72)]
    def test_cools_then_starts_earlier_than_arrival(self):
        s = {"arrival": {"ts": self.ARR, "target": 23.5}}
        start, tin, lead = hc.predict_arrival_start(CFG, s, 27.9, self.NOW, self.series(0.0), 0.0, 1770)
        self.assertLess(start, self.ARR - 3600)            # 도착 시각 그대로(선행 0)가 아님
        self.assertLess(tin, 15)                             # 4일 동안 식은 실내
        self.assertGreaterEqual(tin, CFG["frost"]["on"])     # 동파 하한 아래로는 안 내려감
        now_based, _ = hc.arrival_plan(CFG, s, 27.9, 0.0, 1770)
        self.assertEqual(now_based, self.ARR)                # 기존 계산은 선행 0 → 의미 없음
    def test_colder_forecast_starts_earlier(self):
        s = {"arrival": {"ts": self.ARR, "target": 23.5}}
        warm = hc.predict_arrival_start(CFG, s, 27.9, self.NOW, self.series(8.0), 8.0, 1770)[0]
        cold = hc.predict_arrival_start(CFG, s, 27.9, self.NOW, self.series(-5.0), -5.0, 1770)[0]
        self.assertLess(cold, warm)
    def test_soon_matches_now_based(self):                   # 도착이 가까우면 기존 계산과 같아짐
        s = {"arrival": {"ts": self.NOW + 3 * 3600, "target": 23.5}}
        start, tin, lead = hc.predict_arrival_start(CFG, s, 10.0, self.NOW, self.series(0.0), 0.0, 1770)
        self.assertEqual(start, self.NOW)                    # 이미 시작 조건(10°C→23.5에 3h로는 부족)
    def test_no_arrival(self):
        self.assertEqual(hc.predict_arrival_start(CFG, {}, 20, self.NOW, [], 0, 1770), (None, None, None))

class PreheatLearn(unittest.TestCase):
    def test_factor(self):
        self.assertEqual(hc.learned_factor({}), 1.0)
        self.assertAlmostEqual(hc.learned_factor({"preheat_k": [1.3]}), 1.3)
        self.assertAlmostEqual(hc.learned_factor({"preheat_k": [1.0, 1.4, 1.2]}), 1.2)
        self.assertEqual(hc.learned_factor({"preheat_k": [3.0]}), hc.LEARN_MAX)
        self.assertEqual(hc.learned_factor({"preheat_k": [0.3]}), hc.LEARN_MIN)

    def _cfg(self):
        c = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "heater_config.json")))
        c["preheat"]["model"] = "1node"; return c

    def test_learn_on_reach(self):
        cfg = self._cfg(); t0 = 1_800_000_000
        st = {"mode": "comfort", "source": "arrival", "on": 23.5, "off": 24,
              "preheat_run": {"start": t0, "lead_h": 8.0, "t_in": 8, "target": 23.5, "arr_ts": t0 + 8 * 3600, "capped": False}}
        dtn = datetime.datetime.fromtimestamp(t0 + 10 * 3600)
        ch, logs = hc.schedule_step(cfg, st, 23.6, 1.0, dtn, t0 + 10 * 3600)
        self.assertNotIn("preheat_run", st)
        self.assertEqual(st["preheat_k"], [1.25])
        self.assertTrue(any("비율 1.25" in m for m in logs))

    def _sun_run(self, sun_w):
        """6h 예열 동안 매분 sun_w(W)를 넣고, 7h 예측 대비 6h에 도달."""
        cfg = self._cfg(); t0 = 1_800_000_000
        st = {"mode": "comfort", "source": "arrival", "on": 23, "off": 23.5, "preheat_k": [1.1],
              "preheat_run": {"start": t0, "lead_h": 7.5, "t_in": 6, "target": 23, "arr_ts": t0 + 8 * 3600, "capped": False}}
        logs = []
        for m in range(1, 6 * 60 + 1):
            t = t0 + m * 60; tin = 22.0 if m < 360 else 23.1
            logs += hc.schedule_step(cfg, st, tin, 0.0, datetime.datetime.fromtimestamp(t), t, sun_w=sun_w)[1]
        return st, logs

    def test_sunny_preheat_not_learned(self):
        st, logs = self._sun_run(800.0)            # 6h × 0.8kW = 4.8kWh 볕
        self.assertNotIn("preheat_run", st)
        self.assertEqual(st["preheat_k"], [1.1])   # 계수 그대로
        self.assertTrue(st["preheat_hist"][-1]["sunny"])
        self.assertAlmostEqual(st["preheat_hist"][-1]["sun_kwh"], 4.8, delta=0.1)
        self.assertTrue(any("볕 든 예열" in m for m in logs))

    def test_cloudy_preheat_learned(self):
        st, logs = self._sun_run(100.0)            # 0.6kWh < 1.0 → 학습
        self.assertEqual(st["preheat_k"], [1.1, 0.8])
        self.assertFalse(st["preheat_hist"][-1]["sunny"])
        st, _ = self._sun_run(None)                # 일사 모름 → 예전처럼 학습
        self.assertEqual(st["preheat_k"], [1.1, 0.8])

    def test_capped_not_learned_and_mode_change_drops(self):
        cfg = self._cfg(); t0 = 1_800_000_000
        st = {"mode": "comfort", "source": "arrival", "on": 23.5, "off": 24,
              "preheat_run": {"start": t0, "lead_h": 14.0, "t_in": 7, "target": 23.5, "arr_ts": t0 + 14 * 3600, "capped": True}}
        hc.schedule_step(cfg, st, 23.6, 1.0, datetime.datetime.fromtimestamp(t0 + 15 * 3600), t0 + 15 * 3600)
        self.assertNotIn("preheat_k", st)
        st2 = {"mode": "comfort", "source": "cmd", "on": 25, "off": 25.5, "preheat_run": {"start": t0, "lead_h": 5, "target": 23.5, "arr_ts": t0}}
        ch, logs = hc.schedule_step(cfg, st2, 20.0, 1.0, datetime.datetime.fromtimestamp(t0 + 3600), t0 + 3600)
        self.assertNotIn("preheat_run", st2)

    def test_learned_factor_lengthens_lead(self):
        cfg = self._cfg(); now = 1_800_000_000
        st = {"arrival": {"ts": now + 20 * 3600, "target": 23.5}}
        s0, l0 = hc.arrival_plan(cfg, st, 15.0, 5.0, 2240)
        st["preheat_k"] = [1.3]
        s1, l1 = hc.arrival_plan(cfg, st, 15.0, 5.0, 2240)
        self.assertGreater(l1, l0)

    def test_learned_factor_per_model(self):   # 2노드는 preheat_k2만 본다
        cfg = self._cfg(); cfg["preheat"]["model"] = "2node"; now = 1_800_000_000
        st = {"arrival": {"ts": now + 20 * 3600, "target": 23.5}, "t_mass": 14.0}
        _, l0 = hc.arrival_plan(cfg, st, 12.0, 0.0, 1800)
        st["preheat_k"] = [1.5]
        self.assertEqual(hc.arrival_plan(cfg, st, 12.0, 0.0, 1800)[1], l0)
        st["preheat_k2"] = [1.3]
        self.assertGreater(hc.arrival_plan(cfg, st, 12.0, 0.0, 1800)[1], l0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

R = hc.red_cfg(CFG)

class SensorOk(unittest.TestCase):
    def test_fresh_ok(self):        self.assertTrue(hc.sensor_ok(5.0, 1000, 1000 + 60_000, 30 * 60_000))
    def test_stale(self):           self.assertFalse(hc.sensor_ok(5.0, 0, 31 * 60_000, 30 * 60_000))
    def test_missing(self):
        self.assertFalse(hc.sensor_ok(None, 0, 0, 1)); self.assertFalse(hc.sensor_ok(5.0, None, 0, 1))
    def test_out_of_range(self):    # 배터리 방전 등 쓰레기값
        self.assertFalse(hc.sensor_ok(-40.0, 0, 0, 1)); self.assertFalse(hc.sensor_ok(85.0, 0, 0, 1))

class Delta(unittest.TestCase):
    def test_moves_toward_observed(self):
        d = hc.update_delta(3.0, 24.0, 22.0, 600, 3600)          # 관측 차 2.0, 10분/60분
        self.assertTrue(2.0 < d < 3.0); self.assertAlmostEqual(d, 3.0 + (1/6) * (2.0 - 3.0))
    def test_zero_dt_noop(self):    self.assertEqual(hc.update_delta(3.0, 30, 0, 0, 3600), 3.0)
    def test_clamped(self):         self.assertEqual(hc.update_delta(0.0, 50, 0, 10**6, 3600), 10.0)

class Fuse(unittest.TestCase):
    # 1층 제어(동파). 다락−1층 delta=3 → d(1층−다락) = −3
    def test_both_ok_uses_primary(self):
        self.assertEqual(hc.fuse_control("frost", 4.0, True, 7.2, True, -3.0, R), (4.0, "primary"))
    def test_primary_only(self):
        self.assertEqual(hc.fuse_control("frost", 4.0, True, None, False, -3.0, R), (4.0, "primary-only"))
    def test_fallback_frost_is_conservative(self):   # 1층 고장 → 다락 7 − 3 − 여유 1.5 = 2.5 → 켜짐 쪽
        t, src = hc.fuse_control("frost", None, False, 7.0, True, -3.0, R)
        self.assertEqual(src, "fallback"); self.assertAlmostEqual(t, 7.0 - 3.0 - R["fallback_margin_frost"])
        self.assertTrue(hc.decide_relay("frost", 3, 5, t, False, False))
    def test_fallback_comfort_no_margin(self):
        t, src = hc.fuse_control("comfort", None, False, 25.0, True, -2.0, R)
        self.assertEqual((t, src), (23.0, "fallback"))
    def test_sleep_attic_dead_uses_floor(self):       # 취침: 다락 고장 → 1층 21 + delta 2 = 23
        self.assertEqual(hc.fuse_control("sleep", None, False, 21.0, True, 2.0, R), (23.0, "fallback"))
    def test_disagree_frost_takes_colder(self):       # 1층이 20°C로 튀어도(고장) 다락 기준 추정 4−3−1.5 쪽을 믿음
        t, src = hc.fuse_control("frost", 20.0, True, 4.0, True, -3.0, R)
        self.assertEqual(src, "disagree-min"); self.assertAlmostEqual(t, 4.0 - 3.0 - R["fallback_margin_frost"])
    def test_disagree_comfort_keeps_primary(self):
        self.assertEqual(hc.fuse_control("comfort", 10.0, True, 25.0, True, -2.0, R), (10.0, "disagree"))
    def test_both_dead(self):
        self.assertEqual(hc.fuse_control("frost", None, False, None, False, -3.0, R), (None, "none"))

class Pair(unittest.TestCase):
    def test_pair(self): self.assertEqual(hc.indoor_pair(CFG), ("내부1층", "다락"))
    def test_no_attic(self):
        cfg = dict(CFG); cfg["sleep"] = {"on": 20, "off": 21}
        self.assertEqual(hc.indoor_pair(cfg), ("내부1층", None))

DM = hc.dm_cfg(CFG)

class Deadman(unittest.TestCase):
    def test_off_first_time_arms(self):   self.assertEqual(hc.deadman_action(False, None, None, DM), ("arm", 1800))
    def test_off_recent_no_write(self):    self.assertIsNone(hc.deadman_action(False, 1700, 60, DM))
    def test_off_rearm_after_interval(self): self.assertEqual(hc.deadman_action(False, 1500, 300, DM), ("arm", 1800))
    def test_off_cleared_externally_rearms(self):   # 앱에서 지웠거나 플러그 재부팅
        self.assertEqual(hc.deadman_action(False, 0, 60, DM), ("arm", 1800))
    def test_on_clears_pending(self):      self.assertEqual(hc.deadman_action(True, 1700, 60, DM), ("clear", 0))
    def test_on_clears_when_armed_unreported(self): self.assertEqual(hc.deadman_action(True, None, 60, DM), ("clear", 0))
    def test_on_nothing_pending(self):     self.assertIsNone(hc.deadman_action(True, 0, None, DM))
    def test_unknown_relay_noop(self):     self.assertIsNone(hc.deadman_action(None, 0, None, DM))
    def test_disabled(self):
        self.assertIsNone(hc.deadman_action(False, None, None, dict(DM, enabled=False)))
    def test_fires_before_freeze(self):    # 30분: 외기 −19°C, 실내 3°C에서 냉각 ~2.4°C/h → 켜질 때 ~1.8°C
        self.assertLessEqual(DM["sec"], 1800)


class TestStage(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(hc.detect_stage(720), 1); self.assertEqual(hc.detect_stage(1086), 2)
        self.assertEqual(hc.detect_stage(1775), 3); self.assertIsNone(hc.detect_stage(0)); self.assertIsNone(hc.detect_stage(2500))
    def test_stage_from_samples(self):
        self.assertEqual(hc.stage_from_samples([1049]), (None, None))                 # 표본 하나로는 판단 안 함
        self.assertEqual(hc.stage_from_samples([1049, 1760, 1771]), (3, 1760))         # 켜짐 직후 낮은 값 하나는 무시(11-15 오인)
        self.assertEqual(hc.stage_from_samples([1100, 1090, 1110, 1760]), (2, 1105))
        self.assertEqual(hc.stage_from_samples([0, 50, 1763]), (None, None))
    def test_preheat_uses_measured_P(self):
        # 1단(720W)이면 외기 0°C에서 T_eq=15°C → 목표 도달 불가 → 최대 선행
        self.assertEqual(hc.preheat_lead_hours(CFG, 5, 0, 720), CFG["preheat"]["max_lead_hours"])
        self.assertLess(hc.preheat_lead_hours(CFG, 15, 8, 1763), CFG["preheat"]["max_lead_hours"])
    def test_advice_frost(self):
        cfg = dict(CFG); cfg["stages"] = [720, 1102, 1763]
        a = hc.stage_advice(cfg, "frost", 1, 720, -12, None, None, None, False, 0, False)   # T_eq=3.3<5
        self.assertIn("동파 위험", a)
        a = hc.stage_advice(cfg, "frost", 1, 720, 0, None, None, None, False, 0, False)
        self.assertIn("예열 불가", a)
        self.assertIsNone(hc.stage_advice(cfg, "frost", 3, 1763, 0, None, None, None, False, 0, False))
        off = json.loads(json.dumps(cfg)); off["preheat"]["enabled"] = False   # 예열 꺼져 있으면 '예열 불가' 조언 없음
        self.assertIsNone(hc.stage_advice(off, "frost", 1, 720, 0, None, None, None, False, 0, False))
    def test_advice_occupied(self):
        cfg = dict(CFG); cfg["stages"] = [720, 1102, 1763]
        a = hc.stage_advice(cfg, "comfort", 1, 720, None, 10, 22.4, 23.0, True, 75, True)
        self.assertIn("출력 부족", a)
        self.assertIsNone(hc.stage_advice(cfg, "comfort", 1, 720, None, 10, 23.2, 23.0, False, 0, False))


class TestArrival(unittest.TestCase):
    def test_plan_and_start(self):
        import time as _t
        arr_ts = at(16, 0, base=datetime.datetime(2026, 11, 9)).timestamp()   # 월요일 16:00(금요일 예열과 무관)
        s = st(arrival={"ts": arr_ts, "target": 23})
        start, lead = hc.arrival_plan(CFG, s, 5, 0, 1763)
        self.assertGreater(lead, 0); self.assertLess(start, arr_ts)
        dtn = datetime.datetime.fromtimestamp(start - 60)
        ch, logs = hc.schedule_step(CFG, s, 5, 0, dtn, start - 60, 1763, 0)
        self.assertFalse(ch); self.assertEqual(s["mode"], "frost")
        dtn = datetime.datetime.fromtimestamp(start + 60)
        ch, logs = hc.schedule_step(CFG, s, 5, 0, dtn, start + 60, 1763, 0)
        self.assertTrue(ch); self.assertEqual(s["mode"], "comfort"); self.assertEqual(s["source"], "arrival"); self.assertEqual(s["on"], 23)
    def test_noshow_clears(self):
        arr_ts = at(16, 0, base=datetime.datetime(2026, 11, 9)).timestamp()
        s = st(mode="comfort", source="arrival", arrival={"ts": arr_ts, "target": 23})
        tn = arr_ts + CFG.get("arrival_noshow_hours", 3) * 3600 + 60
        ch, logs = hc.schedule_step(CFG, s, 23, 0, datetime.datetime.fromtimestamp(tn), tn, 1763, 0)
        self.assertTrue(ch); self.assertEqual(s["mode"], "frost"); self.assertNotIn("arrival", s)
    def test_low_stage_uses_max_lead(self):
        arr_ts = at(16, 0, base=datetime.datetime(2026, 11, 9)).timestamp()
        s = st(arrival={"ts": arr_ts, "target": 23})
        start, lead = hc.arrival_plan(CFG, s, 5, 0, 720)   # 1단·외기 0 → 도달 불가 → 최대 선행
        self.assertEqual(lead, CFG["preheat"]["max_lead_hours"])


class PreheatPower(unittest.TestCase):
    """무인 예열은 보조 히터도 함께 돈다 → 선행시간 계산에 보조 W를 더해 덜 일찍 시작(11-20)."""
    def aux(self, age_s, now=1_800_000_000):
        return {"updated": datetime.datetime.fromtimestamp(now - age_s).strftime("%Y-%m-%d %H:%M:%S"), "on": False}

    def test_adds_aux_when_fresh(self):
        now = 1_800_000_000
        self.assertEqual(hc.preheat_power(CFG, 1772, self.aux(60, now), now), 1772 + 470)

    def test_main_only_when_aux_stale_or_missing(self):
        now = 1_800_000_000
        self.assertEqual(hc.preheat_power(CFG, 1772, self.aux(3600, now), now), 1772)
        self.assertEqual(hc.preheat_power(CFG, 1772, None, now), 1772)
        self.assertEqual(hc.preheat_power(CFG, 1772, {"updated": "garbage"}, now), 1772)

    def test_disabled_by_config(self):
        now = 1_800_000_000
        cfg = dict(CFG); cfg["aux"] = {"enabled": True, "preheat_boost": False}
        self.assertEqual(hc.preheat_power(cfg, 1772, self.aux(60, now), now), 1772)
        cfg["aux"] = {"enabled": False}
        self.assertEqual(hc.preheat_power(cfg, 1772, self.aux(60, now), now), 1772)

    def test_excluded_when_selftest_failed(self):
        now = 1_800_000_000
        a = self.aux(60, now); a["heat_ok"] = False
        self.assertEqual(hc.preheat_power(CFG, 1772, a, now), 1772)
        a["heat_ok"] = True
        self.assertEqual(hc.preheat_power(CFG, 1772, a, now), 1772 + 470)

    def test_falls_back_to_config_watts(self):
        self.assertEqual(hc.preheat_power(CFG, None, None), CFG["preheat"]["heater_watts"])

    def test_shorter_lead_with_aux(self):
        # 식은 집(12°C)·바깥 5°C: 메인만 약 7h → 보조 포함 약 3h (11-20 실측 보정 모델)
        main = hc.preheat_lead_hours(CFG, 12, 5, 1772)
        both = hc.preheat_lead_hours(CFG, 12, 5, 1772 + 470)
        self.assertLess(both, main - 2)

    def test_calibrated_11_20(self):
        # 11-20 실측: 1층 8.8°C, 바닥외부 0~1°C에서 메인만으론 10h 안에 23.5°C 불가(실제 6h에 19°C) → 최대 선행
        cfg = dict(CFG); pre = dict(CFG["preheat"]); pre["target_temp"] = 23.5; cfg["preheat"] = pre
        self.assertEqual(hc.preheat_lead_hours(cfg, 8.8, 0.5, 1815), CFG["preheat"]["max_lead_hours"])
