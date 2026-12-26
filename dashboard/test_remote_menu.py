# -*- coding: utf-8 -*-
"""remote_menu 단위 테스트. 실행: cd dashboard && python3 -m unittest test_remote_menu"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import remote_menu as rm

NOW = 1_800_000_000
CTX = {"heater_state": {"mode": "comfort", "on": 23.0, "off": 23.5},
       "fan_cmd": {"mode": "on", "ts": NOW - 600}, "aux_cmd": {"mode": "off", "ts": NOW - 5 * 3600},
       "radio": "venice", "now": NOW}


class Menu(unittest.TestCase):
    def test_describe_current_values(self):
        d = {x["id"]: x for x in rm.describe(CTX)}
        self.assertEqual(d["temp"]["cur"], 23.0)
        self.assertEqual(d["mode"]["cur"], "comfort")
        self.assertEqual(d["fan"]["cur"], "on")          # 10분 전 수동 켜기 → 유지 중
        self.assertEqual(d["aux"]["cur"], "auto")        # 5시간 전 수동은 지나서 자동
        self.assertEqual(d["radio"]["cur"], "venice")
        self.assertIsNone(d["light"]["cur"])
        self.assertIn({"v": "off", "t": "끄기"}, d["radio"]["options"])
        items = rm.describe(CTX)
        self.assertEqual(items[0]["id"], "screen"); self.assertEqual(items[0]["pick"], "clock")   # 맨 앞 TV 화면, 확인 = 시계
        self.assertNotIn("timer", [x["id"] for x in items])

    def test_commands(self):
        self.assertEqual(rm.command("temp", "23.5", CTX), ("난방 23.5", None))
        self.assertEqual(rm.command("temp", 22.26, CTX)[0], "난방 22.5")      # 0.5 단위로 맞춤
        sleep = dict(CTX, heater_state={"mode": "sleep", "on": 22})
        self.assertEqual(rm.command("temp", "22", sleep), ("취침 22", None))
        self.assertEqual(rm.command("mode", "sleep", CTX), ("취침", None))
        self.assertEqual(rm.command("fan", "auto", CTX), ("선풍기 자동", None))
        self.assertEqual(rm.command("aux", "on", CTX), ("보조 켜", None))
        self.assertEqual(rm.command("light", "off", CTX), ("다락등 꺼", None))
        self.assertEqual(rm.command("radio", "venice", CTX), ("라디오 3", None))
        self.assertEqual(rm.command("radio", "off", CTX), ("라디오 끔", None))
        self.assertEqual(rm.command("screen", "clock", CTX), ("시계", None))

    def test_rejects(self):
        self.assertIsNone(rm.command("temp", "30", CTX)[0])          # 범위 밖
        self.assertIsNone(rm.command("temp", "abc", CTX)[0])
        self.assertIsNone(rm.command("mode", "frost", CTX)[0])       # 동파는 리모컨 메뉴에 없음
        self.assertIsNone(rm.command("fan", "max", CTX)[0])
        self.assertIsNone(rm.command("nope", "1", CTX)[0])
        self.assertIsNone(rm.command("screen", "dash", CTX)[0])      # 이미 대시보드


if __name__ == "__main__":
    unittest.main()
