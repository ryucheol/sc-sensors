#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1층 온도 변화율(사용자 12-26) — TV 오버레이·TV 대시보드·시트 '농막_현재' 히터 행이 함께 쓴다.

thermal_log.csv(heater_control 1분 기록)의 1층 온도(t1)를 최소제곱 직선으로 맞춰 °C/h.
계산 구간(사용자 12-26): 메인 히터(thermal_log relay)나 보조 히터(aux_log.csv on)가 켜지거나 꺼지면 그 시각부터
다시 잰다. 단 최대 최근 window_min(12)분 — 30분이면 히터 꺼진 뒤 '오르다 내리는' 꺾임을 못 따라감(12-26 10:07~10:22 ±0 표시, 실제 −0.7°/h).
10분보다 짧으면 0.1°C 한 칸에 ±0.6°/h씩 흔들림. 상태가 바뀐 직후엔 숫자 대신 상황(사용자 12-26):
  켜짐(warm_on_min 8분)·꺼짐(warm_off_min 5분) 동안은 예상값 '🔥 ≈+2.0°/h' / '≈−2.5°/h'(EST_*, 메인·보조 각각 반영, 화면에선 다른 색).
  근거(12-25 16~24시 24번): 처음 3분 기울기의 방향 일치 꺼짐 1/12·켜짐 0/12, 5분 7/12·0/12, 8분 12/12·3/12
  — 켜도 1층 센서는 5~8분 더 내려가고(반응 지연), 꺼지면 몇 분 그대로다가 성층으로 빨리 식음.
표시는 °/h 하나(사용자 12-26: °/10분은 같은 값÷6이라 뺌, 흐름은 1시간 확대 그래프로).
점이 부족하거나 마지막 기록이 max_age_min(5)분보다 오래되면 None.
"""
import os, time, datetime

BASE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LOG = os.path.join(BASE, "thermal_log.csv")
AUX = os.path.join(BASE, "aux_log.csv")
# 메인이 꺼진 직후(숫자 대신) 보여 줄 예상 하락률 = −EST_K × (1층 − 바깥) °C/h (사용자 12-26 "예상값, 색 다르게").
# 12-01~26 comfort 꺼짐 52번(꺼진 뒤 8~12분 기울기 ÷ 실내외 차) 중앙값 0.083, 사분위 0.03~0.105, 평균 오차 1.1°/h
# (맑은 낮엔 햇볕으로 오히려 오르는 경우가 있어 틀림, 밤엔 0.05~0.12 → 오차 작음).
EST_K = 0.085
# 켜진 직후 예상 상승률(사용자 12-26 "가열 시작 문구 대신 예상 속도"). 12-01~26 comfort 켜짐 52번, 켜진 뒤 6~20분 기울기
# 중앙값 +2.0°C/h — 전력·실내외 차로 회귀해도 오차가 줄지 않아(0.95 vs 상수 0.91) 상수로 둠.
EST_HEAT = 2.0
# 보조(≈490 W)가 더하는 몫(사용자 12-26 "메인·보조 각각 반영"): 메인+보조 켜진 뒤 3~15분 기울기 12-20~26 5번
# 3.9·4.3·4.2·1.6·4.3 → 중앙 +4.2 − 메인만 2.0 ≈ +2.2°C/h. 표본이 적어 대략값.
EST_AUX = 2.2


def slope_per_h(points):
    """(순수) [(초, °C)] → 최소제곱 기울기 °C/h, 점이 2개 미만이거나 시간 폭이 0이면 None."""
    n = len(points)
    if n < 2:
        return None
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    if sxx <= 0:
        return None
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points)
    return sxy / sxx * 3600.0


def _ts(s):
    return time.mktime(datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timetuple())


def parse_rows(lines, cols):
    """(순수) CSV 줄 → [(초, col값들…)]. 숫자로 못 읽는 줄은 건너뜀."""
    out = []
    for ln in lines:
        f = ln.strip().split(",")
        if len(f) <= max(cols) or not f[0][:4].isdigit():
            continue
        try:
            out.append((_ts(f[0]),) + tuple(float(f[c]) for c in cols))
        except ValueError:
            continue
    return out


def parse_tail(lines, now, window_min=30, max_age_min=5, col=5):
    """(순수, 옛 호환) CSV 줄들 → 최근 window_min분의 [(초, t1)]. 마지막 점이 너무 오래되면 []."""
    pts = [(r[0], r[1]) for r in parse_rows(lines, (col,))]
    if not pts or now - pts[-1][0] > max_age_min * 60:
        return []
    return [p for p in pts if p[0] >= now - window_min * 60]


def last_change(series):
    """(순수) [(초, 상태)] → (마지막으로 바뀐 시각(바뀐 뒤 첫 점), 새 상태 bool) 또는 None."""
    c = None
    for i in range(1, len(series)):
        if bool(series[i][1]) != bool(series[i - 1][1]):
            c = (series[i][0], bool(series[i][1]))
    return c


def _aux_at(aux_rows, ts):
    """(순수) ts 시점의 보조 상태(그 전 마지막 기록, 90초 여유)."""
    on = 0
    for a in aux_rows:
        if a[0] <= ts + 90: on = 1 if a[1] else 0
        else: break
    return on


def _aux_states(rows, aux_rows):
    """(순수) rows 각 시점의 보조 상태 목록(정렬된 두 목록을 한 번에 훑음, 90초 여유)."""
    out, j, on = [], 0, 0
    for r in rows:
        while j < len(aux_rows) and aux_rows[j][0] <= r[0] + 90:
            on = 1 if aux_rows[j][1] else 0; j += 1
        out.append(on)
    return out


def phase_history(rows, aux_rows, prev, new, n_min, keep=3, recent_s=3 * 3600, min_pts=7):
    """(순수) 같은 전환(prev=(메인,보조) → new)이 있었던 지난 사례들의 '전환 뒤 n_min분' 1층 기울기(°C/h).
    12-26 사용자: 고정 예상값이 실제와 안 맞음 → 비슷한 주기가 반복되면 지난 주기의 같은 구간이 가장 잘 맞음.
    (12-26 15~21시: 메인만 켜짐 첫 8분 −0.4~−5.1, 보조 합세 +3.7~+5.3, 둘 다 꺼짐 첫 5분 −0.9~−3.1, 고정값은 +2.0/−2.5)
    다음 전환이 n_min 안에 오면 그 앞까지만(점 min_pts 이상). 최근 recent_s 안의 사례가 있으면 그것만, 최근 keep개."""
    ax = _aux_states(rows, aux_rows)
    st = [((1 if r[1] else 0), ax[i]) for i, r in enumerate(rows)]
    out = []
    for i in range(1, len(rows)):
        if st[i - 1] == prev and st[i] == new:
            seg = [rows[i]]
            for k in range(i + 1, min(len(rows), i + n_min + 1)):
                if st[k] != new or rows[k][0] - rows[k - 1][0] > 180: break
                seg.append(rows[k])
            if len(seg) >= min(min_pts, n_min + 1):
                sl = slope_per_h([(r[0], r[2]) for r in seg])
                if sl is not None:
                    out.append((rows[i][0], sl))
    if not out:
        return []
    near = [o for o in out if out[-1][0] - o[0] <= recent_s]
    return [o[1] for o in (near or out)][-keep:]


def _median(v):
    v = sorted(v); n = len(v)
    return None if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


def rate_info(rows, aux_rows, now, window_min=12, warm_on_min=8, warm_off_min=5, max_age_min=5, min_points=5):
    """(순수) _rate_info + 지금 히터 상태 main·aux(사용자 12-26: 켜진 히터를 아이콘으로)."""
    i = _rate_info(rows, aux_rows, now, window_min, warm_on_min, warm_off_min, max_age_min, min_points)
    if i is not None:
        i["main"] = bool(rows[-1][1])
        i["aux"] = bool(aux_rows and _aux_at(aux_rows, now) and now - aux_rows[-1][0] <= max_age_min * 60)
    return i


def _rate_info(rows, aux_rows, now, window_min=12, warm_on_min=8, warm_off_min=5, max_age_min=5, min_points=5):
    """(순수) rows=[(초, relay, t1)], aux_rows=[(초, on)] → dict 또는 None.
    {"rate": °C/h|None, "minutes": 계산 구간(분), "full": window_min 전체인지, "since_change": 변화 뒤 분|None,
     "calc": 상황 표시 중, "phase": "heat"|"rest"(calc일 때), "left": 숫자까지 남은 분}"""
    if not rows or now - rows[-1][0] > max_age_min * 60:
        return None
    lo = now - window_min * 60
    recent = [r for r in rows if r[0] >= lo - 120]
    ch = [c for c in (last_change([(r[0], r[1]) for r in recent]),
                      last_change([a for a in aux_rows if a[0] >= lo - 120])) if c is not None and c[0] > lo]
    last = max(ch) if ch else None
    start = last[0] if last else lo
    since = (now - start) / 60.0 if last else None
    if last:
        need = warm_on_min if last[1] else warm_off_min
        if since < need:
            out = {"rate": None, "minutes": round(since), "full": False, "since_change": round(since), "calc": True,
                   "phase": "heat" if last[1] else "rest", "left": max(1, int(round(need - since)))}
            lr = rows[-1]
            aux_on = bool(aux_rows and aux_rows[-1][1] and now - aux_rows[-1][0] <= max_age_min * 60)
            if lr[1]:                                                                 # 메인 켜짐 → 전형적 상승률
                base = EST_HEAT
            elif len(lr) > 3 and lr[3] is not None:                                   # 메인 꺼짐 → 실내외 차로 식는 속도
                base = -EST_K * (lr[2] - lr[3])
            else:
                base = None
            if base is not None:
                out["est"] = round(base + (EST_AUX if aux_on else 0.0), 1)
            # 지난 같은 전환의 같은 구간 실측(중앙값)이 있으면 그걸 쓴다 — 고정값은 처음 쓰는 상황의 대비책
            ax = _aux_states(rows, aux_rows)
            new = ((1 if lr[1] else 0), _aux_at(aux_rows, now))
            idx = max(i for i, r in enumerate(rows) if r[0] <= start + 30) if any(r[0] <= start + 30 for r in rows) else None
            prev = None
            if idx is not None:
                for j in range(idx, -1, -1):
                    s_j = ((1 if rows[j][1] else 0), ax[j])
                    if s_j != new: prev = s_j; break
            if prev is not None:
                h = phase_history([r for r in rows if r[0] < start - 60], aux_rows, prev, new, need)
                m = _median(h)
                if m is not None:
                    out["est"] = round(m, 1); out["est_n"] = len(h)
            return out
    pts = [(r[0], r[2]) for r in rows if r[0] >= start]
    if len(pts) < min_points:
        return None
    s = slope_per_h(pts)
    if s is None:
        return None
    mins = (now - start) / 60.0
    return {"rate": round(s, 4), "minutes": int(round(mins)), "full": not last, "since_change": None if not last else round(since),
            "calc": False}


def _tail(path, nbytes):
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - nbytes))
        return fh.read().decode("utf-8", "replace").splitlines()[1:]


def floor_rate_info(now=None, window_min=12, path=LOG, aux_path=AUX):
    now = time.time() if now is None else now
    try:
        rows = parse_rows(_tail(path, 120 * 360), (2, 5, 9))   # relay, 1층, 바깥 — 약 6시간(지난 주기 실측 예상용)
    except OSError:
        return None
    try:
        aux = parse_rows(_tail(aux_path, 40 * 380), (1,))
    except OSError:
        aux = []
    return rate_info(rows, aux, now, window_min)


def floor_rate(now=None, window_min=12, path=LOG, aux_path=AUX):
    """1층 °C/h(소수 1자리) 또는 None(계산 중 포함) — 도달 예상 등 숫자가 필요한 곳."""
    i = floor_rate_info(now, window_min, path, aux_path)
    return None if not i or i.get("rate") is None else round(i["rate"], 1)


def _sgn(v, fmt):
    if abs(v) < 0.5 * 10 ** -int(fmt[-2]):
        return "±" + (fmt % 0)
    return ("+" if v > 0 else "−") + (fmt % abs(v))


def fmt_rate(r):
    """(순수) °C/h 한 단위 — +1.2°C/h / −0.4°C/h / '--'."""
    if r is None:
        return "--"
    return _sgn(r, "%.1f") + "°C/h"


def heater_icons(i):
    """(순수) 글자만 되는 곳(오버레이·시트)의 히터 표시: 메인 🔥, 보조 🔸. HTML 화면은 🔥 크기로 구분(tv.html·시계 상자)."""
    i = i or {}
    return ("🔥" if i.get("main") else "") + ("🔸" if i.get("aux") else "")


def fmt_body(i):
    """(순수) 변화율 글자만(아이콘 없이) — '↗ +0.7°/h' / '≈−2.5°/h'(예상) / '-.-°/h' / '--'."""
    if not i:
        return "--"
    if i.get("calc"):
        if i.get("est") is not None or i.get("phase") == "heat":
            return "≈" + _sgn(i.get("est", EST_HEAT) if i.get("est") is not None else EST_HEAT, "%.1f") + "°/h"
        return "-.-°/h"
    r = i["rate"]
    arw = "↗" if r >= 0.1 else ("↘" if r <= -0.1 else "→")
    return "%s %s°/h" % (arw, _sgn(r, "%.1f"))


def fmt_info(i, short=False):
    """(순수) '↗ +0.7°/h' / '🔥 ≈+2.0°/h' / '--'(사용자 12-26: °C→°, 계산 구간 '(N분)'은 '/10분'과 헷갈려 뺌).
    short는 옛 호출 호환용(같은 결과)."""
    if not i:
        return "--"
    ic = heater_icons(i)                                   # 켜진 히터(12-26), 예상값은 '≈'(화면은 색도 다름)
    return (ic + " " if ic else "") + fmt_body(i)


if __name__ == "__main__":
    print(fmt_info(floor_rate_info()))
