#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""집 TV에 농막 대시보드 띄우기용 **읽기 전용 중계**(집 Pi에서 실행, 12-02).

집 TV(구글 TV·크롬캐스트)는 Tailscale에 없어서 농막 Pi 대시보드(http://pi:8080)에 바로 못 간다.
집 Pi(Tailscale 안)가 집 LAN에서 이 주소를 대신 열어 준다:  TV → http://<집 Pi>:8080/ → (Tailscale) → 농막 Pi.

농막 LTE를 아끼고 농막 기기를 집에서 건드리지 않도록:
  - 화면(tv.html)은 1시간, 상태(/api/status)는 STATUS_TTL초(기본 60초) 동안 캐시 → 농막으로는 분당 한 번 이하
  - 라디오는 늘 꺼짐으로 답한다(/api/radio는 농막에 묻지 않음, /radio.aac는 막음 — 라디오 중계는 시간당 수십 MB)
  - 리모컨 메뉴·라디오 바꾸기·타이머 확인 등 상태를 바꾸는 요청은 모두 막음(403)
실행:  python3 dashboard/home_view.py            (환경변수 FARM_DASH=http://pi:8080, PORT=8080, STATUS_TTL=60)
캐스트: TV_DASH_URL=http://<집 Pi IP>:8080/ TV_CAST_NAME=<집 TV 이름 일부> ~/cast-venv/bin/python dashboard/tv_cast.py
"""
import os, sys, json, time, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FARM = os.environ.get("FARM_DASH", "http://pi:8080").rstrip("/")
PORT = int(os.environ.get("PORT", "8080"))
STATUS_TTL = int(os.environ.get("STATUS_TTL", "60"))
PAGE_TTL = 3600
RADIO_OFF = {"radio": False, "radio_st": None, "radio_vol": 1.0}
BEACON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tv_dash_beacon.log")


def log_beacon(client_ip, query, path=None):
    """TV 화면이 열리면 보내는 비콘을 tv_cast.py가 읽는 형식으로 남긴다(캐스트 '화면 열림 확인'용, 최근 50줄)."""
    path = path or BEACON
    from urllib.parse import unquote
    ln = "%s %s %s\n" % (time.strftime("%m-%d %H:%M:%S"), client_ip, unquote(query)[:1500])
    old = open(path, encoding="utf-8").readlines()[-49:] if os.path.exists(path) else []
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(old + [ln])


def route(method, path):
    """요청 → 'page' | 'status' | 'radio_off' | 'noop' | 'deny' (순수)."""
    p = path.split("?", 1)[0]
    if method == "GET" and p in ("/", "/index.html"):
        return "page"
    if method == "GET" and p == "/api/status":
        return "status"
    if method == "GET" and p == "/api/radio":
        return "radio_off"
    if p in ("/api/beacon", "/favicon.ico"):
        return "noop"
    return "deny"           # /radio.aac, /api/radio/*, /api/menu*, /api/timer/ack, 그 밖의 모든 것


def sanitize(status):
    """농막 상태 JSON에서 라디오를 끈 것으로 고친다(집 TV에서 라디오가 켜지지 않게, 순수)."""
    s = dict(status)
    s["radio"] = False
    s["radio_here"] = False
    s.pop("radio_st", None)
    s["view"] = "home"
    return s


class Cache:
    """키별 (시각, 값). 만료 전이면 저장값, 아니면 fetch()로 새로. 실패하면 오래된 값이라도 돌려준다."""

    def __init__(self, clock=time.time):
        self.clock, self.data, self.lock = clock, {}, threading.Lock()

    def get(self, key, ttl, fetch):
        with self.lock:
            hit = self.data.get(key)
            if hit and self.clock() - hit[0] < ttl:
                return hit[1], "hit"
        try:
            val = fetch()
        except Exception:
            if hit:
                return hit[1], "stale"
            raise
        with self.lock:
            self.data[key] = (self.clock(), val)
        return val, "miss"


CACHE = Cache()


def _farm(path, timeout=15):
    with urllib.request.urlopen(FARM + path, timeout=timeout) as r:
        return r.read()


class H(BaseHTTPRequestHandler):
    server_version = "home-view/1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _handle(self, method):
        r = route(method, self.path)
        try:
            if r == "page":
                b, _ = CACHE.get("page", PAGE_TTL, lambda: _farm("/"))
                return self._send(200, b, "text/html; charset=utf-8")
            if r == "status":
                b, how = CACHE.get("status", STATUS_TTL, lambda: _farm("/api/status?vis=visible"))
                s = sanitize(json.loads(b.decode("utf-8")))
                s["view_cache"] = how
                return self._send(200, json.dumps(s, ensure_ascii=False))
            if r == "radio_off":
                return self._send(200, json.dumps(RADIO_OFF))
            if r == "noop":
                if self.path.startswith("/api/beacon"):
                    try: log_beacon(self.client_address[0], self.path.split("?", 1)[1] if "?" in self.path else "")
                    except Exception: pass
                return self._send(204, b"", "text/plain")
            return self._send(403, "읽기 전용(집 화면)", "text/plain; charset=utf-8")
        except Exception as e:
            return self._send(502, json.dumps({"error": "농막 Pi에 닿지 않음: %s" % e}, ensure_ascii=False))

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print("집 화면 중계: http://0.0.0.0:%d/ → %s (상태 %d초 캐시, 읽기 전용)" % (PORT, FARM, STATUS_TTL), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
