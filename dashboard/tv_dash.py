# -*- coding: utf-8 -*-
"""농막 TV 대시보드 — 읽기 전용 로컬 웹 서버.

TV 브라우저에서 http://10.42.0.1:8080 을 열면 히터·온도·예보를 큰 글씨로 보여준다.
- 표준 라이브러리만 사용(외부 CDN 없음 → 회선이 끊겨도 LAN에서 동작).
- 명령은 받지 않는다(GET만). 농막 LAN(10.42.0.0/24)·Tailscale·로컬에서만 응답.
  예외: /api/radio/step?d=±1 — 리모컨 CH▲/CH▼로 라디오 방송 앞뒤로(11-29).
        /api/menu(GET 목록) · /api/menu/apply(POST) — 리모컨 메뉴(remote_menu.py 항목만, 텔레그램과 같은 execute로 실행,
        2초에 1번·10분에 20번까지, 바꿀 때마다 텔레그램에 조용히 기록). 동파로 바꾸는 항목은 없다.
- /api/status : 상태 JSON(30초마다 페이지가 가져감)
- /radio.aac  : KBS 클래식 FM(1FM) 중계 — tv_radio_on 파일이 있을 때만. KBS가 주는 서명 주소(HLS)를 매번 새로 받아
                ffmpeg로 형식만 바꿔(-c:a copy, 재압축 없음) ADTS AAC로 흘려보낸다(약 190kbps ≈ 시간당 85MB).
                동시에 3개까지, 라디오를 끄거나 방송을 바꾸면 2초 안에 끊는다.
"""
import ipaddress, json, os, select, subprocess, sys, threading, time, urllib.request
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # ~/smart-cabin
HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("TV_DASH_PORT", "8080"))
ALLOW = [ipaddress.ip_network(n) for n in ("10.42.0.0/24", "100.64.0.0/10", "127.0.0.0/8", "fd7a:115c:a1e0::/48", "::1/128")]
SERIES_H = 24          # 그래프 시간
SERIES_STEP_MIN = 5    # 그래프 간격
RADIO_FLAG = os.path.join(BASE, "tv_radio_on")   # 내용 첫 줄 = 방송 id(radio_stations.py)
# 라디오 소리는 TV에서만(사용자 11-29: 휴대폰·PC로 대시보드를 열면 화면만). TV는 고정 IP. 주소 뒤 ?radio=1 이면 다른 기기도 재생.
RADIO_IPS = set(os.environ.get("TV_RADIO_IPS", "10.42.0.14").split(","))


def radio_here(ip, query=""):
    """(순수) 이 접속 기기에서 라디오 소리를 낼까."""
    return ip in RADIO_IPS or "radio=1" in (query or "")
sys.path.insert(0, HERE)
import radio_stations as rs                        # noqa: E402
import remote_menu as rm                           # noqa: E402
import radio_gain as rg                            # noqa: E402  방송별 음량 맞추기
_menu_hist = []                                    # 메뉴 실행 시각(속도 제한)
_menu_lock = threading.Lock()


def menu_ctx():
    return {"heater_state": jload("heater_state.json", {}) or {}, "fan_cmd": jload("fan_cmd.json", {}) or {},
            "aux_cmd": jload("aux_cmd.json", {}) or {}, "radio": radio_station(), "timer": jload("timer.json", {}) or {},
            "now": time.time()}


def calendar_info(now):
    """대시보드 '일정' 칸: 24시간 안 일정(notify/calendar_sync.py가 5분마다 받은 calendar.json)."""
    d = jload("calendar.json", {}) or {}
    nd = os.path.join(BASE, "notify")
    if nd not in sys.path: sys.path.insert(0, nd)
    try:
        import calendar_sync as cs
        evs = cs.upcoming(d, now)
    except Exception:
        evs = []
    return {"fetched": int(d.get("fetched") or 0),
            "events": [{"title": e.get("title"), "start": int(e["start"] / 1000), "end": int(e["end"] / 1000),
                        "allDay": bool(e.get("allDay"))} for e in evs]}


def timer_info(now):
    """대시보드용 타이머: 기다리는 중이면 남은 시간, 울렸는데 확인 전이면 ringing(1시간 지나면 숨김)."""
    t = jload("timer.json", {}) or {}
    if not t.get("due") or t.get("acked"):
        return None
    if t.get("fired"):
        return {"what": t.get("what"), "ringing": True, "minutes": t.get("minutes")} if now - t["fired"] < 3600 else None
    return {"what": t.get("what"), "due": int(t["due"]), "minutes": t.get("minutes")}


def menu_apply(item_id, value, ip):
    """리모컨 메뉴 실행 → (ok, 문구). 텔레그램 봇과 같은 execute를 써서 잠금·동작이 같다."""
    cmd, why = rm.command(item_id, value, menu_ctx())
    if not cmd:
        return False, why
    now = time.time()
    with _menu_lock:
        _menu_hist[:] = [t for t in _menu_hist if now - t < 600]
        if _menu_hist and now - _menu_hist[-1] < 2:
            return False, "너무 빠름 — 잠시 뒤에"
        if len(_menu_hist) >= 20:
            return False, "10분에 20번까지"
        _menu_hist.append(now)
    nd = os.path.join(BASE, "notify")
    if nd not in sys.path: sys.path.insert(0, nd)
    try:
        import telegram_bot as tb
        out = str(tb.execute(cmd))
    except Exception as e:
        return False, "실행 실패: %s" % e
    first = (out.strip().splitlines() or [""])[0]
    try:
        import telegram_notify as tg
        tg.send("📺 TV 리모컨: %s → %s" % (cmd, first[:200]), silent=True)
    except Exception:
        pass
    try:
        with open(os.path.join(BASE, "tv_menu.log"), "a", encoding="utf-8") as f:
            f.write("%s %s %s → %s\n" % (time.strftime("%m-%d %H:%M:%S"), ip, cmd, first[:120]))
    except Exception:
        pass
    return not first.startswith(("⚠", "오류", "❌")), first
_icy = {}                                          # 방송 id → (시각, 곡 제목)
_vis = {}                                          # 접속 주소 → 마지막 화면 보임 상태(visible/hidden)


def radio_station():
    """켜져 있으면 방송 id, 꺼져 있으면 None."""
    try:
        return rs.parse_flag(open(RADIO_FLAG, encoding="utf-8").read())
    except OSError:
        return None


_bg_run = set(); _bg_lock = threading.Lock()


def bg_refresh(key, fn, wait=1.5):
    """fn()을 따로 돌려 캐시를 갱신(같은 key는 한 번에 하나). 최대 wait초만 기다림 —
    바깥 회선이 죽어도 /api/status가 KBS·ICY 응답(최대 10초)을 기다리며 늦어지지 않게(11-29)."""
    with _bg_lock:
        if key in _bg_run:
            return
        _bg_run.add(key)

    def go():
        try: fn()
        except Exception: pass
        finally:
            with _bg_lock: _bg_run.discard(key)
    t = threading.Thread(target=go, daemon=True); t.start(); t.join(wait)


def icy_now(sid):
    """ICY 방송의 지금 곡 제목(30초 캐시, 바깥 요청은 따로 돌림)."""
    st = rs.STATIONS.get(sid) or {}
    if st.get("kind") != "icy":
        return None
    if time.time() - _icy.get(sid, (0, None))[0] >= 30:
        bg_refresh("icy:" + sid, lambda: _icy_fetch(sid, st))
    return _icy.get(sid, (0, None))[1]


def _icy_fetch(sid, st):
    """메타데이터 한 덩어리만 읽고 끊는다(한 번에 수 KB). 실패해도 시각은 남겨 30초 동안 다시 묻지 않음."""
    v = _icy.get(sid, (0, None))[1]
    _icy[sid] = (time.time(), v)
    try:
        req = urllib.request.Request(st["url"], headers={"Icy-MetaData": "1", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            mi = int(r.headers.get("icy-metaint") or 0)
            if mi:
                r.read(mi)
                n = r.read(1)[0] * 16
                raw = r.read(n).rstrip(b"\x00")
                try: meta = raw.decode("utf-8")
                except UnicodeDecodeError: meta = raw.decode("latin-1")
                v = rs.icy_title(meta)
    except Exception:
        pass
    _icy[sid] = (time.time(), v)
KBS_API = "https://cfpwwwapi.kbs.co.kr/api/v1/landing/live/channel_code/%s"   # 24 = 1FM(클래식), 21 = 1라디오
MBC_API = "https://sminiplay.imbc.com/aacplay.ashx?agent=webapp&channel=%s"     # sfm = 표준FM
RADIO_MAX = 3
RADIO_PREBUF_S = 2.0      # 처음 이만큼(초) 모아 한꺼번에 보냄 — 버퍼 없이 바로 틀면 처음 1초에 몇 번 끊김(12-05 집 TV)
RADIO_PREBUF_MAX = 256 * 1024
KBS_NOW = "https://static.api.kbs.co.kr/mediafactory/v1/schedule/onair_now?rtype=json&local_station_code=00&channel_code=%s"
_progs = {}                                        # KBS 채널 → {"ts", "v"}


def hhmm(t):
    """'09000000' → '09:00' (KBS 편성 시각 HHMMSSff)."""
    t = str(t or "")
    return "%s:%s" % (t[:2], t[2:4]) if len(t) >= 4 else ""


def parse_prog(d, now_hhmm):
    """(순수) onair_now 응답 → {"title","start","end","next"} 또는 None. now_hhmm 예 '0947'."""
    try:
        sch = d[0]["schedules"]
    except (KeyError, IndexError, TypeError):
        return None
    cur = None
    for i, s in enumerate(sch):
        a, b = str(s.get("service_start_time", ""))[:4], str(s.get("service_end_time", ""))[:4]
        if a and b and (a <= now_hhmm < b or (b < a and (now_hhmm >= a or now_hhmm < b))):
            cur = i; break
    if cur is None:
        cur = 0 if sch else None
    if cur is None:
        return None
    s = sch[cur]
    nxt = sch[cur + 1].get("program_title") if cur + 1 < len(sch) else None
    return {"title": s.get("program_title") or s.get("programming_table_title"),
            "start": hhmm(s.get("service_start_time")), "end": hhmm(s.get("service_end_time")), "next": nxt}


def prog_fresh(p, now, hm):
    """(순수) 캐시한 프로그램을 그대로 써도 되나. 실패·빈 값(v None)도 1분은 다시 묻지 않음(예전엔 매번 10초씩 기다림)."""
    v = p["v"]
    if v is None:
        return now - p["ts"] < 60
    if now - p["ts"] >= 300:
        return False
    return not v.get("end") or hm < v["end"] or v["end"] < v.get("start", "")


def kbs_prog(code=24):
    """지금 KBS 채널(code) 프로그램(5분 캐시, 실패하면 이전 값, 바깥 요청은 따로 돌림)."""
    _prog = _progs.setdefault(code, {"ts": 0, "v": None})
    if not prog_fresh(_prog, time.time(), time.strftime("%H:%M")):
        def fetch():
            _prog["ts"] = time.time()
            with urllib.request.urlopen(KBS_NOW % code, timeout=10) as r:
                _prog["v"] = parse_prog(json.load(r), time.strftime("%H%M"))
            _prog["ts"] = time.time()
        bg_refresh("kbs:%s" % code, fetch)
    return _prog["v"]
_radio_n = [0]; _radio_lock = threading.Lock()


def mbc_url(ch):
    """MBC 라디오 재생 주소(API가 HLS 주소를 글자로 돌려줌)."""
    req = urllib.request.Request(MBC_API % ch, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        u = r.read().decode("utf-8", "replace").strip()
    if not u.startswith("http"):
        raise RuntimeError("MBC 주소 없음")
    return u


def stream_url(st):
    if st["kind"] == "kbs": return kbs_url(st.get("code", 24))
    if st["kind"] == "mbc": return mbc_url(st["ch"])
    return st["url"]


def kbs_url(code=24):
    """KBS 클래식 FM 재생 주소(서명이 붙어 시간이 지나면 만료 → 매번 새로)."""
    with urllib.request.urlopen(KBS_API % code, timeout=15) as r:
        d = json.load(r)
    items = d.get("channel_item") or []
    for it in items:
        if it.get("media_type") == "radio" and it.get("service_url"):
            return it["service_url"]
    for it in items:
        if it.get("service_url"):
            return it["service_url"]
    raise RuntimeError("KBS 주소 없음")


def jload(name, default=None):
    try:
        with open(os.path.join(BASE, name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def tail_lines(path, max_bytes):
    """파일 끝에서 max_bytes 안의 완전한 줄들(순수 I/O)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", "replace")
    except Exception:
        return []
    lines = data.splitlines()
    return lines[1:] if size > max_bytes else lines[1:]   # 첫 줄: 잘린 줄 또는 머리글


def fnum(s):
    try:
        return float(s)
    except Exception:
        return None


def series(now_ts):
    """thermal_log.csv 최근 SERIES_H시간을 SERIES_STEP_MIN분 간격으로: [epoch, 1층, 다락, 바깥, relay, watt]."""
    # 1분 1줄 ≈ 90바이트 → 24h ≈ 130KB. 넉넉히 250KB
    rows = tail_lines(os.path.join(BASE, "thermal_log.csv"), 250_000)
    t0 = now_ts - SERIES_H * 3600
    out = []; last_bucket = None; on_acc = []
    for ln in rows:
        p = ln.split(",")
        if len(p) < 11: continue
        try:
            ts = time.mktime(time.strptime(p[0], "%Y-%m-%d %H:%M:%S"))
        except Exception:
            continue
        if ts < t0: continue
        b = int(ts // (SERIES_STEP_MIN * 60))
        on_acc.append(1 if p[2] == "1" else 0)
        if b == last_bucket: continue
        last_bucket = b
        out.append([int(ts), fnum(p[5]), fnum(p[7]), fnum(p[9]), max(on_acc) if on_acc else 0, fnum(p[3])])
        on_acc = []
    return out


def series_1h(now_ts, minutes=62):
    """지난 1시간 확대 그래프용 1분 원자료: [epoch, 1층, 다락, relay, 보조]. (사용자 12-26: 24시간 옆에 나란히)"""
    t0 = now_ts - minutes * 60
    aux = []
    for ln in tail_lines(os.path.join(BASE, "aux_log.csv"), 12_000):
        p = ln.split(",")
        try:
            aux.append((time.mktime(time.strptime(p[0], "%Y-%m-%d %H:%M:%S")), p[1].strip() == "1"))
        except Exception:
            continue
    out = []; ai = 0; aon = False
    for ln in tail_lines(os.path.join(BASE, "thermal_log.csv"), 12_000):
        p = ln.split(",")
        if len(p) < 11: continue
        try:
            ts = time.mktime(time.strptime(p[0], "%Y-%m-%d %H:%M:%S"))
        except Exception:
            continue
        while ai < len(aux) and aux[ai][0] <= ts + 30:
            aon = aux[ai][1]; ai += 1
        if ts < t0: continue
        out.append([int(ts), fnum(p[5]), fnum(p[7]), 1 if p[2] == "1" else 0, 1 if aon else 0])
    return out


RADIO_LAST = os.path.join(BASE, "tv_radio_last")       # tv_cast.py와 같은 파일(마지막으로 들은 방송)


def radio_step(d):
    """라디오 방송을 d(±1)만큼 옮겨 켬. 꺼져 있었으면 마지막 방송(없으면 기본)을 켬 → 새 방송 id."""
    cur = radio_station()
    if cur:
        sid = rs.step(cur, d)
    else:
        try:
            sid = open(RADIO_LAST, encoding="utf-8").read().strip()
        except OSError:
            sid = ""
        sid = sid if sid in rs.STATIONS else rs.DEFAULT
    write_atomic(RADIO_FLAG, "%s\n%s\n" % (sid, time.strftime("%Y-%m-%d %H:%M:%S")))
    write_atomic(RADIO_LAST, sid + "\n")
    return sid


def write_atomic(path, text):
    """임시 파일에 쓰고 바꿔치기 — 중계 쪽이 쓰는 도중의 빈 파일을 '기본 방송'으로 잘못 읽지 않게(11-29)."""
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


SWITCH = os.environ.get("UPLINK_SWITCH", "/run/uplink_switch")   # uplink_failover.sh가 기본 회선을 바꿀 때마다 새로 씀


def switched_since(t):
    """t 뒤에 회선이 바뀌었나(라디오 중계를 새 회선으로 다시 열게, 11-29: 복귀 때 20초 끊김 → 줄이기)."""
    try:
        return os.path.getmtime(SWITCH) > t
    except OSError:
        return False


_hd = None


def _clock_mod():
    """시계 중계(home_dash.py의 /clock/ 코드 재사용, 12-26): 농막에서도 시계 위에서 확인 2초 → 대시보드, 날씨 위치 = 농막.
    home_dash는 import 할 때 HOME_LATLON·HOME_DASH_LAN을 읽으므로 그 전에 농막 값으로."""
    global _hd
    if _hd is None:
        os.environ.setdefault("HOME_LATLON", "36.2712,126.7799")       # 동지집(시계 기본값은 대전 둔산동)
        os.environ.setdefault("HOME_DASH_LAN", "10.42.0.0/24")
        import home_dash as m
        _hd = m
    return _hd


# 농막 시계: CH 짧게 = 뉴스 페이지(앱 그대로), CH 길게(0.7초) = 라디오 방송 앞/뒤(사용자 12-26).
# 앱은 누르는 순간(keydown) 페이지를 넘기므로 CH는 먼저 다 받아 두고, 놓을 때 짧았으면 앱에 같은 키를 다시 보냄.
# keyup을 놓쳐도 0.6초 동안 반복 입력이 없으면 놓은 것으로 봄(home_dash 확인 길게와 같은 방식).
CLOCK_CH_JS = ("<script>(function(){var t=0,k='',done=false,rt=0,syn=false,tip=null;"
    "function isCh(x){return x==='ChannelUp'||x==='ChannelDown'||x==='PageUp'||x==='PageDown'}"
    "function show(s){if(!tip){tip=document.createElement('div');tip.style.cssText='position:fixed;left:50%;top:8%;"
    "transform:translateX(-50%);z-index:2147483647;background:rgba(0,0,0,.85);color:#fff;font:700 3vw sans-serif;"
    "padding:.5em 1.2em;border-radius:.6em';document.documentElement.appendChild(tip)}tip.textContent=s;tip.style.display='block';"
    "clearTimeout(show.t);show.t=setTimeout(function(){tip.style.display='none'},2500)}"
    "function step(up){show('방송 바꾸는 중…');var x=new XMLHttpRequest();x.open('GET','/api/radio/step?d='+(up?-1:1)+'&t='+Date.now());"
    "x.timeout=5000;x.setRequestHeader('X-TV-Dash','1');x.onload=function(){try{var r=JSON.parse(x.responseText);"
    "show((r.radio_icon||'📻')+' '+r.radio_num+'. '+r.radio_name)}catch(e){}};x.send()}"
    "function rel(){clearTimeout(rt);if(t&&!done){syn=true;try{window.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}))}"
    "catch(e){}syn=false}t=0}"
    "window.addEventListener('keydown',function(e){if(syn||!isCh(e.key))return;e.stopImmediatePropagation();e.preventDefault();"
    "var n=Date.now();if(!t){t=n;k=e.key;done=false}clearTimeout(rt);rt=setTimeout(rel,600);"
    "if(!done&&n-t>=700){done=true;step(k==='ChannelUp'||k==='PageUp')}},true);"
    "window.addEventListener('keyup',function(e){if(!isCh(e.key))return;e.stopImmediatePropagation();rel()},true)})()</script>")


# 시계 화면 오른쪽 위 온도 상자(사용자 12-26: 시계에선 보여야) — TvOverlay는 캐스트 화면 위에 안 그려져서(12-26 12:00 시험)
# 페이지 안에 직접. 1분마다 /api/status. 오래된 센서(15분)는 '--'.
CLOCK_TEMP_JS = ("<script>(function(){if(!/CrKey/.test(navigator.userAgent))return;var b=null;"   # TV 캐스트에서만(휴대폰·PC는 안 보임)
    "function f(v){return v===null||v===undefined?'--':Number(v).toFixed(1)}"
    "function draw(d){if(!document.body)return;if(!b){b=document.createElement('div');b.style.cssText='position:fixed;top:.25vw;right:.3vw;"
    "z-index:2147483640;background:rgba(0,0,0,.55);color:#fff;font:600 1.15vw sans-serif;padding:.25em .7em;border-radius:.8em;"
    "pointer-events:none;white-space:nowrap';document.body.appendChild(b)}"
    "var s=d.sensors||{},now=Date.now();function g(n,k){var e=s[n]||{};return e.time_ms&&now-e.time_ms<900000?e[k]:null}"
    "var h=g('내부1층','hum'),fi=d.floor_rate_info||{};"
    "function e(x){return String(x).replace(/[&<>]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}"
    "var rt=e(fi.body||fi.text||'--');if(fi.est!==undefined&&fi.est!==null)rt='<span style=\"color:#ff9ecf\">'+rt+'</span>';"
    "rt=(fi.main?'🔥':'')+(fi.aux?'<span style=\"font-size:.6em\">🔥</span>':'')+(fi.main||fi.aux?' ':'')+rt;"   # 큰 불=메인, 작은 불=보조   # 예상값은 분홍(12-26)
    "b.innerHTML='🌡 1층 '+f(g('내부1층','temp'))+'° '+(h===null?'--':Math.round(h))+'% ('+rt+')  ·  다락 '+f(g('다락','temp'))+'°'}"
    "function load(){var x=new XMLHttpRequest();x.open('GET','/api/status?vis=clock&t='+Date.now());x.timeout=15000;"
    "x.onload=function(){if(x.status===200){try{draw(JSON.parse(x.responseText))}catch(e){}}};x.send()}"
    "load();setInterval(load,60000)})()</script>")


def same_origin(headers):
    """(순수) 바꾸는 요청이 대시보드 페이지에서 온 것인가(CSRF 막기, 11-29).
    전용 헤더 X-TV-Dash: 1 필수 — 다른 사이트의 페이지는 이 헤더를 붙이면 사전 확인(OPTIONS)이 필요한데 여기선 받지 않음.
    Origin이 붙어 오면 Host와 같아야 함."""
    if headers.get("X-TV-Dash") != "1":
        return False
    o = headers.get("Origin")
    if o and o not in ("null",) and o.split("://", 1)[-1] != (headers.get("Host") or ""):
        return False
    return True


def radio_info():
    sid = radio_station()
    if not sid:
        return {"radio": False, "radio_st": None, "radio_name": None, "radio_icon": None, "radio_prog": None, "radio_track": None}
    st = rs.STATIONS[sid]
    return {"radio": True, "radio_st": sid, "radio_name": st["name"],
            "radio_icon": rs.ICON.get(st.get("group"), "📻"),
            "radio_prog": kbs_prog(st.get("code", 24)) if st["kind"] == "kbs" else None,
            "radio_track": icy_now(sid), "radio_vol": rg.station_volume(sid)}


def _floor_rate(now_ts):
    """1층 시간당 변화 °C/h(heater/temp_rate, 최근 30분 직선) — 실패하면 None."""
    try:
        import sys as _s
        _s.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "heater"))
        from temp_rate import floor_rate
        return floor_rate(now_ts)
    except Exception:
        return None


def _floor_rate_info(now_ts):
    """변화율 상세(히터 상태 변화 뒤 재계산, 계산 중 여부·구간 분) + 표시 문구 — 실패하면 None."""
    try:
        import sys as _s
        _s.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "heater"))
        from temp_rate import floor_rate_info, fmt_info
        i = floor_rate_info(now_ts)
        if i is not None:
            i["text"] = fmt_info(i)
            from temp_rate import fmt_body
            i["body"] = fmt_body(i)
        return i
    except Exception:
        return None


def status():
    now_ts = time.time()
    hs = jload("heater_status.json", {}) or {}
    st = jload("heater_state.json", {}) or {}
    fc = jload("forecast.json", {}) or {}
    hourly = [h for h in (fc.get("hourly") or []) if h.get("ms", 0) / 1000.0 >= now_ts - 3600][:13]
    keep = ("updated", "mode", "relay", "watt", "today_kwh", "t_ctl", "ctl_sensor", "stage", "stage_w",
            "delta_attic_floor", "t_mass", "arrival", "arrival_start_est", "arrival_start_pred",
            "arrival_solar_start", "manual", "advice", "heater_ok")
    return {
        "now": int(now_ts),
        "heater": {k: hs.get(k) for k in keep},
        "state": {k: st.get(k) for k in ("mode", "on", "off", "source", "since")},
        "sensors": jload("latest.json", {}) or {},
        "qingping": jload("qingping_latest.json", {}) or {},
        "fan": jload("fan_status.json", {}) or {},
        "aux": jload("aux_status.json", {}) or {},
        "floor_rate": _floor_rate(now_ts),
        "floor_rate_info": _floor_rate_info(now_ts),
        "forecast": {"hourly": hourly, "daily": fc.get("daily") or {}, "base": fc.get("base")},
        "series": series(now_ts),
        "series1h": series_1h(now_ts),
        "timer": timer_info(now_ts),
        "calendar": calendar_info(now_ts),
        **radio_info(),
    }


def radio_log(msg):                              # 라디오 중계 진단(home_dash.log, gitignore)
    try:
        with open(os.path.join(BASE, "home_dash.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


class H(BaseHTTPRequestHandler):
    server_version = "tvdash/1"

    def log_message(self, *a):
        pass

    def _allowed(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
            if ip.version == 6 and ip.ipv4_mapped: ip = ip.ipv4_mapped
            return any(ip in n for n in ALLOW)
        except Exception:
            return False

    def _send(self, code, body, ctype):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._allowed():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(HERE, "tv.html"), encoding="utf-8") as f:
                    html = f.read()
                if os.environ.get("TV_KEEPAWAKE") != "1":   # 구석 영상 끔(12-25: 캐스트 화면 깜박임) — 켜려면 TV_KEEPAWAKE=1
                    html = html.replace("<head>", "<head><script>window.NO_KEEPAWAKE=1</script>", 1)
                return self._send(200, html, "text/html; charset=utf-8")
            except Exception as e:
                return self._send(500, "tv.html: %s" % e, "text/plain; charset=utf-8")
        if path.startswith("/clock-news"):            # 시계 뉴스 → 워커(GitLab Origin으로, home_dash와 같음)
            return _clock_mod().Home._news(self, self.path[len("/clock-news"):] or "/")
        if path in ("/clock/", "/clock/index.html", "/clock/beta/", "/clock/beta/index.html"):   # 시계·베타 첫 페이지:
            m = _clock_mod()                             # home_dash 덧붙임에서 구석 영상(화면보호기 막기)만 뺌
            try:                                         # — 농막 TV(Chrome 140 캐스트)는 그 영상 층 때문에 화면이 깜박임(12-24, 12-26)
                body, ct = m.clock_get("/beta/index.html" if path.startswith("/clock/beta/") else "/index.html")
            except Exception as e:
                return self._send(502, "clock: %s" % e, "text/plain; charset=utf-8")
            body = m.clock_page(body)
            i = body.find(b"(function(){function kv(){")
            j = body.find(b"(function(){if(!/CrKey/", i)
            if i >= 0 and j > i:
                body = body[:i] + body[j:]
            body = body.replace(b"<head>", b"<head>" + (CLOCK_CH_JS + CLOCK_TEMP_JS).encode(), 1)
            return self._send(200, body, ct)
        if path == "/clock" or path.startswith("/clock/"):   # 시계 중계: 확인 0.7초 = 모드, 2초 = 대시보드
            return _clock_mod().Home._clock(self, path[len("/clock"):] or "/")
        if path == "/api/clockvis":
            return self._send(200, "{}", "application/json")
        if path == "/api/screen":                     # 시계에서 확인 2초 → 대시보드(페이지가 스스로 / 로 감)
            if not same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            to = (parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("to") or [""])[0]
            if to not in ("dash", "clock", "clock_beta"):                # clock: 대시보드 메뉴 'TV 화면 → 시계'(페이지가 스스로 /clock/ 으로)
                return self._send(404, "no", "text/plain; charset=utf-8")
            try:                                      # tv_keep이 되살릴 화면도 같게(tv_cast.want와 같은 형식)
                write_atomic(os.path.join(BASE, "tv_dash_wanted"),
                             time.strftime("%Y-%m-%d %H:%M:%S\n") + {"clock": "--clock", "clock_beta": "--clock beta"}.get(to, "") + "\n")
                os.remove(os.path.join(BASE, "tv_keep_paused"))
            except OSError:
                pass
            nav = {"clock": "/clock/", "clock_beta": "/clock/beta/"}.get(to) or "/?v=%d" % time.time()
            return self._send(200, json.dumps({"ok": True, "nav": nav}), "application/json")
        if path == "/keepawake.mp4":   # 화면보호기 막는 16x16 무음 영상(tv.html 구석에서 반복, 12-03)
            try:
                with open(os.path.join(HERE, "keepawake.mp4"), "rb") as f:
                    b = f.read()
            except OSError:
                return self._send(404, "no", "text/plain; charset=utf-8")
            self.send_response(200); self.send_header("Content-Type", "video/mp4")
            self.send_header("Cache-Control", "max-age=86400"); self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b); return
        if path == "/api/menu":        # 리모컨 메뉴 목록과 지금 값
            return self._send(200, json.dumps({"items": rm.describe(menu_ctx())}, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if path == "/api/radio/step":  # 리모컨 CH▲(-1)/CH▼(+1): 라디오 방송만 앞뒤로(꺼져 있으면 마지막 방송 켜기)
            if not same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            d = -1 if "d=-1" in q else 1
            sid = radio_step(d)
            st = rs.STATIONS[sid]
            return self._send(200, json.dumps({"radio": True, "radio_st": sid, "radio_name": st["name"],
                                               "radio_num": rs.ORDER.index(sid) + 1, "radio_count": len(rs.ORDER),
                                               "radio_icon": rs.ICON.get(st.get("group"), "📻"),
                                               "radio_vol": rg.station_volume(sid)},
                                              ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/radio/toggle":  # 리모컨 확인 길게: 라디오 켜기(마지막 방송)/끄기(11-29)
            if not same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            cur = radio_station()
            if cur:
                write_atomic(RADIO_LAST, cur + "\n")
                try: os.remove(RADIO_FLAG)
                except OSError: pass
                return self._send(200, json.dumps({"radio": False, "radio_name": rs.STATIONS[cur]["name"]},
                                                  ensure_ascii=False), "application/json; charset=utf-8")
            sid = radio_step(0)                    # 꺼져 있으면 radio_step은 마지막 방송을 켬
            st = rs.STATIONS[sid]
            return self._send(200, json.dumps({"radio": True, "radio_st": sid, "radio_name": st["name"],
                                               "radio_icon": rs.ICON.get(st.get("group"), "📻"),
                                               "radio_vol": rg.station_volume(sid)}, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if path == "/api/radio/gain":  # 메뉴가 닫힌 채 리모컨 ▲(+1)/▼(-1): 지금 방송 음량 보정 ±1 dB(방송마다 저장, 11-29)
            if not same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            sid = radio_station()
            if not sid:
                return self._send(200, json.dumps({"radio": False}), "application/json")
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            db = rg.set_user_db(sid, rg.user_db(sid) + (-1 if "d=-1" in q else 1))
            return self._send(200, json.dumps({"radio": True, "radio_name": rs.STATIONS[sid]["name"], "db": db,
                                               "radio_vol": rg.station_volume(sid), "max": rg.station_volume(sid) >= 1.0,
                                               "min_db": rg.USER_MIN, "max_db": rg.USER_MAX}, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if path == "/api/radio":       # 페이지가 3초마다 묻는 가벼운 상태(방송 id만, 바깥 통신 없음)
            sid = radio_station()
            return self._send(200, json.dumps({"radio": bool(sid), "radio_st": sid,
                                               "radio_vol": rg.station_volume(sid) if sid else 1.0}), "application/json")
        if path == "/radio.aac":
            return self._radio()
        if path == "/api/beacon":      # 화면 진단(크기·넘침) 기록 — 최근 50줄만
            try:
                q = self.path.split("?", 1)[1] if "?" in self.path else ""
                from urllib.parse import unquote
                ln = "%s %s %s\n" % (time.strftime("%m-%d %H:%M:%S"), self.client_address[0], unquote(q)[:1500])
                fn = os.path.join(BASE, "tv_dash_beacon.log")
                old = open(fn, encoding="utf-8").readlines()[-49:] if os.path.exists(fn) else []
                open(fn, "w", encoding="utf-8").writelines(old + [ln])
            except Exception:
                pass
            return self._send(204, b"", "text/plain")
        if path == "/api/status":
            try:
                q = self.path.split("?", 1)[1] if "?" in self.path else ""
                vis = dict(kv.split("=", 1) for kv in q.split("&") if "=" in kv).get("vis")
                ip = self.client_address[0]
                if vis and _vis.get(ip) != vis:
                    _vis[ip] = vis
                    fn = os.path.join(BASE, "tv_vis.log")
                    old = open(fn, encoding="utf-8").readlines()[-99:] if os.path.exists(fn) else []
                    open(fn, "w", encoding="utf-8").writelines(old + ["%s %s %s\n" % (time.strftime("%m-%d %H:%M:%S"), ip, vis)])
            except Exception:
                pass
            try:
                s = status(); s["radio_here"] = radio_here(self.client_address[0], q)
                return self._send(200, json.dumps(s, ensure_ascii=False), "application/json; charset=utf-8")
            except Exception as e:
                return self._send(500, json.dumps({"error": str(e)}), "application/json")
        return self._send(404, "not found", "text/plain; charset=utf-8")

    def _radio(self):
        sid = radio_station()
        if not sid:
            return self._send(404, "radio off", "text/plain; charset=utf-8")
        if not radio_here(self.client_address[0], self.path.split("?", 1)[1] if "?" in self.path else ""):
            return self._send(403, "radio: TV only", "text/plain; charset=utf-8")   # 휴대폰·PC는 화면만(데이터·중계 자리 아낌)
        st = rs.STATIONS[sid]
        with _radio_lock:
            if _radio_n[0] >= RADIO_MAX:
                return self._send(503, "busy", "text/plain; charset=utf-8")
            _radio_n[0] += 1
        p = None; t_start = time.time(); why = "?"; relays = 0
        try:
            try:
                urls = [stream_url(st)] + list(st.get("alt") or [])
            except Exception as e:
                return self._send(502, "%s: %s" % (st["name"], e), "text/plain; charset=utf-8")
            fmt = "adts" if st["fmt"] == "aac" else "mp3"
            first = b""
            for url in urls:                         # 10초 안에 소리가 안 오면 예비 주소로
                p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
                                      "-reconnect_delay_max", "5", "-i", url, "-vn", "-c:a", "copy", "-f", fmt, "-"],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if select.select([p.stdout], [], [], 10)[0]:
                    first = p.stdout.read(4096)
                if first:
                    break
                try: p.kill(); p.wait(timeout=5)
                except Exception: pass
                p = None
            if not first:
                return self._send(502, "%s: 소리 없음" % st["name"], "text/plain; charset=utf-8")
            self.connection.settimeout(30)           # TV가 30초 넘게 못 받으면(Wi-Fi 멈춤) 쓰기를 포기하고 끊음
            self.send_response(200)
            self.send_header("Content-Type", "audio/aac" if fmt == "adts" else "audio/mpeg")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            t0 = time.time()                         # 미리 모으기: 실시간으로만 오는 방송은 처음 버퍼가 비어 끊기므로
            while time.time() - t0 < RADIO_PREBUF_S and len(first) < RADIO_PREBUF_MAX:   # 2초 분량을 모아 한 번에
                if not select.select([p.stdout], [], [], max(0.05, RADIO_PREBUF_S - (time.time() - t0)))[0]:
                    break
                b = p.stdout.read1(4096)
                if not b:
                    break
                first += b
            chk = got = time.time(); relays = 0
            self.wfile.write(first)
            while True:                              # select로 기다려 ffmpeg가 멈춰도 2초마다 방송 바뀜을 보고,
                if select.select([p.stdout], [], [], 2)[0]:   # 20초 넘게 소리가 없으면 끊음(동시 재생 자리 붙잡지 않게)
                    b = p.stdout.read1(4096)
                    if not b:                        # 중계가 끝남(KBS 서명 주소 만료 등, 12-05 10:42 시계에서 7분 30초 만에 끊김)
                        if relays >= 5 or radio_station() != sid or switched_since(t_start):
                            why = "중계 끝남(이어 붙이기 안 함)"; break                    # → 같은 연결에 새 주소로 이어 붙임(TV는 끊기지 않음)
                        relays += 1
                        radio_log("radio relay %d: %s %ds" % (relays, sid, time.time() - t_start))
                        try: p.kill(); p.wait(timeout=5)
                        except Exception: pass
                        p = None
                        try:
                            p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
                                                  "-reconnect_delay_max", "5", "-i", stream_url(st), "-vn", "-c:a", "copy",
                                                  "-f", fmt, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        except Exception as e:
                            why = "이어 붙이기 실패 %s" % e; break
                        continue
                    self.wfile.write(b); got = time.time()
                elif time.time() - got > 20:
                    why = "20초 소리 없음"; break
                if time.time() - chk > 2:
                    chk = time.time()
                    if radio_station() != sid:      # 꺼졌거나 다른 방송으로 바뀜 → 끊음(페이지가 새로 연결)
                        why = "방송 바뀜/꺼짐"; break
                    if switched_since(t_start):     # 회선이 바뀜(uplink_failover) → 옛 회선 연결은 곧 죽으니 바로 끊고 새로
                        why = "회선 바뀜"; break
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            why = "TV가 연결 끊음(%s)" % type(e).__name__
        finally:
            if why != "?" or time.time() - t_start > 15:   # 끊긴 까닭을 남김(12-05 10:52 시계 라디오 원인 불명)
                radio_log("radio end: %s %s after %ds, relays=%d" % (sid, why, time.time() - t_start, relays))
            if p:
                try: p.kill(); p.wait(timeout=5)
                except Exception: pass
            with _radio_lock:
                _radio_n[0] -= 1

    def do_POST(self):
        if not self._allowed():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        path = self.path.split("?")[0]
        if path not in ("/api/menu/apply", "/api/timer/ack"):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        if not same_origin(self.headers):
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        if path == "/api/timer/ack":           # 울린 타이머를 TV에서 확인 → 다시 말하기 멈춤
            nd = os.path.join(BASE, "notify")
            if nd not in sys.path: sys.path.insert(0, nd)
            import timer
            return self._send(200, json.dumps({"ok": timer.cancel()}), "application/json")
        from urllib.parse import parse_qs
        q = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        ok, msg = menu_apply((q.get("id") or [""])[0], (q.get("v") or [""])[0], self.client_address[0])
        return self._send(200, json.dumps({"ok": ok, "msg": msg}, ensure_ascii=False), "application/json; charset=utf-8")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--dump":
        print(json.dumps(status(), ensure_ascii=False)[:2000]); sys.exit(0)
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.serve_forever()
