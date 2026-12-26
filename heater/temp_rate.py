#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1층 시간당 온도 변화율(사용자 12-26) — TV 오버레이·TV 대시보드·시트 '농막_현재' 히터 행이 함께 쓴다.

thermal_log.csv(heater_control 1분 기록) 끝의 최근 window_min(30)분 1층 온도(t1)를 최소제곱 직선으로 맞춰 °C/h.
센서가 0.1°C 단위이고 선풍기 켜고 끔에 따라 몇 분씩 흔들리므로 끝 두 점 차이 대신 직선 기울기를 쓴다.
점이 min_points(10)개 미만이거나 마지막 기록이 max_age_min(5)분보다 오래되면 None.
"""
import os, time, datetime

BASE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LOG = os.path.join(BASE, "thermal_log.csv")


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


def parse_tail(lines, now, window_min=30, max_age_min=5, col=5):
    """(순수) CSV 줄들 → 최근 window_min분의 [(초, t1)]. 마지막 점이 너무 오래되면 []."""
    pts = []
    for ln in lines:
        f = ln.strip().split(",")
        if len(f) <= col or not f[0][:4].isdigit():
            continue
        try:
            ts = time.mktime(datetime.datetime.strptime(f[0], "%Y-%m-%d %H:%M:%S").timetuple())
            pts.append((ts, float(f[col])))
        except ValueError:
            continue
    if not pts or now - pts[-1][0] > max_age_min * 60:
        return []
    return [p for p in pts if p[0] >= now - window_min * 60]


def floor_rate(now=None, window_min=30, min_points=10, path=LOG):
    """1층 °C/h (소수 1자리) 또는 None."""
    now = time.time() if now is None else now
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 120 * (window_min + 15)))
            lines = fh.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return None
    pts = parse_tail(lines, now, window_min)
    if len(pts) < min_points:
        return None
    s = slope_per_h(pts)
    return None if s is None else round(s, 1)


def fmt_rate(r):
    """(순수) +1.2°C/h / −0.4°C/h / '--'."""
    if r is None:
        return "--"
    if abs(r) < 0.05:
        return "±0.0°C/h"
    return ("+%.1f" % r if r > 0 else "−%.1f" % abs(r)) + "°C/h"


if __name__ == "__main__":
    print(fmt_rate(floor_rate()))
