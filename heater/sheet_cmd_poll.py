#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""구글 시트 '명령' 탭 폴링 → 히터 명령 실행 → 결과 기록. cron 매분 실행하되 실제 확인은 매시 7분(POLL_MINUTE, LTE 절약).

시트(Apps Script v9) '명령' 탭: A 명령(사람이 입력) · B 상태 · C 처리시각 · D 결과 · E 입력시각(onEdit 자동).
이 스크립트는 mode:cmd_pull 로 B가 빈 행을 받아 heater_cmd.py 로 실행하고 mode:cmd_ack 로 B~D를 채운다.
허용 명령(첫 토큰): 난방 동파 취침 도착 상태 점검 기상 (영문 heat/frost/sleep/arrive/status/check/weather).
'기상'은 weather/kma_sync.py --force 를 백그라운드로 띄운다(기상청 → 시트 즉시 갱신).
입력 후 CMD_TTL_H 시간이 지난 행은 실행하지 않고 '만료'로 표시(Pi가 오래 오프라인이었던 경우 보호).
설정: gateway.env 의 GW_WEBAPP_URL(없으면 게이트웨이 기본 URL)·FARMHUT_SECRET.
"""
import re, csv, os, sys, json, time, subprocess, urllib.request, socket, datetime

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
LOG = os.path.join(BASE, "sheet_cmd.log")
CMD_TTL_H = 12.0
PY = sys.executable or "/usr/bin/python3"
VENV_PY = os.path.expanduser("~/tuya-venv/bin/python")

ALIASES = {
    "난방": "난방", "heat": "난방", "comfort": "난방",
    "동파": "동파", "frost": "동파",
    "취침": "취침", "sleep": "취침",
    "도착": "도착", "arrive": "도착", "arrival": "도착",
    "상태": "상태", "status": "상태", "현황": "상태",
    "점검": "점검", "check": "점검", "히터점검": "점검",
    "기상": "기상", "weather": "기상", "날씨": "기상",
    "선풍기": "선풍기", "fan": "선풍기", "팬": "선풍기",
    "공유": "공유", "share": "공유", "인터넷": "공유",
    "센서": "센서", "온도": "센서", "습도": "센서", "sensors": "센서", "sensor": "센서",
    "보조": "보조", "보조히터": "보조", "aux": "보조",
    "아침": "아침", "wake": "아침",
    "시보": "시보", "chime": "시보",
    "다락등": "전등", "다락등2": "전등", "다락불": "전등", "전등": "전등", "light": "전등",
    "불": "불", "lights": "불", "등": "불",
    "조리": "조리", "요리": "조리", "cook": "조리",
    "환기": "환기", "문열기": "환기", "vent": "환기",
    "사용량": "사용량", "usage": "사용량", "데이터": "사용량",
    "접속": "접속", "netlog": "접속", "접속기록": "접속",
}
EVENTS_FILE = os.path.join(BASE, "events.csv")   # 열모델에서 뺄 '잴 수 없는 열' 구간: start,end,kind,note
EVENT_DEFAULT_MIN = {"조리": 60, "환기": 20}
_HM = re.compile(r"^(\d{1,2}):(\d{2})$")


def _hm_today(s, now):
    m = _HM.match(s)
    if not m: return None
    d = datetime.datetime.fromtimestamp(now).replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    return d.timestamp()


def event_plan(kind, toks, now, rows):
    """조리·환기 명령 해석(순수) → ("add", start, end) / ("end", 행 번호, now) / ("show", None, None) / ("err", 문구, None).
    rows = [(start, end, kind, note)] (epoch). 예: 조리 / 조리 40분 / 조리 끝 / 조리 11:50~13:00 / 환기 12:30 12:50"""
    t = " ".join(toks).replace("~", " ").replace("-", " ").split()
    if not t:
        return "add", now, now + EVENT_DEFAULT_MIN[kind] * 60
    if t[0] in ("끝", "끔", "닫음", "종료", "end", "off"):
        open_ = [i for i, r in enumerate(rows) if r[2] == kind and r[0] <= now <= r[1]]
        return ("end", open_[-1], now) if open_ else ("err", "진행 중인 %s 기록이 없습니다" % kind, None)
    if t[0] in ("상태", "목록", "list"):
        return "show", None, None
    m = re.match(r"^(\d{1,3})\s*분$", t[0]) or (re.match(r"^(\d{1,3})$", t[0]) if len(t) == 1 or t[1] == "분" else None)
    if m:
        return "add", now, now + int(m.group(1)) * 60
    if len(t) >= 2:
        a, b = _hm_today(t[0], now), _hm_today(t[1], now)
        if a is not None and b is not None:
            if b <= a: return "err", "끝 시각이 시작보다 앞섭니다", None
            if a > now + 60: return "err", "미래 시각은 안 됩니다(지금부터면 '%s 40분')" % kind, None
            return "add", a, b
    return "err", "%s / %s 40분 / %s 끝 / %s 11:50~13:00" % (kind, kind, kind, kind), None


def load_events(path=None):
    rows = []
    try:
        for r in csv.reader(open(path or EVENTS_FILE, encoding="utf-8")):
            if not r or r[0] == "start": continue
            f = lambda s: datetime.datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()
            rows.append((f(r[0]), f(r[1]), r[2], r[3] if len(r) > 3 else ""))
    except OSError:
        pass
    return rows


def save_events(rows, path=None):
    path = path or EVENTS_FILE
    fmt = lambda x: time.strftime("%Y-%m-%d %H:%M", time.localtime(x))
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["start", "end", "kind", "note"])
        for r in sorted(rows): w.writerow([fmt(r[0]), fmt(r[1]), r[2], r[3]])
    os.replace(path + ".tmp", path)


def event_cmd(kind, toks, now=None, path=None):
    now = now or time.time()
    rows = load_events(path)
    act, a, b = event_plan(kind, toks, now, rows)
    hm = lambda x: time.strftime("%H:%M", time.localtime(x))
    if act == "err": return "오류", a
    if act == "show":
        recent = [r for r in rows if r[1] >= now - 3 * 86400]
        return "완료", ("최근 3일 기록: " + ", ".join("%s %s~%s" % (r[2], time.strftime("%m-%d %H:%M", time.localtime(r[0])), hm(r[1])) for r in recent)) if recent else "최근 3일 기록 없음"
    if act == "end":
        r = rows[a]; rows[a] = (r[0], b, r[2], r[3]); save_events(rows, path)
        return "완료", "%s 기록 끝: %s~%s (열모델 학습에서 이 구간과 뒤 30분을 뺍니다)" % (kind, hm(r[0]), hm(b))
    rows.append((a, b, kind, "명령")); save_events(rows, path)
    tail = " — 끝나면 '%s 끝'" % kind if b > now else ""
    return "완료", "%s 기록: %s~%s%s (열모델 학습에서 이 구간과 뒤 30분을 뺍니다)" % (kind, hm(a), hm(b), tail)
CHIME_FILE = os.path.join(BASE, "chime.json")   # alert_sound.py 시보 켜짐/꺼짐(파일 없으면 켜짐)


def chime_cmd(toks, path=None):
    """시보 / 시보 켜 / 시보 끔 → (status, 문구)."""
    path = path or CHIME_FILE
    try: on = bool(json.load(open(path)).get("on", True))
    except Exception: on = True
    a = toks[0] if toks else ""
    if a in ("켜", "켜기", "켬", "on", "ON"): new = True
    elif a in ("꺼", "끔", "끄기", "off", "OFF"): new = False
    elif a in ("", "상태"): new = None
    else: return "오류", "시보 / 시보 켜 / 시보 끔"
    if new is not None:
        with open(path + ".tmp", "w") as f: json.dump({"on": new, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
        os.replace(path + ".tmp", path); on = new
    return "완료", "시보 %s — 난방 모드 07~22시 정각·30분에 Home Mini로 시각·실내온도%s" % (
        "켜짐" if on else "꺼짐", "" if on else " (지금은 말하지 않음, 경보는 그대로)")


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception: pass


def load_env():
    env = {}
    try:
        for ln in open(os.path.join(BASE, "gateway.env"), encoding="utf-8"):
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln: continue
            k, v = ln.split("=", 1); env[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError: pass
    url = env.get("GW_WEBAPP_URL")
    if not url:   # 게이트웨이 소스의 기본 URL을 그대로 쓴다
        import re
        src = open(os.path.join(BASE, "gateway", "passive_gateway.py"), encoding="utf-8").read()
        m = re.search(r'"(https://script\.google\.com/macros/s/[^"]+/exec)"', src)
        url = m.group(1) if m else None
    return url, env.get("FARMHUT_SECRET", "CHANGE-ME")


def post(url, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


class Link:
    """호스트별 HTTPS 연결을 열어 두고 재사용(12-23, 연결 지속형). Apps Script는 POST /exec → 302 → googleusercontent GET이라
       호스트 두 개를 각각 붙잡아 둔다. 서버가 쉬는 연결을 닫았으면 한 번만 새로 맺어 다시 보낸다.
       fresh = 이번 호출에서 새 연결을 맺었는지(연결이 끊겨 있었는지) — 데몬이 다음 간격을 정할 때 쓴다."""

    def __init__(self, factory=None):
        import http.client
        self.http = http.client
        self.factory = factory or (lambda h, t: http.client.HTTPSConnection(h, timeout=t))
        self.conns, self.opened, self.reused, self.fresh = {}, 0, 0, False

    def close(self):
        for c in self.conns.values():
            try: c.close()
            except Exception: pass
        self.conns = {}

    def _one(self, method, url, body, headers, timeout):
        import urllib.parse
        u = urllib.parse.urlsplit(url); host = u.netloc
        path = u.path + ("?" + u.query if u.query else "")
        stale = (self.http.RemoteDisconnected, self.http.CannotSendRequest, self.http.ResponseNotReady,
                 self.http.BadStatusLine, BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
        for attempt in (0, 1):
            c = self.conns.get(host); new = c is None
            if new:
                c = self.conns[host] = self.factory(host, timeout); self.opened += 1; self.fresh = True
            try:
                c.timeout = timeout
                if getattr(c, "sock", None) is not None: c.sock.settimeout(timeout)
                c.request(method, path, body=body, headers=dict(headers, Connection="keep-alive"))
                r = c.getresponse(); data = r.read()
                if not new: self.reused += 1
                if getattr(r, "will_close", False): c.close(); self.conns.pop(host, None)
                return r.status, r.getheader("Location"), data
            except stale:
                try: c.close()
                except Exception: pass
                self.conns.pop(host, None)
                if new or attempt: raise
            except Exception:
                try: c.close()
                except Exception: pass
                self.conns.pop(host, None); raise

    def post_json(self, url, payload, timeout=30):
        self.fresh = False
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        st, loc, data = self._one("POST", url, body, {"Content-Type": "application/json"}, timeout)
        for _ in range(3):                      # Apps Script: 302 → script.googleusercontent.com (GET)
            if st in (301, 302, 303, 307, 308) and loc:
                st, loc, data = self._one("GET", loc, None, {}, timeout)
            else:
                break
        if st >= 400: raise RuntimeError("HTTP %d" % st)
        return json.loads(data.decode("utf-8", "replace"))


def online():
    try:
        socket.create_connection(("script.google.com", 443), timeout=4).close(); return True
    except OSError: return False


def preheat_started(st):
    """도착 예열이 이미 시작됐으면 시작 epoch, 아니면 None. 제어기가 예열을 켤 때 mode=comfort, source=arrival, since=시각."""
    if (st or {}).get("mode") == "comfort" and st.get("source") in ("arrival", "preheat") and st.get("since"):
        return st["since"]
    return None


# 가열 여유율 = 히터 출력 ÷ (열손실 UA × (목표 − 바깥)). 1이면 겨우 유지, 1 미만이면 목표 도달 불가.
#   UA는 열모델 중간 피팅값(docs/THERMAL_MODEL.ko.md §10, 11-20: 1층 UA1 59 W/K). 재피팅하면 여기 갱신.
UA_W_PER_K = 60.0
AUX_W = 470.0   # 보조 히터 실측(켜져 있으면 출력에 더함)


def heat_margin(p_w, ua, target, tout):
    """(여유율, 도달 가능 최고 °C) — 순수. 목표가 바깥보다 높지 않거나 값이 없으면 None."""
    if not p_w or not ua or target is None or tout is None or target - tout <= 0:
        return None
    return p_w / (ua * (target - tout)), tout + p_w / ua


def outdoor_now(max_age_h=2.0):
    """(바깥 °C, 출처) — 부여 기상대(kma_obs.csv, 2시간 이내)를 우선, 없으면 바깥 센서(건물 열을 받아 ~1.5°C 높음)."""
    try:
        with open(os.path.join(BASE, "kma_obs.csv"), encoding="utf-8") as f:
            last = f.read().strip().splitlines()[-1].split(",")
        age = (time.time() - datetime.datetime.strptime(last[0], "%Y-%m-%d %H:%M").timestamp()) / 3600.0
        if age <= max_age_h and last[1] not in ("", None):
            return float(last[1]), "부여"
    except Exception:
        pass
    try:
        v = json.load(open(os.path.join(BASE, "latest.json"))).get("바닥외부") or {}
        if v.get("temp") is not None:
            return float(v["temp"]), "센서"
    except Exception:
        pass
    return None, None


def margin_text(st, s):
    """'가열여유 1.13(최고 28°C, 부여 −1°C)' 또는 None."""
    try:
        cfg = json.load(open(os.path.join(BASE, "heater_config.json")))
        p_w = s.get("stage_w") or (cfg.get("preheat") or {}).get("heater_watts")
    except Exception:
        p_w = s.get("stage_w")
    try:
        if json.load(open(os.path.join(BASE, "aux_status.json"))).get("on"): p_w = (p_w or 0) + AUX_W
    except Exception: pass
    if st.get("on") is None or st.get("off") is None: return None
    target = (float(st["on"]) + float(st["off"])) / 2.0
    tout, src = outdoor_now()
    m = heat_margin(p_w, UA_W_PER_K, target, tout)
    if not m: return None
    r, tmax = m
    return "%s가열여유 %.2f(최고 %.0f°C, %s %.1f°C)" % ("⚠ " if r < 1.0 else "", r, tmax, src, tout)


def co2_text(now=None, max_age_min=30):
    """'CO2 850ppm' (Qingping 마지막 값, 30분 이내) / 오래되면 'CO2 ?(마지막 HH:MM)' / 파일 없으면 None."""
    try:
        q = json.load(open(os.path.join(BASE, "qingping_latest.json")))
    except Exception:
        return None
    now = now or time.time()
    if q.get("co2") is None:
        return None
    if now - q.get("ts", 0) > max_age_min * 60:
        return "CO2 ?(마지막 %s)" % time.strftime("%m-%d %H:%M", time.localtime(q.get("ts", 0)))
    c = int(q["co2"])
    return "CO2 %dppm%s" % (c, " ⚠환기" if c >= 1500 else "")


def status_text():
    """현재 상태 한 줄(상태 명령·각 명령 결과 뒤에 붙임)."""
    try: s = json.load(open(os.path.join(BASE, "heater_status.json")))
    except Exception: s = {}
    try: st = json.load(open(os.path.join(BASE, "heater_state.json")))
    except Exception: st = {}
    mode = {"comfort": "난방", "frost": "동파", "sleep": "취침"}.get(st.get("mode"), st.get("mode", "?"))
    parts = ["%s ON%g/OFF%g" % (mode, st.get("on", 0), st.get("off", 0))]
    if s.get("t_ctl") is not None: parts.append("%s %.1f°C" % (s.get("ctl_sensor", "실내"), s["t_ctl"]))
    rel = "히터 %s" % ("ON" if s.get("relay") else "OFF")
    if s.get("stage"): rel += "(%d단 %sW)" % (s["stage"], s.get("stage_w"))
    parts.append(rel)
    if s.get("today_kwh") is not None: parts.append("오늘 %.1fkWh" % s["today_kwh"])
    mt = margin_text(st, s)
    if mt: parts.append(mt)
    ct = co2_text()
    if ct: parts.append(ct)
    try:
        fs = json.load(open(os.path.join(BASE, "fan_status.json")))
        parts.append("선풍기 %s" % ("ON" if fs.get("on") else "OFF"))
    except Exception: pass
    try:
        as_ = json.load(open(os.path.join(BASE, "aux_status.json")))
        if as_.get("on"): parts.append(aux_text(as_, short=True))
    except Exception: pass
    if s.get("arrival"):
        try:
            a = s["arrival"]; ts = a.get("ts") if isinstance(a, dict) else None
            parts.append("도착예약 %s" % (datetime.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts else a))
            started = preheat_started(st)
            if started:   # 예열이 이미 시작됨 → 예고 대신 실제 시작 시각
                parts.append("예열 중(%s 시작)" % datetime.datetime.fromtimestamp(started).strftime("%m-%d %H:%M"))
            else:
                t = arrival_start_text(s, time.time())
                if t: parts.append(t)
        except Exception: pass
    if s.get("updated"):
        try:
            age = (time.time() - datetime.datetime.strptime(s["updated"], "%Y-%m-%d %H:%M:%S").timestamp()) / 60.0
            if age > 5: parts.append("⚠ 제어기 상태 %.0f분 전" % age)
        except Exception: pass
    return " · ".join(parts)


def light_status(timeout=10):
    """다락등 상태 한 조각('다락등2 켜짐') — Tuya 로컬 조회라 '상태' 명령에만 붙인다(실패해도 상태 답은 나감)."""
    if not os.path.exists(VENV_PY): return None
    try:
        r = subprocess.run([VENV_PY, os.path.join(HERE, "light_cmd.py"), "다락등"], capture_output=True, text=True,
                           timeout=timeout, env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=BASE)
        out = r.stdout.strip().split(" (")[0]
        return out if r.returncode == 0 and out else "다락등 ?(조회 실패)"
    except Exception:
        return "다락등 ?(조회 실패)"


FAN_WORDS = {"켜": "on", "켜기": "on", "켬": "on", "on": "on", "꺼": "off", "끄기": "off", "끔": "off", "off": "off",
             "자동": "auto", "auto": "auto"}


def aux_text(st, short=False, now=None):
    """aux_status.json → '보조히터 ON 468W' 같은 한 줄(순수). ON인데 전력이 거의 없으면 본체 스위치를 의심한다.
       short=False면 이유·자가 점검 결과·갱신 시각까지."""
    st = st or {}
    on = bool(st.get("on")); w = st.get("watt")
    txt = "보조히터 %s" % ("ON" if on else "OFF")
    if on and isinstance(w, (int, float)):
        txt += " %.0fW" % w + (" — 켜졌는데 전력 없음(본체 스위치 확인)" if w < 50 else "")
    if short:
        return txt
    if st.get("why"): txt += " — %s" % st["why"]
    ok = st.get("heat_ok"); ok_ts = st.get("heat_ok_ts")
    if ok is not None:
        when = datetime.datetime.fromtimestamp(ok_ts).strftime("%m-%d %H:%M") if ok_ts else "?"
        txt += " · 자가 점검 %s(%s)" % ("정상" if ok else "가열 안 됨", when)
    if st.get("updated"): txt += " · %s 기준" % str(st["updated"])[5:16]
    return txt


def aux_cmd(toks):
    """보조 켜|꺼|자동 → aux_cmd.json (aux_control.py가 매분 반영). 켜/꺼는 2시간 뒤 자동. 동파 위험(1층 2.5°C 이하)은 '꺼'보다 우선."""
    m = next((FAN_WORDS[t.lower()] for t in toks if t.lower() in FAN_WORDS), None)
    if not m:
        try: st = json.load(open(os.path.join(BASE, "aux_status.json")))
        except Exception: st = {}
        return "완료", aux_text(st) + " (명령: 보조 켜|꺼|자동)"
    json.dump({"mode": m, "ts": time.time()}, open(os.path.join(BASE, "aux_cmd.json"), "w"))
    msg = {"on": "보조히터 켜기(2시간 뒤 자동으로 돌아감)", "off": "보조히터 끄기(2시간, 단 동파 위험이면 켬)", "auto": "보조히터 자동"}[m]
    return "완료", msg + " — 반영 최대 1분"


def fan_hold_s(toks):
    """'1시간' '30분' '1.5h' 같은 유지 시간(초) 또는 None(순수). 10분~12시간으로 자름."""
    for t in toks:
        mm = re.fullmatch(r"(\d+(?:\.\d+)?)(시간|h|분|m)", t.lower())
        if mm:
            v = float(mm.group(1)) * (3600 if mm.group(2) in ("시간", "h") else 60)
            return int(max(600, min(12 * 3600, v)))
    return None


def fan_cmd(toks):
    """선풍기 켜|꺼|자동 → fan_cmd.json (fan_control.py가 매분 반영). 켜/꺼는 일정 시간 뒤 자동으로 돌아감."""
    m = next((FAN_WORDS[t.lower()] for t in toks if t.lower() in FAN_WORDS), None)
    if not m:
        try: fs = json.load(open(os.path.join(BASE, "fan_status.json")))
        except Exception: fs = {}
        return "완료", "선풍기 %s — %s (명령: 선풍기 켜|꺼|자동)" % ("ON" if fs.get("on") else "OFF", fs.get("why", "?"))
    hold_s = fan_hold_s(toks)
    rec = {"mode": m, "ts": time.time()}
    if hold_s and m != "auto": rec["hold_s"] = hold_s
    json.dump(rec, open(os.path.join(BASE, "fan_cmd.json"), "w"))
    hold = ((json.load(open(os.path.join(BASE, "heater_config.json"))).get("fan") or {}).get("manual_hold_h", 4)
            if os.path.exists(os.path.join(BASE, "heater_config.json")) else 4)
    msg = {"on": "선풍기 켜기", "off": "선풍기 끄기", "auto": "선풍기 자동"}[m]
    if m != "auto":
        msg += "(%s 뒤 자동으로 돌아감)" % (("%d분" % (hold_s // 60)) if hold_s else "%s시간" % hold)
    return "완료", msg + " — 반영 최대 1분"


def sensors_text(latest=None, now=None):
    """모든 센서의 온도·습도·배터리·수신 경과(분) 한 줄씩 + 다락−1층 차(순수에 가깝게: latest·now 주입 가능)."""
    if latest is None:
        try: latest = json.load(open(os.path.join(BASE, "latest.json")))
        except Exception: latest = {}
    now = time.time() if now is None else now
    order = ["내부1층", "다락", "바닥외부"]
    names = order + sorted(k for k in latest if k not in order)
    lines = []
    for k in names:
        v = latest.get(k)
        if not v: continue
        age = (now - v.get("time_ms", 0) / 1000.0) / 60.0 if v.get("time_ms") else None
        s = "%s %s°C %s%%" % (k, "?" if v.get("temp") is None else "%.1f" % v["temp"],
                              "?" if v.get("hum") is None else "%.0f" % v["hum"])
        extra = []
        if age is not None: extra.append("%d분 전" % round(age) if age >= 1 else "방금")
        if v.get("batt") is not None: extra.append("배터리 %s%%" % v["batt"])
        if extra: s += " (" + ", ".join(extra) + ")"
        if age is not None and age > 45: s += " ⚠ 수신 끊김?"
        lines.append(s)
    f, a = (latest.get("내부1층") or {}).get("temp"), (latest.get("다락") or {}).get("temp")
    if f is not None and a is not None: lines.append("다락−1층 %+.1f°C" % (a - f))
    return "\n".join(lines) if lines else "센서 값 없음(latest.json)"


def uplink_text():
    """지금 Pi의 인터넷 경로(기본 경로 장치) 한 줄."""
    try:
        r = subprocess.run(["ip", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=5).stdout
        dev = r.split(" dev ")[1].split()[0]
    except Exception:
        return "알 수 없음"
    if dev == "eth1":
        return "LTE 동글(6GB) — Ryufarm 기기는 차단·한도 적용"
    if dev.startswith("wlan"):
        try:
            ssid = subprocess.run(["nmcli", "-g", "GENERAL.CONNECTION", "device", "show", dev],
                                  capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            ssid = "?"
        return "Wi-Fi %s(%s) — 차단·한도 없이 모두 사용" % (ssid, dev)
    return dev


WAN_GUARD = "/usr/local/sbin/farmhut-wan-guard"


def share_parse(toks):
    """공유 인자 → ("open", 초, MB|None) | ("apply", None, None) | ("status", None, None) (순수).
    시간 기본 1시간·최대 24시간, 용량은 '300MB'·'1기가'·'1GB' (없으면 스크립트 기본 100MB, 최대 2048)."""
    import re
    txt = "".join(toks).lower()
    if not txt: return ("open", 3600, None)
    if txt in ("끔", "꺼", "끄기", "차단", "off", "닫기", "막기"): return ("apply", None, None)
    if txt in ("상태", "status", "?"): return ("status", None, None)
    mb = None
    for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(mb|메가|gb|기가|g)(?![a-z가-힣])", txt):
        mb = (mb or 0) + float(n) * (1024 if u in ("gb", "기가", "g") else 1)
    txt2 = re.sub(r"(\d+(?:\.\d+)?)\s*(mb|메가|gb|기가|g)(?![a-z가-힣])", "", txt)
    sec = 0
    for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(시간|h|분|m)", txt2):
        sec += float(n) * (3600 if u in ("시간", "h") else 60)
    if not sec and re.fullmatch(r"\d+(?:\.\d+)?", txt2): sec = float(txt2) * 3600
    if not sec and mb is None: return ("status", None, None)
    if not sec: sec = 3600
    if mb is not None: mb = int(min(max(mb, 10), 2048))
    return ("open", int(min(max(sec, 60), 86400)), mb)


def share_cmd(toks):
    if not os.path.exists(WAN_GUARD): return "오류", "farmhut-wan-guard 미설치(sudo bash scripts/install_wan_guard.sh)"
    act, sec, mb = share_parse(toks)
    args = ["sudo", "-n", WAN_GUARD, act] + ([str(sec)] if sec else []) + ([str(mb)] if (act == "open" and mb) else [])
    r = subprocess.run(args, capture_output=True, text=True, timeout=20)
    out = (r.stdout + r.stderr).strip()
    if act == "status":
        out = out.replace(" · ", "\n")
        out = "인터넷 경로: %s\n" % uplink_text() + out
        try:
            du = json.load(open(os.path.join(BASE, "data_usage.json")))
            out += "\n────\nLTE 동글 전체 이번 달 %s / %sGB (%.1f%%, 최근 1시간 %s, %s 기준)" % (
                du.get("used"), du.get("limit_gb"), du.get("pct", 0), du.get("last_hour"), str(du.get("updated", ""))[11:16])
        except Exception:
            pass
    if act == "open" and r.returncode == 0:
        out += " — 넘거나 시간이 끝나면 자동 차단. 먼저 막으려면 '공유 끔', 더 필요하면 '공유 1시간 1기가'"
    return ("완료" if r.returncode == 0 else "오류"), out[-500:]


def run(cmd_text):
    """시트 한 행의 명령 문자열 실행 → (status, result)."""
    toks = [t.rstrip("에,.") for t in cmd_text.replace("　", " ").split() if t.strip()]
    verb = None
    for i, t in enumerate(toks):
        if t.lower() in ALIASES: verb = ALIASES[t.lower()]; word = toks.pop(i); break
    if not verb:
        return "오류", "알 수 없는 명령 — 난방 / 동파 / 취침 / 도착 HH:MM [내일|날짜] [목표°C] / 도착 취소 / 상태 / 점검 / 기상 / 선풍기 켜|꺼|자동 / 공유 [N시간|N분|끔] / 센서 / 보조 켜|꺼|자동 / 아침 06:30 / 시보 켜|끔 / 다락등 켜|꺼 / 불 켜|꺼 <등|1층|전체> / 불 상태 / 사용량 [오늘|지난달] / 접속 [기기] [오늘|어제]"
    if verb == "접속":     # 기기별 인터넷 접속 기록(notify/net_log.py, 서비스 net-log)
        return netlog_cmd(toks)
    if verb == "사용량":   # 기기별 인터넷 사용량(notify/dev_usage.py, nftables 계측)
        return usage_cmd(toks)
    if verb == "상태":
        lt = light_status()
        return "완료", status_text() + (" · " + lt if lt else "")
    if verb == "선풍기":
        return fan_cmd(toks)
    if verb == "공유":
        return share_cmd(toks)
    if verb == "센서":
        return "완료", sensors_text()
    if verb == "보조":
        return aux_cmd(toks)
    if verb == "시보":
        return chime_cmd(toks)
    if verb in ("조리", "환기"):
        return event_cmd(verb, toks)
    if verb == "불":     # 433 MHz 전등 + 다락등(Tuya) — lights/lights.py (docs/LIGHTS.ko.md)
        try:
            lt = _lights()
            ok, msg = lt.run(toks)
        except Exception as e:
            return "오류", "불 명령 실패: %s" % e
        return ("완료" if ok else "오류"), msg[-600:]
    if verb == "전등":   # Tuya 스위치 모듈(로컬) — tuya-venv에서 light_cmd.py
        if not os.path.exists(VENV_PY): return "오류", "tuya-venv 없음"
        r = subprocess.run([VENV_PY, os.path.join(HERE, "light_cmd.py"), word] + toks, capture_output=True, text=True,
                           timeout=30, env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=BASE)
        return ("완료" if r.returncode == 0 else "오류"), (r.stdout + r.stderr).strip()[-400:]
    if verb == "아침":
        import wake_heat as wh
        w = wh.load_wake()
        try: w2, msg = wh.parse_cmd(toks, w)
        except ValueError as e: return "오류", str(e)
        if msg is None: return "완료", wh.describe(w)
        wh.save_wake(w2); return "완료", msg
    if verb == "기상":   # 기상청 → 시트 즉시 갱신. 최대 몇 분 걸리므로 백그라운드로 띄우고 바로 응답
        sync = os.path.join(BASE, "weather", "kma_sync.py")
        if not os.path.exists(sync): return "오류", "weather/kma_sync.py 없음(git pull 필요)"
        subprocess.Popen([PY, sync, "--force"], cwd=BASE, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return "완료", "기상 갱신 시작 — 1~3분 뒤 안내!A14·대시보드 확인 (기록: kma_sync.log)"
    if verb == "점검":
        if not os.path.exists(VENV_PY): return "오류", "tuya-venv 없음"
        r = subprocess.run([VENV_PY, os.path.join(HERE, "heater_selftest.py")], capture_output=True, text=True,
                           timeout=180, env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=BASE)
        out = (r.stdout + r.stderr).strip()
        return ("완료" if r.returncode == 0 else "오류"), out[-800:]
    r = subprocess.run([PY, os.path.join(HERE, "heater_cmd.py"), verb] + toks, capture_output=True, text=True,
                       timeout=60, env=dict(os.environ, PYTHONIOENCODING="utf-8"), cwd=BASE)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0: return "오류", out[-600:]
    if verb == "동파":   # 떠날 때: 등록된 433 등과 다락등 모두 끄기(실패해도 동파 명령은 성공)
        try:
            note = _lights().all_off_note()
            if note: out += "\n" + note
        except Exception as e:
            out += "\n불 끄기 실패: %s" % e
    return "완료", (out + "\n" + status_text())[-800:]


def usage_cmd(toks):
    """사용량 [오늘|이번달|지난달] → 기기별·회선별 표(동글/핫스팟 Wi-Fi · LTE)."""
    import importlib
    p = os.path.join(BASE, "notify")
    if p not in sys.path: sys.path.insert(0, p)
    import dev_usage
    du = importlib.reload(dev_usage)
    which = next((t for t in toks if t in ("오늘", "이번달", "지난달")), "이번달")
    st = du.load()
    note = "" if st.get("updated") else "\n(계측 미설치: sudo bash scripts/install_dev_acct.sh + cron)"
    return "완료", (du.report(st, which) + note)[-900:]


def netlog_cmd(toks):
    """접속 [기기 이름|IP] [오늘|어제|YYYY-MM-DD] → 언제·어디에 접속했는지 요약."""
    import importlib
    p = os.path.join(BASE, "notify")
    if p not in sys.path: sys.path.insert(0, p)
    import net_log
    nl = importlib.reload(net_log)
    txt = nl.report_cmd(toks)
    if not os.path.isdir(nl.LOGDIR):
        txt += "\n(기록 서비스 미설치: sudo bash scripts/install_net_log.sh)"
    return "완료", txt[-1500:]


def arrival_start_text(s, now):
    """도착 예약 예열 시작 표시(순수). 켜는 기준은 제어기의 arrival_start_est(실측 실내·예보 최저로 매분 계산)라 그것을 먼저,
    실내가 예보대로 식는 것까지 시뮬레이션한 예고(arrival_start_pred, 더 보수적)는 15분 넘게 다를 때만 참고로 붙인다.
    (12-20: 예고만 보여 주어 '02:14 → 02:18 → 02:19'처럼 계속 지금으로 밀려 보였는데 실제 시작은 03:13이었다)"""
    hm = lambda t: datetime.datetime.fromtimestamp(t).strftime("%m-%d %H:%M")
    est, pred = s.get("arrival_start_est"), s.get("arrival_start_pred")
    out = ""
    if est:
        lead = s.get("arrival_lead_h")
        lt = ", 선행 %.1fh" % lead if lead else ""
        out = ("예상시작 %s(실제 판단%s)" % (hm(est), lt)) if est > now else ("예상시작 곧(계산 %s%s)" % (hm(est), lt))
    if pred and (not est or abs(pred - est) >= 900):
        lp = s.get("arrival_lead_pred_h") or 0
        tin = s.get("arrival_tin_pred")
        cap = " 상한" if lp >= 11.99 else ""
        if pred <= now + 60:
            ptxt = "보수 예고로는 지금 시작(선행 %.1fh%s)" % (lp, cap)
        else:
            ptxt = "보수 예고 %s(그때 실내 약 %s°C, 선행 %.1fh%s)" % (hm(pred), tin, lp, cap)
        out = (out + " · " + ptxt) if out else ("예상시작 %s" % ptxt)
    return out


def _lights():
    """lights/lights.py 모듈(텔레그램 봇처럼 오래 떠 있는 곳에서도 git pull 반영되게 매번 확인)."""
    import importlib
    p = os.path.join(BASE, "lights")
    if p not in sys.path: sys.path.insert(0, p)
    import lights
    return importlib.reload(lights)


POLL_MINUTE = 7   # 기본: 매시 7분에 한 번(LTE 절약, 사용자 11-16 결정)
FAST_EVERY = 2    # 재실(난방·취침) + Wi-Fi 동글 경로면 2분마다 — Claude 음성 대화가 시트에 명령을 적음(사용자 11-21)
# 시트에서 받는 명령: 도착(캘린더 중계) + 음성 대화용 제어. 공유(데이터)·점검(오래 걸림)·기상은 텔레그램으로만.
SHEET_VERBS = {"도착", "난방", "동파", "취침", "선풍기", "보조", "조리", "환기", "전등", "불", "시보", "아침", "상태", "센서"}


def uplink_dev():
    """인터넷 기본 경로 장치('wlan0'=Wi-Fi 동글, 'eth1'=LTE) 또는 None."""
    try:
        out = subprocess.run(["ip", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=3).stdout
        t = out.split()
        return t[t.index("dev") + 1] if "dev" in t else None
    except Exception:
        return None


def due_now(mode, minute, dev=None):
    """이번 분에 시트를 확인할지(순수). 재실(comfort·sleep)이고 Wi-Fi 경로면 FAST_EVERY분마다, 아니면 매시 POLL_MINUTE분."""
    if mode in ("comfort", "sleep") and dev == "wlan0":
        return minute % FAST_EVERY == 0
    return minute == POLL_MINUTE


def sheet_allowed(text):
    """시트 명령 탭에서 실행할 명령인지(순수): SHEET_VERBS만(공유·점검·기상 제외)."""
    t = text.replace("\u3000", " ").split()
    return bool(t) and ALIASES.get(t[0].lower()) in SHEET_VERBS


DAEMON_HB = os.path.join(BASE, "sheet_cmd_daemon.json")
KA_FAST_S, KA_SLOW_S, KA_PRESENT_S = 300, 600, 120   # 연결 살아 있으면 5분, 끊겨 있었으면 10분, 재실+Wi-Fi 2분


def daemon_alive(now=None, hb=None):
    """연결 지속형 데몬이 돌고 있으면 True(순수에 가깝게) → cron은 쉬고 데몬에 맡긴다. 데몬이 죽으면 cron 매시 7분으로 복귀."""
    now = time.time() if now is None else now
    if hb is None:
        try: hb = json.load(open(DAEMON_HB))
        except Exception: return False
    return now - (hb.get("ts") or 0) < max(KA_SLOW_S, KA_PRESENT_S) + 300


KA_PROBE_EVERY = 6   # 연결이 5분을 못 버티면 10분 간격으로 6번(1시간) 하고 다시 5분을 시험


def next_wait(mode, dev, fresh, prev_wait, ks, ok=True):
    """(순수) 다음 확인까지 초, ks(상태 dict: slow_left)를 제자리 수정.
       재실(comfort·sleep)+Wi-Fi 경로 = 2분. 실패 = 10분.
       5분 쉬고 확인했더니 연결이 끊겨 있었으면(fresh) 서버가 5분을 못 기다리는 것 → 10분 간격으로 1시간, 그 뒤 다시 5분 시험.
       그 밖(연결 재사용, 또는 10분 뒤 새로 맺은 직후)은 5분."""
    if mode in ("comfort", "sleep") and dev == "wlan0": return KA_PRESENT_S
    if not ok: return KA_SLOW_S
    if fresh and prev_wait == KA_FAST_S:
        ks["slow_left"] = KA_PROBE_EVERY
    if ks.get("slow_left", 0) > 0:
        ks["slow_left"] -= 1; return KA_SLOW_S
    return KA_FAST_S


def poll_once(url, secret, postf):
    """명령 탭 한 번 확인 → 실행 → 결과 기록. 처리한 명령 수 반환."""
    res = postf(url, {"secret": secret, "mode": "cmd_pull"})
    if not res.get("ok"): log("pull 오류: %s" % res); return 0
    if res.get("cal_error"): log("캘린더 오류(시트): %s" % res["cal_error"])
    cmds = res.get("commands") or []
    if not cmds: return 0
    acks = []
    for c in cmds:
        row, text = c.get("row"), str(c.get("cmd", "")).strip()
        entered = c.get("entered_ms")
        try: age_h = (time.time() * 1000 - float(entered)) / 3.6e6 if entered else 0.0
        except Exception: age_h = 0.0
        if age_h > CMD_TTL_H:
            status, result = "만료", "입력 후 %.0f시간 지나 실행하지 않음(Pi 오프라인?) — 필요하면 다시 입력" % age_h
        elif not sheet_allowed(text):
            status, result = "무시", "시트에서 안 받는 명령(공유·점검·기상 등) — 텔레그램 봇으로"
        else:
            try: status, result = run(text)
            except subprocess.TimeoutExpired: status, result = "오류", "시간 초과"
            except Exception as e: status, result = "오류", str(e)
        log("row %s %r → %s: %s" % (row, text, status, result.replace("\n", " | ")[:200]))
        acks.append({"row": row, "status": status, "result": result, "done_ms": int(time.time() * 1000)})
    try:
        r2 = postf(url, {"secret": secret, "mode": "cmd_ack", "acks": acks})
        if not r2.get("ok"): log("ack 오류: %s" % r2)
    except Exception as e: log("ack 실패: %s" % e)
    return len(cmds)


def _mode():
    try: return json.load(open(os.path.join(BASE, "heater_state.json"))).get("mode")
    except Exception: return None


def main():
    if daemon_alive(): return            # 연결 지속형 데몬이 맡고 있음
    _md = _mode()
    m = time.localtime().tm_min
    if not (m == POLL_MINUTE or (_md in ("comfort", "sleep") and m % FAST_EVERY == 0)): return   # ip 호출 줄이기
    if not due_now(_md, m, uplink_dev()): return
    url, secret = load_env()
    if not url: log("WEBAPP_URL 없음"); return
    if not online(): return
    try: poll_once(url, secret, post)
    except Exception as e: log("pull 실패: %s" % e)


def daemon():
    """연결 지속형(systemd sheet-cmd.service): 연결을 열어 둔 채 5분(끊겼으면 10분)마다 확인.
       git pull로 이 파일이 바뀌면 스스로 끝내고 systemd가 새 코드로 다시 띄운다."""
    import fcntl
    me = os.path.realpath(__file__); mt0 = os.path.getmtime(me)
    url, secret = load_env()
    if not url: log("WEBAPP_URL 없음 — 데몬 종료"); return
    link = Link(); n = 0; wait = 0; ks = {}
    log("연결 지속형 데몬 시작")
    while True:
        ok = True
        try:
            with open(os.path.join(BASE, ".sheet_cmd.lock"), "a") as lk:
                fcntl.flock(lk, fcntl.LOCK_EX)        # 텔레그램 봇과 같은 잠금(실행 중 겹침 방지)
                poll_once(url, secret, link.post_json)
        except Exception as e:
            ok = False; link.close(); log("pull 실패(데몬): %s" % e)
        n += 1
        wait = next_wait(_mode(), uplink_dev(), link.fresh, wait, ks, ok)
        hb = {"ts": time.time(), "polls": n, "opened": link.opened, "reused": link.reused,
              "last_fresh": link.fresh, "ok": ok, "next_s": wait}
        try:
            with open(DAEMON_HB + ".tmp", "w") as f: json.dump(hb, f)
            os.replace(DAEMON_HB + ".tmp", DAEMON_HB)
        except OSError: pass
        if n % 12 == 1: log("데몬: %d번 확인, 새 연결 %d · 재사용 %d, 다음 %d초" % (n, link.opened, link.reused, wait))
        end = time.time() + wait
        while time.time() < end:
            time.sleep(min(15, max(0.0, end - time.time())))
            try:
                if os.path.getmtime(me) != mt0: log("코드 바뀜 → 데몬 재시작"); return
            except OSError: pass


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        daemon(); sys.exit(0)
    import fcntl
    _lk = open(os.path.join(BASE, ".sheet_cmd.lock"), "w")
    try: fcntl.flock(_lk, fcntl.LOCK_EX | fcntl.LOCK_NB)   # cron 겹침·수동 실행 중복 방지
    except OSError: sys.exit(0)
    main()
