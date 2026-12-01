#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ryufarm 기기별 인터넷 사용량 — 회선별(동글/핫스팟 Wi-Fi = wlan0, LTE 6GB = eth1), 하루·한 달.

계측은 nftables 카운터(scripts/farmhut-dev-acct, 차단 없음)가 하고, 이 스크립트가 10분마다 읽어
늘어난 만큼(재부팅·표 재적용으로 카운터가 0이 되면 그 값 전부)을 날짜별로 쌓는다.
기록: dev_usage.json  {"last": {키: 바이트}, "days": {"YYYY-MM-DD": {IP: {회선: [올림, 내림]}}}}  (최근 70일)
이름: /etc/NetworkManager/dnsmasq-shared.d/farmhut-static.conf 의 dhcp-host=MAC,IP,이름
실행: python3 notify/dev_usage.py              # 수집(cron 10분)
      python3 notify/dev_usage.py report [오늘|이번달|지난달]   # 표 출력(명령 '사용량'과 같음)
"""
import os, sys, json, time, datetime, subprocess

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
OUT = os.path.join(BASE, "dev_usage.json")
STATIC = "/etc/NetworkManager/dnsmasq-shared.d/farmhut-static.conf"
ACCT = "/usr/local/sbin/farmhut-dev-acct"
KEEP_DAYS = 70
NICK = {"tcl-tv": "TV", "homemini": "Home Mini", "shelly-heater": "Shelly 히터", "tuya-fan": "선풍기 플러그",
        "tuya-aux": "보조 히터 플러그", "tuya-attic-light": "다락등", "tuya-spare-relay": "예비 릴레이"}
PI_IP = "10.42.0.1"
LINK = {"wlan0": "동글/핫스팟", "eth1": "LTE"}


def parse_dump(js):
    """nft -j list table → {"up|IP|회선": 바이트, "down|IP|회선": 바이트} (순수)."""
    out = {}
    for item in (js or {}).get("nftables", []):
        s = item.get("set")
        if not s or s.get("name") not in ("up", "down"):
            continue
        for e in s.get("elem", []) or []:
            el = e.get("elem", e) if isinstance(e, dict) else {}
            val = el.get("val", {})
            parts = val.get("concat") if isinstance(val, dict) else None
            cnt = el.get("counter", {}) or {}
            if parts and len(parts) == 2:
                out["%s|%s|%s" % (s["name"], parts[0], parts[1])] = int(cnt.get("bytes", 0))
    return out


def accumulate(state, cur, day):
    """카운터 현재값 cur을 state에 반영(순수, state를 고쳐 돌려줌). 줄었으면(재시작) 현재값 전부를 증가분으로."""
    last = state.setdefault("last", {})
    days = state.setdefault("days", {})
    d = days.setdefault(day, {})
    for k, v in cur.items():
        prev = last.get(k)
        # 처음 본 키는 카운터가 표 생성 때 0에서 시작했으므로 값 전부가 증가분
        inc = v if prev is None or v < prev else v - prev
        last[k] = v
        if inc <= 0:
            continue
        direction, ip, link = k.split("|")
        slot = d.setdefault(ip, {}).setdefault(link, [0, 0])
        slot[0 if direction == "up" else 1] += inc
    for old in sorted(days)[:-KEEP_DAYS]:
        del days[old]
    return state


def names(path=STATIC):
    out = {}
    try:
        for ln in open(path, encoding="utf-8"):
            ln = ln.strip()
            if ln.startswith("dhcp-host="):
                p = ln.split("=", 1)[1].split(",")
                if len(p) >= 3:
                    out[p[1].strip()] = NICK.get(p[2].strip(), p[2].strip())
    except OSError:
        pass
    out.setdefault(PI_IP, "Pi(라디오 중계·시트·텔레그램)")
    return out


def fmt(b):
    if b >= 1024 ** 3: return "%.2fGB" % (b / 1024 ** 3)
    if b >= 1024 ** 2: return "%.0fMB" % (b / 1024 ** 2)
    return "%.0fKB" % (b / 1024)


def totals(state, which, today=None):
    """which: 오늘|이번달|지난달 → (제목, {IP: {회선: 합계바이트}})."""
    today = today or datetime.date.today()
    if which == "오늘":
        keys, title = [today.isoformat()], today.strftime("%m-%d")
    else:
        first = today.replace(day=1)
        if which == "지난달":
            first = (first - datetime.timedelta(days=1)).replace(day=1)
        ym = first.strftime("%Y-%m")
        keys, title = [k for k in state.get("days", {}) if k.startswith(ym)], first.strftime("%Y-%m")
    t = {}
    for k in keys:
        for ip, links in state.get("days", {}).get(k, {}).items():
            for link, (u, dn) in links.items():
                t.setdefault(ip, {}).setdefault(link, 0)
                t[ip][link] += u + dn
    return title, t


def report(state, which="이번달", nm=None, today=None):
    nm = nm if nm is not None else names()
    title, t = totals(state, which, today)
    if not t:
        return "기기별 사용량 %s: 기록 없음(계측 시작 전이거나 사용 없음)" % title
    rows = sorted(t.items(), key=lambda kv: -sum(kv[1].values()))
    lines = ["기기별 인터넷 사용량 %s (올림+내림)" % title]
    for ip, links in rows:
        tot = sum(links.values())
        if tot < 1024 ** 2 and which != "오늘":
            continue
        parts = " · ".join("%s %s" % (LINK.get(l, l), fmt(b)) for l, b in sorted(links.items(), key=lambda x: -x[1]) if b)
        lines.append("%s: %s (%s)" % (nm.get(ip, ip), fmt(tot), parts))
    allb = {}
    for links in t.values():
        for l, b in links.items():
            allb[l] = allb.get(l, 0) + b
    lines.append("합계: " + " · ".join("%s %s" % (LINK.get(l, l), fmt(b)) for l, b in allb.items()))
    return "\n".join(lines)


def load(path=OUT):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(state, path=OUT):
    tmp = path + ".tmp"
    json.dump(state, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, path)


def collect():
    r = subprocess.run(["sudo", "-n", ACCT, "dump"], capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        print(time.strftime("%F %T"), "계측 읽기 실패(설치: sudo bash scripts/install_dev_acct.sh):", r.stderr.strip()[:200])
        return 1
    st = accumulate(load(), parse_dump(json.loads(r.stdout or "{}")), datetime.date.today().isoformat())
    st["updated"] = time.strftime("%F %T")
    save(st)
    return 0


def main(argv):
    if argv and argv[0] == "report":
        print(report(load(), argv[1] if len(argv) > 1 else "이번달"))
        return 0
    return collect()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
