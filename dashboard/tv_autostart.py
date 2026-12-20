# -*- coding: utf-8 -*-
"""TV를 켜면 난방 대시보드가 바로 뜨게(사용자 11-29). 사용자 서비스 tv-autostart, ~/cast-venv/bin/python.

15초마다 ADB로 TV 전원 상태(dumpsys power mWakefulness)를 본다.
  꺼짐(Asleep/Dozing) → 켜짐(Awake)으로 바뀌면 최대 40초 기다리며 맨 앞 화면을 보고,
  홈 화면(launcherx)이면 대시보드를 캐스트한다. 유튜브 등 다른 앱이 이어서 뜨면(TV가 마지막 앱을 띄운 경우) 건드리지 않는다.
켜진 채로 다른 앱(유튜브 등)을 쓰다 홈 화면으로 돌아와 1분(HOME_WAIT) 그대로 두면 대시보드를 다시 띄운다(사용자 12-20).
켜고 끄기: 표시 파일 tv_autostart_off 가 있으면 쉰다 — 텔레그램 'TV 자동 끔' / 'TV 자동 켜'.
라디오는 마지막 상태 그대로(라디오가 켜진 채였으면 대시보드와 함께 소리도 남).
ADB가 안 되면(TV 디버깅 꺼짐 등) 조용히 기다린다. 기록: tv_autostart.log
"""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import adb_fix   # noqa: E402
TV = os.environ.get("TV_ADB", "10.42.0.14:5555")
OFF = os.path.join(BASE, "tv_autostart_off")
LOG = os.path.join(BASE, "tv_autostart.log")
CAST = [os.path.expanduser("~/cast-venv/bin/python"), os.path.join(HERE, "tv_cast.py")]
HOME_PKG = "com.google.android.apps.tv.launcherx"
HOMES = (HOME_PKG, "com.google.android.tvlauncher")
NEUTRAL = ("com.android.systemui",)   # 알림·볼륨 막 등: 앱 전환으로 보지 않음
HOME_WAIT = 60           # 앱 → 홈으로 돌아와 이만큼(초) 머무르면 대시보드
EVERY = 15
FAIL_AS_OFF = 4          # ADB가 4번(약 1분) 연속 안 되면 TV 꺼짐으로 봄


def log(msg):
    try:
        lines = open(LOG, encoding="utf-8").readlines()[-199:] if os.path.exists(LOG) else []
        lines.append("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        open(LOG, "w", encoding="utf-8").writelines(lines)
    except Exception:
        pass


def adb_state():
    """(wakefulness, 맨 앞 패키지) 또는 (None, None)."""
    try:
        subprocess.run(["adb", "connect", TV], capture_output=True, timeout=10)
        adb_fix.ensure(TV, log)                   # 'unauthorized'로 굳었으면 다시 붙임(12-20)
        r = subprocess.run(["adb", "-s", TV, "shell",
                            "dumpsys power | grep -m1 mWakefulness=; dumpsys activity activities | grep -m1 mResumedActivity"],
                           capture_output=True, text=True, timeout=15)
    except Exception:
        return None, None
    return parse(r.stdout or "")


def parse(out):
    """(순수) → (wakefulness, 패키지)."""
    wake = pkg = None
    for ln in out.splitlines():
        ln = ln.strip()
        if ln.startswith("mWakefulness="):
            wake = ln.split("=", 1)[1].strip()
        elif ln.startswith("mResumedActivity:"):
            for tok in ln.split():
                if "/" in tok:
                    pkg = tok.split("/", 1)[0]; break
    return wake, pkg


def turned_on(prev, cur):
    """(순수) 꺼짐 → 켜짐 전이인가."""
    return prev in ("Asleep", "Dozing") and cur == "Awake"


def next_prev(prev, wake, fails, limit=FAIL_AS_OFF):
    """(순수) 이번 결과로 '이전 상태'와 연속 실패 수 갱신. ADB가 limit번 연속 안 되면 꺼짐(Asleep)으로 본다
    — TV가 오래 꺼져 네트워크까지 내려가면 응답이 없는데, 마지막 Awake가 남아 다시 켜도 감지 못 하던 문제(11-29)."""
    if wake:
        return wake, 0
    fails += 1
    return ("Asleep" if fails >= limit else prev), fails


def home_tick(st, wake, pkg, now, wait=HOME_WAIT):
    """(순수) 앱 → 홈 복귀 감시. st: None(대기) / "app"(앱이 앞) / 숫자(홈 복귀 시각).
    → (새 st, 지금 캐스트할지). ADB가 안 되면(wake None) 그대로 둔다."""
    if not wake:
        return st, False
    if wake != "Awake":
        return None, False
    if pkg in HOMES:
        if st == "app":
            return now, False
        if isinstance(st, (int, float)) and now - st >= wait:
            return None, True                 # 한 번만 — 다시 앱을 거쳐 와야 또 띄움
        return st, False
    if pkg and pkg not in NEUTRAL:
        return "app", False
    return st, False


def cast(why):
    try:
        r = subprocess.run(CAST, capture_output=True, text=True, timeout=150, cwd=BASE)
        log("%s → 대시보드 캐스트: %s" % (why, ((r.stdout or "").strip().splitlines() or ["?"])[-1]))
    except Exception as e:
        log("캐스트 실패: %s" % e)


def main():
    prev = None; fails = 0; hst = None
    log("시작")
    while True:
        wake, pkg = adb_state()
        hst, fire = home_tick(hst, wake, pkg, time.time())
        if fire and not os.path.exists(OFF):
            cast("앱에서 홈으로 돌아와 %d초 그대로" % HOME_WAIT)
            wake, pkg = adb_state()
            hst, _ = home_tick(None, wake, pkg, time.time())
        if wake and turned_on(prev, wake) and not os.path.exists(OFF):
            log("TV 켜짐 감지(%s → Awake, 맨 앞 %s)" % (prev, pkg))
            for _ in range(8):                       # 켜진 직후 홈/마지막 앱이 뜰 때까지 최대 40초
                if pkg == HOME_PKG:
                    cast("홈 화면")
                    hst = None
                    break
                if pkg and pkg not in (HOME_PKG, "com.google.android.tvlauncher", "com.android.systemui"):
                    log("다른 앱(%s)이 떠서 그대로 둠" % pkg)
                    break
                time.sleep(5)
                wake, pkg = adb_state()
        prev, fails = next_prev(prev, wake, fails)
        time.sleep(EVERY)


if __name__ == "__main__":
    sys.exit(main())
