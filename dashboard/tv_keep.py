# -*- coding: utf-8 -*-
"""TV 대시보드 지키기 — 구글 TV가 화면보호기(앰비언트)로 넘어가면 대시보드를 다시 캐스트한다.

구글 TV는 입력·영상 재생이 없으면 화면보호기로 넘어가고, TCL 75Q6C엔 '사용 안 함' 메뉴가 없다(11-29).
페이지에 무음 영상을 넣는 방법은 화면이 0.5초마다 깜박여서 버렸다.

동작(cron 3분마다, ~/cast-venv/bin/python):
  - tv_cast.py가 캐스트에 성공하면 표시 파일 tv_dash_wanted 를 만들고, '--stop'(텔레그램 'TV 끔')이면 지운다.
  - 표시 파일이 없으면 아무것도 안 한다(TV를 건드리지 않음).
  - TV 앱이 DashCast면 그대로. 화면보호기(Backdrop 등)면 다시 캐스트.
  - 그 밖의 앱(유튜브·넷플릭스 등)이나 앱 없음(홈 화면)이면 사람이 다른 걸 하는 것 → 표시 파일을 지우고 손 떼기.
  - TV가 꺼져 있으면(못 찾음) 표시 파일은 두고 넘어감 — 켜면 홈 화면이라 위 규칙으로 손 뗌.
기록: tv_keep.log (앱 id를 남겨 화면보호기가 어떤 id로 보이는지 확인)
"""
import os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
WANT = os.path.join(BASE, "tv_dash_wanted")
LOG = os.path.join(BASE, "tv_keep.log")
DASHCAST = "84912283"
AMBIENT_IDS = {"E8C28D3C"}                      # 크롬캐스트 Backdrop(화면보호기)
AMBIENT_WORDS = ("backdrop", "ambient", "screensaver", "화면 보호", "앰비언트")


def log(msg):
    try:
        lines = open(LOG, encoding="utf-8").readlines()[-299:] if os.path.exists(LOG) else []
        lines.append("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        open(LOG, "w", encoding="utf-8").writelines(lines)
    except Exception:
        pass


def classify(app_id, name):
    """(순수) → 'dash' | 'ambient' | 'other'."""
    if app_id == DASHCAST:
        return "dash"
    if app_id in AMBIENT_IDS or any(w in (name or "").lower() for w in AMBIENT_WORDS):
        return "ambient"
    return "other"


def main():
    if not os.path.exists(WANT):
        return 0
    import tv_cast
    tv, allc, br = tv_cast.find_tv(timeout=10)
    try:
        if not tv:
            log("TV 못 찾음(꺼짐?) — 다음에 다시")
            return 0
        tv.wait(timeout=10)
        st = tv.status
        app_id, name = (st.app_id, st.display_name) if st else (None, None)
        kind = classify(app_id, name)
        if kind == "dash":
            return 0
        if kind == "ambient":
            log("화면보호기(%s %s) → 대시보드 다시 캐스트" % (app_id, name))
            rc = tv_cast.run(tv, allc, argv=[])
            log("다시 캐스트 결과 %s" % rc)
            return 0
        log("다른 앱/홈(%s %s) → 대시보드 지키기 중지" % (app_id, name))
        try: os.remove(WANT)
        except OSError: pass
        return 0
    finally:
        try:
            if tv: tv.disconnect(timeout=5)
        except Exception:
            pass
        br.stop_discovery()


if __name__ == "__main__":
    sys.exit(main())
