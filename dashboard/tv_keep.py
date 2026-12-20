# -*- coding: utf-8 -*-
"""TV 대시보드 지키기 — 대시보드를 띄워 둔 동안 구글 TV가 화면보호기로 넘어가지 않게 한다.

구글 TV는 입력이 10분(screen_off_timeout 600000) 없으면 화면보호기(Backdrop 드림)로 넘어가고, TCL 75Q6C엔
'사용 안 함' 메뉴가 없다. 캐스트 상태로는 알 수 없다(화면보호기가 위에 덮여도 앱은 DashCast로 보임, 11-29).
페이지 무음 영상은 0.5초마다 깜박여서 버렸다.

방법(11-29, ADB): TV 개발자 옵션 'USB 디버깅'을 켜면 5555 포트로 Pi가 adb 연결(처음 한 번 TV에서 허용).
  - 표시 파일 tv_dash_wanted(tv_cast.py가 캐스트하면 만들고 --stop이면 지움)가 없으면 아무것도 안 한다.
  - 맨 앞 화면이 캐스트(mediashell)면: 화면에 아무 변화 없는 키(왼쪽 Shift)를 보내 '사용자 있음' 시간을 새로 고친다
    → 10분 타이머가 다시 시작돼 화면보호기가 안 뜬다. 이미 화면보호기(Dreaming)면 같은 키로 깨운다.
  - 맨 앞이 다른 앱(유튜브·홈·설정 등)이면 사람이 다른 걸 하는 것 → '쉼'(tv_keep_paused)으로 두고 손 뗀다
    (화면보호기가 떠도 깨우지 않음). 뒤로 가기로 대시보드에 돌아오면 다시 지킨다 — 예전엔 표시 파일을 지워서
    유튜브 보고 돌아온 뒤 화면보호기가 떴다(11-29 19:30 유튜브 → 21:0x 화면보호기).
  - 화면보호기(Dreaming, 맨 앞 dreamx)인데 '쉼'이 아니면 키로 깨운다(밑에 대시보드가 있음).
  - TV가 꺼져 있으면(Asleep) 넘어간다.
  - adb가 안 되면(설치 안 됨·TV 디버깅 꺼짐) 예전 방식: 캐스트 앱이 화면보호기 앱이면 다시 캐스트.
cron 3분마다(~/cast-venv/bin/python). 기록: tv_keep.log
"""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
WANT = os.path.join(BASE, "tv_dash_wanted")
PAUSED = os.path.join(BASE, "tv_keep_paused")
DREAM_PKGS = ("com.google.android.apps.tv.dreamx",)
LOG = os.path.join(BASE, "tv_keep.log")
TV = os.environ.get("TV_ADB", "10.42.0.14:5555")
CAST_PKG = "com.google.android.apps.mediashell"
POKE_KEY = "KEYCODE_SHIFT_LEFT"
DASHCAST = "84912283"
AMBIENT_IDS = {"E8C28D3C"}
AMBIENT_WORDS = ("backdrop", "ambient", "screensaver", "화면 보호", "앰비언트")


def log(msg):
    try:
        lines = open(LOG, encoding="utf-8").readlines()[-299:] if os.path.exists(LOG) else []
        lines.append("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        open(LOG, "w", encoding="utf-8").writelines(lines)
    except Exception:
        pass


def adb(*args, timeout=15):
    r = subprocess.run(["adb", "-s", TV] + list(args), capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def tv_state():
    """(맨 앞 패키지, wakefulness) 또는 None(adb 안 됨)."""
    try:
        subprocess.run(["adb", "connect", TV], capture_output=True, text=True, timeout=15)
        import adb_fix
        adb_fix.ensure(TV, log)                   # 'unauthorized'로 굳었으면 다시 붙임(12-20)
        rc, out = adb("shell", "dumpsys activity activities | grep -m1 mResumedActivity; "
                               "dumpsys power | grep -m1 mWakefulness=")
    except Exception:
        return None
    if rc != 0 or "mWakefulness=" not in out:
        return None
    return parse_state(out)


def parse_state(out):
    """(순수) dumpsys 출력 → (패키지 또는 None, wakefulness)."""
    pkg = None; wake = None
    for ln in out.splitlines():
        ln = ln.strip()
        if ln.startswith("mResumedActivity:"):
            for tok in ln.split():
                if "/" in tok:
                    pkg = tok.split("/", 1)[0]; break
        elif ln.startswith("mWakefulness="):
            wake = ln.split("=", 1)[1].strip()
    return pkg, wake


def decide(pkg, wake, paused=False):
    """(순수) → 'skip'(넘어감) | 'poke'(키 보내기) | 'pause'(다른 앱 — 쉼)."""
    if wake in ("Asleep", "Dozing") or not pkg:      # 맨 앞 앱을 못 읽었으면(전환 중 등) 이번엔 넘어감
        return "skip"
    if pkg == CAST_PKG:
        return "poke"
    if wake == "Dreaming" or pkg in DREAM_PKGS:      # 화면보호기: 대시보드 위에 덮였으면 깨움
        return "skip" if paused else "poke"
    return "pause"


def classify(app_id, name):
    """(순수, 예전 방식) → 'dash' | 'ambient' | 'other'."""
    if app_id == DASHCAST:
        return "dash"
    if app_id in AMBIENT_IDS or any(w in (name or "").lower() for w in AMBIENT_WORDS):
        return "ambient"
    return "other"


def release(why):
    log("%s → 대시보드 지키기 중지" % why)
    try: os.remove(WANT)
    except OSError: pass


def main_adb(state):
    pkg, wake = state
    paused = os.path.exists(PAUSED)
    act = decide(pkg, wake, paused)
    if act == "skip":
        return 0
    if act == "pause":
        if not paused:
            log("맨 앞 %s (%s) → 쉼(대시보드로 돌아오면 다시 지킴)" % (pkg, wake))
            try: open(PAUSED, "w").write(pkg + "\n")
            except OSError: pass
        return 0
    if paused and pkg == CAST_PKG:
        log("대시보드로 돌아옴 → 다시 지킴")
        try: os.remove(PAUSED)
        except OSError: pass
    rc, out = adb("shell", "input", "keyevent", POKE_KEY)
    if wake == "Dreaming":
        log("화면보호기 중 → 키로 깨움 (rc %s)" % rc)
    elif rc != 0:
        log("키 보내기 실패: %s" % out.strip()[:120])
    return 0


def main_cast():
    import tv_cast
    tv, allc, br = tv_cast.find_tv(timeout=10)
    try:
        if not tv:
            return 0
        tv.wait(timeout=10)
        st = tv.status
        app_id, name = (st.app_id, st.display_name) if st else (None, None)
        kind = classify(app_id, name)
        if kind == "dash":
            return 0
        if kind == "ambient":
            page = tv_cast.wanted_page()             # 시계를 띄워 둔 거면 시계로 되살림
            log("(adb 없음) 화면보호기(%s %s) → 다시 캐스트(%s)" % (app_id, name, page or "대시보드"))
            tv_cast.run(tv, allc, argv=tv_cast.page_argv(page))
            return 0
        release("(adb 없음) 다른 앱/홈(%s %s)" % (app_id, name))
        return 0
    finally:
        try:
            if tv: tv.disconnect(timeout=5)
        except Exception:
            pass
        br.stop_discovery()


def main():
    if not os.path.exists(WANT):
        return 0
    st = tv_state()
    if st is not None:
        return main_adb(st)
    return main_cast()


if __name__ == "__main__":
    sys.exit(main())
