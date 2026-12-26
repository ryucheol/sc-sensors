#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""기상청 단기예보·부여 관측 → 구글 시트 자동 갱신 (1단계). 설계: docs/KMA_SHEET_PUSH.ko.md

실행 경로(모두 같은 잠금 파일을 써서 겹치지 않음):
  - systemd kma-sync.timer (매시 12·42분)  → kma-sync.service
  - NetworkManager 디스패처 90-kma-sync (연결될 때) → kma-sync.service
  - 시트 '명령' 탭의 '기상' → heater/sheet_cmd_poll.py 가 이 스크립트를 --force 로 직접 실행

하는 일:
  0) 시간대가 KST인지, 시계가 NTP로 맞춰졌는지 확인(안 맞으면 중단 — 날짜·발표시각 오판 방지)
  1) 오프라인이면 즉시 종료
  2) 단기예보: 새 발표가 나왔을 때만 어제 23시 발표 + 최신 발표를 받아 '오늘 00시부터 81개 시각' 표 작성
  3) 부여(236) 관측: 시트 마지막 시각(웹앱 ?q=weather) 다음 시각부터 지금 정시까지(최대 31일, 7일씩)
  4) 웹앱 mode:"weather" 로 한 번에 업로드. 실패하면 상태 파일을 갱신하지 않아 다음 실행에서 재시도
  2단계(kma_stage2.py: 예보검증·중기예보·일자료)는 스위치가 있을 때만 — kma_stage2.on 파일 또는 KMA_SYNC_STAGE2=1
  또는 --stage2. 웹앱 Code.gs v12 필요. 현장 미검증 API라 먼저 --stage2 --dry-run 으로 확인.

옵션: --force(발표 비교 없이 예보 재전송) · --dry-run(업로드 대신 페이로드 출력, 상태 저장 안 함) · --stage2
비밀: 인증키(kma.env)·SECRET(gateway.env)은 로그·출력에 찍지 않는다.
"""
import os, sys, json, time, datetime, subprocess, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(BASE, "heater"))

import forecast_fetch as ff          # noqa: E402  auth_key(), online(), fetch(), base_candidates()
import kma_obs_fetch as ko           # noqa: E402  fetch(key, stn, tm1, tm2)

STATE = os.path.join(BASE, "kma_sync_state.json")
LOG = os.path.join(BASE, "kma_sync.log")
LOCK = os.path.join(BASE, ".kma_sync.lock")
N_FC_ROWS = 81                 # 동지집_예보 A3:G83
OBS_MAX_DAYS = 31              # 오래 꺼져 있었어도 이만큼만 백필
OBS_CHUNK_DAYS = 7             # 관측 API 한 번에 요청하는 기간
OBS_DEFAULT_HOURS = 48         # 시트 마지막 시각을 모를 때
FC_ROWS_PARAM = 2000           # 5일치 전 항목(1000이면 잘릴 수 있음)
STN = "236"                    # 부여 ASOS
SKY_TXT = {1: "맑음", 3: "구름많음", 4: "흐림"}
PTY_TXT = {1: "비", 2: "비/눈", 3: "눈", 4: "소나기", 5: "빗방울", 6: "빗방울눈날림", 7: "눈날림"}
IDX_RN, IDX_CA = 15, 25        # kma_sfctm3: RN · CA_TOT(전운량)
IDX_RN_DAY = 16                # RN_DAY: 그날 00시부터 누적 강수(mm). RN은 11~3월엔 3시간 강수(3·6·…시만) → 12-27부터 누적 차로 1시간 강수
LAST_23 = None                 # 마지막 get_vilage의 어제 23시 발표 item(예보검증용)


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception: pass


# ── 0) 시간대·시계 ────────────────────────────────────────────────

def tz_is_kst():
    return time.strftime("%z") == "+0900"


def ntp_synced():
    """True/False, timedatectl이 없으면 None(개발 PC 등)."""
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                           capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    v = r.stdout.strip().lower()
    if r.returncode != 0 or v not in ("yes", "no"): return None
    return v == "yes"


def wait_clock(max_wait=180, step=10):
    """NTP 동기화를 최대 max_wait초 기다린다. 끝내 안 되면 False."""
    t0 = time.time()
    while True:
        s = ntp_synced()
        if s is None or s: return True
        if time.time() - t0 >= max_wait: return False
        time.sleep(step)


# ── 2) 단기예보 ────────────────────────────────────────────────────

def _num(v):
    try:
        f = float(v)
        return int(f) if f == int(f) else f
    except Exception:
        return ""


def sky_text(sky, pty):
    try: pty = int(pty)
    except Exception: pty = 0
    if pty: return PTY_TXT.get(pty, "강수")
    try: return SKY_TXT.get(int(sky), "")
    except Exception: return ""


def merge_items(*item_lists):
    """여러 발표분을 (fcstDate,fcstTime)별로 합침. 뒤에 준 발표가 같은 시각을 통째로 덮는다."""
    out = {}
    for items in item_lists:
        per = {}
        for it in items or []:
            per.setdefault((it["fcstDate"], it["fcstTime"]), {})[it["category"]] = it["fcstValue"]
        out.update(per)
    return out


def vilage_rows(merged, today, n=N_FC_ROWS):
    """today(date) 00시 이후 시각부터 n개: [시각, 기온, 습도, 강수확률, 강수량, 하늘, 풍속]."""
    t0 = today.strftime("%Y%m%d") + "0000"
    rows = []
    for (d, t) in sorted(merged):
        if d + t < t0: continue
        c = merged[(d, t)]
        dt = datetime.datetime.strptime(d + t, "%Y%m%d%H%M")
        rows.append([dt.strftime("%Y-%m-%d %H:%M"), _num(c.get("TMP")), _num(c.get("REH")),
                     _num(c.get("POP")), c.get("PCP", ""), sky_text(c.get("SKY"), c.get("PTY")),
                     _num(c.get("WSD"))])
        if len(rows) >= n: break
    return rows


def expected_base(now):
    """지금 받을 수 있는 최신 발표(발표 15분 뒤부터). 'YYYYMMDDHHMM'."""
    bd, bt = ff.base_candidates(now)[0]
    return bd + bt


def get_vilage(key, now, fetch=ff.fetch):
    """→ (base_prev, base, rows). 어제 23시 발표로 오늘 앞 시간을 채우고 최신 발표로 덮는다.
    어제 23시 발표 item은 모듈 변수 LAST_23 에 남긴다(2단계 예보검증용)."""
    global LAST_23
    LAST_23 = None
    latest, used = None, None
    for bd, bt in ff.base_candidates(now):
        got = fetch(key, bd, bt, FC_ROWS_PARAM)
        if got: latest, used = got, bd + bt; break
    if not latest:
        raise RuntimeError("단기예보 수신 실패(모든 발표 NODATA)")
    prev_base = (now - datetime.timedelta(days=1)).strftime("%Y%m%d") + "2300"
    prev = None
    if used != prev_base:
        try: prev = fetch(key, prev_base[:8], prev_base[8:], FC_ROWS_PARAM)
        except Exception as e: log("어제 23시 발표 수신 실패(최신 발표만 사용): %s" % e)
    LAST_23 = prev if prev else (latest if used == prev_base else None)
    rows = vilage_rows(merge_items(prev, latest), now.date())
    return (prev_base if prev else ""), used, rows


# ── 3) 관측 ───────────────────────────────────────────────────────

def _obs_val(tok, i):
    try: v = float(tok[i])
    except Exception: return ""
    return "" if v <= -9 else _num(v)


def hourly_rain(tm, tok, prev):
    """(순수) 1시간 강수(mm). prev=바로 한 시간 전 토큰 또는 None.
    누적(RN_DAY)의 차. 01시는 새날(누적 리셋)이라 그 값 그대로, 00시 값은 전날 합계라 23시와의 차.
    누적 결측(-9)=0(무강수). 한 시간 전을 모르면 RN(4~10월 1시간, 겨울엔 3시간)을 대신 씀."""
    day = _obs_val(tok, IDX_RN_DAY)
    if day == "":
        return 0
    if tm[8:10] == "01":
        return round(float(day), 1)
    if prev is None:
        rn = _obs_val(tok, IDX_RN)
        return rn if rn != "" else 0
    pd = _obs_val(prev, IDX_RN_DAY)
    d = float(day) - (float(pd) if pd != "" else 0.0)
    return _num(round(d if d >= 0 else float(day), 1))


def obs_row(tm, tok, prev=None):
    """kma_sfctm3 한 줄 → [시각, 기온, 습도, 강수(1시간), 운량]. prev=한 시간 전 토큰(강수 누적 차용)."""
    dt = datetime.datetime.strptime(tm, "%Y%m%d%H%M").strftime("%Y-%m-%d %H:%M")
    return [dt, _obs_val(tok, ko.IDX["ta"]), _obs_val(tok, ko.IDX["hm"]), hourly_rain(tm, tok, prev),
            _obs_val(tok, IDX_CA)]


def obs_window(now, last_str):
    """업로드할 관측 구간 (start, end) datetime. last_str='YYYY-MM-DD HH:MM'(시트 마지막) 또는 None."""
    end = now.replace(minute=0, second=0, microsecond=0)
    floor = end - datetime.timedelta(days=OBS_MAX_DAYS)
    if last_str:
        try: start = datetime.datetime.strptime(last_str, "%Y-%m-%d %H:%M") + datetime.timedelta(hours=1)
        except ValueError: start = end - datetime.timedelta(hours=OBS_DEFAULT_HOURS)
    else:
        start = end - datetime.timedelta(hours=OBS_DEFAULT_HOURS)
    return max(start, floor), end


def get_obs(key, start, end, fetch=ko.fetch):
    """start 한 시간 전부터 받아(강수 누적 차용) start~end 행만 돌려줌."""
    got = {}
    t = start - datetime.timedelta(hours=1)
    while t <= end:
        t2 = min(end, t + datetime.timedelta(days=OBS_CHUNK_DAYS) - datetime.timedelta(hours=1))
        got.update(fetch(key, STN, t.strftime("%Y%m%d%H00"), t2.strftime("%Y%m%d%H00")))
        t = t2 + datetime.timedelta(hours=1)
    rows = []
    s0 = start.strftime("%Y%m%d%H00")
    for tm in sorted(got):
        if tm < s0: continue
        ptm = (datetime.datetime.strptime(tm, "%Y%m%d%H%M") - datetime.timedelta(hours=1)).strftime("%Y%m%d%H%M")
        rows.append(obs_row(tm, got[tm], got.get(ptm)))
    return rows


# ── 4) 업로드 ─────────────────────────────────────────────────────

def webapp():
    import sheet_cmd_poll as scp            # gateway.env: GW_WEBAPP_URL(없으면 게이트웨이 기본)·FARMHUT_SECRET
    url, secret = scp.load_env()
    return url, secret, scp.post


def weather_last(url):
    """웹앱 GET ?q=weather → {'obs_last': 'YYYY-MM-DD HH:MM', ...}. v11 이전이면 {}."""
    try:
        with urllib.request.urlopen(url + "?q=weather", timeout=30) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return d.get("weather_last") or {}
    except Exception as e:
        log("시트 마지막 시각 조회 실패(상태 파일로 대체): %s" % e)
        return {}


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f: return json.load(f)
    except Exception: return {}


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


STAGE2_FLAG = os.path.join(BASE, "kma_stage2.on")
SENT_KEYS = ("vilage", "obs_hourly", "mid", "obs_daily", "verify")


def stage2_enabled():
    return os.environ.get("KMA_SYNC_STAGE2") == "1" or os.path.exists(STAGE2_FLAG)


def add_stage2(payload, did, key, now, st, srv):
    """2단계: 예보검증 · 중기예보 · 부여 일자료(확정 + 오늘 잠정). 항목별로 실패해도 나머지는 진행."""
    import kma_stage2 as s2
    today = now.date()
    items_23 = LAST_23
    if "vilage" in payload and items_23 and st.get("verify_day") != today.strftime("%Y-%m-%d"):
        vr = s2.verify_rows(items_23, today)
        if vr:
            payload["verify"] = {"date": today.strftime("%Y-%m-%d"), "rows": vr}
            did.append("예보검증 %s 24행" % today)
    try:
        cand = s2.mid_candidates(now)
        if cand and st.get("mid_tmfc") != cand[0]:
            tm, rows = s2.get_mid(key, now)
            payload["mid"] = {"tmfc": tm, "rows": rows}
            did.append("중기 %s %d행" % (tm, len(rows)))
            try:   # 떠날 때 점검(heater/depart_check.py)이 4~10일 최저를 보도록 로컬에도 남긴다
                tmp = os.path.join(BASE, "mid_forecast.json.tmp")
                with open(tmp, "w", encoding="utf-8") as f: json.dump({"tmfc": tm, "rows": rows}, f, ensure_ascii=False)
                os.replace(tmp, os.path.join(BASE, "mid_forecast.json"))
            except Exception as e:
                log("중기예보 로컬 저장 실패: %s" % e)
    except Exception as e:
        log("중기예보 실패(2단계): %s" % e)
    try:
        hourly = list(payload.get("obs_hourly") or [])
        t0 = datetime.datetime.combine(today, datetime.time(0))
        if not any(r[0].startswith(today.strftime("%Y-%m-%d 00")) for r in hourly) and now >= t0 + datetime.timedelta(hours=1):
            hourly = get_obs(key, t0, now.replace(minute=0, second=0, microsecond=0)) + hourly
        last_daily = srv.get("daily_last") or st.get("daily_last")
        hm_src = list(hourly)
        d1, d2 = s2.daily_window(today, last_daily)
        if d1 <= d2:
            # 확정할 날의 최고습도(L열)는 시간자료로만 구할 수 있다. 이번 실행의 시간자료가 그날 24시간을
            # 다 덮지 못하면(며칠 만에 연결·2단계 처음 켬) 그 기간 시간자료를 따로 받는다(업로드는 안 함).
            cnt = {}
            for r in hourly: cnt[r[0][:10]] = cnt.get(r[0][:10], 0) + 1
            days = [(d1 + datetime.timedelta(days=i)).strftime("%Y-%m-%d") for i in range((d2 - d1).days + 1)]
            if any(cnt.get(dd, 0) < 24 for dd in days):
                try:
                    hm_src = get_obs(key, datetime.datetime.combine(d1, datetime.time(0)),
                                     datetime.datetime.combine(d2, datetime.time(23))) + hm_src
                except Exception as e:
                    log("최고습도용 시간자료 실패(L열 빈칸): %s" % e)
        hm_max = {}
        for r in hm_src:
            if r[2] != "": hm_max[r[0][:10]] = max(hm_max.get(r[0][:10], r[2]), r[2])
        rows = s2.get_daily(key, today, last_daily, hm_max)
        prov = s2.provisional_row(today, hourly)
        if prov: rows.append(prov)
        if rows:
            payload["obs_daily"] = rows
            did.append("일자료 %s~%s %d행" % (rows[0][0], rows[-1][0], len(rows)))
    except Exception as e:
        log("일자료 실패(2단계): %s" % e)


def run(force=False, dry=False, now=None, stage2=None):
    """한 번 동기화. 반환 코드: 0 정상/할 일 없음, 1 실패."""
    if not tz_is_kst():
        log("중단: 시간대가 KST가 아님(%s) — sudo timedatectl set-timezone Asia/Seoul" % time.strftime("%Z %z"))
        return 1
    if not ff.online():
        log("오프라인 — 건너뜀"); return 0
    if os.environ.get("KMA_SYNC_SKIP_CLOCK") != "1" and not wait_clock():
        log("중단: 시계가 NTP로 맞춰지지 않음(3분 대기) — timedatectl 확인"); return 1
    now = now or datetime.datetime.now()
    key = ff.auth_key()
    if not key:
        log("중단: 기상청 인증키 없음(~/smart-cabin/kma.env)"); return 1
    url, secret, post = webapp()
    if not url:
        log("중단: 웹앱 URL 없음(gateway.env GW_WEBAPP_URL)"); return 1

    st = load_state()
    srv = weather_last(url)
    payload = {"secret": secret, "mode": "weather", "fetched_at": now.strftime("%Y-%m-%d %H:%M")}
    did = []

    want = expected_base(now)
    if force or st.get("vilage_base") != want or st.get("vilage_day") != now.strftime("%Y-%m-%d"):
        try:
            prev_b, base, rows = get_vilage(key, now)
            payload["vilage"] = {"base_prev": prev_b, "base": base, "rows": rows}
            did.append("예보 %s %d행" % (base, len(rows)))
        except Exception as e:
            log("단기예보 실패: %s" % e)

    start, end = obs_window(now, srv.get("obs_last") or st.get("obs_last"))
    if start <= end:
        try:
            rows = get_obs(key, start, end)
            if rows:
                payload["obs_hourly"] = rows
                did.append("관측 %s~%s %d행" % (rows[0][0], rows[-1][0], len(rows)))
        except Exception as e:
            log("관측 실패: %s" % e)

    if stage2 if stage2 is not None else stage2_enabled():
        if force: st = dict(st, mid_tmfc=None)
        add_stage2(payload, did, key, now, st, srv)

    if not any(k in payload for k in SENT_KEYS):
        log("할 일 없음"); return 0
    if dry:
        shown = dict(payload, secret="***")
        print(json.dumps(shown, ensure_ascii=False, indent=1)); return 0

    try:
        res = post(url, payload)
    except Exception as e:
        log("업로드 실패: %s — 다음 실행에서 재시도" % e); return 1
    if not res.get("ok"):
        log("업로드 오류: %s — 웹앱이 v11인지, SECRET이 맞는지 확인" % res.get("error")); return 1
    # 구버전 웹앱은 모르는 키를 조용히 무시하고 ok:true 로 답한다(v10b는 weather 전체, v11은 2단계 키).
    # 보낸 키마다 응답에 결과가 없으면 기록 안 된 것 → 실패 처리해 상태를 저장하지 않는다.
    missing = [k for k in SENT_KEYS if k in payload and k not in res]
    if missing:
        need = "v12" if set(missing) <= {"mid", "obs_daily", "verify"} else "v11"
        log("업로드 무시됨: 웹앱이 %s 미만(응답에 %s 없음, version %s) — Code.gs %s 배포 후 자동 재시도"
            % (need, missing, res.get("version", "?"), need)); return 1
    if "vilage" in payload:
        st["vilage_base"] = payload["vilage"]["base"]; st["vilage_day"] = now.strftime("%Y-%m-%d")
    if "obs_hourly" in payload:
        st["obs_last"] = (res.get("obs_hourly") or {}).get("last") or payload["obs_hourly"][-1][0]
    if "verify" in payload:
        st["verify_day"] = payload["verify"]["date"]
    if "mid" in payload:
        st["mid_tmfc"] = payload["mid"]["tmfc"]
    if "obs_daily" in payload:
        conf = [r[0] for r in payload["obs_daily"] if not r[12]]
        if conf: st["daily_last"] = conf[-1]
    st["last_ok"] = now.strftime("%Y-%m-%d %H:%M")
    save_state(st)
    log("완료: %s → %s" % (", ".join(did), {k: v for k, v in res.items() if k in SENT_KEYS}))
    return 0


def main(argv):
    import fcntl
    lk = open(LOCK, "w")
    try: fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)   # 타이머·디스패처·명령 탭 동시 실행 방지
    except OSError:
        print("다른 kma_sync 실행 중 — 종료"); return 0
    return run(force="--force" in argv, dry="--dry-run" in argv, stage2=True if "--stage2" in argv else None)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
