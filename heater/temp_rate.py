#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1층 온도 변화율(사용자 12-26) — TV 오버레이·TV 대시보드·시트 '농막_현재' 히터 행이 함께 쓴다.

thermal_log.csv(heater_control 1분 기록)의 1층 온도(t1)를 최소제곱 직선으로 맞춰 °C/h.
계산 구간(사용자 12-26): 메인 히터(thermal_log relay)나 보조 히터(aux_log.csv on)가 켜지거나 꺼지면 그 시각부터
다시 잰다. 단 최대 최근 window_min(12)분 — 30분이면 히터 꺼진 뒤 '오르다 내리는' 꺾임을 못 따라감(12-26 10:07~10:22 ±0 표시, 실제 −0.7°/h).
10분보다 짧으면 0.1°C 한 칸에 ±0.6°/h씩 흔들림. 상태가 바뀐 직후엔 숫자 대신 상황(사용자 12-26):
  켜짐 → '🔥 가열 시작 · 반응까지 약 N분'(warm_on_min 8분), 꺼짐 → '⏸ 히터 쉼 · 1층 먼저 식는 중'(warm_off_min 5분).
  근거(12-25 16~24시 24번): 처음 3분 기울기의 방향 일치 꺼짐 1/12·켜짐 0/12, 5분 7/12·0/12, 8분 12/12·3/12
  — 켜도 1층 센서는 5~8분 더 내려가고(반응 지연), 꺼지면 몇 분 그대로다가 성층으로 빨리 식음.
표시는 °C/h와 °C/10분(소수 2자리)을 함께(사용자 12-26).
점이 부족하거나 마지막 기록이 max_age_min(5)분보다 오래되면 None.
"""
import os, time, datetime

BASE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LOG = os.path.join(BASE, "thermal_log.csv")
AUX = os.path.join(BASE, "aux_log.csv")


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


def rate_info(rows, aux_rows, now, window_min=12, warm_on_min=8, warm_off_min=5, max_age_min=5, min_points=5):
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
            return {"rate": None, "minutes": round(since), "full": False, "since_change": round(since), "calc": True,
                    "phase": "heat" if last[1] else "rest", "left": max(1, int(round(need - since)))}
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
        rows = parse_rows(_tail(path, 120 * (window_min + 15)), (2, 5))
    except OSError:
        return None
    try:
        aux = parse_rows(_tail(aux_path, 40 * (window_min + 15)), (1,))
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


def fmt_info(i, short=False):
    """(순수) '↗ +0.7°/h · +0.12°/10분' / '계산 중 3분' / '--'(사용자 12-26: °C→°, 계산 구간 '(N분)'은 '/10분'과 헷갈려 뺌).
    short는 옛 호출 호환용(같은 결과)."""
    if not i:
        return "--"
    if i.get("calc"):
        if i.get("phase") == "heat":
            return "🔥 가열 시작 · 반응까지 약 %d분" % i.get("left", 1)
        return "⏸ 히터 쉼 · 1층 먼저 식는 중"
    r = i["rate"]
    arw = "↗" if r >= 0.1 else ("↘" if r <= -0.1 else "→")
    return "%s %s°/h · %s°/10분" % (arw, _sgn(r, "%.1f"), _sgn(r / 6.0, "%.2f"))


if __name__ == "__main__":
    print(fmt_info(floor_rate_info()))
