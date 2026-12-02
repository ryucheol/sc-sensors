# -*- coding: utf-8 -*-
"""집(home-pi) TV 대시보드 서버 — 농막 데이터는 Tailscale로 가져오고, 라디오는 집 인터넷으로 직접.

  python3 dashboard/home_dash.py        # 0.0.0.0:8080 (HOME_DASH_PORT)

- 화면(tv.html)은 이 저장소의 것을 그대로 보낸다.
- /api/status: 농막 Pi(CABIN_DASH, 기본 http://100.119.0.27:8080)의 상태를 30초마다 미리 받아 두고 바로 준다
  (DERP 중계라 왕복 0.1초·응답 1초 넘게 걸림 → TV가 기다리지 않게). 라디오 칸만 집 상태로 바꿔 넣는다.
- 라디오(/radio.aac, /api/radio*)는 tv_dash.py 코드를 그대로 쓰되 집 Pi의 tv_radio_on/tv_radio_last 를 본다.
  농막 LTE를 쓰지 않는다. 소리는 캐스트 기기(User-Agent CrKey)와 주소 뒤 ?radio=1 로 연 기기에서만.
- 히터·메뉴를 바꾸는 요청(/api/menu*, /api/timer/ack, POST 전부)은 받지 않는다(집 TV에서 농막을 건드리지 않게).
- 집 LAN(HOME_DASH_LAN, 기본 192.168.0.0/24)에서도 응답한다.
"""
import ipaddress, json, os, subprocess, sys, threading, time, urllib.request
from urllib.parse import parse_qs
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tv_dash as td  # noqa: E402

CABIN = os.environ.get("CABIN_DASH", "http://100.119.0.27:8080").rstrip("/")
PORT = int(os.environ.get("HOME_DASH_PORT", "8080"))
REFRESH_S = 30
CAST_PY = os.path.expanduser(os.environ.get("CAST_PY", "~/cast-venv/bin/python"))
td.ALLOW.extend(ipaddress.ip_network(n) for n in os.environ.get("HOME_DASH_LAN", "192.168.0.0/24").split(","))
BLOCK = ("/api/menu", "/api/timer")              # 농막을 바꾸는 길(메뉴·타이머)
RADIO_KEYS = ("radio", "radio_st", "radio_name", "radio_icon", "radio_prog", "radio_track", "radio_vol")
_cabin = {"ts": 0, "v": None}
_tv = {}                                         # 캐스트 기기 페이지의 vis·idle(초)·ts


def fetch_cabin():
    with urllib.request.urlopen(CABIN + "/api/status", timeout=30) as r:
        return json.load(r)


def refresher():
    while True:
        try:
            _cabin["v"] = fetch_cabin(); _cabin["ts"] = time.time()
        except Exception:
            pass                                   # 못 받으면 이전 값 유지
        time.sleep(REFRESH_S)


def is_cast(ua):
    """(순수) 캐스트 기기(DashCast)인가. DashCast는 캐스트 주소의 ?radio=1 을 떼어 버려서(12-03) 페이지가 TV인 줄 모름
    → User-Agent의 CrKey로 알아본다. 집 TV IP는 DHCP라 RADIO_IPS로 못 박음."""
    return "CrKey/" in (ua or "")


def merge(cabin, radio, here):
    """(순수) 농막 상태에서 라디오 칸만 집 것으로 바꾼다."""
    s = {k: v for k, v in (cabin or {}).items() if k not in RADIO_KEYS}
    s.update(radio)
    s["radio_here"] = here
    s["ok_action"] = "clock"                       # 집 TV: 확인 짧게 = 밤 시계(농막 메뉴 대신)
    return s


class Home(td.H):
    server_version = "homedash/1"

    def log_message(self, fmt, *a):            # 라디오 요청만 남김(소리·리모컨 진단, *.log는 gitignore)
        if self.path.startswith(("/radio.aac", "/api/radio/")):
            try:
                with open(os.path.join(td.BASE, "home_dash.log"), "a", encoding="utf-8") as f:
                    f.write("%s %s %s\n" % (time.strftime("%m-%d %H:%M:%S"), self.client_address[0], fmt % a))
            except OSError:
                pass

    def _is_cast(self):
        return is_cast(self.headers.get("User-Agent"))

    def do_GET(self):
        if not self._allowed():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        path = self.path.split("?")[0]
        if path.startswith(BLOCK):
            return self._send(404, "not here", "text/plain; charset=utf-8")
        if path == "/api/status":
            if _cabin["v"] is None:
                try: _cabin["v"] = fetch_cabin(); _cabin["ts"] = time.time()
                except Exception as e:
                    return self._send(502, json.dumps({"error": "cabin: %s" % e}), "application/json")
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            if self._is_cast():                    # TV 화면이 보이나(home_keep.py가 /api/tvvis로 읽음)
                qs = parse_qs(q)
                vis, idle = (qs.get("vis") or ["?"])[0], int((qs.get("idle") or ["0"])[0] or 0)
                if vis == "hidden" and _tv.get("vis") != "hidden":   # 가려진 순간의 입력 없던 시간(화면보호기 판단용)
                    _tv.update(hid_idle=idle, hid_ts=time.time())
                _tv.update(vis=vis, idle=idle, ts=time.time(), ip=self.client_address[0])
            here = self._is_cast() or td.radio_here(self.client_address[0], q)
            s = merge(_cabin["v"], td.radio_info(), here)
            return self._send(200, json.dumps(s, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/tvvis":                   # 캐스트 기기 페이지가 마지막으로 알린 화면 상태
            return self._send(200, json.dumps(dict(_tv, age=round(time.time() - _tv["ts"]) if _tv.get("ts") else None)),
                              "application/json")
        if path == "/api/screen":                  # 리모컨 확인 짧게 → 밤 시계로(캐스트는 cast-venv의 home_keep.py가)
            if not td.same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            try:
                subprocess.Popen([CAST_PY, os.path.join(td.HERE, "home_keep.py"), "--clock"], cwd=td.BASE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return self._send(200, json.dumps({"ok": True}), "application/json")
            except OSError as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}), "application/json")
        if path == "/radio.aac" and self._is_cast():   # tv_dash._radio는 IP·?radio=1만 봄 → 캐스트 기기는 표시를 붙여 줌
            self.path += ("&" if "?" in self.path else "?") + "radio=1"
        return super().do_GET()                    # 화면·라디오·beacon은 tv_dash 그대로(집 Pi 파일)

    def do_POST(self):
        return self._send(405, "read-only", "text/plain; charset=utf-8")


if __name__ == "__main__":
    threading.Thread(target=refresher, daemon=True).start()
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer(("0.0.0.0", PORT), Home).serve_forever()
