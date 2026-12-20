# -*- coding: utf-8 -*-
"""TV ADB 연결이 '허용 안 됨(unauthorized)'으로 굳으면 끊었다 다시 붙인다.

12-20: 3주 만에 TV를 켰더니 Pi의 ADB 연결이 unauthorized로 굳어 tv_autostart가 TV 켜짐을 못 알아챘다
(대시보드 자동 안 뜸). 손으로 adb disconnect → connect 하자 TV가 저장된 '항상 허용'을 확인해 바로 device가 됐고,
tv_autostart가 13초 만에 대시보드를 띄웠다. 그 손일을 tv_autostart·tv_keep 이 알아서 하게 한다.
  - unauthorized 일 때만 손댄다(TV가 자고 있을 때의 offline 은 정상이라 그대로).
  - 너무 자주 하지 않게 MIN_GAP초(기본 5분)에 한 번. 두 프로그램이 표시 파일 tv_adb_fix_ts 를 같이 본다.
  - Pi 키가 TV에 저장돼 있지 않으면 다시 붙일 때마다 TV에 '허용' 창이 뜬다 → 5분 간격이면 사용자가 누를 기회가 된다.
"""
import os, subprocess, time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAMP = os.path.join(BASE, "tv_adb_fix_ts")
MIN_GAP = 300


def state_of(devices_out, tv):
    """(순수) `adb devices` 출력 → 그 TV의 상태 글자('device'·'unauthorized'·'offline') 또는 None."""
    for ln in (devices_out or "").splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[0] == tv:
            return parts[1]
    return None


def due(last_ts, now, gap=MIN_GAP):
    """(순수) 다시 붙이기를 해도 되는 때인가."""
    return last_ts is None or now - last_ts >= gap


def _last():
    try:
        return float(open(STAMP).read().strip())
    except Exception:
        return None


def ensure(tv, log=None, now=None):
    """unauthorized면(그리고 MIN_GAP 지났으면) disconnect → connect. 손댔으면 결과 상태, 아니면 None. 예외 없음."""
    try:
        now = now or time.time()
        out = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10).stdout
        if state_of(out, tv) != "unauthorized" or not due(_last(), now):
            return None
        try:
            open(STAMP, "w").write("%d\n" % now)
        except OSError:
            pass
        subprocess.run(["adb", "disconnect", tv], capture_output=True, timeout=10)
        time.sleep(1)
        subprocess.run(["adb", "connect", tv], capture_output=True, timeout=10)
        time.sleep(1)
        after = state_of(subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10).stdout, tv)
        if log:
            log("ADB 허용 안 됨 → 다시 붙임: %s%s" % (after, "" if after == "device" else " (TV 화면의 'USB 디버깅 허용'에서 '항상 허용' 체크 후 허용)"))
        return after
    except Exception:
        return None
