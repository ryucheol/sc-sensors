#!/usr/bin/env python3
"""스마트 날씨 시계(ESP32-C2)에 240x240 그림을 올리는 스크립트 (맥·리눅스/Pi·윈도우 공용).

시계 웹 UI(/photo)에서 찾은 API:
  GET  /photo/list                      -> {"files":[{name,size,enabled}], total, used, interval}
  POST /photo/upload   (multipart "file")
  GET  /photo/delete?name=<파일명>
  GET  /photo/toggle?name=<파일명>&state=0|1   (슬라이드쇼 포함 여부)
  GET  /photo/interval?val=<초>
  GET  /theme/list,  /theme/toggle?id=<n>&state=0|1   (2 = Photo)

이 스크립트가 올리는 파일은 모두 'sc_' 접두사를 붙이고, 새 파일을 올린 뒤
이전 sc_* 파일을 지운다. 기존 사진(girl.jpg 등)은 건드리지 않는다
(--exclusive를 주면 슬라이드쇼 체크만 끈다. 파일은 지우지 않음).

플래시 마모를 막으려고 최소 간격 5분, 그림이 직전과 똑같으면 올리지 않음(--force로 둘 다 무시).
여러 컴퓨터(맥·Pi·윈도우)가 같은 시계를 갱신해도 겹치지 않도록, 이 판단은 시계에 올라가 있는
sc_ 파일 이름(sc_MMDD_HHMM_<그림해시6>.jpg)을 기준으로 한다 — 다른 컴퓨터가 4분 안에 올렸거나
같은 그림이 이미 있으면 건너뛴다. 시계가 같은 네트워크에 없으면 한 줄 남기고 조용히 끝낸다.

예:
  python3 smartclock_push.py --title "농막" --line "1층 12.3°C" --line "다락 9.8°C"
  python3 smartclock_push.py --image photo.png --exclusive
  python3 smartclock_push.py --farm farm_now.json
  python3 smartclock_push.py --farm-url        # 5분마다 (맥 launchd · Pi cron · 윈도우 작업 스케줄러)
  python3 smartclock_push.py --list
"""
import argparse, hashlib, io, json, os, re, socket, sys, time, uuid
import urllib.error
import urllib.request, urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

DEFAULT_HOST = "192.168.0.156"   # DHCP라 바뀔 수 있음 — secrets의 host나 SMARTCLOCK_HOST로 덮어씀
PREFIX = "sc_"
SIZE = 240
from farm_screen import font   # 한글 글꼴 찾기(맥/Pi 공용)
STATE = Path(__file__).with_name(".smartclock_state.json")
MIN_INTERVAL_S = 5 * 60


# ---------- HTTP ----------
def api(host, path, params=None, timeout=8):
    url = f"http://{host}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def list_files(host):
    return json.loads(api(host, "/photo/list"))


def upload(host, name, data, mime="image/jpeg"):
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"http://{host}/photo/upload", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        if r.status != 200:
            raise RuntimeError(f"upload HTTP {r.status}")


# ---------- 그림 ----------
def render_text(title, lines, bg="#101418", fg="#ffffff", accent="#ffad4d"):
    img = Image.new("RGB", (SIZE, SIZE), bg)
    d = ImageDraw.Draw(img)
    y = 18
    if title:
        d.text((SIZE // 2, y + 14), title, font=font(26), fill=accent, anchor="mm")
        y += 42
    # 줄 수에 맞춰 글자 크기 자동 조절
    n = max(len(lines), 1)
    fs = max(18, min(40, (SIZE - y - 30) // n - 6))
    for ln in lines:
        d.text((SIZE // 2, y + fs // 2 + 4), ln, font=font(fs), fill=fg, anchor="mm")
        y += fs + 8
    d.text((SIZE // 2, SIZE - 14), datetime.now().strftime("%m/%d %H:%M 갱신"),
           font=font(14, bold=False), fill="#6e7f90", anchor="mm")
    return img


def load_image(path):
    img = Image.open(path).convert("RGB")
    return ImageOps.fit(img, (SIZE, SIZE), Image.LANCZOS)   # 웹 UI처럼 가운데 정사각형 자르기


def to_jpeg(img, quality=85):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


# ---------- 온도 기록(그래프용) ----------
HIST = Path(__file__).with_name(".smartclock_hist.json")


CABIN_DASH = os.environ.get("CABIN_DASH", "http://100.119.0.27:8080").rstrip("/")   # 농막 Pi 대시보드(Tailscale)
WEATHER = Path(__file__).with_name(".smartclock_weather.json")
KMA_NOW = Path(__file__).with_name(".smartclock_kma_now.json")
WEATHER_EVERY_S = 30 * 60  # 예보는 농막 Pi에서 30분에 한 번만(한 번 17KB). 집 대시보드(home_dash)에 5분마다 물으면
                           # 그쪽 30초 미리 받기가 계속 켜져 농막 LTE를 하루 50MB 가까이 쓰므로 거치지 않는다.
GAP_S = 20 * 60            # 기록이 이보다 길게 비면 농막 Pi에서 옛 기록을 가져온다
BACKFILL_EVERY_S = 3600    # 농막 LTE 절약: 못 채운 빈 곳이 있어도 한 시간에 한 번만 시도


def has_gap(pts, now, hours=24, gap_s=GAP_S):
    """최근 hours시간 안에 gap_s보다 길게 빈 곳이 있나. pts = [[iso시각, 온도], ...] (시각순)"""
    start = now - timedelta(hours=hours)
    ts = [start] + [t for t in (datetime.fromisoformat(p[0]) for p in pts) if start < t < now] + [now]
    return any((y - x).total_seconds() > gap_s for x, y in zip(ts, ts[1:]))


def fetch_series(timeout=10):
    """농막 Pi /api/status 의 series(24시간, 5분 간격: [epoch초, 1층, 다락, 바깥, ...]) → {라벨: [[iso, 온도], ...]}"""
    with urllib.request.urlopen(CABIN_DASH + "/api/status", timeout=timeout) as r:
        series = json.loads(r.read().decode()).get("series") or []
    out = {"1층": [], "다락": [], "바깥": []}
    for row in series:
        iso = datetime.fromtimestamp(row[0]).replace(microsecond=0).isoformat()
        for label, t in zip(out, row[1:4]):
            if t is not None:
                out[label].append([iso, t])
    return out


def merge_hist(mine, old, near_s=150):
    """old 중 mine에 가까운(near_s초 안) 값이 없는 것만 끼워 넣는다."""
    have = [datetime.fromisoformat(p[0]) for p in mine]
    add = [p for p in old if all(abs((datetime.fromisoformat(p[0]) - h).total_seconds()) > near_s for h in have)]
    return sorted(mine + add)


def local_hist(d, keep_h=26, now=None, fetch=fetch_series):
    """웹앱이 시간별 기록을 안 줄 때: 5분마다 받은 현재값을 로컬에 쌓아 그래프에 쓴다.
    꺼져 있던 동안의 빈 곳은 농막 Pi의 24시간 기록으로 채운다(닿지 않으면 있는 것만 씀)."""
    now = now or datetime.now()
    h = json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else {}
    tried = h.pop("_backfill", 0)
    if d["updated"]:
        for label, t, _ in d["rooms"]:
            if t is None:
                continue
            pts = h.setdefault(label, [])
            ts = d["updated"].isoformat()
            if not pts or pts[-1][0] < ts:
                pts.append([ts, t])
    if abs(now.timestamp() - tried) >= BACKFILL_EVERY_S and any(has_gap(v, now) for v in h.values()):
        tried = now.timestamp()
        try:
            for label, old in fetch().items():
                h[label] = merge_hist(h.get(label, []), old)
        except (OSError, ValueError, TypeError, IndexError, AttributeError) as e:
            print(f"{now:%m-%d %H:%M} 옛 기록 못 가져옴 — 있는 것만으로 그림: {e}")
    cut = (now - timedelta(hours=keep_h)).isoformat()
    h = {k: [p for p in v if p[0] >= cut] for k, v in h.items()}
    HIST.write_text(json.dumps({**h, "_backfill": tried}, ensure_ascii=False), encoding="utf-8")
    return {k: [(datetime.fromisoformat(ts), t) for ts, t in v] for k, v in h.items()}


# ---------- 메인 ----------
NAME_RE = re.compile(r"^sc_(\d{4})_(\d{4})(?:_([0-9a-f]{6}))?\.jpg$")


def clock_files(info, now=None):
    """시계의 sc_ 파일 → [(이름, 올린 시각 또는 None, 해시6 또는 None)]. 이름의 MMDD_HHMM을 올해(연말 넘김 보정)로 해석."""
    now = now or datetime.now()
    out = []
    for f in info.get("files", []):
        m = NAME_RE.match(f["name"])
        if not f["name"].startswith(PREFIX):
            continue
        ts = None
        if m:
            try:
                ts = datetime.strptime(f"{now.year}{m.group(1)}{m.group(2)}", "%Y%m%d%H%M")
                if ts > now + timedelta(days=1):
                    ts = ts.replace(year=now.year - 1)
            except ValueError:
                ts = None
        out.append((f["name"], ts, m.group(3) if m else None))
    return out


def skip_reason(files, digest6, now=None, min_s=MIN_INTERVAL_S):
    """다른 컴퓨터가 올린 것까지 보고 건너뛸 이유(없으면 None)."""
    now = now or datetime.now()
    if any(h == digest6 for _, _, h in files):
        return "같은 그림이 이미 시계에 있음"
    times = [t for _, t, _ in files if t]
    if times:
        age = (now - max(times)).total_seconds()
        if -120 < age < min_s - 60:   # 컴퓨터 시계 차이 2분까지 허용
            return f"{age/60:.0f}분 전에 올라간 그림이 있음(다른 컴퓨터 포함)"
    return None


def weather_status(url=None, now=None):
    """농막 Pi /api/status 를 30분 보관해 쓴다. 새로 못 받으면 보관본(낡음 표시는 weather_screen이 함)."""
    now = now or datetime.now()
    try:
        old = json.loads(WEATHER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if old.get("status") and 0 <= now.timestamp() - old.get("tried", 0) < WEATHER_EVERY_S:
        return old["status"]
    try:
        with urllib.request.urlopen((url or CABIN_DASH) + "/api/status", timeout=15) as r:
            st = {k: v for k, v in json.loads(r.read().decode()).items() if k in ("forecast", "sensors", "kma_now")}
    except (OSError, ValueError, AttributeError):
        if not old.get("status"):
            raise
        st = old["status"]
    WEATHER.write_text(json.dumps({"tried": now.timestamp(), "status": st}, ensure_ascii=False), encoding="utf-8")
    return st


KMA_NOW_EVERY_S = 15 * 60   # 실황은 한 시간에 한 번 바뀌지만 나오는 대로 곧 반영


def kma_now(now=None):
    """기상청 초단기실황(집 인터넷으로 직접). 인증키(~/smart-cabin/kma.env)가 없으면 None, 실패하면 보관본."""
    now = now or datetime.now()
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "weather"))
    import kma_now as kma
    key = kma.auth_key()
    if not key:
        return None
    try:
        old = json.loads(KMA_NOW.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if 0 <= now.timestamp() - old.get("tried", 0) < KMA_NOW_EVERY_S:
        return old.get("v")
    try:
        v = kma.fetch(key, now)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"{now:%m-%d %H:%M} 초단기실황 못 받음: {e}")
        v = old.get("v")     # 100분 넘게 낡으면 weather_screen이 버림
    KMA_NOW.write_text(json.dumps({"tried": now.timestamp(), "v": v}), encoding="utf-8")
    return v


def weather_extras(url=None, now=None, farm=None):
    """농막 화면과 번갈아 보일 날씨 그림. 보이는 시간은 시계의 사진 간격(/photo/interval)을 똑같이 따른다.
    농막 Pi에서 날씨를 못 가져오면 빈 목록(농막 화면만 올림)."""
    import weather_screen
    now = now or datetime.now()
    outside = next(((t, rh, farm["updated"]) for lab, t, rh in farm["rooms"] if lab == "바깥"), None) if farm else None
    try:
        st = weather_status(url, now)
        d = weather_screen.parse({**st, "kma_now": kma_now(now) or st.get("kma_now")}, now, outside)
        if d["t"] is None and not d["next"]:
            raise ValueError("센서·예보 자료 없음")
        return [("w", weather_screen.render(d, now))]
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        print(f"{now:%m-%d %H:%M} 날씨 못 가져옴 — 농막 화면만 올림: {e}")
        return []


def push(host, img, exclusive=False, force=False, dry_run=False, extras=()):
    """img가 기준 그림(겹침 판단은 이것만). extras=[(꼬리표, 그림)]는 sc_<꼬리표>_… 이름으로 함께 올린다."""
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    since = time.time() - state.get("last_push", 0)
    # launchd·cron이 정확히 5분마다 깨우면 몇 초 모자랄 수 있어 1분 여유를 둔다
    if not force and not dry_run and since < MIN_INTERVAL_S - 60:
        print(f"{datetime.now():%m-%d %H:%M} 마지막 업로드 후 {since/60:.0f}분 — 최소 {MIN_INTERVAL_S//60}분 간격이라 생략 (--force로 무시)")
        return

    data = to_jpeg(img)
    digest = hashlib.sha1(data).hexdigest()
    if not force and not dry_run and digest == state.get("last_hash"):
        print(f"{datetime.now():%m-%d %H:%M} 변화 없음 — 업로드 생략")
        return
    name = f"{PREFIX}{datetime.now():%m%d_%H%M}_{digest[:6]}.jpg"
    batch = [(name, data)] + [(name.replace(PREFIX, f"{PREFIX}{tag}_", 1), to_jpeg(im)) for tag, im in extras]
    if dry_run:
        for n, b in batch:
            Path(n).write_bytes(b)
            print(f"[dry-run] {n} ({len(b)} B) 저장만 함")
        return

    try:
        info = list_files(host)
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        print(f"{datetime.now():%m-%d %H:%M} 시계({host})에 닿지 않음 — 같은 네트워크가 아니거나 꺼져 있음: {e}")
        return
    files = clock_files(info)
    why = None if force else skip_reason(files, digest[:6])
    if why:
        state.update(last_hash=digest)
        STATE.write_text(json.dumps(state))
        print(f"{datetime.now():%m-%d %H:%M} {why} — 업로드 생략")
        return
    free = info["total"] - info["used"]
    need = sum(len(b) for _, b in batch)
    if need > free:
        sys.exit(f"시계 저장공간 부족: 필요 {need} B, 여유 {free} B")

    new = [n for n, _ in batch]
    for n, b in batch:
        upload(host, n, b)
    for f in info["files"]:
        if f["name"].startswith(PREFIX) and f["name"] not in new:
            api(host, "/photo/delete", {"name": f["name"]})
        elif exclusive and f.get("enabled", True) and not f["name"].startswith(PREFIX):
            api(host, "/photo/toggle", {"name": f["name"], "state": 0})
    for n in new:
        api(host, "/photo/toggle", {"name": n, "state": 1})

    STATE.write_text(json.dumps({"last_push": time.time(), "last_name": name, "last_hash": digest}))
    print(f"{datetime.now():%m-%d %H:%M} 업로드 완료: {name} ({len(data)} B)" + (f" + {len(batch) - 1}장(날씨)" if extras else ""))


def load_cfg():
    """secrets/farm_webapp.json — {"url":…, "token":…, "host":"192.168.0.x"(선택)}. 없으면 빈 dict."""
    f = Path(__file__).with_name("secrets").joinpath("farm_webapp.json")
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def main():
    for st in (sys.stdout, sys.stderr):   # 윈도우 콘솔(cp949)에서 ✓·° 등으로 죽지 않게
        try:
            st.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default=os.environ.get("SMARTCLOCK_HOST") or load_cfg().get("host") or DEFAULT_HOST,
                   help="시계 주소 (우선순위: --host > SMARTCLOCK_HOST > secrets/farm_webapp.json의 host > 기본값)")
    p.add_argument("--title")
    p.add_argument("--line", action="append", default=[], help="본문 줄 (여러 번 가능)")
    p.add_argument("--image", help="이미지 파일을 240x240으로 잘라 올림")
    p.add_argument("--farm-url", action="store_true", help="secrets/farm_webapp.json의 Apps Script 웹앱에서 농막 값을 읽어 화면 생성")
    p.add_argument("--weather", action="store_true", help="농막 화면과 함께 날씨 그림도 올림(시계의 사진 간격대로 번갈아 보임)")
    p.add_argument("--farm", metavar="JSON", help="'농막_현재' 탭 값(행 리스트) JSON으로 농막 화면 생성")
    p.add_argument("--exclusive", action="store_true", help="다른 사진은 슬라이드쇼에서 빼기")
    p.add_argument("--force", action="store_true", help="최소 간격 무시")
    p.add_argument("--dry-run", action="store_true", help="업로드 없이 jpg만 저장")
    p.add_argument("--list", action="store_true", help="시계 파일 목록 출력")
    p.add_argument("--log", metavar="FILE", help="출력을 이 파일에 덧붙임(창 없는 pythonw·cron·작업 스케줄러용)")
    a = p.parse_args()
    if a.log:
        Path(a.log).parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(a.log, "a", encoding="utf-8", buffering=1)

    if a.list:
        info = list_files(a.host)
        for f in info["files"]:
            print(f"{'✓' if f.get('enabled', True) else ' '} {f['name']:24} {f['size']:>8} B")
        print(f"사용 {info['used']}/{info['total']} B, 슬라이드 간격 {info['interval']}초")
        return
    d = None
    if a.farm_url:
        import farm_screen
        cfg = load_cfg()
        if not cfg.get("url"):
            sys.exit("secrets/farm_webapp.json 이 없거나 url이 비어 있습니다 (farm_webapp.json.example 참고)")
        # q=now: sheets/Code.gs v15 doGet 분기. 단독 웹앱(doGet 하나)은 q를 무시하므로 같이 보내도 무방
        url = cfg["url"] + "?" + urllib.parse.urlencode({"q": "now", "t": cfg["token"]})
        with urllib.request.urlopen(url, timeout=30) as r:   # 구글이 302로 넘김 → urllib가 따라감
            resp = json.loads(r.read().decode())
        # 응답: 행 리스트(v15/단독 웹앱) 또는 {"now": 행, "hist": '최근5일_시간별' 행}(v16)
        if isinstance(resp, dict) and "now" not in resp:
            sys.exit(f"웹앱 오류: {resp}")
        rows = resp["now"] if isinstance(resp, dict) else resp
        d = farm_screen.parse(rows)
        hist = local_hist(d)
        if isinstance(resp, dict) and resp.get("hist"):
            hist = farm_screen.hist_from_rows(resp["hist"])
        img = farm_screen.render(d, hist=hist)
    elif a.farm:
        import farm_screen
        img = farm_screen.render(farm_screen.parse(json.loads(Path(a.farm).read_text(encoding="utf-8"))))
    elif a.image:
        img = load_image(a.image)
    elif a.title or a.line:
        img = render_text(a.title, a.line)
    else:
        p.error("--farm-url, --farm, --title/--line, --image 중 하나는 필요합니다")
    push(a.host, img, exclusive=a.exclusive, force=a.force, dry_run=a.dry_run,
         extras=weather_extras(farm=d) if a.weather else ())


if __name__ == "__main__":
    main()
