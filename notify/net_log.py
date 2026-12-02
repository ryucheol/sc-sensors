#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ryufarm 기기 인터넷 접속 기록 — 언제, 어디에(도메인), 얼마나.

두 가지를 함께 적는다(Pi, 서비스 net-log, 아무것도 막지 않음):
  1) DNS 질의: eth0에서 udp 53을 엿봄(tcpdump) → 어떤 기기가 언제 어떤 이름을 물었는지.
     WAN 가드에 막힌 기기도 이름은 계속 묻기 때문에 '시도'가 보인다.
  2) 끝난 연결: conntrack 이벤트(DESTROY) → 상대 IP·포트, 올림·내림 바이트, 연결 시간, 나간 회선.
     상대 IP는 바로 앞의 DNS 답으로 도메인 이름을 붙인다. 가드가 막은 연결은 여기 안 나온다.
기록: netlog/YYYY-MM-DD-dns.csv, netlog/YYYY-MM-DD-flow.csv (KEEP_DAYS일 보관, git 제외)
한계: 기기가 DoH·DoT(암호화 DNS)를 쓰면 이름 없이 IP만 남는다.

실행: python3 notify/net_log.py run                     # 서비스(net-log)가 실행
      python3 notify/net_log.py report [기기] [오늘|어제|YYYY-MM-DD]   # 명령 '접속'과 같음
설치: sudo bash scripts/install_net_log.sh
"""
import os, re, sys, csv, time, datetime, threading, subprocess, ipaddress, collections

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
LOGDIR = os.path.join(BASE, "netlog")
LAN = ipaddress.ip_network("10.42.0.0/24")
PI_IP = "10.42.0.1"
KEEP_DAYS = 31
DNS_TTL = 6 * 3600          # IP→이름 기억 시간(초)
DNS_COLS = ["시각", "기기", "질의", "종류"]
FLOW_COLS = ["끝난 시각", "기기", "상대", "상대 IP", "프로토콜", "포트", "올림 B", "내림 B", "초", "회선"]

sys.path.insert(0, HERE)
try:
    import dev_usage
except Exception:          # 이름표만 빌려 씀 — 없어도 동작
    dev_usage = None

# ── 순수 함수(시험 대상) ───────────────────────────────────────────

_DNS_Q = re.compile(r"IP6? (\S+)\.(\d+) > (\S+)\.53: (\d+)\+?\S*(?: \[[^\]]*\])* (\S+)\? (\S+?)\.? \(")
_DNS_R = re.compile(r"IP6? (\S+)\.53 > (\S+)\.(\d+): (\d+)\S*(?: [A-Za-z]+)? (\d+)/\d+/\d+ (.*?)(?: \(\d+\))?$")
_ANS_IP = re.compile(r"\bA{1,4} ([0-9a-fA-F:.]+)")


def parse_dns(line):
    """tcpdump -n -l -t 한 줄 → ('q', 기기, 포트, id, 종류, 이름) | ('r', 기기, 포트, id, [IP…]) | None."""
    line = line.strip()
    m = _DNS_Q.search(line)
    if m:
        src, port, _dst, qid, qtype, name = m.groups()
        return ("q", src, port, qid, qtype, name.rstrip(".").lower())
    m = _DNS_R.search(line)
    if m:
        _srv, dst, port, qid, _n, rest = m.groups()
        return ("r", dst, port, qid, _ANS_IP.findall(rest))
    return None


def parse_ct(line):
    """conntrack -E -e DESTROY -o extended 한 줄 → dict | None.
    원래 방향(src·dst·sport·dport·bytes)과 답 방향(src·dst·bytes)을 나눠 읽는다."""
    if "DESTROY" not in line:
        return None
    toks = line.split()
    proto = next((t for t in toks if t in ("tcp", "udp", "icmp")), None)
    kv = [t.split("=", 1) for t in toks if "=" in t]
    orig, reply, cur, seen_src = {}, {}, None, 0
    for k, v in kv:
        if k == "src":
            seen_src += 1
            cur = orig if seen_src == 1 else reply
        if cur is not None and k in ("src", "dst", "sport", "dport", "bytes", "packets") and k not in cur:
            cur[k] = v
    if not orig.get("src") or not orig.get("dst"):
        return None
    dt = next((int(v) for k, v in kv if k == "delta-time" and v.isdigit()), None)
    return {"proto": proto or "?", "src": orig["src"], "dst": orig["dst"], "dport": orig.get("dport", ""),
            "up": int(orig.get("bytes", 0) or 0), "down": int(reply.get("bytes", 0) or 0),
            "nat_ip": reply.get("dst", ""), "secs": dt}


def is_lan(ip):
    try:
        return ipaddress.ip_address(ip) in LAN
    except ValueError:
        return False


def _local_only(ip):
    """인터넷으로 나가지 않는 주소: 멀티캐스트(mDNS 224.0.0.251 등)·브로드캐스트·링크 로컬."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return a.is_multicast or a.is_link_local or a.is_loopback or a.is_unspecified or str(a) == "255.255.255.255"


def outbound(flow):
    """LAN 기기 → 바깥 연결인지(Pi 자신, LAN끼리, 멀티캐스트·브로드캐스트 제외)."""
    return bool(flow) and is_lan(flow["src"]) and flow["src"] != PI_IP and not is_lan(flow["dst"]) \
        and not _local_only(flow["dst"])


class DnsMemory:
    """(기기, IP) → 이름. 답이 온 이름을 DNS_TTL초 기억. 질의 id로 이름을 짝지음."""

    def __init__(self, ttl=DNS_TTL):
        self.ttl, self.pending, self.map = ttl, {}, {}

    def query(self, client, port, qid, name):
        self.pending[(client, port, qid)] = name
        if len(self.pending) > 4000:
            self.pending.pop(next(iter(self.pending)))

    def answer(self, client, port, qid, ips, now):
        name = self.pending.pop((client, port, qid), None)
        if name:
            for ip in ips:
                self.map[(client, ip)] = (name, now)
                self.map[("*", ip)] = (name, now)
        return name

    def name(self, client, ip, now):
        for key in ((client, ip), ("*", ip)):
            v = self.map.get(key)
            if v and now - v[1] <= self.ttl:
                return v[0]
        return ""

    def prune(self, now):
        for k in [k for k, v in self.map.items() if now - v[1] > self.ttl]:
            del self.map[k]


def link_of(nat_ip, addrs):
    """NAT된 Pi 바깥 주소 → 회선 이름('wlan0'=동글/핫스팟, 'eth1'=LTE). addrs: {IP: 장치}."""
    dev = addrs.get(nat_ip, "")
    return {"wlan0": "동글/핫스팟", "eth1": "LTE"}.get(dev, dev)


def fmt_b(b):
    if b >= 1024 ** 3: return "%.2fGB" % (b / 1024 ** 3)
    if b >= 1024 ** 2: return "%.1fMB" % (b / 1024 ** 2)
    return "%.0fKB" % (b / 1024)


def short_domain(name):
    """보기용으로 끝 세 마디만(a.b.c.example.com → c.example.com). 같은 서비스의 여러 서버를 한 줄로 묶는다."""
    p = name.split(".")
    return ".".join(p[-3:]) if len(p) > 3 else name


def report(dns_rows, flow_rows, who=None, title=""):
    """하루치 기록 → 사람이 읽는 요약(순수). who: IP 또는 None(전체)."""
    if who:
        dns_rows = [r for r in dns_rows if r["기기"] == who]
        flow_rows = [r for r in flow_rows if r["기기"] == who]
    if not dns_rows and not flow_rows:
        return "접속 기록 %s: 없음" % title
    out = ["접속 기록 %s%s" % (title, (" · " + who) if who else "")]
    hours = collections.Counter()
    by_dom = collections.defaultdict(lambda: [0, 0, 0])      # 내림, 올림, 연결 수
    for r in flow_rows:
        up, dn = int(r["올림 B"] or 0), int(r["내림 B"] or 0)
        hours[r["끝난 시각"][11:13]] += up + dn
        d = by_dom[short_domain(r["상대"]) if r["상대"] else r["상대 IP"]]
        d[0] += dn; d[1] += up; d[2] += 1
    tot = sum(v[0] + v[1] for v in by_dom.values())
    if flow_rows:
        out.append("실제 사용 %s · 연결 %d개" % (fmt_b(tot), len(flow_rows)))
        hl = " ".join("%s시 %s" % (h, fmt_b(b)) for h, b in sorted(hours.items()) if b >= 1024 * 100)
        if hl: out.append("시간대별(100KB 이상): " + hl)
        out.append("많이 받은 곳:")
        for dom, (dn, up, n) in sorted(by_dom.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:8]:
            out.append("  %s %s (연결 %d)" % (dom, fmt_b(dn + up), n))
    qn = collections.Counter(short_domain(r["질의"]) for r in dns_rows)
    if dns_rows:
        first, last = dns_rows[0]["시각"][11:16], dns_rows[-1]["시각"][11:16]
        out.append("이름 질의 %d번 (%s~%s), 많이 물은 이름:" % (len(dns_rows), first, last))
        for dom, n in qn.most_common(8):
            out.append("  %s ×%d" % (dom, n))
        if not flow_rows:
            out.append("(질의만 있고 연결이 없음 → 가드에 막혔거나 연결 실패)")
    return "\n".join(out)


# ── 파일 ──────────────────────────────────────────────────────────

def _path(day, kind):
    return os.path.join(LOGDIR, "%s-%s.csv" % (day, kind))


def _owner():
    try:
        st = os.stat(BASE); return st.st_uid, st.st_gid
    except OSError:
        return None


def append(kind, row, now=None):
    now = now or time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    p = _path(day, kind)
    new = not os.path.exists(p)
    os.makedirs(LOGDIR, exist_ok=True)
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(DNS_COLS if kind == "dns" else FLOW_COLS)
        w.writerow(row)
    if new:
        o = _owner()
        if o and os.geteuid() == 0:
            try: os.chown(p, *o)
            except OSError: pass


def read(day, kind):
    try:
        with open(_path(day, kind), encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def prune_files(now=None):
    now = now or time.time()
    try:
        for fn in os.listdir(LOGDIR):
            m = re.match(r"(\d{4}-\d{2}-\d{2})-", fn)
            if m and (now - time.mktime(time.strptime(m.group(1), "%Y-%m-%d"))) > KEEP_DAYS * 86400:
                os.remove(os.path.join(LOGDIR, fn))
    except OSError:
        pass


def names():
    nm = dev_usage.names() if dev_usage else {}
    return nm


def iface_addrs():
    out = {}
    try:
        r = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
        for ln in r.splitlines():
            p = ln.split()
            if len(p) >= 4:
                out[p[3].split("/")[0]] = p[1]
    except Exception:
        pass
    return out


# ── 실행(서비스) ──────────────────────────────────────────────────

def _ts(now):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))


def run():
    mem, lock = DnsMemory(), threading.Lock()
    state = {"addrs": iface_addrs(), "addrs_at": time.time()}

    def dns_loop():
        cmd = ["tcpdump", "-n", "-l", "-t", "-p", "-i", "eth0", "udp port 53 and net %s" % LAN]
        while True:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
            for line in p.stdout:
                ev = parse_dns(line)
                if not ev: continue
                now = time.time()
                if ev[0] == "q":
                    _, client, port, qid, qtype, name = ev
                    if not is_lan(client) or client == PI_IP: continue
                    with lock: mem.query(client, port, qid, name)
                    append("dns", [_ts(now), client, name, qtype], now)
                else:
                    _, client, port, qid, ips = ev
                    with lock: mem.answer(client, port, qid, ips, now)
            time.sleep(10)          # tcpdump가 끝나면(인터페이스 재시작 등) 다시

    def ct_loop():
        cmd = ["conntrack", "-E", "-e", "DESTROY", "-o", "extended"]
        while True:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
            for line in p.stdout:
                fl = parse_ct(line)
                if not outbound(fl): continue
                now = time.time()
                if now - state["addrs_at"] > 60:
                    state["addrs"], state["addrs_at"] = iface_addrs(), now
                with lock: dom = mem.name(fl["src"], fl["dst"], now)
                append("flow", [_ts(now), fl["src"], dom, fl["dst"], fl["proto"], fl["dport"], fl["up"], fl["down"],
                                fl["secs"] if fl["secs"] is not None else "", link_of(fl["nat_ip"], state["addrs"])], now)
            time.sleep(10)

    for fn in (dns_loop, ct_loop):
        threading.Thread(target=fn, daemon=True).start()
    while True:
        time.sleep(3600)
        with lock: mem.prune(time.time())
        prune_files()


def _resolve_who(arg, nm):
    if not arg: return None
    if is_lan(arg): return arg
    low = arg.lower()
    for ip, n in nm.items():
        if low in n.lower(): return ip
    return arg


def report_cmd(args, today=None):
    """['TV', '어제'] 같은 인자 → 요약 문자열."""
    today = today or datetime.date.today()
    day, who_arg = today, None
    for a in args:
        if a == "오늘": day = today
        elif a == "어제": day = today - datetime.timedelta(days=1)
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", a): day = datetime.date.fromisoformat(a)
        else: who_arg = a
    nm = names()
    who = _resolve_who(who_arg, nm)
    d = day.isoformat()
    title = d[5:] + ((" " + nm.get(who, "")) if who and nm.get(who) else "")
    txt = report(read(d, "dns"), read(d, "flow"), who, title)
    if not who:          # 전체면 기기별 한 줄 요약을 앞에
        per = collections.Counter()
        for r in read(d, "flow"):
            per[r["기기"]] += int(r["올림 B"] or 0) + int(r["내림 B"] or 0)
        q = collections.Counter(r["기기"] for r in read(d, "dns"))
        devs = sorted(set(per) | set(q), key=lambda ip: (-per[ip], -q[ip]))
        if devs:
            txt = "\n".join(["기기별: " + " · ".join("%s %s(질의 %d)" % (nm.get(ip, ip), fmt_b(per[ip]), q[ip]) for ip in devs[:8])]) + "\n" + txt
    return txt


def main(argv):
    if argv and argv[0] == "run":
        run(); return 0
    if argv and argv[0] == "report":
        print(report_cmd(argv[1:])); return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
