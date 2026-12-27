#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TV 오버레이(사용자 12-26): 유튜브 등 다른 앱 위에 현재 온도를 작게 띄운다 — TCL Google TV + TvOverlay 앱
(com.tabdeveloper.tvoverlay, Play 스토어). cron 매분.

TvOverlay REST: POST http://TV:port/notify_fixed {"id","message","icon","messageColor","backgroundColor","shape","expiration","visible"}
  - 같은 id로 다시 보내면 내용이 바뀜, visible:false면 지움.
  - expiration을 3분으로 걸어 Pi가 죽거나 끄면 TV에서 저절로 사라진다(낡은 온도가 남지 않게).
권한: 다른 앱 위에 그리기 — adb shell appops set com.tabdeveloper.tvoverlay SYSTEM_ALERT_WINDOW allow
대시보드 캐스트 중엔 숨김(사용자 12-26): tv_dash_wanted(tv_cast.py가 만듦)가 있고 TV 맨 앞 화면이 캐스트
  (com.google.android.apps.mediashell)면 visible:false — 대시보드에 이미 온도가 크게 나옴. 유튜브 등으로 넘어가면 다시 보임.
  TvOverlay 자체 시계도 같이 숨긴다(POST /set/overlay clockOverlayVisibility 0, 벗어나면 clock_visibility로 되돌림).
  시계 설정은 바뀔 때(숨김↔보임)만 보낸다 — 사용자가 앱에서 바꾼 값을 매분 덮어쓰지 않게(상태 tv_overlay_state.json).
  adb는 tv_dash_wanted가 있을 때만 부른다(평소엔 매분 adb 안 함). adb가 안 되면 그냥 보인다.
설정 파일 tv_overlay.json(gitignore): {"enabled": true, "host": "10.42.0.14", "port": 5001, "clock_visibility": 95}
  끄기: enabled=false → 다음 실행에서 표시를 지움.
실행: python3 dashboard/tv_overlay.py [--dry-run|--off]   테스트: cd dashboard && python3 -m unittest test_tv_overlay
"""
import os, sys, json, time, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "heater"))
from temp_rate import floor_rate_info, fmt_info

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
CFG = os.path.join(BASE, "tv_overlay.json")
LATEST = os.path.join(BASE, "latest.json")
WANT = os.path.join(BASE, "tv_dash_wanted")
STATE = os.path.join(BASE, "tv_overlay_state.json")
CAST_PKG = "com.google.android.apps.mediashell"
DEFAULT = {"enabled": True, "host": "10.42.0.14", "port": 5001, "id": "cabin_temps", "stale_min": 15,
           "expiration": "3m", "background": "#99000000", "clock_visibility": 95}


def load(p, d=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return d


def cfg():
    c = dict(DEFAULT)
    c.update(load(CFG, {}) or {})
    return c


def fmt(t):
    return "--" if t is None else ("%.1f" % t).replace("-", "−")


def build_message(latest, now, info, stale_min=15):
    """(순수) 오버레이 한 줄: 1층 온도·습도(변화율) · 다락 온도(사용자 12-26) · 바깥(바닥외부, 12-27). 오래된 센서 값은 '--'."""
    def t(name, key="temp"):
        e = (latest or {}).get(name) or {}
        v, ms = e.get(key), e.get("time_ms")
        return v if (v is not None and ms and now - ms / 1000.0 <= stale_min * 60) else None
    h = t("내부1층", "hum")
    hs = "%d%%" % round(h) if h is not None else "--%"
    return "1층 %s° %s (%s)  ·  다락 %s°  ·  바깥 %s°" % (fmt(t("내부1층")), hs, fmt_info(info, short=True), fmt(t("다락")), fmt(t("바닥외부")))


def hide_for_dashboard(wanted, pkg, page=""):
    """(순수) (온도 숨김, TvOverlay 시계 숨김). 캐스트가 맨 앞일 때:
    대시보드·내 시계 모두 둘 다 숨김. 시계 화면의 온도는 페이지 안 상자로(tv_dash CLOCK_TEMP_JS) —
    TvOverlay는 캐스트 화면 위에 그려지지 않음(12-26 12:00 시험)."""
    if not (bool(wanted) and pkg == CAST_PKG):
        return False, False
    return True, True


def wanted_page():
    """tv_dash_wanted 둘째 줄(tv_cast.py: 시계면 '--clock …', 대시보드면 빈칸)."""
    try:
        lines = open(WANT, encoding="utf-8").read().splitlines()
        return lines[1].strip() if len(lines) > 1 else ""
    except OSError:
        return ""


def front_pkg(c):
    """TV 맨 앞 앱 패키지 또는 None(adb 실패)."""
    import subprocess
    tv = "%s:%s" % (c["host"], c.get("adb_port", 5555))
    try:
        r = subprocess.run(["adb", "-s", tv, "shell", "dumpsys activity activities | grep -m1 mResumedActivity"],
                           capture_output=True, text=True, timeout=8)
    except Exception:
        return None
    for tok in (r.stdout or "").split():
        if "/" in tok:
            return tok.split("/", 1)[0]
    return None


def clock_change(hide, st, c):
    """(순수) 시계 설정을 보낼 값(0~95) 또는 None(바뀐 것 없음).
    숨길 땐 매번 0을 보낸다 — 사용자가 앱에서 시계를 다시 켜면 대시보드 위에 남던 것(12-26 09:45). 되돌리기는 바뀔 때 한 번만."""
    if hide:
        return 0
    if not (st or {}).get("clock_hidden"):
        return None
    return 0 if hide else int(c.get("clock_visibility", 95))


def post(c, body, path="/notify_fixed"):
    req = urllib.request.Request("http://%s:%s%s" % (c["host"], c["port"], path),
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.status


def main(argv):
    c = cfg()
    wanted = os.path.exists(WANT)
    hide, hide_clock = hide_for_dashboard(wanted, front_pkg(c), wanted_page()) if wanted else (False, False)
    if "--off" in argv or not c.get("enabled", True) or hide:
        body = {"id": c["id"], "visible": False}
    else:
        now = time.time()
        msg = build_message(load(LATEST, {}), now, floor_rate_info(now), c["stale_min"])
        body = {"id": c["id"], "visible": True, "message": msg, "icon": "mdi:thermometer",
                "messageColor": "#FFFFFF", "iconColor": "#FFB347", "borderColor": "#00000000",
                "backgroundColor": c["background"], "shape": "rounded", "expiration": c["expiration"]}
    st = load(STATE, {}) or {}
    cv = clock_change(hide_clock, st, c)
    if "--dry-run" in argv:
        print(json.dumps(body, ensure_ascii=False), "| 시계:", cv); return 0
    if cv is not None:
        try:
            post(c, {"clockOverlayVisibility": cv}, "/set/overlay")
            st["clock_hidden"] = bool(hide_clock)
            json.dump(st, open(STATE, "w", encoding="utf-8"))
        except Exception as e:
            if "-v" in argv:
                print("시계 설정 실패: %s" % e)
    try:
        post(c, body)
    except Exception as e:      # TV 꺼짐·앱 없음 — 조용히 넘어감(매분 재시도)
        if "-v" in argv:
            print("오버레이 전송 실패: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
