#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""연결 지속형 시트 명령(Link·next_wait·daemon_alive) 테스트. 실행: cd heater && python3 test_sheet_link.py"""
import os, sys, json, http.client, unittest
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import sheet_cmd_poll as scp


class FakeResp:
    def __init__(self, status, body=b"", loc=None, close=False):
        self.status, self._b, self._loc, self.will_close = status, body, loc, close
    def read(self): return self._b
    def getheader(self, k): return self._loc if k == "Location" else None


class FakeConn:
    """호출마다 script(목록)에서 응답을 꺼냄. 'dead'면 서버가 닫은 연결처럼 RemoteDisconnected."""
    log = []
    def __init__(self, host, script):
        self.host, self.script, self.sock, self.timeout, self.closed = host, script, None, None, False
    def request(self, method, path, body=None, headers=None):
        FakeConn.log.append((self.host, method, path))
        self._next = self.script[self.host].pop(0)
    def getresponse(self):
        if self._next == "dead": raise http.client.RemoteDisconnected("closed")
        return self._next
    def close(self): self.closed = True


def link_with(script):
    made = []
    def fac(h, t):
        c = FakeConn(h, script); made.append(c); return c
    return scp.Link(factory=fac), made


URL = "https://script.google.com/macros/s/X/exec"
ECHO = "https://script.googleusercontent.com/macros/echo?k=1"


class LinkTest(unittest.TestCase):
    def test_redirect_and_reuse(self):
        ok = json.dumps({"ok": True, "commands": []}).encode()
        script = {"script.google.com": [FakeResp(302, loc=ECHO), FakeResp(302, loc=ECHO)],
                  "script.googleusercontent.com": [FakeResp(200, ok), FakeResp(200, ok)]}
        link, made = link_with(script)
        self.assertEqual(link.post_json(URL, {"a": 1})["ok"], True)
        self.assertTrue(link.fresh); self.assertEqual(link.opened, 2)
        self.assertEqual(link.post_json(URL, {"a": 1})["ok"], True)
        self.assertFalse(link.fresh); self.assertEqual(link.opened, 2); self.assertEqual(link.reused, 2)

    def test_server_closed_reconnects_once(self):
        ok = json.dumps({"ok": True}).encode()
        script = {"script.google.com": [FakeResp(302, loc=ECHO), "dead", FakeResp(302, loc=ECHO)],
                  "script.googleusercontent.com": [FakeResp(200, ok), FakeResp(200, ok)]}
        link, made = link_with(script)
        link.post_json(URL, {})
        self.assertTrue(link.post_json(URL, {})["ok"])   # 닫힌 연결 → 새로 맺어 다시 보냄
        self.assertTrue(link.fresh); self.assertEqual(link.opened, 3)

    def test_http_error(self):
        link, _ = link_with({"script.google.com": [FakeResp(500, b"x")]})
        with self.assertRaises(RuntimeError): link.post_json(URL, {})


class WaitTest(unittest.TestCase):
    def test_schedule(self):
        F, S, P = scp.KA_FAST_S, scp.KA_SLOW_S, scp.KA_PRESENT_S
        self.assertEqual(scp.next_wait("comfort", "wlan0", True, 0, {}), P)     # 재실+Wi-Fi 2분
        self.assertEqual(scp.next_wait("frost", "eth1", False, 0, {}, ok=False), S)
        ks = {}
        self.assertEqual(scp.next_wait("frost", "eth1", True, 0, ks), F)        # 첫 연결 직후 → 5분 시험
        self.assertEqual(scp.next_wait("frost", "eth1", False, F, ks), F)       # 5분 뒤 재사용 성공 → 계속 5분
        w = [scp.next_wait("frost", "eth1", True, F, ks)]                        # 5분을 못 버팀 → 10분 × 6
        for _ in range(5): w.append(scp.next_wait("frost", "eth1", True, S, ks))
        self.assertEqual(w, [S] * 6)
        self.assertEqual(scp.next_wait("frost", "eth1", True, S, ks), F)        # 1시간 뒤 다시 5분 시험

    def test_daemon_alive(self):
        self.assertTrue(scp.daemon_alive(1000.0, {"ts": 900.0}))
        self.assertFalse(scp.daemon_alive(10000.0, {"ts": 900.0}))
        self.assertFalse(scp.daemon_alive(1000.0, {}))


if __name__ == "__main__":
    unittest.main()
