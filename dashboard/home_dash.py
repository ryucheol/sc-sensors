# -*- coding: utf-8 -*-
"""집(home-pi) TV 대시보드 서버 — 농막 데이터는 Tailscale로 가져오고, 라디오는 집 인터넷으로 직접.

  python3 dashboard/home_dash.py        # 0.0.0.0:8080 (HOME_DASH_PORT)

- 화면(tv.html)은 이 저장소의 것을 그대로 보낸다.
- /api/status: 농막 Pi(CABIN_DASH, 기본 http://100.119.0.27:8080)의 상태를 30초마다 미리 받아 두고 바로 준다
  (DERP 중계라 왕복 0.1초·응답 1초 넘게 걸림 → TV가 기다리지 않게). 라디오 칸만 집 상태로 바꿔 넣는다.
  미리 받기는 최근 ACTIVE_S(5분) 안에 화면이 /api/status 를 물었을 때만 — 아무도 안 볼 때 농막 LTE를 쓰지 않게(12-03).
  오래 쉰 뒤 첫 요청은 옛 값을 바로 주고 곧바로 새로 받는다(다음 몇 초 안의 요청부터 새 값).
- 라디오(/radio.aac, /api/radio*)는 tv_dash.py 코드를 그대로 쓰되 집 Pi의 tv_radio_on/tv_radio_last 를 본다.
  농막 LTE를 쓰지 않는다. 소리는 캐스트 기기(User-Agent CrKey)와 주소 뒤 ?radio=1 로 연 기기에서만.
- 히터·메뉴를 바꾸는 요청(/api/menu*, /api/timer/ack, POST 전부)은 받지 않는다(집 TV에서 농막을 건드리지 않게).
- 집 LAN(HOME_DASH_LAN, 기본 192.168.0.0/24)에서도 응답한다.
"""
import base64, ipaddress, json, os, subprocess, sys, threading, time, urllib.error, urllib.request
from urllib.parse import parse_qs
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tv_dash as td  # noqa: E402

CABIN = os.environ.get("CABIN_DASH", "http://100.119.0.27:8080").rstrip("/")
PORT = int(os.environ.get("HOME_DASH_PORT", "8080"))
REFRESH_S = 30
ACTIVE_S = int(os.environ.get("HOME_DASH_ACTIVE_S", "300"))   # 마지막 화면 요청 뒤 이만큼만 농막 상태를 미리 받음
CLOCK_ORIGIN = "https://clock-cdafab.gitlab.io"
CLOCK_PAGE_S = 600
# 뉴스: 시계는 사용자 Cloudflare 워커를 거치는데 워커가 Origin을 clock-cdafab.gitlab.io 만 허락(12-03) → home-pi 사본은
# 브라우저가 막음. JS 안의 워커 주소를 /clock-news 로 바꾸고, home-pi가 GitLab Origin을 붙여 워커에 대신 물음.
NEWS_WORKER = os.environ.get("CLOCK_NEWS_WORKER", "https://clock-rss-proxy.ryuch.workers.dev")
NEWS_PATH = "/clock-news"                               # 시계 index.html 은 10분 간직(배포가 바뀌면 그 뒤 새 파일로)
_clk = {}                                        # 경로 → (받은 시각, 내용, 형식). assets/ 는 해시 이름이라 영구
_clk_lock = threading.Lock()


def _clock_fetch(sub):
    with urllib.request.urlopen(CLOCK_ORIGIN + sub, timeout=30) as r:
        v = (time.time(), r.read(), r.headers.get("Content-Type", "application/octet-stream"))
    with _clk_lock:
        _clk[sub] = v
    return v


def clock_get(sub):
    """GitLab 시계 파일(캐시). GitLab이 파일마다 1~5초 걸려서(12-03) TV가 새로 읽을 때마다 기다리지 않게.
    index.html 이 오래됐으면 옛것을 바로 주고 뒤에서 새로 받음. 처음 받는 index는 그 안의 assets 도 미리 받아 둠."""
    if sub.endswith("/version.json"):              # 앱이 새 버전 확인용으로 주기적으로 읽음 → 늘 새로(12-26: 옛 1.14.49가 영구 캐시돼
        try:                                       # 1.14.52 페이지가 '새 버전'으로 보고 다시 읽기 반복 → 두 버전이 번갈아 깜박임)
            v = _clock_fetch(sub)
            return v[1], v[2]
        except Exception:
            pass
    with _clk_lock:
        v = _clk.get(sub)
    if v and (sub.startswith("/assets/") or time.time() - v[0] < CLOCK_PAGE_S):
        return v[1], v[2]
    if v:                                          # 오래된 index: 그대로 주고 새로 받기(index 아닌 파일은 그 파일만)
        if sub == "/index.html":
            threading.Thread(target=_clock_warm, daemon=True).start()
        else:
            threading.Thread(target=_clock_fetch, args=(sub,), daemon=True).start()
        return v[1], v[2]
    v = _clock_fetch(sub)
    if sub == "/index.html":
        threading.Thread(target=_clock_warm, args=(v[1],), daemon=True).start()
    return v[1], v[2]


def _clock_warm(page=None):
    """index.html 과 그 안의 ./assets/* (+ 뉴스 워커 등 번들 안의 assets 이름) 를 미리 받아 둠."""
    import re
    try:
        if page is None:
            page = _clock_fetch("/index.html")[1]
        names = set(re.findall(rb'\./assets/([\w.-]+)', page))
        for n in list(names):
            sub = "/assets/" + n.decode()
            with _clk_lock:
                have = sub in _clk
            body = _clk[sub][1] if have else _clock_fetch(sub)[1]
            if sub.endswith(".js"):
                names |= set(re.findall(rb'assets/([\w-]+\.(?:js|css|woff2?|png|svg|json))', body))
        for n in names:
            sub = "/assets/" + n.decode()
            with _clk_lock:
                have = sub in _clk
            if not have:
                try: _clock_fetch(sub)
                except Exception: pass
    except Exception:
        pass


def clock_page(body):
    """(순수) 시계 index.html 고치기: 키 처리 덧붙임 + 구글 글꼴 CSS를 막지 않게(처음 뜰 때 38초 멈춤, 12-03)."""
    body = body.replace(b"<head>", b"<head>" + CLOCK_PROBE.encode(), 1)
    return body.replace(b'rel="stylesheet">', b'rel="stylesheet" media="print" onload="this.media=\'all\'">', 1) \
        if b"fonts.googleapis.com" in body else body
# 집 TV용 시계 덧붙임(12-03): 리모컨 확인 길게(0.7초) = 모드 바꾸기 night → day → red.
# 시계 앱은 확인 길게 = 잠자기/깨우기이고 모드는 화면 버튼으로만 바뀜(리모컨으로 못 누름) → 앱보다 먼저 키를 받아
# theme_mode를 바꿔 저장하고 새로 읽는다. auto_mode_applied_at도 지금으로 → 앱의 자동 모드가 바로 되돌리지 않게.
# 짧게는 그대로 앱에(뉴스 읽기).
# TV(Chromecast)는 위치를 못 줘서 시계가 실패를 기다렸다 기본 위치로 날씨를 받음(약 5초) → 집 위치를 바로 줌.
HOME_LAT, HOME_LON = (float(x) for x in os.environ.get("HOME_LATLON", "36.3504,127.3845").split(","))   # 시계 기본값(대전)
# 화면보호기 막기: 시계 위 화면보호기는 캐스트 상태로도 페이지(visibility)로도 안 보이고 wakeLock도 안 됨(12-03 23:54).
# 브라우저는 보이는 영상이 재생되는 동안 화면을 켜 둠 → 16x16 검은 무음 영상(keepawake.mp4, 4초)을 구석에서 반복.
KEEP_MP4 = "data:video/mp4;base64," + base64.b64encode(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                         "keepawake.mp4"), "rb").read()).decode()
CLOCK_PROBE = ("<script>(function(){try{var P={coords:{latitude:%s,longitude:%s,accuracy:1000},timestamp:Date.now()};"
               "Object.defineProperty(navigator,'geolocation',{configurable:true,value:{"
               "getCurrentPosition:function(ok){setTimeout(function(){P.timestamp=Date.now();ok(P)},0)},"
               "watchPosition:function(ok){setTimeout(function(){ok(P)},0);return 1},clearWatch:function(){}}})}catch(x){}})();"
               "(function(){var M=['night','day','red'],t=0,lv=0,rt=0,tip=null;" % (HOME_LAT, HOME_LON) +
               # 확인: 짧게(앱에 그대로) · 2초(놓으면 대시보드). 놓는 순간에 실행. 화면 모드는 ▲▼ 길게로 옮김(12-26 사용자 —
               # 확인 하나에 세 가지라 2초 전에 떼면 모드가 바뀌어 헷갈림) —
               # 누른 채로 대시보드로 가면 이어 오는 확인이 대시보드에서 라디오 켜기(0.8초)가 됨. keyup을 놓쳐도 0.6초 뒤 놓음으로 봄.
               "function hint(s){if(!tip){tip=document.createElement('div');tip.style.cssText='position:fixed;left:50%;bottom:6%;"
               "transform:translateX(-50%);z-index:2147483647;background:rgba(0,0,0,.8);color:#fff;font:600 2.6vw sans-serif;"
               "padding:.6em 1.2em;border-radius:.6em';document.documentElement.appendChild(tip)}tip.textContent=s;"
               "tip.style.display=s?'block':'none'}"
               "var MN={night:'원래 모드',day:'반전 모드',red:'야간 모드'};"
               "function nxt(d){var c='night';try{c=localStorage.getItem('theme_mode')||'night'}catch(x){}var i=M.indexOf(c);if(i<0)i=0;return M[(i+d+M.length)%M.length]}"
               "function mode(d){try{localStorage.setItem('theme_mode',nxt(d||1));"
               "localStorage.setItem('auto_mode_applied_at',String(Date.now()))}catch(x){}location.reload()}"
               "function dash(){hint('대시보드로 가는 중…');var x=new XMLHttpRequest();x.open('GET','/api/screen?to=dash&t='+Date.now());"
               "x.timeout=5000;x.setRequestHeader('X-TV-Dash','1');x.onload=function(){try{var r=JSON.parse(x.responseText);"
               "if(r.nav)location.href=r.nav}catch(e){}};x.send()}"
               "function rel(){clearTimeout(rt);var l=lv;t=0;lv=0;hint('');if(l===2)dash()}"
               "window.addEventListener('keydown',function(e){if(e.key!=='Enter')return;var n=Date.now();if(!t)t=n;"
               "clearTimeout(rt);rt=setTimeout(rel,600);if(n-t>=700){e.stopImmediatePropagation();e.preventDefault()}"
               "if(n-t>=2000&&lv<2){lv=2;hint('놓으면 대시보드로')}"
               "else if(n-t>=700&&lv<1){lv=1;hint('2초 누르면 대시보드')}},true);"
               "window.addEventListener('keyup',function(e){if(e.key!=='Enter')return;if(lv){e.stopImmediatePropagation();"
               "e.preventDefault()}rel()},true);"
               # ▲▼: 짧게 = 앱 밝기 ±5%(놓을 때 한 번 보냄), 0.7초 길게 = 화면 모드(▲ 다음·▼ 이전: 원래→반전→야간), 놓는 순간 실행
               "var at=0,ak='',al=0,art=0,asyn=false;"
               "function arel(){clearTimeout(art);var k=ak,l=al;if(!at)return;at=0;al=0;hint('');"
               "if(l){mode(k==='ArrowUp'?1:-1)}else{asyn=true;try{window.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}))}catch(x){}asyn=false}}"
               "window.addEventListener('keydown',function(e){if(asyn||(e.key!=='ArrowUp'&&e.key!=='ArrowDown'))return;"
               "var T=document.activeElement&&document.activeElement.tagName;if(T==='INPUT'||T==='TEXTAREA'||T==='SELECT')return;"
               "e.stopImmediatePropagation();e.preventDefault();var n=Date.now();if(!at){at=n;ak=e.key;al=0}clearTimeout(art);art=setTimeout(arel,600);"
               "if(!al&&n-at>=700){al=1;hint('놓으면 '+MN[nxt(ak==='ArrowUp'?1:-1)])}},true);"
               "window.addEventListener('keyup',function(e){if(e.key!=='ArrowUp'&&e.key!=='ArrowDown')return;"
               "var T=document.activeElement&&document.activeElement.tagName;if(T==='INPUT'||T==='TEXTAREA'||T==='SELECT')return;"
               "e.stopImmediatePropagation();arel()},true)})();"
               # 시계가 가려졌나(화면보호기) home-pi에 알림 → home_keep이 시계를 다시 띄움. 화면보호기 막기(wakeLock)도 시도(12-03 23:38)
               "(function(){var li=Date.now();window.addEventListener('keydown',function(){li=Date.now()},true);"
               "var rn=0,r0=Date.now();(function rf(){rn++;requestAnimationFrame(rf)})();"
               "function rep(){var n=Date.now(),fps=n-r0<5000?'':(rn/((n-r0)/1000)).toFixed(1);if(fps){rn=0;r0=n}"
               "try{var x=new XMLHttpRequest();x.open('GET','/api/clockvis?fps='+fps+'&vis='+(document.hidden?'hidden':'visible')+"
               "'&idle='+Math.round((Date.now()-li)/1000)+'&kv='+(function(k){return k?(k.paused?'paused':'play'+Math.round(k.currentTime)):'none'})(document.getElementById('keepawake'))+'&rd='+(window.__rd?window.__rd():'')+'&t='+Date.now());x.send()}catch(e){}}"
               "function wl(){try{navigator.wakeLock&&navigator.wakeLock.request('screen').catch(function(){})}catch(e){}}"
               "document.addEventListener('visibilitychange',function(){rep();if(!document.hidden)wl()});"
               "setInterval(rep,30000);rep();wl()})();"
               "(function(){function kv(){if(!document.body)return setTimeout(kv,500);var v=document.createElement('video');"
               "v.id='keepawake';v.src='" + KEEP_MP4 + "';v.muted=true;v.loop=true;v.autoplay=true;v.setAttribute('playsinline','');"
               "v.style.cssText='position:fixed;right:0;bottom:0;width:16px;height:16px;opacity:.02;z-index:2147483646;pointer-events:none';"
               "document.body.appendChild(v);var p=v.play();if(p&&p.catch)p.catch(function(){});"
               "setInterval(function(){if(v.paused){var q=v.play();if(q&&q.catch)q.catch(function(){})}},10000)}kv()})();"
               # 라디오: 대시보드에서 켠 라디오를 시계에서도 계속(12-03). tv.html과 같은 /api/radio(3초마다)·/radio.aac.
               # 소리는 TV(Chromecast, UA CrKey)에서만 — 휴대폰으로 /clock/ 을 열면 화면만(주소 뒤 ?radio=1 이면 소리도).
               "(function(){if(!/CrKey/.test(navigator.userAgent)&&!/[?&]radio=1/.test(location.search))return;"
               "var on=false,st=null,vol=1,rt=0,a=null,ct=-1,mv=0,sp=0,spT=0;"
               "window.__rd=function(){return (a?(a.paused?'P':'p')+Math.round(a.currentTime)+'r'+a.readyState+(a.error?'e'+a.error.code:''):(on?'none':'off'))+(tts()?'t':'')};"
               "function tts(){try{return speechSynthesis.speaking||speechSynthesis.pending}catch(e){return false}}"
               "function kill(){clearTimeout(rt);if(a){var o=a;a=null;o.onerror=o.onended=null;try{o.pause()}catch(e){}"
               "o.removeAttribute('src');try{o.load()}catch(e){}if(o.parentNode)o.parentNode.removeChild(o)}}"
               "function start(w){kill();ct=-1;mv=Date.now();if(!document.body)return rt=setTimeout(start,500);var x=document.createElement('audio');a=x;"
               "x.preload='auto';x.volume=vol;x.onerror=x.onended=function(ev){if(a===x&&on){var w=ev.type==='ended'?'ended':'err'+(x.error?x.error.code:'');clearTimeout(rt);rt=setTimeout(function(){start(w)},2000)}};"
               "x.src='/radio.aac?'+(st||'')+'-'+Date.now()+'&radio=1'+(w?'&'+w:'');document.body.appendChild(x);"
               "try{var p=x.play();if(p&&p.catch)p.catch(function(){})}catch(e){}}"
               "function poll(){var x=new XMLHttpRequest();x.open('GET','/api/radio?t='+Date.now());x.timeout=5000;"
               "x.onload=function(){if(x.status!==200)return;try{var r=JSON.parse(x.responseText);"
               "if(r.radio&&r.radio_vol>0){vol=Math.min(1,r.radio_vol);if(a)a.volume=vol}"
               "if(r.radio&&(!on||r.radio_st!==st)){on=true;st=r.radio_st;start()}"
               "else if(r.radio&&a&&a.paused&&!tts()){start('paused')}"
               "else if(!r.radio&&on){on=false;kill()}}catch(e){}};x.send()}"
               # 재생이 오류 없이 멈추면(TV Wi-Fi 느림, 12-05) 15초 뒤 새로 연결 — tv.html과 같음
               # 시계가 시보·뉴스를 음성(speechSynthesis)으로 읽는 동안은 기다렸다가(최대 2분), 끝나면 늘 새로 연결
               # — 12-05 11:20·11:30 YTN: 시보 뒤 연결은 살아 있는데 소리만 멈춤(재생기가 소리를 빼앗긴 채로 남음)
               # 음성은 문장마다 잠깐씩 쉬므로 5초 동안 조용해야 끝으로 봄(11:40 문장 사이에 다시 붙여 7초 만에 또 끊김)
               "setInterval(function(){if(!tts())spT=0;else{if(!spT)spT=Date.now();if(Date.now()-spT<120000){sp=Date.now();mv=sp;return}}"
               "if(sp){if(Date.now()-sp<5000){mv=Date.now();return}sp=0;if(on){start('tts');return}}"
               "if(!on||!a||document.hidden){mv=Date.now();return}"
               "if(a.currentTime!==ct){ct=a.currentTime;mv=Date.now();return}if(Date.now()-mv>15000)start('stall')},2000);"
               "poll();setInterval(poll,3000)})()</script>")
CLOCK_MARK = os.path.join(td.BASE, "home_keep_clock")   # home_keep.py CLOCK_MARK 와 같은 파일
DASH_MARK = os.path.join(td.BASE, "home_keep_dash")     # home_keep.py DASH_MARK 와 같은 파일(시계 → 대시보드)
CAST_PY = os.path.expanduser(os.environ.get("CAST_PY", "~/cast-venv/bin/python"))
td.ALLOW.extend(ipaddress.ip_network(n) for n in os.environ.get("HOME_DASH_LAN", "192.168.0.0/24").split(","))
BLOCK = ("/api/menu", "/api/timer")              # 농막을 바꾸는 길(메뉴·타이머)
RADIO_KEYS = ("radio", "radio_st", "radio_name", "radio_icon", "radio_prog", "radio_track", "radio_vol")
_cabin = {"ts": 0, "v": None, "asked": 0.0}     # asked: 마지막 /api/status 요청 시각
_wake = threading.Event()
_tv = {}                                         # 캐스트 기기 페이지의 vis·idle(초)·ts, loaded: 페이지를 받아 간 시각
DASH_PAGES = ("/", "/index.html", "/tv.html")
CLOCK_PAGES = ("/clock", "/clock/", "/clock/index.html")


def fetch_cabin():
    with urllib.request.urlopen(CABIN + "/api/status", timeout=30) as r:
        return json.load(r)


def should_fetch(now, asked, ts):
    """(순수) 미리 받기를 할 때인가: 최근 ACTIVE_S 안에 화면 요청이 있었고 받은 지 REFRESH_S가 지났음."""
    return now - asked < ACTIVE_S and now - ts >= REFRESH_S


def refresher():
    while True:
        if should_fetch(time.time(), _cabin["asked"], _cabin["ts"]):
            try:
                _cabin["v"] = fetch_cabin()
            except Exception:
                pass                               # 못 받으면 이전 값 유지
            _cabin["ts"] = time.time()             # 실패해도 REFRESH_S 뒤에 다시(농막이 안 될 때 계속 두드리지 않게)
        _wake.wait(REFRESH_S); _wake.clear()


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

    def log_message(self, fmt, *a):            # 라디오·시계 요청만 남김(소리·리모컨 진단, *.log는 gitignore)
        p = self.path.split("?")[0]
        if p.startswith(("/radio.aac", "/api/radio/", "/api/screen", "/clock", "/api/clockerr")) or p in ("/", "/index.html"):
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
        if self._is_cast() and path in DASH_PAGES + CLOCK_PAGES:   # home_keep이 캐스트가 실제로 닿았나 확인(Waiting for address)
            _tv.setdefault("loaded", {})["clock" if path in CLOCK_PAGES else "dash"] = time.time()
        if path == "/api/status":
            _cabin["asked"] = time.time()
            if time.time() - _cabin["ts"] >= REFRESH_S:   # 쉬다가 다시 보기 시작: 미리 받기를 바로 깨움
                _wake.set()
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
                _tv.update(vis=vis, idle=idle, ts=time.time(), ip=self.client_address[0], fps=(qs.get("fps") or [None])[0] or None)
            here = self._is_cast() or td.radio_here(self.client_address[0], q)
            s = merge(_cabin["v"], td.radio_info(), here)
            return self._send(200, json.dumps(s, ensure_ascii=False), "application/json; charset=utf-8")
        if path == "/api/clockvis":                # 시계 페이지가 알린 화면 상태 → /api/tvvis 의 clock
            if self._is_cast():
                qs = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
                vis, idle = (qs.get("vis") or ["?"])[0], int((qs.get("idle") or ["0"])[0] or 0)
                c = _tv.setdefault("clock", {})
                if vis == "hidden" and c.get("vis") != "hidden":
                    c.update(hid_idle=idle, hid_ts=time.time())
                c.update(vis=vis, idle=idle, ts=time.time(), kv=(qs.get("kv") or ["?"])[0], fps=(qs.get("fps") or [None])[0] or None,
                         rd=(qs.get("rd") or [""])[0])          # 라디오 재생기: P멈춤/p재생 위치 r준비 e오류 t음성중
            return self._send(200, "{}", "application/json")
        if path == "/api/tvvis":                   # 캐스트 기기 페이지가 마지막으로 알린 화면 상태
            return self._send(200, json.dumps(dict(_tv, age=round(time.time() - _tv["ts"]) if _tv.get("ts") else None)),
                              "application/json")
        if path == "/api/screen":                  # 리모컨 확인 짧게 → 밤 시계로 · 시계에서 확인 2초 → 대시보드로
            if not td.same_origin(self.headers):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            to = (parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("to") or ["clock"])[0]
            if to == "dash":                       # 시계 페이지가 스스로 대시보드로 감. home_keep에는 표시 파일로 알려
                try:                               # '쉼'을 풀고, 대시보드가 실제로 떴는지 지켜봄(안 뜨면 캐스트)
                    with open(DASH_MARK, "w") as f:
                        f.write("%d" % time.time())
                except OSError:
                    pass
                return self._send(200, json.dumps({"ok": True, "nav": "/?v=%d" % time.time()}), "application/json")
            if self._is_cast():                    # TV의 대시보드 페이지가 스스로 /clock/ 으로 감(바로 뜸). 다시 캐스트하면
                try:                               # 20초 걸려서(12-03). home_keep에는 표시 파일로 알려 '쉼'(대시보드로 안 되돌림)
                    with open(CLOCK_MARK, "w") as f:
                        f.write("%d" % time.time())
                except OSError:
                    pass
                return self._send(200, json.dumps({"ok": True, "nav": "/clock/"}), "application/json")
            try:                                   # 그 밖(옛 페이지 등): cast-venv의 home_keep.py가 캐스트
                subprocess.Popen([CAST_PY, os.path.join(td.HERE, "home_keep.py"), "--clock"], cwd=td.BASE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return self._send(200, json.dumps({"ok": True}), "application/json")
            except OSError as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}), "application/json")
        if path == NEWS_PATH or path.startswith(NEWS_PATH + "/"):   # 시계 뉴스 → 워커(GitLab Origin으로)
            return self._news(self.path[len(NEWS_PATH):] or "/")
        if path == "/clock" or path.startswith("/clock/"):   # 시계 중계(확인 2초 = 대시보드, ▲▼ 길게 = 모드, 위 CLOCK_PROBE)
            return self._clock(path[len("/clock"):] or "/")
        if path == "/radio.aac" and self._is_cast():   # tv_dash._radio는 IP·?radio=1만 봄 → 캐스트 기기는 표시를 붙여 줌
            self.path += ("&" if "?" in self.path else "?") + "radio=1"
        return super().do_GET()                    # 화면·라디오·beacon은 tv_dash 그대로(집 Pi 파일)

    def _news(self, rest):
        req = urllib.request.Request(NEWS_WORKER + rest, headers={"Origin": CLOCK_ORIGIN, "User-Agent": "Mozilla/5.0"})
        try:
            r = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as e:
            r = e
        except Exception as e:
            return self._send(502, "news: %s" % e, "text/plain; charset=utf-8")
        with r:
            body = r.read()
            self.send_response(r.status if hasattr(r, "status") else r.code)
            for h in ("Content-Type", "X-Seen-Cursor"):
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    def _clock(self, sub):
        if sub == "/":
            sub = "/index.html"
        try:
            body, ct = clock_get(sub)
        except Exception as e:
            return self._send(502, "clock: %s" % e, "text/plain; charset=utf-8")
        if sub == "/index.html":
            body = clock_page(body)
            return self._send(200, body, ct)
        b = body.replace(NEWS_WORKER.encode(), NEWS_PATH.encode()) if sub.endswith(".js") else body
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(b)))
        if sub.startswith("/assets/"):             # 이름에 해시 → 안 바뀜: TV도 오래 간직
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        return self._send(405, "read-only", "text/plain; charset=utf-8")


if __name__ == "__main__":
    threading.Thread(target=refresher, daemon=True).start()
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer(("0.0.0.0", PORT), Home).serve_forever()
