#!/usr/bin/env python3
"""
passive_gateway.py — 라즈베리파이 상주 게이트웨이.

현재값: 비콘(MiBeacon/FE95)을 '연결 없이' 계속 수신 → 복호화 → '농막_현재' 주기 갱신.
평균:   수신한 passive 샘플로 '시간가중 평균'을 매 정시 '농막_평균'(파생값)에 올림 — 연결 불필요.
이력:   각 센서에 '연결'해 '시트 마지막 이후'만 받아 '농막_시간별'(권위 min/max)에 올림.
        배터리 절약을 위해 '시작 시 1회 + 하루 1회'만 연결(기기 ~5개월 버퍼라 공백은 자동 백필).
오류/BLE 끊김: 자동 재시작. systemd로 부팅 자동시작·자동복구(아래 .service 참고).

필요: pip install bleak cryptography
설정: sensor_keys.json(bindkey, gitignore), 환경변수 FARMHUT_SECRET
"""
import asyncio
import json
import os
import socket
import sqlite3
import struct
import subprocess
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from bleak import BleakScanner, BleakClient
from bleak.exc import BleakError
from cryptography.hazmat.primitives.ciphers.aead import AESCCM

# ── 설정 ───────────────────────────────────────────────
_HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # 저장소 루트(데이터·키·latest.json 위치). 스크립트는 gateway/ 아래
# 기본값 = 농막. 두 번째 인스턴스(예: 선반)는 아래 3개를 env로 '함께' 지정한다.
#   GW_WEBAPP_URL(대상 시트) · GW_KEYS_FILE(그 센서 bindkey) · GW_QUEUE_DB(독립 큐)
# 셋 중 일부만 주면 main()에서 중단 → 선반 값이 농막 시트로 잘못 올라가는 사고 방지.
WEBAPP_URL = os.environ.get("GW_WEBAPP_URL") or "https://script.google.com/macros/s/AKfycbzEJn5u4lIAJprA69xR_yRSEeRmk2I_qe_igsAlPqEq1umHdsNkykOcF_imW3Zj5s_Rzg/exec"
SECRET = os.environ.get("FARMHUT_SECRET", "CHANGE-ME")
CFG = os.environ.get("GW_KEYS_FILE") or os.path.join(_HERE, "sensor_keys.json")
QUEUE_DB = os.environ.get("GW_QUEUE_DB") or os.path.join(_HERE, "gateway_queue.db")  # 평균 store-and-forward(오프라인 대비)

CURRENT_INTERVAL = float(os.environ.get("GW_CURRENT_INTERVAL", 600))    # '농막_현재' 하트비트 주기(초): 변화 없어도 최소 이 간격마다 1회
CURRENT_COOLDOWN = float(os.environ.get("GW_CURRENT_COOLDOWN", 60))     # 변화 시 업로드 최소 간격(초) — 잦은 쓰기 방지
HISTORY_INTERVAL = float(os.environ.get("GW_HISTORY_INTERVAL", 86400))  # 이력 동기화(연결) 주기: 시작 시 1회 + 하루 1회
AVG_BUCKET = float(os.environ.get("GW_AVG_BUCKET", 3600))               # 시간별 평균 집계 단위(초)=1시간
AVG_CHECK = 20.0                                                        # 버킷 경계 점검 간격(초)
BEACON_LOG = os.environ.get("GW_BEACON_LOG", "change").lower()          # 수신 로그: change(값 바뀔 때만, 기본)|all(반복까지 모두)|off
HUMI_DEADBAND = float(os.environ.get("GW_HUMI_DEADBAND", 1.0))          # 습도 데드밴드(%): 마지막 '변화'값 대비 이 미만이면 변화로 안 침(로그·업로드 트리거만. 평균은 전 샘플 사용)
MONITOR = os.environ.get("GW_MONITOR", "0").lower() in ("1", "true", "yes", "on")
PRESENCE_SSID = os.environ.get("GW_PRESENCE_SSID", "Ryuspot")   # 이 SSID(폰 핫스팟·들고 다니는 Wi-Fi 동글)에 붙으면 재실. 쉼표로 여러 개, 빈 문자열이면 재실 기록 끔
PRESENCE_SSIDS = {s.strip() for s in PRESENCE_SSID.split(",") if s.strip()}
PRESENCE_ABSENT_MIN = float(os.environ.get("GW_PRESENCE_ABSENT_MIN", 240))  # 동파 명령 없이 핫스팟만 사라진 경우 이 분이 지나면 출발(추정)로 기록   # 모니터(읽기전용): 수신 로그만, 서버 업로드·센서 연결 없음
SCAN_TIMEOUT = 15.0
IDLE_TIMEOUT = 10.0
OVERLAP = 2
HIST_SYNC_BUDGET = 180.0        # 한 센서 이력 동기화(이어받기 포함) 총 제한시간(초) — 약한 링크에서 무한루프 방지
HIST_STALE_MAX = 3              # 연속 '무진전' 라운드 한도 — 이 이상이면 부분 저장 후 중단(기존 재시도 라운드가 다음에 재접속)
HISTORY_RETRY_ROUNDS = 3        # 이력 연결 실패 시 재시도 라운드 수(하루 간격이라 실패가 비쌈)
HISTORY_RETRY_BACKOFF = 120.0   # 실패 센서 재시도 간 대기(초)


# ── 시간가중 평균(passive 샘플 → 버킷 평균) ─────────────
class TWAvg:
    """한 버킷(예: 1시간) 동안 '값×지속시간'을 누적해 시간가중 평균을 낸다.
    on-change 방송이라 값이 바뀔 때까지 같은 값이 유지되므로, 단순평균보다 정확."""
    __slots__ = ("val", "t", "wsum", "secs", "touched")

    def __init__(self):
        self.val = None; self.t = None; self.wsum = 0.0; self.secs = 0.0; self.touched = False

    def update(self, val, now):
        if self.val is not None and self.t is not None and now > self.t:
            self.wsum += self.val * (now - self.t); self.secs += now - self.t
        self.val = val; self.t = now; self.touched = True

    def flush(self, bucket_end):
        """버킷 끝까지 마지막 값을 누적하고 평균 반환 후 리셋(값은 다음 버킷으로 이월)."""
        if self.val is not None and self.t is not None and bucket_end > self.t:
            self.wsum += self.val * (bucket_end - self.t); self.secs += bucket_end - self.t
            self.t = bucket_end
        avg = (self.wsum / self.secs) if (self.secs > 0 and self.touched) else None
        self.wsum = 0.0; self.secs = 0.0; self.touched = False
        return avg

# ── GATT ───────────────────────────────────────────────
FE95 = "0000fe95-0000-1000-8000-00805f9b34fb"
SERVICE = "ebe0ccb0-7a0a-4b0c-8a1a-6ff2997da3a6"
C_TIME = "ebe0ccb7-7a0a-4b0c-8a1a-6ff2997da3a6"
C_LATEST = "ebe0ccbb-7a0a-4b0c-8a1a-6ff2997da3a6"
C_INDEX = "ebe0ccba-7a0a-4b0c-8a1a-6ff2997da3a6"
C_HIST = "ebe0ccbc-7a0a-4b0c-8a1a-6ff2997da3a6"


_mid_dots = False   # 점(.)이 이어지는 줄이 진행 중인지


def log(msg):
    """일반 로그 — 진행 중인 '점 줄'이 있으면 먼저 개행으로 닫는다."""
    global _mid_dots
    pre = "\n" if _mid_dots else ""
    _mid_dots = False
    print(f"{pre}[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def log_open(msg):
    """'점 줄' 시작: 타임스탬프+메시지를 개행 없이 출력(뒤에 점이 이어붙음)."""
    global _mid_dots
    pre = "\n" if _mid_dots else ""
    print(f"{pre}[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", end="", flush=True)
    _mid_dots = True


def mark(ch):
    """진행 중인 수신 줄에 표식 한 글자 추가(센서 번호: 바닥0 · 1층1 · 다락2)."""
    global _mid_dots
    print(ch, end="", flush=True)
    _mid_dots = True


def load_cfg():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f)


# ── 비콘 복호화(현재값) ─────────────────────────────────
def decrypt_mibeacon(sd, key):
    if len(sd) < 15:
        return None
    frctrl = int.from_bytes(sd[0:2], "little")
    if not (frctrl & 0x08):
        return None
    i = 5
    if frctrl & 0x10:
        i += 6
    if frctrl & 0x20:
        cap = sd[i]; i += 1
        if cap & 0x20:
            i += 2
    nonce = bytes(sd[5:11]) + bytes(sd[2:5]) + bytes(sd[-7:-4])
    ct = bytes(sd[i:-7])
    if not ct:
        return None
    try:
        return AESCCM(key, tag_length=4).decrypt(nonce, ct + bytes(sd[-4:]), b"\x11")
    except Exception:
        return None


def parse_objects(pt):
    out = {}
    idx = 0
    while idx + 3 <= len(pt):
        oid = int.from_bytes(pt[idx:idx + 2], "little")
        ln = pt[idx + 2]
        val = pt[idx + 3:idx + 3 + ln]
        if len(val) < ln:
            break
        if oid == 0x1004 and ln == 2:
            out["temp"] = struct.unpack("<h", val)[0] / 10
        elif oid == 0x1006 and ln == 2:
            out["humi"] = struct.unpack("<H", val)[0] / 10
        elif oid == 0x100D and ln == 4:
            t, h = struct.unpack("<hH", val); out["temp"] = t / 10; out["humi"] = h / 10
        elif oid == 0x100A and ln == 1:
            out["batt"] = val[0]
        idx += 3 + ln
    return out


# ── 업로드/조회(Apps Script) ────────────────────────────
def _post(payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(WEBAPP_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def net_info():
    """현재 wlan 연결의 SSID와 IP (현재 탭 '갱신시각' 옆에 표시용). 실패 시 빈 문자열."""
    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    ssid = ""
    try:
        # 활성 연결명(스캔 캐시와 무관하게 항상 확실) → 그 연결의 SSID
        out = subprocess.run(["nmcli", "-g", "GENERAL.STATE,GENERAL.CONNECTION", "device", "show", "wlan0"],
                             capture_output=True, text=True, timeout=4).stdout.splitlines()
        state = out[0].strip() if out else ""
        conn = out[1].strip() if len(out) > 1 else ""
        # 실제 연결(100)일 때만. 핫스팟이 꺼지면 NM이 같은 연결로 계속 재시도(activating)하는데,
        # 그때 연결명만 보면 'Ryuspot에 붙어 있다'고 오인해 재실(도착·4시간 부재 출발) 판단이 틀어진다(11-15 발견).
        if state.startswith("100") and conn and conn != "--":
            ssid = subprocess.run(["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", conn],
                                  capture_output=True, text=True, timeout=4).stdout.strip() or conn
    except Exception:
        pass
    return {"ssid": ssid, "ip": ip}


def post_current(readings, net=None):
    payload = {"secret": SECRET, "mode": "current", "readings": readings}
    if net:
        payload.update(net)   # ssid, ip
    return _post(payload)


def post_avg(readings):
    return _post({"secret": SECRET, "mode": "avg", "readings": readings})


def post_hist(readings):
    return _post({"secret": SECRET, "mode": "hist", "readings": readings})


def post_batt(readings):
    return _post({"secret": SECRET, "mode": "batt", "readings": readings})


def post_presence(events):
    return _post({"secret": SECRET, "mode": "presence", "events": events})


# ── store-and-forward 로컬 큐 (오프라인/재부팅/정전에도 무손실) ──
# 농막은 인터넷이 방문 때만(폰 테더링). 모든 데이터를 로컬 SQLite에 영구 저장해 두고,
# 인터넷이 있을 때만 시트로 보낸다(센서엔 다시 안 묻는다).
#  - avg_q : passive 시간평균 → '농막_평균'
#  - hist_q: 시간별 min/max → '농막_시간별'. src 'p'(passive 근사)|'s'(센서 authoritative).
#            authoritative('s')가 오면 같은 시간의 passive('p') 값을 덮어쓴다(정확값 교정).
def q_connect():
    db = sqlite3.connect(QUEUE_DB)
    db.execute("CREATE TABLE IF NOT EXISTS avg_q ("
               "time_ms INTEGER, sensor TEXT, temp REAL, hum REAL, sent INTEGER DEFAULT 0, "
               "PRIMARY KEY(time_ms, sensor))")
    db.execute("CREATE TABLE IF NOT EXISTS hist_q ("
               "time_ms INTEGER, sensor TEXT, maxT REAL, minT REAL, maxH REAL, minH REAL, "
               "src TEXT, sent INTEGER DEFAULT 0, PRIMARY KEY(time_ms, sensor))")
    db.execute("CREATE TABLE IF NOT EXISTS pres_q (time_ms INTEGER, kind TEXT, note TEXT, sent INTEGER DEFAULT 0, PRIMARY KEY(time_ms, kind))")  # 재실 도착/출발 이벤트
    db.execute("CREATE TABLE IF NOT EXISTS batt_q ("    # 배터리 이력(수명 추세·예상 소진일용)
               "time_ms INTEGER, sensor TEXT, volt REAL, pct INTEGER, sent INTEGER DEFAULT 0, "
               "PRIMARY KEY(time_ms, sensor))")
    db.commit()
    return db


def q_store_avg(db, batch):
    for r in batch:
        db.execute("INSERT OR IGNORE INTO avg_q(time_ms, sensor, temp, hum) VALUES(?,?,?,?)",
                   (int(r["time_ms"]), r["sensor"], r.get("temp"), r.get("hum")))
    db.commit()


def q_store_batt(db, batch):
    for r in batch:
        db.execute("INSERT OR IGNORE INTO batt_q(time_ms, sensor, volt, pct) VALUES(?,?,?,?)",
                   (int(r["time_ms"]), r["sensor"], r.get("volt"), r.get("pct")))
    db.commit()


def q_store_hist(db, rows, src):
    # 's'(센서 authoritative): 기존(=passive) 행을 덮어쓰고 재전송 표시. 'p'(passive): 없을 때만 넣음.
    sql = ("INSERT OR REPLACE" if src == "s" else "INSERT OR IGNORE") + \
          " INTO hist_q(time_ms, sensor, maxT, minT, maxH, minH, src, sent) VALUES(?,?,?,?,?,?,?,0)"
    for r in rows:
        db.execute(sql, (int(r["time_ms"]), r["sensor"], r.get("maxT"), r.get("minT"),
                         r.get("maxH"), r.get("minH"), src))
    db.commit()


def q_last_sensor_ms(db, sensor):
    row = db.execute("SELECT MAX(time_ms) FROM hist_q WHERE sensor=? AND src='s'", (sensor,)).fetchone()
    return row[0] if row and row[0] is not None else None


def q_pending(db, table):
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE sent=0").fetchone()[0]


def online(timeout=3):
    # 시트 호스트에 빠르게 연결 시도 → 오프라인이면 즉시 False(긴 POST 타임아웃 회피).
    import socket
    try:
        socket.create_connection(("script.google.com", 443), timeout=timeout).close()
        return True
    except Exception:
        return False


def q_drain(db, chunk=300):
    """온라인일 때만 avg_q·hist_q 미전송분을 시트로 보낸다. 오프라인/실패면 로컬에 남겨둠."""
    if not online():
        return
    while True:   # 1) 평균 → 농막_평균
        rows = db.execute("SELECT time_ms, sensor, temp, hum FROM avg_q WHERE sent=0 "
                          "ORDER BY time_ms LIMIT ?", (chunk,)).fetchall()
        if not rows:
            break
        readings = [dict({"sensor": s, "time_ms": t},
                         **({"temp": tp} if tp is not None else {}),
                         **({"hum": h} if h is not None else {})) for t, s, tp, h in rows]
        try:
            res = post_avg(readings)
        except Exception as e:
            log(f"[평균] 업로드 오류(로컬 보관): {e}"); return
        if res.get("mode") != "avg":
            log("[평균] ⚠ Code.gs 재배포 필요(mode:avg) — 로컬 보관"); break
        db.executemany("UPDATE avg_q SET sent=1 WHERE time_ms=? AND sensor=?", [(t, s) for t, s, _, _ in rows])
        db.commit()
        log(f"[평균] 전송 {len(rows)} (남은대기 {q_pending(db, 'avg_q')})")
        if len(rows) < chunk:
            break
    while True:   # 2) min/max → 농막_시간별 (upsert)
        rows = db.execute("SELECT time_ms, sensor, maxT, minT, maxH, minH FROM hist_q WHERE sent=0 "
                          "ORDER BY time_ms LIMIT ?", (chunk,)).fetchall()
        if not rows:
            break
        readings = [{"sensor": s, "time_ms": t, "maxT": mxT, "minT": mnT, "maxH": mxH, "minH": mnH}
                    for t, s, mxT, mnT, mxH, mnH in rows]
        try:
            res = post_hist(readings)
        except Exception as e:
            log(f"[이력] 업로드 오류(로컬 보관): {e}"); return
        if res.get("mode") != "hist":
            log("[이력] ⚠ Code.gs 재배포 필요(mode:hist) — 로컬 보관"); break
        db.executemany("UPDATE hist_q SET sent=1 WHERE time_ms=? AND sensor=?", [(t, s) for t, s, *_ in rows])
        db.commit()
        log(f"[이력] 전송 {len(rows)} (추가 {res.get('added')}/갱신 {res.get('updated')}, 남은대기 {q_pending(db, 'hist_q')})")
        if len(rows) < chunk:
            break
    while True:   # 3) 배터리 → 사이트_배터리
        rows = db.execute("SELECT time_ms, sensor, volt, pct FROM batt_q WHERE sent=0 "
                          "ORDER BY time_ms LIMIT ?", (chunk,)).fetchall()
        if not rows:
            break
        readings = [{"sensor": s, "time_ms": t, "volt": v, "pct": p} for t, s, v, p in rows]
        try:
            res = post_batt(readings)
        except Exception as e:
            log(f"[배터리] 업로드 오류(로컬 보관): {e}"); return
        if res.get("mode") != "batt":
            log("[배터리] ⚠ Code.gs 재배포 필요(mode:batt) — 로컬 보관"); break
        db.executemany("UPDATE batt_q SET sent=1 WHERE time_ms=? AND sensor=?", [(t, s) for t, s, _, _ in rows])
        db.commit()
        log(f"[배터리] 전송 {len(rows)} (남은대기 {q_pending(db, 'batt_q')})")
        if len(rows) < chunk:
            break


def get_sheet_last():
    # 실패(오프라인 등)하면 예외를 던진다 → history_syncer가 온라인 판별에 사용.
    with urllib.request.urlopen(WEBAPP_URL, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    import datetime
    out = {}
    for label, info in (data.get("bySensor") or {}).items():
        last = info.get("last")
        if not last:
            continue
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                out[label] = datetime.datetime.strptime(last, fmt).replace(
                    tzinfo=datetime.timezone.utc).timestamp() * 1000
                break
            except ValueError:
                pass
    return out


# ── 이력 동기화(연결) ───────────────────────────────────
def decode_record(b):
    idx, ts, maxt, maxh, mint, minh = struct.unpack_from("<IIhBhB", b, 0)
    return {"idx": idx, "ts": ts, "maxT": maxt / 10, "maxH": maxh, "minT": mint / 10, "minH": minh}


def iso_hour(ms):
    import datetime
    return datetime.datetime.utcfromtimestamp(ms / 1000).strftime("%Y-%m-%dT%H:%M:%S.000Z")


async def sync_history_one(mac, last_ms):
    # 센서 연결 → authoritative 시간별 min/max 레코드를 '.db 기준 증분'으로 가져온다.
    # last_ms = .db에 이미 있는 마지막 authoritative 시각(없으면 None → 전체).
    # 반환: (rows, meta). meta={first,last,target,missing,exit} — 로깅/재시도 판단용.
    # ★ 대용량·약한 링크에서 BLE 알림이 중간에 유실되면 조용히 잘리던 문제 →
    #   받은 idx 집합과 목표(latest.idx)를 비교해 '구멍'이 남으면 그 지점부터 다시 요청,
    #   전부 채우거나(완료) 연속 무진전/시간초과로 포기(중단)할 때까지 이어받는다.
    dev = await BleakScanner.find_device_by_address(mac, timeout=SCAN_TIMEOUT)
    if dev is None:
        raise RuntimeError("스캔 실패(못 찾음)")
    loop = asyncio.get_event_loop()
    async with BleakClient(dev, services=[SERVICE]) as client:
        counter_s = struct.unpack_from("<I", await client.read_gatt_char(C_TIME), 0)[0]
        now_ms = time.time() * 1000
        latest = decode_record(await client.read_gatt_char(C_LATEST))
        target = latest["idx"]

        start_idx = 0
        if last_ms:
            idx_of_last = (counter_s - (now_ms - last_ms) / 1000) / 3600 - 1
            start_idx = max(0, round(idx_of_last) - OVERLAP)
        start_idx = min(start_idx, target + 1)
        if start_idx > target:
            return [], {"first": None, "last": None, "target": target,
                        "missing": 0, "exit": "최신"}   # 새 레코드 없음

        got = {}                       # idx -> record (중복 자동 제거)
        exit_reason = "완료"
        stale_rounds = 0               # 연속 '한 개도 못 받은' 라운드
        deadline = loop.time() + HIST_SYNC_BUDGET
        req_from = start_idx

        def remaining():
            # 실제 받은 범위 안의 구멍만 센다(버퍼에서 밀려난 start_idx 미만은 추적 안 함).
            lo = min(got) if got else start_idx
            return [i for i in range(lo, target + 1) if i not in got]

        while True:
            prev = len(got)
            await client.write_gatt_char(C_INDEX, struct.pack("<I", req_from), response=True)
            done = asyncio.Event()
            st = {"idle": None}

            def kick():
                if st["idle"]:
                    st["idle"].cancel()
                st["idle"] = loop.call_later(IDLE_TIMEOUT, done.set)

            def on_hist(_s, data):
                if len(data) >= 14:
                    r = decode_record(data)
                    got[r["idx"]] = r
                    if r["idx"] >= target:
                        done.set()
                    else:
                        kick()

            kick()
            await client.start_notify(C_HIST, on_hist)
            await done.wait()
            await client.stop_notify(C_HIST)
            if st["idle"]:
                st["idle"].cancel()

            miss = remaining()
            if not miss:
                break
            stale_rounds = stale_rounds + 1 if len(got) == prev else 0
            if stale_rounds >= HIST_STALE_MAX:
                exit_reason = "중단"; break
            if loop.time() > deadline:
                exit_reason = "시간초과"; break
            req_from = miss[0]         # 가장 앞 구멍부터 다시(목표까지 재스트림, 중복은 자동 제거)

    records = [got[i] for i in sorted(got)]
    rows = []
    for r in records:
        hour_ms = round((now_ms - (counter_s - r["ts"]) * 1000) / 3600000) * 3600000
        rows.append({"time_ms": hour_ms, "maxT": r["maxT"], "minT": r["minT"],
                     "maxH": r["maxH"], "minH": r["minH"], "idx": r["idx"]})
    rows.sort(key=lambda x: x["idx"])
    meta = {"first": records[0]["idx"] if records else None,
            "last": records[-1]["idx"] if records else None,
            "target": target, "missing": len(remaining()), "exit": exit_reason}
    return rows, meta


# ── 메인 루프 ───────────────────────────────────────────
UNATTENDED_INTERVAL = float(os.environ.get("GW_UNATTENDED_INTERVAL", 600))  # 무인(동파 모드) 업로드 최소 간격(초) — LTE 절약
UNATTENDED_JUMP_C = 0.5     # 무인이어도 마지막 업로드보다 이만큼 바뀐 센서가 있으면 즉시
UNATTENDED_LOW_C = 6.0      # 무인이어도 어느 센서든 이 이하(동파 근접)면 즉시


def _heater_mode():
    try:
        with open(HEATER_STATE) as f:
            return json.load(f).get("mode")
    except Exception:
        return None


MODE_KO = {"comfort": "🔥 난방", "sleep": "🌙 취침", "frost": "❄ 동파 방지"}
SRC_KO = {"arrival": "도착 예열", "preheat": "도착 예열", "backstop": "백스톱 자동 복귀", "noshow": "미도착 자동 복귀"}


def rate_text(r):
    """(순수) 1층 시간당 변화 문구 — heater/temp_rate.fmt_rate와 같은 형식."""
    if abs(r) < 0.05:
        return "±0.0°C/h"
    return ("+%.1f" % r if r > 0 else "−%.1f" % abs(r)) + "°C/h"


def fan_text(fs, now, stale_s=600):
    """'선풍기 ON' / '선풍기 OFF(수동)' / '선풍기 ?' (순수). fs = fan_status.json."""
    if not fs or fs.get("on") is None:
        return None
    try:
        age = now - time.mktime(time.strptime(fs["updated"], "%Y-%m-%d %H:%M:%S"))
    except Exception:
        age = 0
    if age > stale_s:
        return "선풍기 ?"
    if fs["on"] and fs.get("idle"):
        return "선풍기 ON(버튼 꺼짐)"
    return "선풍기 %s%s" % ("ON" if fs["on"] else "OFF", "(수동)" if str(fs.get("why", "")).startswith("수동") else "")


def heater_row(st, hs, backstop_h, now, fan=None, rate=None):
    """'농막_현재'에 올릴 히터 행(순수) — 대시보드 '지금 모드·다음 예약·백스톱'이 이 행을 읽는다.
    temp=모드 문구, hum=릴레이, volt=도착 예약. 시간별 요약(1시간 늦음)·시트 명령 탭(텔레그램 명령 빠짐) 대신."""
    if not st or not st.get("mode"):
        return None
    hm = lambda t: time.strftime("%m-%d %H:%M", time.localtime(t))
    m = st["mode"]
    txt = "%s %g/%g" % (MODE_KO.get(m, m), st.get("on", 0), st.get("off", 0))
    if st.get("since"):
        txt += " · %s부터" % hm(st["since"])
    if st.get("source") in SRC_KO:
        txt += " (%s)" % SRC_KO[st["source"]]
    if m in ("comfort", "sleep") and st.get("source") == "cmd" and st.get("last_cmd_ts") and backstop_h:
        txt += " · 백스톱 %s" % hm(st["last_cmd_ts"] + backstop_h * 3600)
    hs = hs or {}
    if hs.get("relay"):
        relay = "ON %.0fW" % (hs.get("watt") or hs.get("stage_w") or 0)
    else:
        relay = "OFF"
    arr = st.get("arrival") or {}
    res = ""
    if arr.get("ts"):
        res = "%s %s°C" % (hm(arr["ts"]), arr.get("target", "?"))
        est, pred = hs.get("arrival_start_est"), hs.get("arrival_start_pred")
        if st.get("source") == "arrival" and m == "comfort" and st.get("since"):   # 예열이 이미 시작됨(12-20: '예상 시작 09:52'로 보이던 것)
            res += " · 예열 중(%s 시작)" % hm(st["since"])
        elif est:                     # 켜는 기준(제어기 매분 계산)을 먼저, 보수 예고는 15분 넘게 다를 때만(12-20)
            res += " · 예상 시작 %s" % (hm(est) if est > now else "곧")
            if pred and abs(pred - est) >= 900:
                res += " (보수 예고 %s)" % (hm(pred) if pred > now + 60 else "지금")
        elif pred:
            res += " · 예상 시작 %s" % hm(pred)
    ft = fan_text(fan, now)
    if ft:
        relay += " · " + ft
    if rate is not None:                       # 1층 변화율(사용자 12-26) — 문자열이면 그대로(temp_rate.fmt_info)
        relay += " · 1층 %s" % (rate if isinstance(rate, str) else rate_text(rate))
    return {"sensor": "히터", "temp": txt, "hum": relay, "volt": res, "time_ms": int(now * 1000)}


def qingping_row(q, now, max_age_s=1800):
    """'농막_현재' Qingping 행(순수): temp·hum은 Qingping 온습도, volt 칸 = CO2 ppm. 30분 넘게 오래되면 None."""
    if not q or q.get("co2") is None or now - q.get("ts", 0) > max_age_s:
        return None
    return {"sensor": "CO2(Qingping)", "temp": q.get("temp"), "hum": q.get("hum"), "volt": q.get("co2"),
            "time_ms": int(q["ts"] * 1000)}


def _qingping_row_now():
    try:
        q = json.load(open(os.path.join(os.path.dirname(HEATER_STATE), "qingping_latest.json")))
    except Exception:
        return None
    return qingping_row(q, time.time())


def _heater_row_now():
    d = os.path.dirname(HEATER_STATE)
    try:
        st = json.load(open(HEATER_STATE))
    except Exception:
        return None
    try:
        hs = json.load(open(os.path.join(d, "heater_status.json")))
    except Exception:
        hs = {}
    try:
        bh = json.load(open(os.path.join(d, "heater_config.json"))).get("backstop_comfort_hours")
    except Exception:
        bh = None
    try:
        fs = json.load(open(os.path.join(d, "fan_status.json")))
    except Exception:
        fs = None
    rate = None
    try:                                   # 1층 시간당 변화(heater/temp_rate, thermal_log 최근 30분)
        import sys as _s
        _s.path.insert(0, os.path.join(d, "heater"))
        from temp_rate import floor_rate_info, fmt_info
        rate = fmt_info(floor_rate_info(path=os.path.join(d, "thermal_log.csv"), aux_path=os.path.join(d, "aux_log.csv")))
    except Exception:
        rate = None
    return heater_row(st, hs, bh, time.time(), fs, rate)


def should_post(mode, now, last_ts, last_temps, temps):
    """'농막_현재' 업로드 여부(순수). 재실(난방·취침)이면 항상(쿨다운은 호출부), 무인(동파)이면
    UNATTENDED_INTERVAL 지났거나 큰 변화·저온일 때만. temps/last_temps: {센서: °C}."""
    if mode != "frost" or not last_ts:
        return True
    if now - last_ts >= UNATTENDED_INTERVAL:
        return True
    for k, t in temps.items():
        if t is None:
            continue
        if t <= UNATTENDED_LOW_C:
            return True
        p = (last_temps or {}).get(k)
        if p is None or abs(t - p) >= UNATTENDED_JUMP_C:
            return True
    return False


async def current_uploader(cfg, latest, dirty):
    """값이 바뀌면(dirty) 즉시 '농막_현재' 업로드하되, 연속 업로드는 최소 CURRENT_COOLDOWN(기본 30s) 간격.
    변화가 없어도 CURRENT_INTERVAL(기본 10분)마다 하트비트로 1회 올려 '갱신시각'을 살려둔다."""
    last_post, last_temps = 0.0, {}
    while True:
        try:
            await asyncio.wait_for(dirty.wait(), timeout=CURRENT_INTERVAL)
        except asyncio.TimeoutError:
            pass    # 변화 없음 → 하트비트
        dirty.clear()
        now_ms = time.time() * 1000
        readings = []
        for label in cfg:
            v = latest[label]
            if "temp" in v and "humi" in v:   # 온도·습도 둘 다 모인 뒤에만 업로드
                r = {"sensor": label, "time_ms": now_ms,
                     "temp": round(v["temp"], 1), "hum": v["humi"]}
                if "batt" in v: r["volt"] = round(2.2 + 0.9 * v["batt"] / 100, 3)
                readings.append(r)
        if readings:   # 히터 제어용: 현재온도를 로컬 파일로 내보냄(인터넷 무관, 항상 최신)
            try:
                _lp = os.path.join(_HERE, "latest.json")
                # time_ms = 그 센서의 마지막 비콘 '수신' 시각(쓴 시각 아님) → 센서별 고장(배터리·전파)을
                # 히터 제어기가 stale로 잡을 수 있게. 하트비트로 옛 값에 새 시각이 찍히는 것을 막는다.
                # batt: 마지막 배터리 %도 함께 저장 → 재시작 후 되읽어 batt_q 공백 방지(순정은 수 시간에 1회만 송신)
                _new = {r["sensor"]: {"temp": r["temp"], "hum": r["hum"],
                                      "time_ms": round(latest[r["sensor"]].get("ts", now_ms / 1000) * 1000),
                                      **({"batt": latest[r["sensor"]]["batt"]}
                                         if "batt" in latest[r["sensor"]] else {})}
                        for r in readings}
                # 재시작 직후 아직 신호를 못 받은 센서는 직전 파일의 값을 '옛 수신 시각 그대로' 유지한다
                # (11-20: 게이트웨이 재시작 1분 동안 다락이 빠져 '수신 끊김' 오경보·선풍기 꺼짐). 정말 죽었으면
                # 옛 time_ms 때문에 제어기의 stale(45분) 판정으로 그대로 잡힌다.
                try:
                    with open(_lp) as _f:
                        for _k, _v in json.load(_f).items():
                            if _k in cfg and _k not in _new and isinstance(_v, dict):
                                _new[_k] = _v
                except Exception:
                    pass
                with open(_lp + ".tmp", "w") as _f:
                    json.dump(_new, _f, ensure_ascii=False)
                os.replace(_lp + ".tmp", _lp)   # 원자적 교체(제어기가 반쯤 쓴 파일을 읽지 않게)
            except Exception:
                pass
        temps_now = {r["sensor"]: r["temp"] for r in readings}
        if readings and not should_post(_heater_mode(), time.time(), last_post, last_temps, temps_now):
            await asyncio.sleep(CURRENT_COOLDOWN)   # 무인: 작은 변화는 모아 두었다가 10분마다(LTE 절약)
            continue
        if readings and await asyncio.to_thread(online):   # 오프라인이면 아예 시도 안 함(현재값은 큐 안 함)
            try:
                net = await asyncio.to_thread(net_info)
                extra = [r for r in (_heater_row_now(), _qingping_row_now()) if r]
                res = post_current(readings + extra, net)
                log(f"[현재] {res.get('updated')}개 갱신 ({net.get('ssid','')} {net.get('ip','')})")
                last_post, last_temps = time.time(), temps_now
            except Exception as e:
                log(f"[현재] 업로드 오류: {e}")
        await asyncio.sleep(CURRENT_COOLDOWN)   # 쿨다운: 이 동안의 변화는 모아서 다음 1회로


async def history_syncer(cfg, box, lock, db):
    # 하루 1회 센서 연결 → authoritative 시간별 min/max를 '.db 기준 증분'으로 .db에 저장.
    # 인터넷 유무와 무관(오프라인에도 .db엔 쌓임) → 센서는 하루 1회만 접근(배터리 절약),
    # 같은 데이터는 재fetch 안 함. 업로드는 q_drain이 온라인일 때 따로 처리.
    # ★ BlueZ: 스캔 중 연결 불가 → 연결 구간에서만 passive 스캐너 정지(lock+box).
    while True:
        # "history": false 센서(커스텀 펌웨어 등 Xiaomi 이력 GATT 없음)는 연결 시도 자체를 건너뜀
        pending = {k: v for k, v in cfg.items() if v.get("history", True)}
        for rnd in range(HISTORY_RETRY_ROUNDS):
            if not pending:
                break
            if rnd:
                log(f"[이력] 실패 {len(pending)}개 재시도 {rnd}/{HISTORY_RETRY_ROUNDS - 1} ({HISTORY_RETRY_BACKOFF:.0f}s 후)")
                await asyncio.sleep(HISTORY_RETRY_BACKOFF)   # 대기 중엔 스캐너 가동
            failed = {}
            async with lock:                                 # ← 연결 구간: 스캐너 정지
                sc = box["scanner"]
                if sc is not None:
                    try: await sc.stop()
                    except Exception: pass
                    box["scanner"] = None   # 잠금 해제 후 passive_loop가 스캐너 재시작
                for label, v in pending.items():
                    try:
                        rows, meta = await sync_history_one(v["mac"], q_last_sensor_ms(db, label))
                        for r in rows:
                            r["sensor"] = label
                        q_store_hist(db, rows, "s")          # authoritative → .db(passive 덮어씀)
                        tag = "" if meta["exit"] in ("완료", "최신") else f" ⚠{meta['exit']}"
                        log(f"[{label}] 이력: {len(rows)}개 저장 "
                            f"(idx {meta['first']}..{meta['last']}/{meta['target']}, 누락 {meta['missing']}){tag}")
                        if meta["missing"]:                  # 구멍 남음 → 다음 라운드에 이어받기
                            failed[label] = v
                    except BleakError as e:
                        log(f"[{label}] 이력 연결오류: {e}"); failed[label] = v
                    except Exception as e:
                        log(f"[{label}] 이력 오류: {e}"); failed[label] = v
                    await asyncio.sleep(1)   # 센서 간 간격
            pending = failed                                 # 잠금 해제 → 스캐너 재개
        if pending:
            log(f"[이력] 최종 실패: {list(pending)} — 다음 주기에 재시도")
        q_drain(db)   # .db → 시트 (온라인일 때만)
        await asyncio.sleep(HISTORY_INTERVAL)


async def hourly_flusher(cfg, avg_state, latest, db):
    """매 정시: passive로 모은 시간가중 avg + 시간별 min/max를 .db에 '영구 저장'.
    - avg  → avg_q(→농막_평균),  min/max → hist_q src='p'(→농막_시간별, authoritative가 덮어씀)
    - 진행 중이던 첫 버킷은 부분이라 제외. db=None(모니터/테스트)이면 로그만.
    - 저장 후 온라인이면 드레인(업로드). 크래시·정전에도 직전 완료 시간까지 .db에 안전(유실 ≤1h)."""
    start_ts = time.time()
    last_bucket = int(start_ts // AVG_BUCKET)
    can_store = db is not None
    if not can_store:
        why = "모니터 모드" if MONITOR else f"버킷 {AVG_BUCKET:.0f}s < 1h"
        log(f"[정시] {why} → 로그만(저장/업로드 안 함)")
    else:
        na, nh = q_pending(db, "avg_q"), q_pending(db, "hist_q")
        if na or nh:
            log(f"[큐] 로컬 대기 avg {na} / hist {nh} — 업로드 시도(오프라인 동안 쌓인 분)")
        q_drain(db)   # 시작 시: 지난 실행/오프라인 동안 밀린 것 먼저
    while True:
        await asyncio.sleep(AVG_CHECK)
        b = int(time.time() // AVG_BUCKET)
        if b <= last_bucket:
            continue
        bucket_end = b * AVG_BUCKET
        full = (last_bucket * AVG_BUCKET) >= start_ts   # 버킷 전체를 관측했는가(부분 버킷 제외)
        t_ms = last_bucket * AVG_BUCKET * 1000
        avg_batch, hist_batch, batt_batch, parts = [], [], [], []
        for label in cfg:
            st = avg_state[label]
            at = st["temp"].flush(bucket_end)
            ah = st["humi"].flush(bucket_end)
            tmin, tmax, hmin, hmax = st["tmin"], st["tmax"], st["hmin"], st["hmax"]
            st["tmin"] = st["tmax"] = st["hmin"] = st["hmax"] = None   # 다음 버킷 위해 리셋
            if not full:
                continue
            if at is not None or ah is not None:
                r = {"sensor": label, "time_ms": t_ms}
                if at is not None: r["temp"] = round(at, 1)
                if ah is not None: r["hum"] = round(ah, 1)
                avg_batch.append(r)
            if tmin is not None or hmin is not None:
                # passive 라벨 t_ms = 관측 시작 정시(예: 09:00 = 09~10시).
                # 센서 authoritative 라벨(sync_history_one)과 같은 정시여야 덮어쓰기(교정)가 맞물린다.
                # 농막 현장 첫 sync 때 09:00 등 급변 시간의 min/max를 read-only로 덤프해 offset 확인할 것
                # (offset +1로 밝혀지면 아래 t_ms 에만 +AVG_BUCKET*1000 추가. sync_history_one은 건드리지 말 것
                #  — 농막_시간별/최근5일/비교가 그 라벨 규약에 묶여 있음).
                hist_batch.append({"sensor": label, "time_ms": t_ms,
                                   "maxT": tmax, "minT": tmin, "maxH": hmax, "minH": hmin})
                parts.append(f"{label} {tmin if tmin is not None else '-'}~{tmax if tmax is not None else '-'}℃")
            b_pct = latest.get(label, {}).get("batt")
            if b_pct is not None:   # 배터리 수명 추세용(매시간 1점)
                batt_batch.append({"sensor": label, "time_ms": t_ms,
                                   "volt": round(2.2 + 0.9 * b_pct / 100, 3), "pct": b_pct})
        last_bucket = b
        if avg_batch or hist_batch:
            hhmm = time.strftime("%H:%M", time.localtime(t_ms / 1000))
            log(f"[정시] {hhmm}  avg {len(avg_batch)}센서 · 범위 {'  '.join(parts)}")
        if not can_store:
            continue
        q_store_avg(db, avg_batch)
        q_store_hist(db, hist_batch, "p")   # passive 근사 min/max (authoritative 없을 때만 들어감)
        q_store_batt(db, batt_batch)
        q_drain(db)


async def passive_loop(cfg, latest, avg_state, dirty, box, lock):
    by_mac = {v["mac"].upper(): (label, bytes.fromhex(v["key"])) for label, v in cfg.items()}
    loop = asyncio.get_running_loop()   # 콜백이 다른 스레드(WinRT)일 수 있어 threadsafe 로 깨움
    sig = {label: {} for label in cfg}  # 마지막으로 '변화'로 인정된 값(데드밴드 기준점)
    order = [l for l in ("바닥외부", "내부1층", "다락") if l in cfg]
    order += [l for l in cfg if l not in order]   # 로그 표시 순서(바닥·1층·다락)
    last_cnt = {}                        # 센서별 마지막 프레임 카운터(sd[4]) — 중복 전송 판별
    dstate = {"line": None, "dots": 0}   # 점 누적용(값 그대로인 고유 비콘마다 점 1개)

    def snap(changed, td, hd):
        """온도3 | 습도3 스냅샷(순서 바닥·1층·다락, 바뀐 센서만 괄호에 증분)."""
        temps, humis = [], []
        for L in order:
            v = latest[L]
            t, h = v.get("temp"), v.get("humi")
            ts = f"{t:.1f}" if t is not None else "-"
            hs = f"{round(h)}" if h is not None else "-"
            if L == changed:
                if td is not None: ts += f"({td:+.1f})"
                if hd is not None: hs += f"({hd:+.1f})"
            temps.append(ts); humis.append(hs)
        return f"[수신] {' '.join(temps)} | {' '.join(humis)}"

    def cb(dev, adv):
        mac = (dev.address or "").upper()
        if mac not in by_mac:
            return
        sd = adv.service_data.get(FE95)
        if not sd or len(sd) < 5:
            return
        label, key = by_mac[mac]
        cnt = sd[4]                       # 프레임 카운터(광고 이벤트마다 +1)
        if last_cnt.get(label) == cnt:    # 같은 counter = 일부러 반복 전송 → 무시
            return
        last_cnt[label] = cnt
        pt = decrypt_mibeacon(sd, key)
        if pt is None:
            return
        vals = parse_objects(pt)
        # pvvx 재부팅 첫 순환 아티팩트: 습도 0%·배터리 0% 객체는 버림(시트 minH=0·batt 0 오염 방지)
        for _k in ("humi", "batt"):
            if vals and vals.get(_k) == 0:
                vals.pop(_k)
        if not vals:
            return
        now = time.time()
        prev = latest[label]
        st = avg_state[label]
        is_change = False
        temp_d = humi_d = None   # 이번 비콘에서 바뀐 값의 증분(바뀐 센서만 표시)
        if "temp" in vals:
            t = vals["temp"]
            st["temp"].update(t, now)                                     # 평균(시간가중)
            st["tmin"] = t if st["tmin"] is None else min(st["tmin"], t)  # passive min/max
            st["tmax"] = t if st["tmax"] is None else max(st["tmax"], t)
            if "temp" not in prev or t != prev["temp"]:
                temp_d = (t - prev["temp"]) if "temp" in prev else 0.0
                is_change = True
        if "humi" in vals:
            h = vals["humi"]
            st["humi"].update(h, now)   # 평균은 모든 샘플 사용(데드밴드 무관)
            st["hmin"] = h if st["hmin"] is None else min(st["hmin"], h)
            st["hmax"] = h if st["hmax"] is None else max(st["hmax"], h)
            base = sig[label].get("humi")
            if base is None or abs(h - base) >= HUMI_DEADBAND:
                humi_d = (h - base) if base is not None else 0.0
                is_change = True
                sig[label]["humi"] = h
        vals["ts"] = now
        prev.update(vals)
        if is_change:
            loop.call_soon_threadsafe(dirty.set)   # 변화 → '농막_현재' 업로더 깨움(쿨다운은 업로더가 관리)
        if BEACON_LOG == "off":
            return
        if BEACON_LOG == "all":            # 모든 고유 비콘을 전체값 한 줄로
            log(snap(label, temp_d, humi_d))
            return
        # 기본(change): 값이 바뀌면 새 줄, 고유 비콘마다 '수신 센서 번호'(바닥0·1층1·다락2) 추가
        mk = str(order.index(label))
        if is_change or dstate["line"] is None:
            dstate["line"] = snap(label, temp_d, humi_d)
            dstate["dots"] = 1
            log_open(f'{dstate["line"]} ')   # 개행 없이 줄 시작
            mark(mk)                          # 이 비콘 = 센서 번호 1개
        else:
            dstate["dots"] += 1
            # 다른 로그([현재]·[이력] 등)에 끊겼거나 60자 넘으면 [수신] 줄을 다시 찍어 맥락 유지
            if (not _mid_dots) or dstate["dots"] % 60 == 0:
                log_open(f'{dstate["line"]} ')
            mark(mk)

    while True:  # 스캐너가 죽거나, 이력 sync로 일시정지되면 재시작
        try:
            async with lock:                 # 이력 sync와 같은 lock으로 스캔/연결 배타
                scanner = BleakScanner(detection_callback=cb)
                await scanner.start()
                box["scanner"] = scanner
            log("[passive] 비콘 수신 시작")
            while box["scanner"] is not None:   # 이력 sync가 None으로 바꾸면 빠져나와 재시작
                await asyncio.sleep(2)
        except Exception as e:
            log(f"[passive] 스캐너 오류, 10초 후 재시작: {e}")
            async with lock:
                sc = box["scanner"]
                if sc is not None:
                    try: await sc.stop()
                    except Exception: pass
                    box["scanner"] = None
            await asyncio.sleep(10)


PRESENCE_STATE = os.path.join(_HERE, "presence_state.json")
HEATER_STATE = os.path.join(_HERE, "heater_state.json")


def _pres_note(latest, mode):
    t1 = latest.get("내부1층", {}).get("temp"); to = latest.get("바닥외부", {}).get("temp")
    lab = {"comfort": "난방", "sleep": "취침", "frost": "동파"}.get(mode, mode or "")
    parts = ["자동기록"]
    if t1 is not None: parts.append("1층 %s℃" % t1)
    if to is not None: parts.append("외기 %s℃" % to)
    if lab: parts.append("모드 %s" % lab)
    return " · ".join(parts)


def _pres_send(db):
    rows = db.execute("SELECT time_ms, kind, note FROM pres_q WHERE sent=0 ORDER BY time_ms").fetchall()
    if not rows or not online(): return
    try:
        res = post_presence([{"time_ms": t, "kind": k, "note": n} for t, k, n in rows])
        if res.get("mode") != "presence":
            log("[재실] ⚠ Code.gs 재배포 필요(mode:presence) — 로컬 보관"); return
        db.executemany("UPDATE pres_q SET sent=1 WHERE time_ms=? AND kind=?", [(t, k) for t, k, _ in rows]); db.commit()
        log("[재실] 전송 %d (%s)" % (len(rows), ", ".join("%s %s" % (k, time.strftime("%m-%d %H:%M", time.localtime(t / 1000))) for t, k, _ in rows)))
    except Exception as e:
        log("[재실] 업로드 오류(로컬 보관): %s" % e)


async def presence_task(latest, db):
    """재실 자동기록. 도착 = 폰 핫스팟(PRESENCE_SSID) 등장 또는 난방/취침 명령.
       출발 = 동파 명령(명령 시각으로 기록). 동파 명령 없이 핫스팟만 PRESENCE_ABSENT_MIN 이상 사라지면 마지막 접속 시각으로 출발(추정).
       출발 뒤 핫스팟이 아직 켜져 있어도(짐 싸는 동안) 재도착으로 기록하지 않는다 — 핫스팟이 한 번 사라진 뒤의 등장만 도착(await_absence).
       검증: 저널의 핫스팟 업로드 구간이 수동 재실기록(11-01 13:00~11-02 08:57, 11-06 19:25~)과 분 단위로 일치."""
    if not PRESENCE_SSID or db is None: return
    st = {"present": False, "since_ms": 0, "last_seen_ms": 0, "last_cmd_since": 0.0, "await_absence": False}
    try: st.update(json.load(open(PRESENCE_STATE)))
    except Exception: pass
    def save():
        try:
            with open(PRESENCE_STATE, "w") as f: json.dump(st, f)
        except Exception: pass
    def queue(kind, t_ms, note):
        db.execute("INSERT OR IGNORE INTO pres_q(time_ms, kind, note) VALUES(?,?,?)", (int(t_ms), kind, note)); db.commit()
        log("[재실] %s %s — %s" % ("도착" if kind == "arrive" else "출발", time.strftime("%m-%d %H:%M", time.localtime(t_ms / 1000)), note))
    while True:
        try:
            now_ms = int(time.time() * 1000)
            ssid = (await asyncio.to_thread(net_info)).get("ssid", "")
            hotspot = (ssid in PRESENCE_SSIDS)
            hs = {}
            try: hs = json.load(open(HEATER_STATE))
            except Exception: pass
            mode, src, since = hs.get("mode"), hs.get("source"), float(hs.get("since") or 0)
            new_cmd = (src in ("cmd", "backstop")) and since > st["last_cmd_since"]
            if hotspot: st["last_seen_ms"] = now_ms
            elif st.get("await_absence"): st["await_absence"] = False; save()   # 출발 뒤 핫스팟이 실제로 사라짐 → 다음 등장은 진짜 도착
            if not st["present"]:
                # 출발(동파) 직후 핫스팟이 아직 켜져 있는 동안은 도착으로 보지 않는다(await_absence). 난방/취침 명령은 언제나 도착.
                if (hotspot and not st.get("await_absence")) or (new_cmd and mode in ("comfort", "sleep") and src == "cmd"):
                    t = now_ms if hotspot else int(since * 1000)
                    st.update(present=True, since_ms=t); queue("arrive", t, _pres_note(latest, mode)); save()
            else:
                if new_cmd and mode == "frost":
                    t = int(since * 1000) if src == "cmd" else (st["last_seen_ms"] or int(since * 1000))
                    note = _pres_note(latest, mode) + ("" if src == "cmd" else " · 추정(백스톱, 마지막 핫스팟 접속 시각)")
                    st.update(present=False, await_absence=True); queue("depart", t, note); save()
                elif (not hotspot) and st["last_seen_ms"] and now_ms - st["last_seen_ms"] > PRESENCE_ABSENT_MIN * 60000 and mode == "frost":
                    st.update(present=False, await_absence=False); queue("depart", st["last_seen_ms"], _pres_note(latest, mode) + " · 추정(핫스팟 소실)"); save()
            if new_cmd: st["last_cmd_since"] = since; save()
            _pres_send(db)
        except Exception as e:
            log("[재실] 오류: %s" % e)
        await asyncio.sleep(60)


async def drain_loop(db):
    # 인터넷이 중간에 생겼을 때(방문·테더링) 밀린 .db를 ~1분 내 올리기 위한 주기 드레인.
    while True:
        await asyncio.sleep(60)
        q_drain(db)


async def main():
    # 2차 인스턴스 안전장치: 대상/키/큐는 반드시 '함께' 지정(일부만 주면 농막으로 오업로드 위험).
    _site_env = [os.environ.get("GW_WEBAPP_URL"), os.environ.get("GW_KEYS_FILE"), os.environ.get("GW_QUEUE_DB")]
    if any(_site_env) and not all(_site_env):
        log("[중단] GW_WEBAPP_URL·GW_KEYS_FILE·GW_QUEUE_DB 는 모두 함께 지정해야 합니다(하나라도 빠지면 중단).")
        sys.exit(2)
    if not MONITOR and SECRET in ("", "CHANGE-ME"):   # 모니터는 업로드 안 하므로 SECRET 불필요
        log("[중단] 환경변수 FARMHUT_SECRET 를 설정하세요.")
        sys.exit(2)
    log(f"대상 시트: ...{WEBAPP_URL[-14:]}  키: {os.path.basename(CFG)}  큐: {os.path.basename(QUEUE_DB)}")
    cfg = load_cfg()
    latest = {label: {} for label in cfg}
    try:   # 이전 실행이 남긴 배터리 %만 되읽기(온도·시각은 되읽지 않음 — stale 판정 보호)
        _lp = os.path.join(_HERE, "latest.json")
        for _k, _v in json.load(open(_lp)).items():
            if _k in latest and isinstance(_v, dict) and isinstance(_v.get("batt"), int):
                latest[_k]["batt"] = _v["batt"]
    except Exception:
        pass
    avg_state = {label: {"temp": TWAvg(), "humi": TWAvg(),
                         "tmin": None, "tmax": None, "hmin": None, "hmax": None} for label in cfg}
    dirty = asyncio.Event()   # 값 변화 신호(passive → current_uploader)
    scan_lock = asyncio.Lock()        # 스캔(passive)과 연결(이력)의 BlueZ 동시사용 방지
    box = {"scanner": None}           # 현재 passive 스캐너 핸들(이력 sync가 멈출 수 있게 공유)
    db = q_connect() if (not MONITOR and AVG_BUCKET >= 3600) else None   # 1h 미만/모니터는 로컬저장 안 함
    if MONITOR:
        log("모니터 모드: 수신 로그만 — 서버 업로드 없음 · 센서 연결 없음 (평균은 계산·로그만)")
        await asyncio.gather(
            passive_loop(cfg, latest, avg_state, dirty, box, scan_lock),
            hourly_flusher(cfg, avg_state, latest, db),   # db=None → 로그만
        )
    else:
        log(f"게이트웨이 시작 (현재 변화시+{CURRENT_COOLDOWN:.0f}s쿨다운/하트비트 {CURRENT_INTERVAL:.0f}s / 평균 {AVG_BUCKET:.0f}s / 이력 {HISTORY_INTERVAL:.0f}s)")
        tasks = [
            passive_loop(cfg, latest, avg_state, dirty, box, scan_lock),
            current_uploader(cfg, latest, dirty),
            hourly_flusher(cfg, avg_state, latest, db),
        ]
        if db is not None:
            tasks += [history_syncer(cfg, box, scan_lock, db), drain_loop(db), presence_task(latest, db)]
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
