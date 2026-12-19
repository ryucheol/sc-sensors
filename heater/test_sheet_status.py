# -*- coding: utf-8 -*-
import os, sys, json, time, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import sheet_cmd_poll as scp


class PreheatStarted(unittest.TestCase):
    def test_started(self):
        self.assertEqual(scp.preheat_started({"mode": "comfort", "source": "arrival", "since": 123.0}), 123.0)
        self.assertEqual(scp.preheat_started({"mode": "comfort", "source": "preheat", "since": 5}), 5)

    def test_not_started(self):
        self.assertIsNone(scp.preheat_started({"mode": "frost", "source": "cmd", "since": 1}))
        self.assertIsNone(scp.preheat_started({"mode": "comfort", "source": "cmd", "since": 1}))   # 사람이 '난방'
        self.assertIsNone(scp.preheat_started({}))
        self.assertIsNone(scp.preheat_started(None))


class Margin(unittest.TestCase):
    def test_numbers(self):   # 11-20 밤: 1760 W, UA 60, 목표 25, 바깥 −1 → 1.13, 최고 28
        r, tmax = scp.heat_margin(1760, 60, 25.0, -1.0)
        self.assertAlmostEqual(r, 1.128, places=2); self.assertAlmostEqual(tmax, 28.3, places=1)

    def test_none_cases(self):
        self.assertIsNone(scp.heat_margin(1760, 60, 5.0, 8.0))   # 바깥이 더 따뜻
        self.assertIsNone(scp.heat_margin(None, 60, 25, 0))
        self.assertIsNone(scp.heat_margin(1760, 60, 25, None))


class StatusText(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.old = scp.BASE; scp.BASE = self.d
        self.arr = time.time() + 3 * 3600

    def tearDown(self):
        scp.BASE = self.old

    def write(self, state, status):
        json.dump(state, open(os.path.join(self.d, "heater_state.json"), "w"))
        json.dump(status, open(os.path.join(self.d, "heater_status.json"), "w"))

    def test_shows_started_instead_of_estimate(self):
        since = time.time() - 6 * 3600
        self.write({"mode": "comfort", "on": 23.5, "off": 24, "source": "arrival", "since": since},
                   {"relay": True, "arrival": {"ts": self.arr}, "arrival_start_est": time.time() + 600})
        t = scp.status_text()
        self.assertIn("예열 중(%s 시작)" % time.strftime("%m-%d %H:%M", time.localtime(since)), t)
        self.assertNotIn("예상시작", t)

    def test_shows_estimate_before_start(self):
        self.write({"mode": "frost", "on": 3, "off": 5, "source": "cmd", "since": 1},
                   {"relay": False, "arrival": {"ts": self.arr}, "arrival_start_est": time.time() + 600})
        self.assertIn("예상시작", scp.status_text())


class ArrivalStartText(unittest.TestCase):
    """12-20: 예고만 보여 계속 '지금'으로 밀려 보이던 문제 — 실제 판단(est) 먼저."""
    def test_est_then_pred(self):
        now = time.mktime((2026, 12, 20, 2, 20, 0, 0, 0, -1)); arr = now + 10.67 * 3600
        s = {"arrival_start_est": arr - 9.78 * 3600, "arrival_lead_h": 9.78,
             "arrival_start_pred": now - 60, "arrival_lead_pred_h": 12.0, "arrival_tin_pred": 5.4}
        t = scp.arrival_start_text(s, now)
        self.assertTrue(t.startswith("예상시작 12-20 03:13(실제 판단, 선행 9.8h)"), t)
        self.assertIn("보수 예고로는 지금 시작(선행 12.0h 상한)", t)

    def test_close_pred_hidden_and_due(self):
        now = time.mktime((2026, 12, 20, 2, 20, 0, 0, 0, -1))
        t = scp.arrival_start_text({"arrival_start_est": now + 3600, "arrival_start_pred": now + 3000}, now)
        self.assertNotIn("보수", t)
        self.assertIn("예상시작 곧", scp.arrival_start_text({"arrival_start_est": now - 30}, now))
        t = scp.arrival_start_text({"arrival_start_pred": now + 7200, "arrival_lead_pred_h": 5, "arrival_tin_pred": 6}, now)
        self.assertTrue(t.startswith("예상시작 보수 예고 12-20 04:20"), t)
        self.assertEqual(scp.arrival_start_text({}, now), "")


class SheetPoll(unittest.TestCase):
    def test_due(self):
        self.assertTrue(scp.due_now("comfort", 4, "wlan0"))
        self.assertFalse(scp.due_now("comfort", 5, "wlan0"))
        self.assertTrue(scp.due_now("sleep", 0, "wlan0"))
        self.assertFalse(scp.due_now("comfort", 4, "eth1"))     # LTE만이면 매시 7분
        self.assertTrue(scp.due_now("comfort", 7, "eth1"))
        self.assertFalse(scp.due_now("frost", 4, "wlan0"))      # 무인: 매시 7분
        self.assertTrue(scp.due_now("frost", 7, None))

    def test_allowed(self):
        for t in ("도착 16:00", "난방 25", "동파", "취침", "선풍기 켜", "조리 40분", "환기 끝", "다락등 켜", "상태", "보조 꺼"):
            self.assertTrue(scp.sheet_allowed(t), t)
        for t in ("공유 2시간", "점검", "기상", "", "아무말"):
            self.assertFalse(scp.sheet_allowed(t), t)


class AuxText(unittest.TestCase):
    def test_on_heating(self):
        self.assertEqual(scp.aux_text({"on": True, "watt": 468.2}, short=True), "보조히터 ON 468W")

    def test_on_no_power(self):   # 릴레이는 켜졌는데 본체 스위치가 꺼진 경우
        self.assertIn("본체 스위치", scp.aux_text({"on": True, "watt": 0.0}, short=True))

    def test_full(self):
        t = scp.aux_text({"on": False, "watt": 0, "why": "자동: 동파 모드 평시", "heat_ok": True,
                          "heat_ok_ts": time.mktime((2026, 11, 22, 1, 20, 0, 0, 0, -1)), "updated": "2026-11-22 07:30:00"})
        self.assertTrue(t.startswith("보조히터 OFF — 자동"))
        self.assertIn("자가 점검 정상(11-22 01:20)", t); self.assertIn("11-22 07:30 기준", t)

    def test_empty(self):
        self.assertEqual(scp.aux_text(None), "보조히터 OFF")


if __name__ == "__main__":
    unittest.main()
