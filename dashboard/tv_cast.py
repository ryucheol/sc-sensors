# -*- coding: utf-8 -*-
"""TV 대시보드를 구글 TV(TCL)에 캐스트한다. ~/cast-venv/bin/python 으로 실행.

  tv_cast.py          # 대시보드 띄우기(DashCast)
  tv_cast.py --stop   # 대시보드 닫기
  tv_cast.py --list   # 찾은 캐스트 기기 목록
  tv_cast.py --clock [beta] [--chime 10|30|60|off]  # 사용자 시계 페이지(…gitlab.io/ 또는 /beta/), 시보 간격 지정
  tv_cast.py --radio on|off|목록|다음|이전|<번호·방송>  # 라디오 켜기(대시보드가 안 떠 있으면 띄움)/끄기/목록/고르기
                                        #   방송: radio_stations.py(클래식 1~4, 한국 뉴스 5~8, 해외 뉴스 9~11, 경제 12~13) — 3초 안에 반영
띄우면 tv_dash_wanted 를 만들어 tv_keep.py(cron)가 화면보호기로 넘어갈 때 다시 띄우게 하고, --stop이면 지운다.
--stop은 화면만 닫고 라디오 켜짐 상태는 남긴다. 대시보드를 띄우면(옵션 없이) 라디오를 마지막 방송으로 켠다(11-29).
소리를 끄려면 --radio off · 리모컨 확인 길게 · 텔레그램 '라디오 끔'.

TV 고르기(검색은 연결이 끝날 때까지 켜 둔다 — 먼저 끄면 연결 실패): 오디오 전용(Home Mini 등)은 제외하고, 이름·모델·제조사에 TV_CAST_NAME(기본 "TCL")이
들어간 기기 → 없으면 첫 번째 영상 기기.
"""
import os, sys, time
import pychromecast
from pychromecast.controllers.dashcast import DashCastController

URL = os.environ.get("TV_DASH_URL", "http://10.42.0.1:8080/")
PAGES = {"clock": ("시계", URL.rstrip("/") + "/clock/"),   # 사용자 시계(11-29)를 대시보드 서버가 중계(12-26: 확인 2초 → 대시보드, 날씨 위치 농막)
         "clock_beta": ("시계 베타", URL.rstrip("/") + "/clock/beta/")}    # 베타도 같은 중계(12-26)
NAME = os.environ.get("TV_CAST_NAME", "TCL").lower()


def find_tv(timeout=12):
    cc, br = pychromecast.get_chromecasts(timeout=timeout)
    video = [c for c in cc if c.cast_info.cast_type != "audio"]
    for c in video:
        ci = c.cast_info
        if NAME in " ".join([ci.friendly_name or "", ci.model_name or "", ci.manufacturer or ""]).lower():
            return c, cc, br
    return None, cc, br          # 이름이 맞는 TV만(다른 영상 기기로 잘못 캐스트하지 않게, 11-29)


RADIO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tv_radio_on")


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import radio_stations as rs  # noqa: E402


def write_atomic(path, text):
    """임시 파일에 쓰고 바꿔치기 — 쓰는 도중 다른 프로세스가 빈 파일을 읽지 않게(11-29)."""
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def radio_now():
    try:
        return rs.parse_flag(open(RADIO, encoding="utf-8").read())
    except OSError:
        return None


LAST = RADIO.replace("tv_radio_on", "tv_radio_last")    # 마지막으로 들은 방송(끈 뒤에도 남음)


def radio_last():
    try:
        sid = open(LAST, encoding="utf-8").read().strip()
        return sid if sid in rs.STATIONS else None
    except OSError:
        return None


def radio(on, sid=None):
    try:
        if on:
            sid = sid or radio_now() or radio_last() or rs.DEFAULT
            write_atomic(RADIO, "%s\n%s\n" % (sid, time.strftime("%Y-%m-%d %H:%M:%S")))
            write_atomic(LAST, sid + "\n")
        elif os.path.exists(RADIO):
            cur = radio_now()
            if cur: write_atomic(LAST, cur + "\n")
            os.remove(RADIO)
    except OSError:
        pass


def main():
    if "--radio" in sys.argv:
        i = sys.argv.index("--radio")
        arg = sys.argv[i + 1] if len(sys.argv) > i + 1 else "on"
        if arg in ("목록", "list"):
            cur = radio_now()
            print("라디오 방송 (지금: %s)\n%s" % (rs.STATIONS[cur]["name"] if cur else "꺼짐", rs.list_text(cur))); return 0
        if arg in ("off", "끔", "꺼", "끄기", "0", "중지"):
            radio(False); print("라디오 끔 (30초 안에 멈춤)"); return 0
        if arg in ("다음", "next", "이전", "prev"):    # 꺼져 있으면 리모컨 CH처럼 마지막 방송을 켬
            cur = radio_now()
            arg = rs.step(cur, 1 if arg in ("다음", "next") else -1) if cur else (radio_last() or rs.DEFAULT)
        sid = None if arg in ("on", "켜", "켬") else rs.resolve(arg)
        if arg not in ("on", "켜", "켬") and not sid:
            print("모르는 방송: %s — 'TV 라디오 목록'으로 확인" % arg); return 2
        radio(True, sid)
        name = rs.STATIONS[radio_now()]["name"]
        if os.path.exists(WANT):
            print("라디오 켬: %s (TV가 30초 안에 바꿔 틂)" % name); return 0
        sys.argv = sys.argv[:i]
        print("라디오 켬: %s — 대시보드부터 띄움" % name)
    if not any(a in sys.argv for a in ("--stop", "--list", "--clock")):
        radio(True)          # 대시보드를 띄우면 라디오도 켬(마지막 방송, 사용자 11-29). 끄기는 리모컨 확인 길게·'라디오 끔'
    tv, allc, br = find_tv()
    try:
        return run(tv, allc)
    finally:
        try:
            if tv: tv.disconnect(timeout=5)
        except Exception:
            pass
        br.stop_discovery()


WANT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tv_dash_wanted")


def want(on, page=""):
    """대시보드 지키기 표시(tv_keep.py가 화면보호기면 다시 캐스트). 캐스트하면 켜고 닫으면 끔.
    둘째 줄 = 띄운 화면 인자(시계면 '--clock beta --chime 30', 대시보드면 빈칸) → adb 없을 때 같은 화면으로 되살림."""
    try:
        if on:
            write_atomic(WANT, time.strftime("%Y-%m-%d %H:%M:%S\n") + page + "\n")
        elif os.path.exists(WANT):
            os.remove(WANT)
    except OSError:
        pass
    try: os.remove(os.path.join(os.path.dirname(WANT), "tv_keep_paused"))   # 새로 띄우거나 닫으면 '쉼'도 풂
    except OSError: pass


def wanted_page():
    """tv_dash_wanted 둘째 줄(띄운 화면 인자) 또는 ''."""
    try:
        lines = open(WANT, encoding="utf-8").read().splitlines()
        return lines[1].strip() if len(lines) > 1 else ""
    except OSError:
        return ""


def page_argv(page):
    """(순수) wanted_page() 글자 → run()에 줄 인자. 시계 인자만 받아들임."""
    toks = (page or "").split()
    return toks if toks[:1] == ["--clock"] else []


def run(tv, allc, argv=None):
    argv = sys.argv if argv is None else argv
    if "--list" in argv:
        for c in allc:
            ci = c.cast_info
            print("%s | %s | %s | %s | %s" % (ci.friendly_name, ci.model_name, ci.manufacturer, ci.host, ci.cast_type))
        return 0
    if not tv:
        print("TV를 찾지 못함(꺼져 있거나 네트워크 대기 꺼짐)"); return 2
    tv.wait(timeout=10)
    if "--stop" in argv:
        want(False)          # 라디오 켜짐 상태는 그대로 → 다시 캐스트하면 마지막 방송이 이어 나옴(사용자 11-29)
        tv.quit_app(); print("닫음: %s" % tv.cast_info.friendly_name); return 0
    # DashCast가 이미 떠 있으면 새 URL을 무시하는 일이 있어(11-28) 먼저 닫고 새로 띄운다
    if tv.status and tv.status.app_id == "84912283":
        tv.quit_app(); time.sleep(3)
    d = DashCastController(); tv.register_handler(d)
    if "--clock" in argv:                        # 바깥 페이지: 비콘이 없으니 4초 뒤 한 번 더 보내 'Waiting for address' 방지
        i = argv.index("--clock")
        key = "clock_beta" if len(argv) > i + 1 and argv[i + 1] in ("beta", "베타") else "clock"
        name, url = PAGES[key]
        page = "--clock" + (" beta" if key == "clock_beta" else "")
        if "--chime" in argv:                    # 시계 v1.14.45: ?chime=10|30|60|off 를 읽어 저장
            v = argv[argv.index("--chime") + 1] if len(argv) > argv.index("--chime") + 1 else ""
            if v in ("10", "30", "60", "off"):
                url += "?chime=" + v
                name += " · 시보 " + ("끔" if v == "off" else v + "분")
                page += " --chime " + v
        want(True, page)                         # 시계도 화면보호기 막기(tv_keep)는 같이
        d.load_url(url, force=True, reload_seconds=0); time.sleep(4)
        d.load_url(url, force=True, reload_seconds=0); time.sleep(3)
        print("캐스트: %s %s → %s" % (name, url, tv.cast_info.friendly_name))
        return 0
    want(True)
    # 다시 띄운 직후 보낸 주소를 놓치면 TV에 "Waiting for address"만 남는다(11-28) →
    # 페이지가 열리면 보내는 비콘(/api/beacon, 로드 1.5초 뒤)이 안 오면 주소를 한 번 더 보낸다
    for k in range(3):
        t0 = time.time()
        d.load_url(URL, force=True, reload_seconds=0)
        if page_loaded(tv.cast_info.host, t0, 20):
            print("캐스트: %s → %s (화면 열림 확인%s)" % (URL, tv.cast_info.friendly_name, "" if k == 0 else ", 재전송 %d회" % k))
            return 0
    print("캐스트 보냄: %s → %s (화면 열림 확인 못 함 — TV에 Waiting for address면 다시 실행)" % (URL, tv.cast_info.friendly_name))
    return 3


BEACON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tv_dash_beacon.log")


def page_loaded(host, since, timeout):
    """since 뒤에 host가 보낸 비콘이 tv_dash_beacon.log에 생기면 True."""
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(1)
        try:
            if os.path.getmtime(BEACON) >= since:
                with open(BEACON, encoding="utf-8") as f:
                    last = f.readlines()[-1]
                if (" %s " % host) in last:
                    return True
        except Exception:
            pass
    return False


if __name__ == "__main__":
    sys.exit(main())
