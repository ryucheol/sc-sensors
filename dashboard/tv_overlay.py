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
  adb는 tv_dash_wanted가 있을 때만 부른다(평소엔 매분 adb 안 함). adb가 안 되면 그냥 보인다.
설정 파일 tv_overlay.json(gitignore): {"enabled": true, "host": "10.42.0.14", "port": 5001}
  끄기: enabled=false → 다음 실행에서 표시를 지움.
실행: python3 dashboard/tv_overlay.py [--dry-run|--off]   테스트: cd dashboard && python3 -m unittest test_tv_overlay
"""
import os, sys, json, time, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "heater"))
from temp_rate import floor_rate, fmt_rate

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
CFG = os.path.join(BASE, "tv_overlay.json")
LATEST = os.path.join(BASE, "latest.json")
WANT = os.path.join(BASE, "tv_dash_wanted")
CAST_PKG = "com.google.android.apps.mediashell"
DEFAULT = {"enabled": True, "host": "10.42.0.14", "port": 5001, "id": "cabin_temps", "stale_min": 15,
           "expiration": "3m", "background": "#99000000"}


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


def build_message(latest, now, rate, stale_min=15):
    """(순수) 오버레이 한 줄: 1층 온도(시간당 변화) · 다락 온도(사용자 12-26: 이 세 개만). 오래된 센서 값은 '--'."""
    def t(name):
        e = (latest or {}).get(name) or {}
        v, ms = e.get("temp"), e.get("time_ms")
        return v if (v is not None and ms and now - ms / 1000.0 <= stale_min * 60) else None
    return "1층 %s° (%s)  ·  다락 %s°" % (fmt(t("내부1층")), fmt_rate(rate), fmt(t("다락")))


def hide_for_dashboard(wanted, pkg):
    """(순수) 대시보드 캐스트가 맨 앞이면 True."""
    return bool(wanted) and pkg == CAST_PKG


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


def post(c, body):
    req = urllib.request.Request("http://%s:%s/notify_fixed" % (c["host"], c["port"]),
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.status


def main(argv):
    c = cfg()
    wanted = os.path.exists(WANT)
    hide = wanted and hide_for_dashboard(wanted, front_pkg(c))
    if "--off" in argv or not c.get("enabled", True) or hide:
        body = {"id": c["id"], "visible": False}
    else:
        now = time.time()
        msg = build_message(load(LATEST, {}), now, floor_rate(now), c["stale_min"])
        body = {"id": c["id"], "visible": True, "message": msg, "icon": "mdi:thermometer",
                "messageColor": "#FFFFFF", "iconColor": "#FFB347", "borderColor": "#00000000",
                "backgroundColor": c["background"], "shape": "rounded", "expiration": c["expiration"]}
    if "--dry-run" in argv:
        print(json.dumps(body, ensure_ascii=False)); return 0
    try:
        post(c, body)
    except Exception as e:      # TV 꺼짐·앱 없음 — 조용히 넘어감(매분 재시도)
        if "-v" in argv:
            print("오버레이 전송 실패: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
