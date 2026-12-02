# -*- coding: utf-8 -*-
"""home_view(집 TV용 읽기 전용 중계) 시험: python3 -m unittest dashboard/test_home_view.py"""
import os, sys, json, unittest, threading, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import home_view as hv


class Pure(unittest.TestCase):
    def test_route(self):
        self.assertEqual(hv.route("GET", "/"), "page")
        self.assertEqual(hv.route("GET", "/api/status?vis=visible&t=1"), "status")
        self.assertEqual(hv.route("GET", "/api/radio?t=1"), "radio_off")
        for p in ("/radio.aac?x", "/api/radio/toggle", "/api/radio/step?d=1", "/api/radio/gain?d=1", "/api/menu"):
            self.assertEqual(hv.route("GET", p), "deny", p)
        self.assertEqual(hv.route("POST", "/api/menu/apply?id=x"), "deny")
        self.assertEqual(hv.route("POST", "/api/timer/ack"), "deny")
        self.assertEqual(hv.route("POST", "/api/status"), "deny")
        self.assertEqual(hv.route("GET", "/api/beacon?x"), "noop")

    def test_sanitize(self):
        s = hv.sanitize({"radio": True, "radio_here": True, "radio_st": "kbs", "t1": 17.1})
        self.assertEqual((s["radio"], s["radio_here"], "radio_st" in s, s["t1"]), (False, False, False, 17.1))

    def test_beacon_format(self):
        import tempfile
        fn = os.path.join(tempfile.mkdtemp(), "b.log")
        for i in range(55): hv.log_beacon("192.168.0.50", "%7B%22w%22%3A1920%7D", fn)
        lines = open(fn, encoding="utf-8").readlines()
        self.assertEqual(len(lines), 50)
        self.assertIn(" 192.168.0.50 ", lines[-1])           # tv_cast.page_loaded가 찾는 꼴
        self.assertIn('{"w":1920}', lines[-1])

    def test_cache(self):
        now = [1000.0]
        c = hv.Cache(clock=lambda: now[0]); calls = []
        f = lambda: calls.append(1) or b"v%d" % len(calls)
        self.assertEqual(c.get("k", 60, f), (b"v1", "miss"))
        now[0] += 30; self.assertEqual(c.get("k", 60, f), (b"v1", "hit"))
        now[0] += 31; self.assertEqual(c.get("k", 60, f), (b"v2", "miss"))
        now[0] += 61
        def boom(): raise OSError("down")
        self.assertEqual(c.get("k", 60, boom), (b"v2", "stale"))      # 농막이 안 닿으면 지난 값
        with self.assertRaises(OSError): c.get("new", 60, boom)


class EndToEnd(unittest.TestCase):
    """가짜 농막 대시보드 → home_view → 요청. 농막에 간 요청 수도 센다."""

    @classmethod
    def setUpClass(cls):
        cls.hits = []

        class Farm(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(s):
                cls.hits.append(s.path)
                if s.path.startswith("/api/status"):
                    b = json.dumps({"radio": True, "radio_here": True, "radio_st": "kbs", "t1": 17.1}).encode()
                elif s.path == "/":
                    b = "<html>농막</html>".encode()
                else:
                    b = b"x"
                s.send_response(200); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)

        cls.farm = ThreadingHTTPServer(("127.0.0.1", 0), Farm)
        threading.Thread(target=cls.farm.serve_forever, daemon=True).start()
        hv.FARM = "http://127.0.0.1:%d" % cls.farm.server_address[1]
        hv.CACHE = hv.Cache()
        cls.home = ThreadingHTTPServer(("127.0.0.1", 0), hv.H)
        threading.Thread(target=cls.home.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.home.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.farm.shutdown(); cls.home.shutdown()

    def get(self, path, data=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=data), timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_flow(self):
        self.assertEqual(self.get("/")[1].decode(), "<html>농막</html>")
        for _ in range(5):
            code, b = self.get("/api/status?vis=visible&t=1")
            s = json.loads(b)
            self.assertEqual((code, s["radio"], s["radio_here"], s["t1"]), (200, False, False, 17.1))
        self.assertEqual(json.loads(self.get("/api/radio?t=1")[1])["radio"], False)
        self.assertEqual(self.get("/radio.aac?kbs")[0], 403)
        self.assertEqual(self.get("/api/radio/toggle")[0], 403)
        self.assertEqual(self.get("/api/menu/apply?id=x", data=b"")[0], 403)
        farm_status = [p for p in self.hits if p.startswith("/api/status")]
        self.assertEqual(len(farm_status), 1)                  # 5번 물어도 농막에는 한 번(캐시)
        self.assertFalse(any("radio" in p or "menu" in p for p in self.hits))


if __name__ == "__main__":
    unittest.main()
