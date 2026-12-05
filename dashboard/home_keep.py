# -*- coding: utf-8 -*-
"""집 TV(Cheol's GTV, Chromecast HD) 대시보드 자동 캐스트 — user 서비스 home-keep, ~/cast-venv/bin/python.

집 TV는 ADB가 없어서(농막 tv_keep.py처럼 화면보호기를 키로 막지 못함) 캐스트 상태와 페이지가 알린 화면 상태로 판단한다.
10초마다(알던 주소로 바로 연결, 안 되면 검색):
  - TV가 1분 넘게 안 보이거나 대기(standby)면 '꺼짐'. 꺼짐 → 다시 보이면 20초 기다렸다 캐스트하고 '쉼'도 푼다.
    (주소가 바뀐 것은 켜짐으로 보지 않음 — 끈 TV를 캐스트가 깨웠다, 12-03)
  - DashCast인데 페이지가 가려짐(home_dash /api/tvvis):
      가려진 순간 리모컨 입력이 IDLE_MIN초 넘게 없었으면 → 화면보호기 → 다시 캐스트.
      입력 직후 가려졌으면 → 사람이 다른 앱(유튜브 등)을 연 것 → '쉼'.
  - 캐스트 앱이 화면보호기(Backdrop)면 → 다시 캐스트(쉼이 아닐 때).
  - 다른 캐스트 앱(유튜브 캐스트 등)이면 → '쉼'.
  대시보드·시계가 그리기를 멈추면(fps < 5) 화면보호기 → 다시 캐스트(frozen, 12-05 09:53 확인).
  대시보드·시계가 리모컨 입력 없이 WAKE_IDLE(9분)이면 다시 캐스트(wake_due) — 화면보호기는 캐스트 상태로도
  페이지로도 안 보이지만 캐스트가 깨우고, 뜨기 전에 다시 띄우면 안 뜸(12-05).
  홈 화면(캐스트 앱 없음)이 HOME_MIN(1분) 이어지면 대시보드를 띄운다(쉼이어도, home_idle).
  '쉼'은 TV를 껐다 켜거나 대시보드 페이지가 다시 보이면 풀린다. 다른 앱 때문에 쉬는 중에 화면보호기이거나
  그 앱이 멈춰/끝나 있는 상태가 AWAY_MIN(10분) 이어져도 풀고 대시보드를 띄운다(away). 시계 쉼은 그대로.
  리모컨으로 화면을 바꾸면(대시보드 확인 짧게 → 시계, 시계 확인 2초 → 대시보드) 90초 지켜보고, 앱이 닫혔거나
  페이지를 안 받아 가면 캐스트로 띄움(check_switch) — 페이지가 스스로 넘어가다 DashCast가 죽기도 함(12-03 08:41).
끄기: 표시 파일 home_keep_off 가 있으면 아무것도 안 한다. home_keep_nowake 가 있으면 9분 다시 캐스트만 안 한다(실험).
시계: home_keep.py --clock — 밤 시계로 바꿈(대시보드에서 리모컨 확인 짧게). 표시 파일 home_keep_clock(시각)을 남겨
  지키는 쪽이 바로 '쉼'이 됨 — 시계 페이지는 화면 상태를 알리지 않아서, 그대로 두면 화면보호기 뒤 대시보드로 되돌림(12-03).
  기록: home_keep.log
DashCast가 이미 떠 있을 때 다시 load_url하면 옛 페이지가 남아서(12-03) 먼저 quit_app 한다.
"""
import json, os, socket, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import pychromecast                                  # noqa: E402
from pychromecast.controllers.dashcast import DashCastController  # noqa: E402

NAME = os.environ.get("HOME_TV_NAME", "Cheol's GTV")
TV_HOST = os.environ.get("HOME_TV_HOST")   # 고정 주소가 있으면(구글 TV는 와이파이 MAC을 무작위로 바꿔 .125/.155를 오감, 12-03)
PORT = int(os.environ.get("HOME_DASH_PORT", "8080"))
OFF = os.path.join(BASE, "home_keep_off")
NOWAKE = os.path.join(BASE, "home_keep_nowake")   # 있으면 9분 다시 캐스트만 끔(화면보호기가 언제 뜨는지 관찰 실험, 12-05)
CLOCK_MARK = os.path.join(BASE, "home_keep_clock")  # --clock 이 남기는 시각 → 지키는 쪽 '쉼'
DASH_MARK = os.path.join(BASE, "home_keep_dash")    # 시계에서 확인 2초 → 대시보드(home_dash가 남김) → '쉼' 풀기
CLOCK_AGAIN = 30         # 이 안에 또 누르면(두 번 눌림) 무시
SWITCH_WATCH = 90        # 리모컨으로 화면을 바꾼 뒤 이만큼 지켜봄 — 페이지가 스스로 넘어가다 DashCast가 죽기도 함(12-03 08:41)
SWITCH_LOAD = 25         # 이 안에 새 페이지를 안 받아 가면 캐스트로 띄움
LOG = os.path.join(BASE, "home_keep.log")
EVERY = 10
MISS_AS_OFF = 6          # 6번(약 1~2분) 연속 못 찾으면 꺼짐 — TV 와이파이가 10~20초씩 끊기기도 해서(12-03 02:00)
BOOT_WAIT = 20           # 켜진 뒤 홈 화면이 뜰 때까지
WAKE_IDLE = 540          # 리모컨 입력 없이 이만큼이면 다시 캐스트(화면보호기는 캐스트·페이지로 안 보임, 약 10분이면 뜸 → 9분 12-05)
HOME_MIN = 60            # 홈 화면(앱 없음)이 이만큼 이어지면 대시보드로(12-05 00:09 유튜브를 닫고 홈 화면에 오래 둠, 10분 → 1분 12-05)
AWAY_MIN = 600           # 쉼 중에 화면보호기·멈춘 다른 앱이 이만큼 이어지면 대시보드로(12-03 22:09 유튜브 뒤 화면보호기)
IDLE_MIN = 300           # 가려진 순간 입력 없던 시간이 이보다 길면 화면보호기로 봄(구글 TV 화면보호기 기본 10분 이상)
DASHCAST = "84912283"
# 사용자 시계(clock-cdafab.gitlab.io)를 home_dash가 중계한 것(/clock/) — 확인 길게 = 모드 바꾸기가 붙음, 처음 뜨는 것도 빠름
CLOCK_URL = os.environ.get("HOME_CLOCK_URL")
AMBIENT_IDS = {"E8C28D3C"}
AMBIENT_WORDS = ("backdrop", "ambient", "screensaver", "화면 보호", "앰비언트")


def log(msg):
    try:
        lines = open(LOG, encoding="utf-8").readlines()[-299:] if os.path.exists(LOG) else []
        lines.append("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        open(LOG, "w", encoding="utf-8").writelines(lines)
    except Exception:
        pass


def classify(app_id, name):
    """(순수) → 'dash' | 'ambient' | 'none' | 'other'."""
    if app_id == DASHCAST:
        return "dash"
    if not app_id:
        return "none"
    if app_id in AMBIENT_IDS or any(w in (name or "").lower() for w in AMBIENT_WORDS):
        return "ambient"
    return "other"


def decide(kind, vis, paused, cast_ts=0):
    """(순수) 켜져 있는 TV에서 할 일 → 'cast' | 'pause' | 'resume' | 'ok'.
    vis: None(모름) 또는 home_dash /api/tvvis 내용(dict: vis, hid_idle, hid_ts, age).
    cast_ts: 마지막으로 캐스트한 시각(시계 포함) — 그 직후 옛 페이지가 닫히며 알린 '가려짐'·'보임'은 무시."""
    if kind == "dash":
        fresh = vis and vis.get("age") is not None and vis["age"] < 90
        if fresh and vis.get("vis") == "hidden" and (vis.get("hid_ts") or 0) > cast_ts + 15:
            if paused:
                return "ok"
            return "cast" if (vis.get("hid_idle") or 0) >= IDLE_MIN else "pause"
        if fresh and vis.get("vis") == "visible" and paused and (vis.get("ts") or 0) > cast_ts + 15:
            return "resume"
        return "ok"
    if kind == "ambient":
        return "ok" if paused else "cast"
    if kind == "other":
        return "ok" if paused else "pause"
    return "ok"                                       # 앱 없음(홈 화면 등): 사람이 쓰는 중일 수 있어 건드리지 않음


def idle_kind(kind, player):
    """(순수) 쉼 중에 'TV를 아무도 안 보는' 상태인가 — 화면보호기 자체이거나, 다른 앱이 멈춰/끝나 있음.
    player: media_controller player_state. 모르면(None/UNKNOWN, 재생 중일 수도) 아님 — 보는 중에 덮으면 안 되므로."""
    return kind == "ambient" or (kind == "other" and player in ("PAUSED", "IDLE"))


def away(why, idle_since, now):
    """(순수) 쉼을 풀고 대시보드로 되돌릴까. why: 쉼 까닭('clock'|'app'), idle_since: idle_kind가 이어진 시작 시각(0=아님).
    유튜브를 보다 멈춰 둔 채 화면보호기가 떠도 쉼이라 그대로였음(12-03 22:09) → AWAY_MIN 넘게 이어지면 되돌림.
    시계 쉼은 건드리지 않음(밤 시계를 대시보드로 덮으면 안 됨)."""
    return why == "app" and idle_since > 0 and now - idle_since >= AWAY_MIN


def clock_hidden(cv, cast_ts, now):
    """(순수) 시계 쉼 중에 시계 페이지가 화면보호기에 가려졌나(→ 시계를 다시 캐스트).
    cv: /api/tvvis 의 clock(vis, idle, ts, hid_idle, hid_ts). 캐스트 상태는 화면보호기 중에도 DashCast 그대로라(12-03 23:38)
    페이지가 알린 것으로만 안다. 입력 직후 가려졌으면 사람이 다른 앱을 연 것 → 그대로."""
    if not cv or not cv.get("ts") or now - cv["ts"] > 90 or cv.get("vis") != "hidden":
        return False
    return (cv.get("hid_ts") or 0) > cast_ts + 15 and (cv.get("hid_idle") or 0) >= IDLE_MIN


ADB = os.path.expanduser(os.environ.get("HOME_ADB", "~/.local/bin/adb"))   # 집 TV ADB(12-05 tcpip 5555, 재부팅 전까지)
LAUNCHERS = ("com.google.android.apps.tv.launcherx", "com.google.android.tvlauncher")


def top_package(host):
    """ADB로 TV 맨 앞 화면의 패키지 이름 — 안 되면 None(재부팅 뒤 5555가 닫힘 등).
    캐스트 상태로는 설정·홈 화면이 똑같이 '앱 없음'이라 설정을 보다가 1분 뒤 대시보드에 덮였음(12-05 10:12)."""
    if not host or not os.path.exists(ADB):
        return None
    import subprocess
    s = "%s:5555" % host
    try:
        subprocess.run([ADB, "connect", s], capture_output=True, timeout=8)
        out = subprocess.run([ADB, "-s", s, "shell", "dumpsys activity activities | grep -m1 topResumedActivity"],
                             capture_output=True, text=True, timeout=8).stdout
    except Exception:
        return None
    for w in out.split():
        if "/" in w and "." in w:
            return w.split("/")[0]
    return None


def is_home(pkg):
    """(순수) ADB로 본 맨 앞 화면이 홈 화면(런처)인가. ADB가 안 되면(None) 예전처럼 홈으로 봄."""
    return pkg is None or pkg in LAUNCHERS


def home_idle(kind, none_since, now):
    """(순수) 홈 화면(캐스트 앱 없음)에 HOME_MIN 넘게 있었나 → 대시보드를 띄움(쉼도 풀고).
    홈 화면은 리모컨으로 메뉴를 보는 중일 수도 있어 바로는 안 건드리지만, 1분 넘게 앱을 안 열었으면 안 쓰는 것으로 봄."""
    return kind == "none" and none_since > 0 and now - none_since >= HOME_MIN


def input_ago(v, now):
    """(순수) 페이지(대시보드·시계)가 알린 마지막 리모컨 입력이 몇 분 전인가 → 로그 꼬리말.
    TV가 꺼졌을 때 직접 끈 것(입력 직후)인지 Google TV 자동 끄기(1시간 등)인지 가리려고(12-05 01:05)."""
    t = []
    for d in (v or {}, (v or {}).get("clock") or {}):
        if d.get("ts") and d.get("idle") is not None:
            t.append(d["ts"] - d["idle"])
    return ", 마지막 입력 %d분 전" % ((now - max(t)) // 60) if t else ""


def wake_due(rep, cast_ts, now):
    """(순수) 화면보호기 막기: 지금 페이지(대시보드 또는 시계)가 알린 '마지막 입력 뒤 초'가 WAKE_IDLE을 넘었나 → 다시 캐스트.
    화면보호기는 캐스트 상태로도 페이지(visible)로도 안 보여서(12-05 09:00) 뜨기 전에 다시 띄운다 — 캐스트가 깨움.
    새 페이지는 입력 시간이 0부터라 입력이 없으면 WAKE_IDLE마다 되풀이. 보고가 오래됐거나 다시 띄운 지 얼마 안 됐으면 아님."""
    if not rep or not rep.get("ts") or now - rep["ts"] > 90 or rep.get("idle") is None:
        return False
    return rep["idle"] >= WAKE_IDLE and now - cast_ts >= WAKE_IDLE


def frozen(rep, cast_ts, now):
    """(순수) 화면보호기가 떴나: 지금 페이지(대시보드·시계)가 알린 화면 그리기 횟수(fps)가 거의 0.
    화면보호기는 캐스트 상태(DashCast 그대로)로도 visibility(visible 그대로)로도 안 보이지만, 페이지가 그리기를 멈춤 —
    12-05 09:53 입력 없이 10분 30초에 시계 fps 59.9 → 0.0, 사용자가 화면보호기를 확인. 방금 띄운 페이지는 아님."""
    if not rep or not rep.get("ts") or now - rep["ts"] > 90 or rep.get("fps") in (None, ""):
        return False
    try:
        fps = float(rep["fps"])
    except (TypeError, ValueError):
        return False
    return fps < 5 and now - cast_ts >= 60


def check_switch(kind, loaded, mark, now):
    """(순수) 리모컨으로 화면(시계·대시보드)을 바꾼 뒤 → 'wait' | 'done' | 'recast'.
    kind: 지금 캐스트 앱(classify), loaded: 그 페이지를 받아 간 시각(없으면 0), mark: 바꾸라고 한 시각.
    페이지가 스스로 넘어가다 앱이 닫히면(홈 화면, 12-03 08:41) 캐스트로 다시 띄운다."""
    age = now - mark
    if kind in ("other", "ambient"):
        return "done"                                 # 사람이 다른 것을 띄움 → 맡김
    if kind == "none":
        return "recast" if age >= 15 else "wait"      # 넘어가는 중에 앱이 닫힘(캐스트로 바꿀 때 앱이 잠깐 없음 ~10초)
    if loaded <= mark:
        return "recast" if age >= SWITCH_LOAD else "wait"
    return "done" if age >= SWITCH_WATCH else "wait"


def my_ip(peer):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((peer, 8009)); return s.getsockname()[0]
    finally:
        s.close()


def tv_vis():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/tvvis" % PORT, timeout=5) as r:
            return json.load(r)
    except Exception:
        return None


def reachable(host, port=8009, timeout=3):
    """TV의 캐스트 포트가 열려 있나 — 검색(mDNS)이 가끔 놓쳐서(12-03 01:12 켜진 TV를 꺼짐으로 봄) 꺼짐 판정 전에 확인."""
    if not host:
        return False
    try:
        socket.create_connection((host, port), timeout=timeout).close(); return True
    except OSError:
        return False


def find_tv():
    cc, br = pychromecast.get_listed_chromecasts(friendly_names=[NAME], timeout=10)
    return (cc[0] if cc else None), br


def loaded_since(kind, t0):
    """캐스트 기기가 t0 뒤에 그 페이지(dash|clock)를 받아 갔나."""
    v = tv_vis() or {}
    return ((v.get("loaded") or {}).get(kind) or 0) > t0


def cast(tv, why, url=None):
    """캐스트하고 시각을 돌려줌. url 없으면 집 대시보드.
    DashCast가 주소를 못 받고 'Waiting for address'에 머무는 일이 있어(12-03 07:52) 페이지를 실제로 받아 갔는지
    home_dash에서 확인하고, 안 받아 갔으면 앱을 닫고 다시 보냄(최대 3번)."""
    kind = "clock" if url and "/clock" in url else "dash"
    if not url:
        url = os.environ.get("HOME_DASH_URL") or "http://%s:%d/" % (my_ip(tv.cast_info.host), PORT)
        url += ("&" if "?" in url else "?") + "v=%d" % time.time()     # 매번 새 주소 → 페이지를 확실히 새로 읽음
    t0 = time.time()
    for n in range(1, 4):
        if tv.status and tv.status.app_id:
            tv.quit_app(); time.sleep(4)
        d = DashCastController(); tv.register_handler(d)
        d.load_url(url, force=True, reload_seconds=0)
        time.sleep(6)                                    # DashCast가 뜬 뒤에 주소를 한 번 더 → 바로 끊거나 한 번만 보내면
        d.load_url(url, force=True, reload_seconds=0)    # 'Waiting for address'에서 멈춤(12-03)
        for _ in range(10):
            time.sleep(1.5)
            if loaded_since(kind, t0):
                log("%s → 캐스트 %s%s" % (why, url, "" if n == 1 else " (%d번째에 뜸)" % n))
                return time.time()
        log("%s → 페이지를 안 받아 감(Waiting for address?) → 다시(%d)" % (why, n))
    log("%s → 캐스트 실패 %s" % (why, url))
    return time.time()


def media_state(tv):
    """지금 앱의 재생 상태(PLAYING/PAUSED/IDLE/BUFFERING) — 모르면 None."""
    try:
        return tv.media_controller.status.player_state
    except Exception:
        return None


def connect(host, info):
    """알던 주소로 바로 연결(검색 mDNS가 자주 놓쳐서). info = (uuid, model, name)."""
    return pychromecast.get_chromecast_from_host((host, 8009, info[0], info[1], info[2]))


def turned_on(was_on, standby):
    """(순수) 이번에 본 TV가 '방금 켜짐'인가: 꺼졌다(1분 넘게 안 보임 또는 standby) 다시 보임.
    주소가 바뀐 것은 켜짐이 아님 — 12-03 01:56 TV가 .155 ↔ .125 를 오가서 끈 TV를 다시 캐스트로 깨웠다."""
    return (not standby) and (not was_on)


def main():
    on, miss, paused, cast_ts, host, info = False, 0, False, 0, None, None
    first, clock_seen, dash_seen = True, clock_mark(), clock_mark(DASH_MARK)
    app_seen = ("?", "?")
    none_since = 0                                       # 홈 화면(앱 없음)이 시작된 시각
    pause_why, idle_since, seen = "", 0, None                 # 쉼 까닭(clock|app), 안 보는 상태 시작 시각, 쉼 중 마지막 상태(기록용)
    pending = None                                       # (페이지 'clock'|'dash', 바꾸라고 한 시각) — check_switch로 지켜봄
    log("시작 (TV %r)" % NAME)
    while True:
        tv = br = None
        try:
            if os.path.exists(OFF):
                time.sleep(EVERY); continue
            host = host or TV_HOST
            ck, dk = clock_mark(), clock_mark(DASH_MARK)
            # 리모컨 전환(시계·대시보드)을 일어난 순서대로 — 한 바퀴(10초) 안에 둘 다 오면 늦은 쪽이 이김
            # (12-05 00:37 대시보드 → 시계를 거꾸로 처리해 시계가 떠 있는데 대시보드로 봄)
            for t, page in sorted([(ck, "clock")] * (ck > clock_seen) + [(dk, "dash")] * (dk > dash_seen)):
                cast_ts, pending = max(cast_ts, t), (page, t)
                if page == "clock":                    # 리모컨으로 시계를 띄움 → 대시보드로 되돌리지 않게 쉼
                    clock_seen = t
                    if not (paused and pause_why == "clock"):
                        log("시계를 띄움 → 쉼(확인 2초 길게 또는 TV를 껐다 켜면 대시보드)")
                    paused, pause_why = True, "clock"
                else:                                  # 시계에서 확인 2초 → 대시보드로 → 다시 지킴
                    dash_seen = t
                    paused = False; log("시계 → 대시보드(리모컨) → 다시 지킴")
            if host and info and reachable(host, timeout=5):
                tv = connect(host, info)
            else:
                tv, br = find_tv()
            if not tv:
                miss += 1
                if on and miss >= MISS_AS_OFF:
                    on = False
                    log("TV 꺼짐 (%s)" % host)
            else:
                miss = 0
                ci = tv.cast_info
                info = (ci.uuid, ci.model_name, ci.friendly_name)
                tv.wait(timeout=15)
                st = tv.status
                standby = bool(st and st.is_stand_by)
                if standby:
                    if on:
                        on = False; log("TV 대기(standby)%s" % input_ago(tv_vis(), time.time()))
                elif turned_on(on, standby):
                    why = "TV 켜짐"
                    on, paused, pending, idle_since, seen, none_since = True, False, None, 0, None, 0
                    log("%s (%s)" % (why, ci.host))
                    if not first:
                        time.sleep(BOOT_WAIT)          # 홈 화면이 뜰 때까지
                    st = tv.status
                    kind = classify(st.app_id if st else None, st.display_name if st else None)
                    v = tv_vis()
                    if first and kind == "dash":       # 서비스 재시작: 떠 있는 대시보드·시계를 덮지 않음(12-03 08:40 시계를 덮음)
                        ld = (v or {}).get("loaded") or {}         # 캐스트 기기가 마지막으로 받아 간 페이지가 가장 정확(12-05 08:31
                        paused = (ld.get("clock", 0) > ld.get("dash", 0)) if ld else (clock_seen > dash_seen)   # 켜짐 캐스트 뒤 옛 표시로 시계로 봄)
                        pause_why = "clock"
                        log("DashCast가 이미 떠 있음(%s) → 그대로" % ("시계, 쉼" if paused else "대시보드"))
                    elif kind == "other":              # 켜자마자 다른 캐스트 앱(유튜브 캐스트 등)이 돌고 있으면 그대로
                        paused, pause_why, idle_since = True, "app", 0; log("켜졌는데 다른 앱(%s) → 쉼" % (st.display_name if st else ""))
                    elif first and kind == "none":     # 서비스 재시작인데 홈 화면 → 사람이 쓰는 중일 수 있어 그대로(12-03 23:07 홈 화면을 덮음)
                        log("서비스 재시작, 홈 화면 → 그대로")
                    else:
                        cast_ts = cast(tv, why)
                else:
                    kind = classify(st.app_id if st else None, st.display_name if st else None)
                    vis = tv_vis()
                    app_now = (st.app_id if st else None, st.display_name if st else None)
                    if app_now != app_seen:            # 캐스트 앱이 바뀔 때마다 기록 — 화면보호기가 어떻게 보이는지 알려고(12-03 홈 버튼 = DashCast 닫힘)
                        app_seen = app_now; log("앱: %s %s (%s)" % (app_now[0], app_now[1], kind))
                    act = decide(kind, vis, paused, cast_ts)
                    none_since = (none_since or time.time()) if kind == "none" else 0
                    if act == "ok" and not pending and home_idle(kind, none_since, time.time()) and \
                            is_home(top_package(ci.host)):
                        paused, idle_since, seen, none_since = False, 0, None, 0
                        cast_ts = cast(tv, "홈 화면 %d분 → 대시보드" % (HOME_MIN // 60))
                        act = "ok"
                    if paused and pause_why == "app" and act == "ok" and not pending:
                        player = media_state(tv)
                        now_seen = (kind, st.display_name if st else None, player)
                        if now_seen != seen:               # 쉼 중 상태가 바뀔 때만 기록(화면보호기가 어떻게 보이는지 알려고)
                            seen = now_seen; log("쉼 중: %s %s %s" % now_seen)
                        if idle_kind(kind, player):
                            idle_since = idle_since or time.time()
                        else:
                            idle_since = 0
                        if away(pause_why, idle_since, time.time()):
                            paused, idle_since, seen = False, 0, None
                            cast_ts = cast(tv, "쉼 중 %d분 안 봄(%s %s) → 대시보드" % (AWAY_MIN // 60, kind, player))
                            act = "ok"
                    if paused and pause_why == "clock" and kind == "dash" and not pending and \
                            clock_hidden((vis or {}).get("clock"), cast_ts, time.time()):
                        url = CLOCK_URL or "http://%s:%d/clock/" % (my_ip(ci.host), PORT)
                        cast_ts = cast(tv, "시계가 가려짐(화면보호기, 입력 %s초 전)" % vis["clock"].get("hid_idle"), url)
                        act = "ok"
                    if kind == "dash" and not pending and act == "ok":   # 화면보호기 막기: 입력 없이 오래면 지금 화면을 다시 캐스트
                        clock_on = paused and pause_why == "clock"
                        rep_ = ((vis or {}).get("clock") if clock_on else vis) or {}
                        if (not paused or clock_on) and frozen(rep_, cast_ts, time.time()):
                            url = (CLOCK_URL or "http://%s:%d/clock/" % (my_ip(ci.host), PORT)) if clock_on else None
                            cast_ts = cast(tv, "화면보호기(그리기 멈춤 fps %s, 입력 %s초 전) → 다시 캐스트(%s)" % (
                                rep_.get("fps"), rep_.get("idle"), "시계" if clock_on else "대시보드"), url)
                        elif (not paused or clock_on) and not os.path.exists(NOWAKE):
                            if wake_due(rep_, cast_ts, time.time()):
                                url = (CLOCK_URL or "http://%s:%d/clock/" % (my_ip(ci.host), PORT)) if clock_on else None
                                cast_ts = cast(tv, "입력 없이 %d분 → 다시 캐스트(화면보호기 막기, %s)" % (
                                    rep_["idle"] // 60, "시계" if clock_on else "대시보드"), url)
                    if pending:
                        page, mark = pending
                        sw = check_switch(kind, ((vis or {}).get("loaded") or {}).get(page) or 0, mark, time.time())
                        if sw != "wait":
                            pending = None
                        if sw == "recast":
                            url = (CLOCK_URL or "http://%s:%d/clock/" % (my_ip(ci.host), PORT)) if page == "clock" else None
                            cast_ts = cast(tv, "%s로 안 넘어감(%s) → 캐스트" % ("시계" if page == "clock" else "대시보드", kind), url)
                            act = "ok"
                    if act == "cast":
                        cast_ts = cast(tv, "화면보호기(%s %s)" % (kind, vis and vis.get("hid_idle")))
                    elif act == "pause":
                        paused, pause_why, idle_since = True, "app", 0; log("다른 앱(%s %s, 가려질 때 입력 %s초 전) → 쉼" % (
                            kind, st.display_name if st else "", vis and vis.get("hid_idle")))
                    elif act == "resume":
                        paused = False; log("대시보드가 다시 보임 → 다시 지킴")
                host = ci.host
                first = False
        except Exception as e:
            log("오류: %s" % e)
        finally:
            try:
                if tv: tv.disconnect(timeout=5)
            except Exception:
                pass
            try:
                if br: br.stop_discovery()
            except Exception:
                pass
        time.sleep(EVERY)


def clock_mark(path=CLOCK_MARK):
    try:
        return float(open(path).read().strip() or 0)
    except (OSError, ValueError):
        return 0.0


def tv_for_clock():
    """시계 캐스트용 TV 연결. 페이지가 방금 알린 TV 주소(/api/tvvis ip)로 바로 → 안 되면 검색(mDNS는 자주 놓침)."""
    v = tv_vis() or {}
    for h in dict.fromkeys(x for x in (TV_HOST, v.get("ip")) if x):
        if not reachable(h, timeout=8):                 # TV가 주소를 바꿨으면 15초 기다리지 않고 다음으로
            log("시계: %s 응답 없음 → 다음" % h); continue   # (라디오가 와이파이를 쓰는 중엔 1~3초 걸림, 12-03 07:58)
        try:
            tv = pychromecast.get_chromecast_from_host((h, 8009, None, None, None))
            tv.wait(timeout=15)
            return tv, None
        except Exception as e:
            log("시계: %s 연결 실패(%s) → 검색" % (h, e))
    tv, br = find_tv()
    if tv:
        tv.wait(timeout=15)
    return tv, br


def cast_clock():
    """밤 시계로 바꿈(집 대시보드에서 리모컨 확인 짧게 → home_dash가 실행). 끝나면 0.
    home_dash가 출력을 버리므로 실패는 모두 home_keep.log 에 남긴다."""
    now = time.time()
    if now - clock_mark() < CLOCK_AGAIN:
        log("시계: %d초 전에 이미 바꾸는 중 → 무시" % (now - clock_mark())); return 0
    try:
        open(CLOCK_MARK, "w").write("%d" % now)
    except OSError:
        pass
    tv = br = None
    try:
        for n in (1, 2):
            try:
                tv, br = tv_for_clock()
                if not tv:
                    raise RuntimeError("TV를 찾지 못함")
                url = CLOCK_URL or "http://%s:%d/clock/" % (my_ip(tv.cast_info.host), PORT)
                cast(tv, "리모컨 확인 → 시계", url)
                return 0
            except Exception as e:
                log("시계: 오류(%d번째) %s" % (n, e))
                for f in (lambda: tv and tv.disconnect(timeout=5), lambda: br and br.stop_discovery()):
                    try: f()
                    except Exception: pass
                tv = br = None
        return 1
    finally:
        try: tv and tv.disconnect(timeout=5)
        except Exception: pass
        try: br and br.stop_discovery()
        except Exception: pass


if __name__ == "__main__":
    if "--clock" in sys.argv:
        sys.exit(cast_clock())
    main()
