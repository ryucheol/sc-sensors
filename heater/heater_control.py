#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""농막 히터 제어 — 동파/난방/취침 히스테리시스 + 금요일 적응형 예열.
   제어센서는 mode에서 유도: 취침=다락, 그 외=기본(내부1층). 계측(전력량·열모델)은 항상 1층 기준.
   venv(~/tuya-venv)로 실행. 게이트웨이가 쓰는 latest.json에서 온도를 읽고 Tuya 플러그를 로컬(LAN) 제어.
   설정: heater_config.json (즉시 반영) / 모드·임계값: heater_state.json (난방/동파 명령이 갱신)."""
import os, json, time, math, datetime, collections

BASE   = os.path.expanduser("~/smart-cabin")
CFG    = os.path.join(BASE, "heater_config.json")
STATE  = os.path.join(BASE, "heater_state.json")
KEYS   = os.path.join(BASE, "tuya_keys.json")
LATEST = os.path.join(BASE, "latest.json")
LOG    = os.path.join(BASE, "heater.log")
STATUS = os.path.join(BASE, "heater_status.json")    # 계측·전력량·고장 스냅샷(서비스만 기록, 제어상태와 분리)
ENERGY_CSV = os.path.join(BASE, "heater_energy.csv") # 시간별 열모델 원시데이터(오프라인 UA/C 피팅용)
THERMAL_CSV = os.path.join(BASE, "thermal_log.csv")  # 1분 열모델 원시데이터(2노드 그레이박스 학습용, gitignore)
_THERMAL_COLS = "ts,mode,relay,watt,volt,t1,h1,t2,h2,to,ho,t_ctl,delta,fan\n"

def thermal_log(mode, relay, watt, volt, t_ctl, delta, floor_s, attic_s, out_s):
    """1분마다 한 줄: 센서 3개 온·습도 + 히터 상태. 학습은 오프라인(scp 후 피팅). 실패해도 제어엔 무영향."""
    try:
        lat = load(LATEST, {}) or {}
        def g(s, k):
            v = lat.get(s, {}).get(k) if s else None
            return "" if v is None else v
        new = not os.path.exists(THERMAL_CSV)
        fan = 1 if os.path.exists(os.path.join(BASE, "fan_on")) else 0   # 수동 플래그: touch fan_on / rm fan_on
        with open(THERMAL_CSV, "a") as f:
            if new: f.write(_THERMAL_COLS)
            f.write("%s,%s,%d,%.0f,%.0f,%s,%s,%s,%s,%s,%s,%s,%.2f,%d\n" % (
                stamp(), mode or "", 1 if relay else 0, watt or 0, volt or 0,
                g(floor_s, "temp"), g(floor_s, "hum"), g(attic_s, "temp"), g(attic_s, "hum"),
                g(out_s, "temp"), g(out_s, "hum"), "" if t_ctl is None else t_ctl, delta, fan))
    except Exception:
        pass

def now(): return time.time()
def stamp(): return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def log(msg):
    line = "[%s] %s" % (stamp(), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a") as f: f.write(line + "\n")
    except Exception: pass

def load(path, default):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return default

def save_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f: json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)

def read_temp(sensor):
    data = load(LATEST, {})
    rec = data.get(sensor) if isinstance(data, dict) else None
    if not rec: return None, None
    return rec.get("temp"), rec.get("time_ms")

def get_device():
    devs = load(KEYS, [])
    for d in devs:
        if d.get("name") == "Main heater": return d
    return devs[0] if devs else None


# ── 히터 단수(기계식 3단) 인식·활용 ───────────────────────────────────────────
# 플러그 실측 W로 현재 단을 알아내(720/1102/1763 W, 11-08 실측) ① 예열 선행시간에 실측 P를 쓰고
# ② 재실 중 출력 부족, ③ 동파모드 한파, ④ 금요일 예열 불가를 조언한다. 단수 변경은 사람 손(기계식 스위치).
STAGES_DEFAULT = [720, 1102, 1763]
FORECAST = os.path.join(BASE, "forecast.json")

def detect_stage(watt, stages=STAGES_DEFAULT, tol=0.12):
    """실측 W → 단수(1..n) 또는 None(무부하·미상). 순수."""
    if watt is None or watt < 100: return None
    best = None
    for i, w in enumerate(stages, 1):
        if abs(watt - w) <= tol * w and (best is None or abs(watt - w) < abs(watt - stages[best - 1])):
            best = i
    return best

STAGE_SETTLE_SEC = 120   # 켜진 직후 표본은 버림(플러그 측정 창에 꺼진 구간이 섞여 1763W가 ~1050W로 잡힘 → 2단 오인, 11-15)
STAGE_MIN_SAMPLES = 3

def stage_from_samples(samples, stages=STAGES_DEFAULT):
    """켜진 뒤 안정된 W 표본들 → (단수, 중앙값 W) 또는 (None, None). 표본 3개 이상의 중앙값으로만 판단(순간값 하나로 단수를 바꾸지 않음). 순수."""
    xs = sorted(w for w in samples if w is not None and w >= 100)
    if len(xs) < STAGE_MIN_SAMPLES: return None, None
    med = xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2.0
    sg = detect_stage(med, stages)
    return (sg, round(med)) if sg is not None else (None, None)

def forecast_min_temp(path=FORECAST, hours=48, now_ms=None):
    """forecast.json 시간별 예보에서 앞으로 hours 시간의 최저 기온. 없으면 None."""
    try:
        fc = json.load(open(path)); now_ms = now_ms or time.time() * 1000
        ts = [h["tmp"] for h in fc.get("hourly", []) if "tmp" in h and now_ms - 3600e3 <= h["ms"] <= now_ms + hours * 3600e3]
        return min(ts) if ts else None
    except Exception:
        return None

def stage_advice(cfg, mode, stage, p_watt, t_min48, t_min12, t_ctl, on_th, relay, on_minutes, falling):
    """단수 조언(순수). 반환 문자열 또는 None. p_watt=현재 단 실측 W.
       - 재실(comfort/sleep): 연속 ON 60분·설정 0.3°C 아래·하강 중 → 한 단 올리기 / 12h 예보상 유지 불가 → 올리기
       - 동파(frost): 48h 예보 최저로 도달가능 온도가 동파 ON+2°C 미만 → 올리기 / 금요일 예열 도달 불가 → 떠나기 전 올리기"""
    stages = cfg.get("stages", STAGES_DEFAULT); top = len(stages)
    if stage is None or p_watt is None: return None
    ua = cfg["preheat"]["ua_w_per_k"]
    if mode in ("comfort", "sleep"):
        if relay and on_minutes >= 60 and t_ctl is not None and on_th is not None and t_ctl < on_th - 0.3 and falling and stage < top:
            return "히터 출력 부족: %d단 %.0fW로 %d분 연속 가동에도 %.1f°C로 내려가는 중 → %d단으로 올리세요" % (stage, p_watt, on_minutes, t_ctl, stage + 1)
        if t_min12 is not None and on_th is not None and stage < top and t_min12 + p_watt / ua < on_th + 1:
            return "12시간 내 예보 최저 %.0f°C: %d단 %.0fW로는 최고 %.0f°C까지만 유지 가능 → %d단 이상으로 올리세요" % (
                t_min12, stage, p_watt, t_min12 + p_watt / ua, stage + 1)
        return None
    if mode == "frost" and t_min48 is not None:
        t_eq = t_min48 + p_watt / ua
        if t_eq < cfg["frost"]["on"] + 2 and stage < top:
            return "한파 예보 최저 %.0f°C: %d단 %.0fW로는 실내 %.0f°C까지만 → 동파 위험, %d단 이상으로 올리세요" % (t_min48, stage, p_watt, t_eq, stage + 1)
        p = cfg.get("preheat", {})
        if p.get("enabled") and stage < top and t_eq <= p.get("target_temp", 23) + 1:
            return "금요일 예열 불가: %d단 %.0fW·예보 최저 %.0f°C면 최고 %.0f°C → 떠나기 전 %d단으로 올리세요" % (
                stage, p_watt, t_min48, t_eq, top)
    return None

def advice_speech(adv):
    """음성용 문구: 기호를 한국어로."""
    return (adv.replace("°C", "도").replace("W로", "와트로").replace("W ", "와트 ").replace("→", ", ")
               .replace("·", ", ").replace("%", "퍼센트"))

AUX_STATUS = os.path.join(BASE, "aux_status.json")

AUX_BAD_EXPIRE_S = 24 * 3600   # '가열 안 됨'은 하루만 믿는다(11-22: 11-20에 원전원 끈 채 남은 기록이 다음 예약의 보조를 빼버림)

def aux_heat_bad_fresh(aux_status, now_ts=None, expire_s=AUX_BAD_EXPIRE_S):
    """보조 '가열 안 됨' 기록이 아직 유효한지(순수). 시각이 없으면 유효로 본다(보수적)."""
    ts = (aux_status or {}).get("heat_ok_ts")
    if not isinstance(ts, (int, float)): return True
    return (now_ts or time.time()) - ts < expire_s

def preheat_power(cfg, stage_w, aux_status=None, now_ts=None, fresh_s=900):
    """도착 예열 선행시간 계산용 출력(W, 순수). 메인 단 W(없으면 preheat.heater_watts)에, 보조 히터가 예열 보강에
       쓰이는 경우(aux.enabled·aux.preheat_boost, 보조 플러그가 최근 fresh_s 안에 응답) 보조 W(aux.watts, 기본 470)를 더한다.
       무인 예열은 시끄러워도 되므로 함께 돌려 예열을 짧게 → 덜 일찍 시작해 데우는 동안 새는 열이 준다(사용자 11-20)."""
    base = stage_w or cfg["preheat"]["heater_watts"]
    a = cfg.get("aux") or {}
    if not a.get("enabled", True) or not a.get("preheat_boost", True) or not aux_status:
        return base
    if aux_status.get("heat_ok") is False and aux_heat_bad_fresh(aux_status, now_ts):
        return base   # 자가 점검·실측에서 가열 안 됨(본체 스위치 꺼짐 등) → 빼고 계산. 하루 지나면 '모름'으로 보고 넣는다
    try:
        age = (now_ts or time.time()) - datetime.datetime.strptime(aux_status["updated"], "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return base
    return base + a.get("watts", 470) if 0 <= age <= fresh_s else base

def load_aux_status(path=None):
    try: return json.load(open(path or AUX_STATUS))
    except Exception: return None

# ── 2노드 예열 모델(11-22 연구: docs/PREHEAT_MODEL.ko.md) ───────────────────────────
# 실내 공기(+가까운 표면) Ca ─ Ham ─ 가구·내장재 Cm, 공기→바깥 Hao, 가구→바깥 Hmo.
# 11-08~22 334시간(1층·바닥외부·메인 kWh + 11-22 보조 477W)으로 맞춘 값 — 바깥 손실 합 ≈ 60 W/K(유지 전력 분석 55~60과 일치).
# 가구 온도는 잴 수 없어 1층 실측으로 매분 추정(mass_step).
PREHEAT2_DEFAULT = {"ca_kwh": 0.32, "cm_kwh": 0.37, "h_ao": 45.0, "h_am": 192.0, "h_mo": 16.0,
                    "margin": 1.1,          # 지난 예열 6번 모두 여유 전 예측 ≥ 실제(안전 쪽). 2노드 학습 계수(preheat_k2)가 곱해진다
                    "aux_on_gap": 1.0, "aux_off_gap": 0.0,   # 보조: 목표−1 아래 켬, 목표에서 끔(aux_control boost_gap_c·boost_off_gap_c와 같게)
                    "step_s": 60}

def p2_cfg(cfg):
    r = dict(PREHEAT2_DEFAULT); r.update((cfg.get("preheat") or {}).get("two_node") or {}); return r

def preheat_model(cfg):
    """'1node'(기존) / '2node' / 'shadow'(결정은 1node, 2node는 계산·기록만)."""
    return (cfg.get("preheat") or {}).get("model", "1node")

def mass_step(tm, t_in, t_out, dt_s, p2):
    """가구 온도 추정 한 걸음(순수): 실측 1층 t_in과 바깥 t_out으로 가구 노드만 적분. tm None이면 t_in에서 시작."""
    if tm is None: return t_in
    if t_in is None or dt_s <= 0: return tm
    to = t_out if t_out is not None else tm
    cm = p2["cm_kwh"] * 3.6e6
    n = max(1, int(dt_s // 600) + 1); h = dt_s / n
    for _ in range(n):
        tm += (p2["h_am"] * (t_in - tm) - p2["h_mo"] * (tm - to)) / cm * h
    return tm

def lead2_hours(p2, t_in, t_mass, t_out, p_main, aux_w, target, max_h):
    """2노드 시뮬레이션(순수): 지금 공기 t_in·가구 t_mass에서 메인 p_main(+보조 aux_w, 실제 켜는 조건대로)을 켜고
       바깥 t_out(예보 최저)일 때 공기가 target에 닿는 시간(h, 여유 계수 전). max_h 안에 못 닿으면 None."""
    if t_in >= target: return 0.0
    ta = float(t_in); tm = float(t_mass if t_mass is not None else t_in); to = 0.0 if t_out is None else float(t_out)
    ca = p2["ca_kwh"] * 3.6e6; cm = p2["cm_kwh"] * 3.6e6; dt = p2["step_s"]
    aux_on = aux_w > 0; t = 0.0
    while t < max_h * 3600.0:
        if aux_w > 0:
            if ta < target - p2["aux_on_gap"]: aux_on = True
            elif ta >= target - p2["aux_off_gap"]: aux_on = False
        P = (p_main or 0) + (aux_w if aux_on else 0)
        dta = (P - p2["h_am"] * (ta - tm) - p2["h_ao"] * (ta - to)) / ca
        dtm = (p2["h_am"] * (ta - tm) - p2["h_mo"] * (tm - to)) / cm
        ta += dta * dt; tm += dtm * dt; t += dt
        if ta >= target: return t / 3600.0
    return None

# ── 일사 반영(그림자, 11-22) ─────────────────────────────────────────────────────
# 맑은 날 1층 일사 이득(W) — 11-22(무인, 맑음) 2노드 역산: 08시 0.4 · 09시 1.1 · 10~12시 1.6~1.7 · 13시 1.4 kW.
# 오후 꼬리는 11-21 참고. (시, W) 선형 보간, 해 진 뒤 0. 동창 68°·남창 158°라 정오 전후가 넓게 높다.
SOLAR_CLEAR_W = [(7.3, 0.0), (8.5, 450.0), (9.5, 1100.0), (10.5, 1550.0), (11.5, 1650.0), (12.5, 1550.0),
                 (13.5, 1350.0), (14.5, 1100.0), (15.5, 600.0), (16.5, 200.0), (17.3, 0.0)]
SKY_FACTOR = {1: 1.0, 2: 0.75, 3: 0.5, 4: 0.15}   # 기상청 SKY 1맑음 3구름많음 4흐림. 비·눈(pty>0)은 0.1
SOLAR_CFG_DEFAULT = {"scale": 0.8,        # 역산 곡선을 20% 깎아 씀(늦게 켜는 쪽 실수가 더 나쁨)
                     "slack_min": 15,     # 도착 15분 전까지 목표 도달
                     "step_s": 120, "cand_min": 10,
                     "cool_mult": 1.5}  # 히터 끈 동안 바깥 손실 배수: 11-21 밤 1층이 2노드보다 3°C 빨리 식음(열이 다락으로) → 이르게 켜는 쪽

def solar_clear_w(hour):
    """맑은 날 일사 이득(W, 순수). hour = 지역시각(소수 시)."""
    pts = SOLAR_CLEAR_W
    if hour <= pts[0][0] or hour >= pts[-1][0]: return 0.0
    for (h0, w0), (h1, w1) in zip(pts, pts[1:]):
        if h0 <= hour <= h1:
            return w0 + (w1 - w0) * (hour - h0) / (h1 - h0)
    return 0.0

def fc_at(hourly, ts):
    """forecast.json hourly에서 ts(epoch초)에 가장 가까운(±90분) 시간 예보 dict, 없으면 None(순수)."""
    best = None
    for h in hourly or []:
        if "ms" not in h: continue
        d = abs(h["ms"] / 1000.0 - ts)
        if d <= 5400 and (best is None or d < best[0]): best = (d, h)
    return best[1] if best else None

def solar_w(ts, hourly, scale=1.0):
    """ts 시각 예상 일사 이득(W, 순수): 맑은 날 곡선 × 예보 하늘 계수 × scale. 예보가 없으면 0(보수적)."""
    lt = time.localtime(ts); hr = lt.tm_hour + lt.tm_min / 60.0
    clear = solar_clear_w(hr)
    if clear <= 0: return 0.0
    h = fc_at(hourly, ts)
    if not h: return 0.0
    f = 0.1 if (h.get("pty") or 0) > 0 else SKY_FACTOR.get(h.get("sky"), 0.0)
    return clear * f * scale

def solar_start(p2, t_in, t_mass, now_ts, arr_ts, target, p_main, aux_w, hourly, t_out_default, max_h, scfg=None):
    """일사 반영 2노드: 도착 arr_ts−slack까지 target에 닿는 '가장 늦은' 히터 시작 시각(epoch, 순수).
       지금(now_ts) 공기 t_in·가구 t_mass에서 출발, 시작 전엔 히터 끔(식음 + 일사), 시작 뒤 메인(+보조, 켜는 조건대로).
       바깥 = 예보 시간별 기온(없으면 t_out_default). 시작 후보는 cand_min분 간격, 가장 이른 후보는 max(now, arr−max_h).
       아무 후보로도 못 닿으면 가장 이른 후보를 돌려준다. 반환 (시작 epoch, 그 시작으로 도착 때 예상 공기°C)."""
    c = dict(SOLAR_CFG_DEFAULT); c.update(scfg or {})
    goal_ts = arr_ts - c["slack_min"] * 60.0
    if t_in is None or goal_ts <= now_ts: return now_ts, t_in
    ca = p2["ca_kwh"] * 3.6e6; cm = p2["cm_kwh"] * 3.6e6; dt = float(c["step_s"])
    # 시간 격자별 바깥·일사를 한 번만 계산
    grid = []; t = now_ts
    while t < goal_ts:
        h = fc_at(hourly, t)
        to = float(h["tmp"]) if h and h.get("tmp") is not None else (0.0 if t_out_default is None else float(t_out_default))
        grid.append((t, to, solar_w(t, hourly, c["scale"]))); t += dt
    tm0 = float(t_mass if t_mass is not None else t_in)

    def run(start):
        ta = float(t_in); tm = tm0; aux_on = False
        for t, to, sw in grid:
            P = 0.0
            if t >= start:
                if aux_w > 0:
                    if ta < target - p2["aux_on_gap"]: aux_on = True
                    elif ta >= target - p2["aux_off_gap"]: aux_on = False
                P = (p_main or 0) + (aux_w if aux_on else 0)
            hao = p2["h_ao"] * (c["cool_mult"] if t < start else 1.0)
            dta = (P + sw - p2["h_am"] * (ta - tm) - hao * (ta - to)) / ca
            dtm = (p2["h_am"] * (ta - tm) - p2["h_mo"] * (tm - to)) / cm
            ta += dta * dt; tm += dtm * dt
            if t >= start and ta >= target: return True, ta
        return False, ta

    earliest = max(now_ts, arr_ts - max_h * 3600.0)
    cand = goal_ts; step = c["cand_min"] * 60.0
    last = None
    while cand >= earliest:
        ok, ta = run(cand)
        if ok: return cand, round(ta, 1)
        last = (cand, ta); cand -= step
    ok, ta = run(earliest)
    return earliest, round(ta, 1)


def preheat_lead_hours2(cfg, t_in, t_out, P=None, t_mass=None, aux_w=0.0, learn=1.0):
    """2노드 선행시간(h): 시뮬레이션 × margin × 학습 계수, max_lead_hours로 자름. P는 메인+보조 합(aux_w는 그중 보조)."""
    p = cfg["preheat"]; p2 = p2_cfg(cfg); maxlead = p["max_lead_hours"]
    if t_in is None: return maxlead
    tgt = p["target_temp"]
    if t_in >= tgt: return 0.0
    P = P or p["heater_watts"]; aux_w = min(aux_w or 0.0, P)
    h = lead2_hours(p2, t_in, t_mass, t_out, P - aux_w, aux_w, tgt, maxlead)
    if h is None: return maxlead
    return max(0.0, min(h * p2["margin"] * learn, maxlead))

def preheat_lead_hours(cfg, t_in, t_out, P=None, t_mass=None, aux_w=0.0, learn=1.0):
    if preheat_model(cfg) == "2node":
        return preheat_lead_hours2(cfg, t_in, t_out, P, t_mass, aux_w, learn)
    return preheat_lead_hours1(cfg, t_in, t_out, P, learn)

def preheat_lead_hours1(cfg, t_in, t_out, P=None, learn=1.0):
    p = cfg["preheat"]
    # 식은 집을 데울 때(11-20 실측): 히터 열의 일부가 벽·가구를 데우는 데 들어가 실내 공기는 '유효 출력' heat_eff×P로,
    # 더 짧은 시정수 heat_tau_hours로 다가간다(1층 8.8→19°C/6h, 바깥 0~1°C: heat_eff 0.62, heat_tau 6.3h).
    # 식는 쪽 시정수 tau_hours(밤 실측 중앙값 12h)는 예고 시뮬레이션(predict_arrival_start)에서 쓴다.
    tgt, ua = p["target_temp"], p["ua_w_per_k"]
    tau = p.get("heat_tau_hours", p["tau_hours"]); eff = p.get("heat_eff", 1.0)
    P = P or p["heater_watts"]   # 실측 단 W가 있으면 그것(1단으로 두면 선행시간·도달가능이 달라진다)
    margin, maxlead = p["margin"] * learn, p["max_lead_hours"]
    if t_in is None:        return maxlead          # 온도 모르면 안전하게 최대 선행
    if t_in >= tgt:         return 0.0
    if t_out is None: t_out = 0.0                    # 외기 모르면 0°C 가정(보수적)
    t_eq = t_out + eff * P / ua
    if t_eq <= tgt + 1:     return maxlead           # 그 외기선 목표 도달 어려움 → 최대 선행
    lead = tau * math.log((t_eq - t_in) / (t_eq - tgt)) * margin
    return max(0.0, min(lead, maxlead))

def default_state(cfg):
    f = cfg["frost"]
    return {"mode":"frost","on":f["on"],"off":f["off"],"source":"default",
            "since":now(),"last_cmd_ts":0,"relay":None}

LEARN_KEEP = 5            # 최근 예열 몇 번을 볼지
LEARN_MIN, LEARN_MAX = 0.8, 1.6   # 학습 계수 범위(한 번의 이상한 예열로 크게 흔들리지 않게)
# 볕 든 예열은 학습에서 뺀다(12-20): 해가 데워 준 만큼 비율이 작게 나와(0.8) 흐린 날 예열을 늦게 만든다.
# 예열 중 '지금 시각 하늘 상태 × 맑은 날 곡선'을 적분한 추정 일사(kWh)가 이 값 이상이면 기록만 하고 계수엔 안 넣음.
# 맑은 날 아침 08:30~11시 ≈ 2.9kWh, 흐림(SKY 4) ≈ 0.4kWh, 밤에 끝난 예열 = 0.
SUN_SKIP_KWH = 1.0


def learn_key(model):
    """모델별 학습 기록 키: 1노드 preheat_k, 2노드 preheat_k2(1노드 비율은 2노드에 맞지 않아 따로 쌓는다)."""
    return "preheat_k2" if model == "2node" else "preheat_k"

def learned_factor(st, model=None):
    """최근 예열들의 '실제 걸린 시간 ÷ 예측 선행시간' 중앙값(순수). 기록 없으면 1.0.
    상한에 걸려 잘린 예열은 예측이 잘린 값이라 학습에서 뺀다(preheat_k에 넣지 않음)."""
    ks = [k for k in (st.get(learn_key(model)) or [])[-LEARN_KEEP:] if isinstance(k, (int, float))]
    if not ks:
        return 1.0
    ks = sorted(ks); m = ks[len(ks) // 2] if len(ks) % 2 else (ks[len(ks) // 2 - 1] + ks[len(ks) // 2]) / 2
    return max(LEARN_MIN, min(LEARN_MAX, m))


def arrival_plan(cfg, st, t_in, t_out_fc, P=None, aux_w=0.0, model=None):
    """도착 예약(st["arrival"]={"ts","target"})의 시작 시각(epoch)과 선행시간(h). 예약 없으면 (None, None). 순수.
       st["t_mass"](2노드 가구 온도 추정)이 있으면 2노드가 쓴다. model로 '1node'/'2node'를 강제할 수 있다(그림자 계산용)."""
    arr = st.get("arrival")
    if not arr or not arr.get("ts"): return None, None
    cfg2 = dict(cfg); pre = dict(cfg["preheat"]); pre["target_temp"] = arr.get("target", cfg["comfort"]["on"]); cfg2["preheat"] = pre
    if model: pre["model"] = model
    # 지난 예열들이 늦었으면 더 일찍, 일렀으면 덜 일찍(학습 계수, 모델별)
    lead = preheat_lead_hours(cfg2, t_in, t_out_fc, P, st.get("t_mass"), aux_w,
                              learned_factor(st, "2node" if pre.get("model") == "2node" else "1node"))
    return arr["ts"] - lead * 3600.0, lead

def forecast_series(path=FORECAST):
    """forecast.json 시간별 예보 → [(epoch초, 기온)] 시간순. 없으면 []."""
    try:
        fc = json.load(open(path))
        return sorted((h["ms"] / 1000.0, float(h["tmp"])) for h in fc.get("hourly", []) if "tmp" in h and "ms" in h)
    except Exception:
        return []

def predict_arrival_start(cfg, st, t_in, now_ts, series, t_out_now=None, P=None, step=600, aux_w=0.0):
    """도착 예약의 '예상' 시작 시각(표시용, 순수). 지금 실내 t_in에서 출발해, 시작 전까지 실내가 예보 기온 쪽으로
       열시정수(tau)대로 식고(동파 모드 하한 frost.on은 히터가 지킴) 그 시점의 온도·남은 기간 예보 최저로 선행시간을 다시 구해
       시작 조건이 처음 맞는 시각을 찾는다. 실제 켜기는 매분 실측으로 판단(arrival_plan) — 이 값은 며칠 전 예고용.
       예보가 없는 구간은 예보 최저(없으면 지금 외기, 그것도 없으면 0°C)로 본다. 반환 (시작 epoch, 그때 예상 실내°C, 선행 h) 또는 (None,)*3."""
    arr = st.get("arrival")
    if not arr or not arr.get("ts") or t_in is None: return None, None, None
    arr_ts = arr["ts"]
    cfg2 = dict(cfg); pre = dict(cfg["preheat"]); pre["target_temp"] = arr.get("target", cfg["comfort"]["on"]); cfg2["preheat"] = pre
    tau_s = cfg["preheat"]["tau_hours"] * 3600.0
    floor = cfg["frost"]["on"]
    beyond = min([t for _, t in series]) if series else (t_out_now if t_out_now is not None else 0.0)
    def t_at(ts):
        if not series or ts > series[-1][0] + 3600 or ts < series[0][0] - 3600:
            return beyond if (not series or ts > series[-1][0]) else (t_out_now if t_out_now is not None else series[0][1])
        return min(series, key=lambda x: abs(x[0] - ts))[1]
    def fmin(a, b):
        xs = [t for ts, t in series if a - 3600 <= ts <= b]
        if not series or b > series[-1][0]: xs.append(beyond)
        return min(xs) if xs else beyond
    T, s = float(t_in), float(now_ts)
    two = preheat_model(cfg) == "2node"; p2 = p2_cfg(cfg); M = st.get("t_mass", T)
    if M is None: M = T
    while s < arr_ts:
        lead = preheat_lead_hours(cfg2, T, fmin(s, arr_ts), P, M, aux_w)
        if s >= arr_ts - lead * 3600.0: return s, round(T, 1), lead
        To = t_at(s)
        if two:   # 2노드: 공기·가구가 함께 식는다(동파 하한은 히터가 지킴)
            ca = p2["ca_kwh"] * 3.6e6; cm = p2["cm_kwh"] * 3.6e6
            for _ in range(int(step // 60)):
                dT = (-p2["h_am"] * (T - M) - p2["h_ao"] * (T - To)) / ca; dM = (p2["h_am"] * (T - M) - p2["h_mo"] * (M - To)) / cm
                T = max(floor, T + dT * 60); M += dM * 60
        else:
            T = max(floor, To + (T - To) * math.exp(-step / tau_s)) if T > floor else T
        s += step
    return arr_ts, round(T, 1), 0.0

def schedule_step(cfg, st, t_in, t_out, dtn, tnow, P=None, t_out_fc=None, aux_w=0.0, sun_w=None):
    """스케줄 판단(순수): 도착 예약 / 금요일 예열 / 노쇼 복귀 / 안전 백스톱. st를 제자리 수정, (changed, 로그메시지목록) 반환.
       t_out_fc = 지금~도착 사이 예보 최저(없으면 현재 외기). sun_w = 지금 추정 일사 이득(W, solar_w scale 1; 모르면 None)."""
    p = cfg["preheat"]; changed = False; logs = []
    # ── 도착 예약("도착 16:00"): 예보 최저·실측 단 W로 역산한 시작 시각이 되면 난방(source=arrival) ──
    arr = st.get("arrival")
    if arr and arr.get("ts"):
        noshow_h = cfg.get("arrival_noshow_hours", 3)
        if st["mode"] != "comfort":
            start_ts, lead = arrival_plan(cfg, st, t_in, t_out_fc if t_out_fc is not None else t_out, P, aux_w)
            if tnow >= start_ts:
                c = cfg["comfort"]; on = arr.get("target", c["on"]); off = on + (c["off"] - c["on"])
                st.update(mode="comfort", on=on, off=off, source="arrival", since=tnow); changed = True
                st["preheat_run"] = {"start": tnow, "lead_h": round(lead, 2), "t_in": t_in, "target": on, "arr_ts": arr["ts"],
                                     "capped": lead >= p["max_lead_hours"] - 1e-6, "model": preheat_model(cfg)}
                if preheat_model(cfg) == "shadow":   # 그림자: 2노드가 냈을 선행시간도 남겨 도달 때 비교
                    _s2, l2 = arrival_plan(cfg, st, t_in, t_out_fc if t_out_fc is not None else t_out, P, aux_w, "2node")
                    st["preheat_run"]["lead2_h"] = round(l2, 2); st["preheat_run"]["capped2"] = l2 >= p["max_lead_hours"] - 1e-6
                logs.append("도착 예약 난방 시작: 도착 %s 목표 %s°C, 내부 %s°C 예보외기 %s°C P=%sW, 선행 %.1fh → 난방 %s/%s"
                            % (time.strftime("%m-%d %H:%M", time.localtime(arr["ts"])), on, t_in,
                               t_out_fc if t_out_fc is not None else t_out, int(P) if P else cfg["preheat"]["heater_watts"], lead, on, off))
        if tnow > arr["ts"] + noshow_h * 3600 and st.get("source") == "arrival":
            f = cfg["frost"]; st.update(mode="frost", on=f["on"], off=f["off"], source="noshow", since=tnow); st.pop("arrival", None); changed = True
            logs.append("도착 예약 노쇼(%dh 내 난방 명령 없음) → 동파 복귀, 예약 해제" % noshow_h)
        elif tnow > arr["ts"] + noshow_h * 3600:
            st.pop("arrival", None); changed = True   # 이미 다른 명령으로 모드가 바뀜 → 예약만 정리
    run = st.get("preheat_run")
    if run:
        if st.get("source") != "arrival" or st.get("mode") != "comfort":
            st.pop("preheat_run", None); changed = True       # 도중에 사람이 모드를 바꿈 → 이번 예열은 학습 안 함
            logs.append("예열 학습 생략: 목표 도달 전에 모드가 바뀜")
        if sun_w is not None and st.get("preheat_run"):   # 예열 중 추정 일사 적분(볕 든 예열 판별용)
            last = run.get("sun_ts", run["start"]); dts = tnow - last
            if 0 < dts <= 600: run["sun_wh"] = round(run.get("sun_wh", 0.0) + max(0.0, sun_w) * dts / 3600.0, 1)
            run["sun_ts"] = tnow
        if not st.get("preheat_run"):
            pass
        elif t_in is not None and t_in >= run["target"]:
            actual_h = (tnow - run["start"]) / 3600.0
            sun_kwh = run.get("sun_wh", 0.0) / 1000.0; sunny = sun_kwh >= SUN_SKIP_KWH
            late_min = (tnow - run["arr_ts"]) / 60.0
            msg = "예열 목표 도달: %.1fh 걸림(예측 %.1fh%s%s), 도착 시각 대비 %+.0f분" % (
                actual_h, run["lead_h"], ", 상한에 걸림" if run.get("capped") else "",
                (", 2노드 %.1fh" % run["lead2_h"]) if run.get("lead2_h") is not None else "", late_min)
            if run.get("solar_start"):
                msg += " · 일사 반영이면 %s 시작(실제 %s, %.1fh 늦게)" % (
                    time.strftime("%H:%M", time.localtime(run["solar_start"])), time.strftime("%H:%M", time.localtime(run["start"])),
                    (run["solar_start"] - run["start"]) / 3600.0)
            st["preheat_hist"] = ((st.get("preheat_hist") or []) + [{
                "start": run["start"], "actual_h": round(actual_h, 2), "lead_h": run["lead_h"], "lead2_h": run.get("lead2_h"),
                "t_in": run.get("t_in"), "target": run["target"], "model": run.get("model"),
                "solar_start": run.get("solar_start"), "sun_kwh": round(sun_kwh, 2), "sunny": sunny}])[-20:]
            rmodel = "2node" if run.get("model") == "2node" else "1node"
            if sunny:
                msg += " → 볕 든 예열(추정 일사 %.1fkWh)이라 비율 %.2f는 기록만, 학습 계수엔 안 넣음(지금 %.2f배)" % (
                    sun_kwh, actual_h / run["lead_h"] if run["lead_h"] > 0 else float("nan"), learned_factor(st, rmodel))
            elif not run.get("capped") and run["lead_h"] > 0.3:
                k = actual_h / run["lead_h"]; key = learn_key(rmodel)
                st[key] = ((st.get(key) or []) + [round(k, 3)])[-LEARN_KEEP:]
                msg += " → 비율 %.2f 기록, 다음 여유 계수 %.2f배" % (k, learned_factor(st, rmodel))
            elif run.get("capped") and late_min > 0:
                msg += " → 상한(max_lead_hours) 때문에 늦음: 상한을 늘리거나 보조 히터 확인"
            if run.get("lead2_h") and rmodel != "2node" and not run.get("capped2") and not sunny:   # 그림자: 2노드 비율도 쌓아 둔다
                st["preheat_k2"] = ((st.get("preheat_k2") or []) + [round(actual_h / run["lead2_h"], 3)])[-LEARN_KEEP:]
            st.pop("preheat_run", None); changed = True
            logs.append(msg)
        elif tnow > run["arr_ts"] + 6 * 3600:
            st.pop("preheat_run", None); changed = True       # 도착 6시간 지나도 못 닿음(이상) → 정리
            logs.append("예열 학습 생략: 도착 6시간 뒤에도 목표 미도달")
    if p.get("enabled") and dtn.weekday() == p["weekday"]:
        target = dtn.replace(hour=p["target_hour"], minute=p["target_min"], second=0, microsecond=0)
        if dtn < target and st["mode"] == "frost":
            lead = preheat_lead_hours(cfg, t_in, t_out, P, st.get("t_mass"), aux_w)
            if dtn >= target - datetime.timedelta(hours=lead):
                c = cfg["comfort"]
                st.update(mode="comfort", on=c["on"], off=c["off"], source="preheat", since=tnow); changed = True
                logs.append("예열 시작: 목표 %s°C@%02d:%02d, 내부 %s°C 외기 %s°C, 선행 %.1fh → 난방 %s/%s"
                            % (p["target_temp"], p["target_hour"], p["target_min"], t_in, t_out, lead, c["on"], c["off"]))
    # 노쇼 복귀: 예열(source=preheat)이 시작된 날 0시 + noshow_hour 까지 '난방' 명령이 없으면 동파 복귀.
    # 금요일 블록 밖에서 판정해야 한다(noshow=토 00:00이라 금요일엔 영원히 참이 될 수 없음).
    if p.get("enabled") and st.get("source") == "preheat":
        try: base = datetime.datetime.fromtimestamp(st.get("since", tnow))
        except Exception: base = dtn
        noshow_at = base.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(hours=p["noshow_hour"])
        if dtn >= noshow_at:
            f = cfg["frost"]; st.update(mode="frost", on=f["on"], off=f["off"], source="noshow", since=tnow); changed = True
            logs.append("노쇼(난방 명령 없음) → 동파 복귀")
    if st["mode"] in ("comfort", "sleep") and st.get("source") == "cmd" and st.get("last_cmd_ts", 0) > 0:
        if (tnow - st["last_cmd_ts"]) > cfg["backstop_comfort_hours"]*3600:
            f = cfg["frost"]; st.update(mode="frost", on=f["on"], off=f["off"], source="backstop", since=tnow); changed = True
            logs.append("안전 백스톱: 재실모드 %sh 무신호 → 동파 복귀" % cfg["backstop_comfort_hours"])
    return changed, logs

def control_sensor(cfg, mode):
    """제어센서는 mode에서 유도(취침=다락, 그 외=기본)."""
    if mode == "sleep":
        return cfg.get("sleep", {}).get("sensor", cfg["sensor"])
    return cfg["sensor"]

# ── 실내 센서 이중화(1층 ↔ 다락) ─────────────────────────────────────────────
# 실내 센서 둘은 열성층화로 차이가 있다(실측: 난방 중 다락이 ~2°C, 난방 끈 뒤 밤엔 ~4°C 더 따뜻).
# 둘 다 살아 있을 때 차이 delta(=다락−1층)를 천천히 학습해 두고, 한쪽이 죽으면 다른 쪽 + delta 로 대신한다.
RED_DEFAULT = {"delta_init": 3.0, "tau_min": 60, "fallback_margin_frost": 1.5,
               "disagree_c": 5.0, "valid_min": -30.0, "valid_max": 60.0}

def red_cfg(cfg):
    r = dict(RED_DEFAULT); r.update(cfg.get("redundancy", {})); return r

def indoor_pair(cfg):
    """(기본센서=1층, 보조센서=다락). 다락 미설정이면 보조 없음."""
    a = cfg["sensor"]; b = cfg.get("sleep", {}).get("sensor")
    return a, (b if b and b != a else None)

def sensor_ok(temp, t_ms, now_ms, stale_ms, vmin=-30.0, vmax=60.0):
    """센서값 사용가능(순수): 값 있음 + 신선함 + 물리적으로 그럴듯한 범위."""
    if temp is None or t_ms is None: return False
    if (now_ms - t_ms) > stale_ms:   return False
    return vmin <= temp <= vmax

def update_delta(delta, t_attic, t_floor, dt, tau_s, clamp=10.0):
    """delta(=다락−1층) 지수이동평균 갱신(순수). 둘 다 정상일 때만 부를 것."""
    if dt <= 0: return delta
    a = min(1.0, dt / float(tau_s))
    d = delta + a * ((t_attic - t_floor) - delta)
    return max(-clamp, min(clamp, d))

def fuse_control(mode, t_ctl, ctl_ok, t_oth, oth_ok, d, r):
    """제어온도 결정(순수). d = 기대차(제어센서 − 다른센서).
       반환 (온도 또는 None, 출처). 출처: primary / primary-only / fallback / disagree / disagree-min / none.
       동파모드에선 항상 '더 춥게' 보는 쪽(=더 일찍 켜는 쪽)으로 치우친다."""
    margin = r["fallback_margin_frost"] if mode == "frost" else 0.0
    if ctl_ok and oth_ok:
        est = t_oth + d
        if abs(t_ctl - est) > r["disagree_c"]:
            if mode == "frost": return min(t_ctl, est - margin), "disagree-min"
            return t_ctl, "disagree"
        return t_ctl, "primary"
    if ctl_ok: return t_ctl, "primary-only"
    if oth_ok: return t_oth + d - margin, "fallback"
    return None, "none"

# ── 데드맨(fail-on): Pi·공유기가 죽으면 플러그가 스스로 켜지게 ─────────────────────
# 플러그 카운트다운(DP9)은 '현재 상태를 뒤집는다'(2026-11-04 집 플러그로 확인: 꺼짐→켜짐, 삭제·재설정 가능).
# 꺼져 있는 동안 sec(30분) 카운트다운을 rearm_sec(5분)마다 다시 걸어 계속 미룬다 → Pi가 살아 있으면 안 터진다.
# 켜질 땐 반드시 지운다(남아 있으면 sec 뒤 꺼져 버림). 히터 다이얼(최대)이 켜짐 고착 시 상한.
DM_DEFAULT = {"enabled": True, "dp": 9, "sec": 1800, "rearm_sec": 300}

def dm_cfg(cfg):
    r = dict(DM_DEFAULT); r.update(cfg.get("deadman", {})); return r

def deadman_action(relay, cd_reported, armed_age, dm):
    """데드맨 판단(순수). 반환 ("arm", 초) / ("clear", 0) / None.
       relay=실측 릴레이(None=모름), cd_reported=플러그가 보고한 남은 초(None=보고 없음),
       armed_age=마지막으로 건 뒤 지난 초(None=건 적 없음)."""
    if not dm.get("enabled") or relay is None:
        return None
    if relay:
        return ("clear", 0) if (cd_reported or armed_age is not None) else None
    if armed_age is None or armed_age >= dm["rearm_sec"] or cd_reported == 0:
        return ("arm", int(dm["sec"]))
    return None

def manual_decide(manual, tnow, mode, t_ctl, ctl_stale, cfg):
    """수동 우선 시간(순수). 사람이 버튼·앱으로 바꾼 상태를 hold_min 동안 존중한다.
    반환 (want, active, why): want=None이면 손대지 않음(수동 상태 유지), True/False면 그 상태로 강제.
    안전 우선: 동파 위험(t ≤ frost.on)이거나 온도 미상인 동파 모드면 켬, 수동 켬이 max_temp에 닿으면 끔(그리고 수동 해제)."""
    mo = cfg.get("manual_override") or {}
    if not manual or not mo.get("enabled", True) or tnow >= manual.get("until", 0):
        return None, False, ""
    frost_on = cfg["frost"]["on"]
    if ctl_stale or t_ctl is None:
        if mode == "frost" and not manual.get("state"):
            return True, False, "온도 미상(동파 모드) — 수동 끔 무시"
        return None, True, "수동 유지(온도 미상)"
    if t_ctl <= frost_on and not manual.get("state"):
        return True, False, "동파 위험 %.1f°C — 수동 끔 무시" % t_ctl
    if manual.get("state") and t_ctl >= mo.get("max_temp", 27):
        return False, False, "수동 켬 상한 %.1f°C 도달 — 끔" % t_ctl
    return None, True, "수동 유지 %d분 남음" % max(0, int((manual["until"] - tnow) / 60))

def decide_relay(mode, on_th, off_th, t_ctl, ctl_stale, cur_relay):
    """히스테리시스 판단(순수): 원하는 릴레이 상태. 온도미상이면 동파=ON, 그 외=현상유지."""
    if ctl_stale:
        return True if mode == "frost" else cur_relay
    if t_ctl <= on_th: return True   # 경계값(=on_th) 보고 시 즉시 ON (값 격자 0.5°C+느린 갱신 보정)
    if t_ctl >= off_th: return False  # 경계값(=off_th) 보고 시 즉시 OFF → 오버슈트·초과가열 감소
    return cur_relay

def assist_hold_decide(mode, off_th, t_ctl, ctl_stale, cur_relay, want, hold, aux_recent, margin=0.5, source=None):
    """(순수) 12-26 사용자: 메인만으론 부족해 보조가 합세한 주기에 끔 기준에 닿으면 보조만 끄고 메인은 계속.
    → (want, hold). 메인은 끔 기준+margin(과열 상한)에서만 끔. comfort·센서 정상·메인 켜짐일 때만, 메인이 꺼지면 해제.
    무인 도착 예열(source=arrival)은 제외 — 보조 규칙(aux_control 3)이 따로 있고 사람 없을 때 0.5°C 더 데울 이유 없음."""
    if mode != "comfort" or source == "arrival" or ctl_stale or not cur_relay:
        return want, False
    if t_ctl >= off_th + margin:
        return False, False
    if want is False and (hold or aux_recent):
        return True, True
    return want, hold


def aux_recent_on(path=None, now_ts=None, window_s=180):
    """aux_log.csv 마지막 몇 줄에 window_s 안의 켜짐(on=1)이 있는지. 보조가 같은 분에 먼저 꺼져도 합세 주기로 본다."""
    now_ts = time.time() if now_ts is None else now_ts
    try:
        with open(path or os.path.join(BASE, "aux_log.csv"), "rb") as fh:
            fh.seek(0, 2); fh.seek(max(0, fh.tell() - 400))
            lines = fh.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return False
    for ln in lines[-5:]:
        f = ln.split(",")
        try:
            ts = time.mktime(datetime.datetime.strptime(f[0], "%Y-%m-%d %H:%M:%S").timetuple())
            if f[1].strip() == "1" and now_ts - ts <= window_s:
                return True
        except (ValueError, IndexError):
            continue
    return False


def apply_relay(d, want):
    (d.turn_on() if want else d.turn_off())
    time.sleep(1)
    s = d.status().get("dps", {})
    return bool(s.get("1")), s.get("19",0)/10.0, s.get("20",0)/10.0   # relay, W, V

SELFTEST_LOCK = os.path.join(BASE, "selftest.lock")


def guard_recent_act(last_act, now_ts, window=180):
    """플러그 가드 last_act("[DRY ]ON|OFF 이유 @유닉스시각") → 최근 window초 안의 실제 조작이면 True(순수)."""
    if not last_act or last_act.startswith("DRY") or "@" not in last_act:
        return False
    try:
        ts = float(last_act.rsplit("@", 1)[1])
    except ValueError:
        return False
    return 0 <= now_ts - ts <= window


def external_actor(dev, now_ts):
    """플러그 상태가 Pi 명령과 어긋났을 때, 사람이 아닌 원인이면 그 이름(자가점검·동파 가드), 아니면 None."""
    try:
        if now_ts - os.path.getmtime(SELFTEST_LOCK) <= 180:
            return "자가점검"
    except OSError:
        pass
    if (dev.get("type") or "").lower() == "shelly":
        try:
            import urllib.request
            g = json.loads(urllib.request.urlopen("http://%s/script/1/status" % dev["ip"], timeout=3).read().decode())
            if guard_recent_act(g.get("last_act", ""), now_ts):
                return "동파 가드(%s)" % g.get("last_act")
        except Exception:
            pass
    return None


def main():
    import sys; sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))   # 루트 심볼릭 링크로 실행돼도 heater/ 모듈 찾기
    from shelly_plug import make_device   # type=shelly → Shelly HTTP RPC, 그 외 → tinytuya(지연 임포트)
    dev = get_device()
    if not dev:
        log("tuya_keys.json에 기기 없음 — 종료"); return
    d = make_device(dev)
    log("히터 제어 시작: %s @ %s %s" % (dev.get("name"), dev["ip"],
        "Shelly" if (dev.get("type") or "").lower() == "shelly" else "Tuya v%s" % dev.get("version")))

    last_hb = 0; last_stale_log = 0
    dm_armed_ts = None; dm_err_log = 0; dm_logged = False
    # ── 계측 누적(heater_status.json에서 복원; 제어와 독립. 재시작 시 acct_last=None → 첫 주기 적분 안 함) ──
    _ss = load(STATUS, {})
    total_wh = _ss.get("total_wh", 0.0); day_wh = _ss.get("day_wh", 0.0)
    day_date = _ss.get("day_date", datetime.date.today().isoformat())
    acct_last = None
    hr = {"key": None, "wdt": 0.0, "tin_dt": 0.0, "tout_dt": 0.0, "dt": 0.0, "on_dt": 0.0, "tin0": None, "tin1": None}
    fault_dt = 0.0; fault_active = False; fail_streak = 0
    seen_status = False   # 시작 후 첫 상태 읽기에서는 수동 감지 안 함(Pi가 꺼진 동안 가드·데드맨이 바꾼 것을 오인 방지)
    # ── 센서 이중화 상태: delta(=다락−1층) 학습값은 재시작해도 이어가도록 status에서 복원 ──
    delta = _ss.get("delta_attic_floor", red_cfg(load(CFG, {}) or {})["delta_init"])
    red_last = None; last_src = None; last_sensor_warn = {}
    prev_mode = None   # 모드 전환을 정확한 시각으로 로깅(현황 30분 간격 보완)
    stage = _ss.get("stage"); stage_w = _ss.get("stage_w")   # 단수(실측 W로 인식, 재시작 시 복원)
    on_since = None; thist = collections.deque(); advice = None; advice_log = 0.0
    wbuf = collections.deque(maxlen=5)   # 단수 인식용: 켜진 지 STAGE_SETTLE_SEC 지난 W 표본
    t_mass = _ss.get("t_mass"); t_mass_ts = None   # 2노드 가구 온도 추정(첫 주기는 1층 값에서 시작)
    aux_warn_ts = 0.0
    sol_cache = (0.0, None, None)   # (계산 시각, 일사 반영 시작 epoch, 그때 도착 예상 공기°C) — 그림자
    while True:
        poll = 60
        try:
            cfg = load(CFG, None)
            if not cfg: log("설정파일 없음"); time.sleep(30); continue
            poll = cfg.get("poll_sec", 60)
            st = load(STATE, None)
            if not st: st = default_state(cfg); save_atomic(STATE, st)

            R = red_cfg(cfg); now_ms = now() * 1000; stale_ms = cfg["stale_temp_min"] * 60 * 1000
            def _ok(t, ms): return sensor_ok(t, ms, now_ms, stale_ms, R["valid_min"], R["valid_max"])
            floor_s, attic_s = indoor_pair(cfg)
            t_in, t_ms = read_temp(floor_s)
            stale = not _ok(t_in, t_ms)                       # 계측(전력량·열모델)은 1층 '실측'만 사용
            t_at, ta_ms = read_temp(attic_s) if attic_s else (None, None)
            at_ok = bool(attic_s) and _ok(t_at, ta_ms)
            t_out, to_ms = read_temp(cfg["preheat"].get("outdoor_sensor", ""))
            if not _ok(t_out, to_ms): t_out = None            # 외기 미상 → 예열은 0°C 가정(기존 동작)

            # ── 이중화: 둘 다 정상이면 delta 학습, 센서 이상은 30분마다 경고 ──
            _t = now(); _dtr = (_t - red_last) if red_last else 0.0; red_last = _t
            if _dtr < 0 or _dtr > 2 * poll: _dtr = 0.0
            # 둘이 크게 어긋나면(한쪽 고장 의심) 학습 중단 — 고장값이 delta에 스며드는 것 방지
            if (not stale) and at_ok and abs((t_at - t_in) - delta) <= R["disagree_c"]:
                delta = update_delta(delta, t_at, t_in, _dtr, R["tau_min"] * 60)
            for _nm, _good, _tv in ((floor_s, not stale, t_in), (attic_s, at_ok, t_at)):
                if _nm and not _good and _t - last_sensor_warn.get(_nm, 0) > 1800:
                    log("⚠ 센서 이상(%s): %s" % (_nm, "수신 끊김" if _tv is None else "오래됐거나 범위 밖(%s°C)" % _tv))
                    last_sensor_warn[_nm] = _t
            # 예열 판단용 1층 온도: 1층이 죽어도 다락+delta로 추정(보수적=더 춥게)
            t_floor_est, _ = fuse_control("frost", t_in, not stale, t_at, at_ok, -delta, R)

            # ── 스케줄: 금요일 적응형 예열 / 노쇼 복귀 / 안전 백스톱 ──
            _arr = st.get("arrival") or {}
            _t_fc = forecast_min_temp(hours=max(1.0, (_arr["ts"] - now()) / 3600.0)) if _arr.get("ts") else None
            _aux_st = load_aux_status()
            p_pre = preheat_power(cfg, stage_w, _aux_st)   # 메인 + (응답하는) 보조 히터
            aux_pre = max(0.0, p_pre - (stage_w or cfg["preheat"]["heater_watts"]))
            if st.get("arrival") and aux_pre == 0 and now() - aux_warn_ts > 3 * 3600:
                aux_warn_ts = now()
                log("⚠ 도착 예열 계산에서 보조 히터 제외 — %s" % (
                    "보조 '가열 안 됨' 기록(본체 스위치 확인)" if (_aux_st or {}).get("heat_ok") is False
                    else "보조 플러그 상태 없음·오래됨"))
            # 2노드 가구 온도 추정: 1층 실측을 따라 매분 적분(1층이 죽으면 멈춤). 재시작해도 status에서 이어감
            _tm_now = now()
            if not stale:
                t_mass = mass_step(t_mass, t_in, t_out, (_tm_now - t_mass_ts) if t_mass_ts else 0.0, p2_cfg(cfg))
                t_mass_ts = _tm_now
            st["t_mass"] = round(t_mass, 2) if t_mass is not None else None
            _sun_w = None
            if st.get("preheat_run"):
                try: _sun_w = solar_w(now(), json.load(open(FORECAST)).get("hourly") or [])
                except Exception: _sun_w = None
            changed, slogs = schedule_step(cfg, st, t_floor_est, t_out, datetime.datetime.now(), now(), p_pre, _t_fc, aux_pre, _sun_w)
            arr_start, arr_lead = arrival_plan(cfg, st, t_floor_est, _t_fc if _t_fc is not None else t_out, p_pre, aux_pre) if st.get("arrival") else (None, None)
            arr_lead2 = (arrival_plan(cfg, st, t_floor_est, _t_fc if _t_fc is not None else t_out, p_pre, aux_pre, "2node")[1]
                         if st.get("arrival") and preheat_model(cfg) != "2node" else None)
            arr_pred = (predict_arrival_start(cfg, st, t_floor_est, now(), forecast_series(), t_out, p_pre, aux_w=aux_pre)
                        if st.get("arrival") and st.get("mode") != "comfort" else (None, None, None))
            # ── 일사 반영 2노드(그림자): 예열 전 도착 예약이면 10분마다 '가장 늦은 시작'을 계산해 기록만 ──
            if st.get("arrival") and st.get("mode") != "comfort" and not stale and now() - sol_cache[0] >= 600:
                try:
                    _p2 = p2_cfg(cfg); _arr = st["arrival"]
                    _hr = (json.load(open(FORECAST)).get("hourly") or [])
                    _ss_ts, _ss_ta = solar_start(_p2, t_floor_est, t_mass, now(), _arr["ts"], _arr.get("target", cfg["comfort"]["on"]),
                                                 p_pre - aux_pre, aux_pre, _hr, _t_fc if _t_fc is not None else t_out,
                                                 cfg["preheat"]["max_lead_hours"], (cfg["preheat"].get("solar") or {}))
                    sol_cache = (now(), _ss_ts, _ss_ta)
                except Exception as e:
                    sol_cache = (now(), None, None); log("일사 반영 계산 실패: %s" % e)
            elif not st.get("arrival"):
                sol_cache = (0.0, None, None)
            _run = st.get("preheat_run")
            if _run and "solar_start" not in _run and sol_cache[1]:
                _run["solar_start"] = sol_cache[1]; changed = True
                slogs.append("일사 반영 2노드(그림자): %s 시작이면 도착 때 %.1f°C 예상 — 실제는 지금 시작" % (
                    time.strftime("%m-%d %H:%M", time.localtime(sol_cache[1])), sol_cache[2] if sol_cache[2] is not None else float("nan")))
            for m in slogs: log(m)
            if changed: save_atomic(STATE, st)

            # ── 제어 센서 선택: mode에서 유도(취침=다락, 그 외=기본). state엔 저장 안 함 ──
            #    (백스톱 등으로 mode가 바뀌면 센서도 자동 복귀. 계측용 t_in/stale은 항상 기본센서=1층 유지) ──
            ctl_sensor = control_sensor(cfg, st["mode"])
            if ctl_sensor == floor_s:
                c_t, c_ok, o_t, o_ok, d_exp = t_in, not stale, t_at, at_ok, -delta
            elif ctl_sensor == attic_s:
                c_t, c_ok, o_t, o_ok, d_exp = t_at, at_ok, t_in, not stale, delta
            else:
                c_t, c_ms = read_temp(ctl_sensor); c_ok = _ok(c_t, c_ms); o_t, o_ok, d_exp = None, False, 0.0
            t_ctl, ctl_src = fuse_control(st["mode"], c_t, c_ok, o_t, o_ok, d_exp, R)
            ctl_stale = t_ctl is None
            if t_ctl is not None: t_ctl = round(t_ctl, 1)
            if ctl_src != last_src:
                if last_src is not None or ctl_src != "primary":
                    log("제어온도 출처: %s → %s (%s 기준, 다락−1층 %.1f°C)" % (last_src, ctl_src, ctl_sensor, delta))
                last_src = ctl_src

            # ── 실제 플러그 상태 읽기(앱·수동·정전복구 등 외부변경 자가보정) ──
            cur_relay = st.get("relay"); cur_watt = 0.0; cur_volt = 0.0; cur_kwh_hw = None; status_ok = False
            DM = dm_cfg(cfg); cur_cd = None
            try:
                s = d.status().get("dps", {})
                cur_cd = s.get(str(DM["dp"]))
                cur_relay = bool(s.get("1")); cur_watt = s.get("19", 0) / 10.0; cur_volt = s.get("20", 0) / 10.0
                _e17 = s.get("17"); cur_kwh_hw = (_e17 / 100.0) if _e17 is not None else None   # DP17: 플러그 하드웨어 누적(0.01kWh 단위)
                status_ok = True; fail_streak = 0
                if cur_relay != st.get("relay"):
                    # Pi가 보낸 명령은 즉시 st["relay"]에 반영되므로, 여기서 어긋나면 바깥(버튼·앱·정전복구)이 바꾼 것
                    mo = cfg.get("manual_override") or {}
                    who = external_actor(dev, time.time()) if (seen_status and st.get("relay") is not None) else None
                    if who:
                        log("플러그 %s — %s가 바꿈(수동으로 보지 않고 계속 자동 제어)" % ("ON" if cur_relay else "OFF", who))
                    elif seen_status and st.get("relay") is not None and mo.get("enabled", True):
                        st["manual"] = {"state": cur_relay, "ts": now(), "until": now() + mo.get("hold_min", 120) * 60}
                        log("수동 조작 감지: 플러그 %s → %d분 동안 존중(동파 위험·상한 %s°C는 예외)"
                            % ("ON" if cur_relay else "OFF", mo.get("hold_min", 120), mo.get("max_temp", 27)))
                    st["relay"] = cur_relay; save_atomic(STATE, st)
                seen_status = True
            except Exception as e:
                fail_streak += 1
                log("상태조회 오류(%d연속): %s" % (fail_streak, e))

            # ── 히스테리시스 제어(제어센서 ctl_sensor/t_ctl 기준) ──
            on_th, off_th = st["on"], st["off"]
            # ── 모드 전환 정확 시각 로깅(현황 30분 간격 보완) ──
            if st["mode"] != prev_mode:
                if prev_mode is None:
                    log("모드 시작: %s [%s/%s] %s %s°C (source=%s)"
                        % (st["mode"], on_th, off_th, ctl_sensor, t_ctl, st.get("source")))
                else:
                    log("모드 전환: %s → %s [%s/%s] %s %s°C (source=%s)"
                        % (prev_mode, st["mode"], on_th, off_th, ctl_sensor, t_ctl, st.get("source")))
                prev_mode = st["mode"]
            want = decide_relay(st["mode"], on_th, off_th, t_ctl, ctl_stale, cur_relay)
            hold0 = bool(st.get("assist_hold"))
            want, hold = assist_hold_decide(st["mode"], off_th, t_ctl, ctl_stale, cur_relay, want, hold0,
                                            aux_recent_on() if (cur_relay and not ctl_stale and t_ctl is not None and t_ctl >= off_th) else False,
                                            cfg.get("assist_hold_margin", 0.5), st.get("source"))
            if hold != hold0:
                st["assist_hold"] = hold; save_atomic(STATE, st)
                log("보조 합세 주기: %s°C 끔 기준 도달 → 보조만 끄고 메인 유지(상한 %.1f°C)" % (t_ctl, off_th + cfg.get("assist_hold_margin", 0.5))
                    if hold else "보조 합세 유지 해제(메인 꺼짐·상한·모드 변경)")
            man = st.get("manual")
            if man and st.get("last_cmd_ts", 0) > man.get("ts", 0):   # 그 뒤 모드 명령이 있었으면 수동 해제
                st.pop("manual", None); man = None; save_atomic(STATE, st)
            m_want, m_active, m_why = manual_decide(man, now(), st["mode"], t_ctl, ctl_stale, cfg)
            if man and not m_active:
                if m_want is not None: log("수동 우선 종료: " + m_why)
                elif now() >= man.get("until", 0): log("수동 우선 시간 끝 — 자동 제어 복귀")
                st.pop("manual", None); save_atomic(STATE, st)
            if m_active: want = None
            elif m_want is not None: want = m_want
            if ctl_stale and now() - last_stale_log > 1800:
                log("⚠ 온도 데이터 오래됨(%s) → %s" % (ctl_sensor, "안전가동(ON)" if st["mode"]=="frost" else "현상유지"))
                last_stale_log = now()

            try:
                if want is not None and want != cur_relay:
                    relay, watt, volt = apply_relay(d, want)
                    st["relay"] = relay; save_atomic(STATE, st)
                    cur_relay = relay; cur_watt = watt    # 스냅샷·고장감지가 변경 직후 실측을 쓰도록 갱신
                    log("%s %s°C(%s) [%s %s/%s] → 플러그 %s (%.0fW %.0fV)"
                        % (ctl_sensor, t_ctl, ctl_src, st["mode"], on_th, off_th, "ON" if relay else "OFF", watt, volt))
                elif now() - last_hb > 1800:    # 30분 하트비트(현황 로그)
                    log("현황: %s %s°C 외기 %s°C [%s %s/%s] 플러그 %s (%.0fW)"
                        % (ctl_sensor, t_ctl, t_out, st["mode"], on_th, off_th, "ON" if cur_relay else "OFF", cur_watt))
                    last_hb = now()
            except Exception as e:
                log("플러그 제어 오류: %s" % e)

            # ── 데드맨: 꺼짐이면 30분 뒤 켜짐을 계속 미루고, 켜짐이면 지운다 ──
            if status_ok:
                try:
                    _age = (now() - dm_armed_ts) if dm_armed_ts else None
                    act = deadman_action(cur_relay, cur_cd, _age, DM)
                    if act:
                        r = d.set_value(DM["dp"], act[1])
                        if isinstance(r, dict) and r.get("Error"): raise RuntimeError(r.get("Error"))
                        if act[0] == "arm":
                            dm_armed_ts = now()
                            if not dm_logged:
                                log("데드맨 작동: 꺼짐 동안 %d분 카운트다운을 %d분마다 연장(DP%s)" % (DM["sec"] // 60, DM["rearm_sec"] // 60, DM["dp"]))
                                dm_logged = True
                        else:
                            dm_armed_ts = None
                except Exception as e:
                    if now() - dm_err_log > 1800:
                        log("⚠ 데드맨 설정 실패(DP%s): %s" % (DM["dp"], e)); dm_err_log = now()

            # ── 계측·축적(제어와 완전 분리: 여기서 예외가 나도 제어엔 영향 없음) ──
            try:
                tnow = now()
                dt = (tnow - acct_last) if acct_last else 0.0
                acct_last = tnow
                if dt < 0 or dt > 2 * poll: dt = 0.0           # 재시작/다운타임 후 stale 적분 방지
                # 전력량 적분(상태조회 성공 시만)
                if status_ok and dt > 0:
                    wh = cur_watt * dt / 3600.0; total_wh += wh; day_wh += wh
                # 일일 롤오버
                today = datetime.date.today().isoformat()
                if today != day_date:
                    log("일일 전력량 %s: %.2f kWh (누적 %.1f kWh)" % (day_date, day_wh / 1000.0, total_wh / 1000.0))
                    day_wh = 0.0; day_date = today
                # 시간별 열모델 원시데이터(오프라인 UA/C 피팅용)
                if status_ok and dt > 0 and not stale and t_in is not None:
                    hk = datetime.datetime.now().strftime("%Y-%m-%d %H")
                    if hr["key"] is None: hr["key"] = hk; hr["tin0"] = t_in
                    if hk != hr["key"]:
                        if hr["dt"] > 0:
                            row = "%s:00,%.1f,%.2f,%.2f,%.2f,%.2f,%.2f\n" % (
                                hr["key"], hr["wdt"] / 3600.0, hr["tin_dt"] / hr["dt"], hr["tout_dt"] / hr["dt"],
                                hr["tin0"] if hr["tin0"] is not None else t_in,
                                hr["tin1"] if hr["tin1"] is not None else t_in, hr["on_dt"] / hr["dt"])
                            try:
                                newf = not os.path.exists(ENERGY_CSV)
                                with open(ENERGY_CSV, "a") as f:
                                    if newf: f.write("hour,Wh,mean_Tin,mean_Tout,Tin_start,Tin_end,on_fraction\n")
                                    f.write(row)
                            except Exception: pass
                        hr = {"key": hk, "wdt": 0.0, "tin_dt": 0.0, "tout_dt": 0.0, "dt": 0.0, "on_dt": 0.0, "tin0": t_in, "tin1": t_in}
                    hr["wdt"] += cur_watt * dt; hr["tin_dt"] += t_in * dt
                    hr["tout_dt"] += (t_out if t_out is not None else 0.0) * dt
                    hr["dt"] += dt; hr["tin1"] = t_in
                    if cur_relay: hr["on_dt"] += dt
                # 히터 가열실패 감지(기대가열인데 전력 없음) — 로그만(업링크 없어 경보는 KT 후)
                wmin = cfg.get("fault_min_watt", 100.0); grace = cfg.get("fault_grace_sec", 300.0)
                expecting = status_ok and (not ctl_stale) and (t_ctl is not None) and (t_ctl < on_th) and cur_relay
                if expecting and cur_watt < wmin:
                    fault_dt += dt
                    if fault_dt >= grace and not fault_active:
                        fault_active = True
                        log("⚠ 히터 가열 안됨: 켜짐인데 %.0fW (%s %.1f°C<%s). 히터 자체 스위치/다이얼/콘센트 확인" % (cur_watt, ctl_sensor, t_ctl, on_th))
                else:
                    if fault_active and status_ok and cur_watt >= wmin: log("히터 정상 복귀(%.0fW)" % cur_watt)
                    if not (expecting and cur_watt < wmin): fault_dt = 0.0; fault_active = False
                # 단수 인식(켜져서 전력이 잡힐 때만) · 연속 ON 시간 · 30분 전 대비 하강 여부 · 조언
                if status_ok and cur_relay and cur_watt >= 100:
                    if on_since is not None and tnow - on_since >= STAGE_SETTLE_SEC: wbuf.append(cur_watt)
                    _sg, _sw = stage_from_samples(wbuf, cfg.get("stages", STAGES_DEFAULT))
                    if _sg is not None:
                        if _sg != stage: log("히터 단수 감지: %s단 → %d단 (중앙값 %dW, 표본 %d)" % (stage if stage else "?", _sg, _sw, len(wbuf)))
                        stage, stage_w = _sg, _sw
                elif status_ok and not cur_relay:
                    wbuf.clear()
                if cur_relay and status_ok:
                    on_since = on_since or tnow
                else:
                    on_since = None
                if t_ctl is not None:
                    thist.append((tnow, t_ctl))
                    while thist and tnow - thist[0][0] > 1900: thist.popleft()
                _old = [v for ts_, v in thist if tnow - ts_ >= 1500]
                falling = bool(_old) and t_ctl is not None and t_ctl < _old[0] - 0.05
                on_min = int((tnow - on_since) / 60) if on_since else 0
                new_adv = stage_advice(cfg, st.get("mode"), stage, stage_w, forecast_min_temp(hours=48),
                                       forecast_min_temp(hours=12), t_ctl, on_th, cur_relay, on_min, falling)
                if new_adv != advice or (new_adv and tnow - advice_log > 3600):
                    if new_adv: log("⚠ 단수 조언: " + new_adv)
                    elif advice: log("단수 조언 해제")
                    advice, advice_log = new_adv, tnow
                # 스냅샷(heater_status.json — 서비스만 기록)
                save_atomic(STATUS, {
                    "updated": stamp(), "mode": st.get("mode"), "relay": cur_relay,
                    "watt": round(cur_watt, 0), "volt": round(cur_volt, 1),
                    "hw_kwh": cur_kwh_hw, "today_kwh": round(day_wh / 1000.0, 3), "total_kwh": round(total_wh / 1000.0, 2),
                    "heater_ok": (not fault_active), "status_fail_streak": fail_streak,
                    "day_wh": round(day_wh, 1), "total_wh": round(total_wh, 1), "day_date": day_date,
                    "ctl_sensor": ctl_sensor, "ctl_src": ctl_src, "t_ctl": t_ctl,
                    "sensor_ok": {floor_s: (not stale), **({attic_s: at_ok} if attic_s else {})},
                    "delta_attic_floor": round(delta, 2),
                    "deadman_armed": bool(dm_armed_ts), "countdown_s": cur_cd,
                    "stage": stage, "stage_w": stage_w, "on_minutes": on_min,
                    "advice": advice, "advice_say": advice_speech(advice) if advice else None,
                    "arrival": st.get("arrival"), "arrival_start_est": arr_start, "arrival_lead_h": arr_lead,
                    "t_mass": round(t_mass, 2) if t_mass is not None else None, "preheat_model": preheat_model(cfg),
                    "arrival_lead2_h": round(arr_lead2, 2) if arr_lead2 is not None else None,
                    "arrival_solar_start": sol_cache[1], "arrival_solar_tin": sol_cache[2],
                    "arrival_start_pred": arr_pred[0], "arrival_tin_pred": arr_pred[1], "arrival_lead_pred_h": arr_pred[2],
                    "manual": ({"state": st["manual"]["state"], "left_min": max(0, int((st["manual"]["until"] - now()) / 60))}
                               if st.get("manual") else None)})
                thermal_log(st.get("mode"), cur_relay, cur_watt, cur_volt, t_ctl, delta,
                            floor_s, attic_s, cfg["preheat"].get("outdoor_sensor", ""))
            except Exception as e:
                log("계측 오류: %s" % e)
        except Exception as e:
            log("루프 오류: %s" % e)
        time.sleep(poll)

if __name__ == "__main__":
    main()
