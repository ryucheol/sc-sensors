# -*- coding: utf-8 -*-
"""라디오 방송별 음량 맞추기(사용자 11-29: 방송마다 음량이 달라 볼륨을 계속 만져야 함).

음량 = 자동 보정(측정 LUFS → 기준 TARGET에 맞춤) + 사용자 보정(방송별 dB, 리모컨 메뉴 '라디오 음량'·텔레그램 '라디오 음량 +2').
TV 페이지는 <audio>.volume(0~1)으로 적용 → 줄이기만 가능하므로 기준을 낮게(−24 LUFS) 잡아 작은 방송도 키울 여유를 둔다.
  측정: radio_loudness.py가 radio_loudness.json에 누적(방송별 여러 번 → 평균). 사용자 보정: radio_gain.json {"user": {id: dB}}
TV 전체 볼륨은 리모컨으로 그대로 — 여기선 방송끼리의 차이만 없앤다.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
MEASURED = os.path.join(BASE, "radio_loudness.json")
USER = os.path.join(BASE, "radio_gain.json")
TARGET = -24.0           # LUFS. 가장 작은 방송(Venice −21)도 약 +3 dB 키울 여유
USER_MIN, USER_MAX = -9, 6


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def measured_lufs(sid, data=None):
    """(순수에 가까움) 측정값 평균 또는 None."""
    v = [x["lufs"] for x in (data if data is not None else _load(MEASURED)).get(sid, []) if "lufs" in x]
    return sum(v) / len(v) if v else None


def user_db(sid, data=None):
    return float(((data if data is not None else _load(USER)).get("user") or {}).get(sid, 0))


def volume(lufs, udb):
    """(순수) 측정 LUFS·사용자 dB → <audio>.volume (0.05~1)."""
    auto = 0.0 if lufs is None else TARGET - lufs
    return round(max(0.05, min(1.0, 10 ** ((auto + udb) / 20.0))), 3)


def station_volume(sid):
    return volume(measured_lufs(sid), user_db(sid)) if sid else 1.0


def set_user_db(sid, db):
    db = max(USER_MIN, min(USER_MAX, round(float(db))))
    d = _load(USER); d.setdefault("user", {})[sid] = db
    tmp = USER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, USER)
    return db


def describe(sid, name):
    l, u = measured_lufs(sid), user_db(sid)
    v = volume(l, u)
    capped = (0.0 if l is None else TARGET - l) + u > 0.05
    return "🔊 %s 음량 보정 %+d dB (측정 %s → 재생 볼륨 %d%%%s)" % (
        name, u, ("%.1f LUFS" % l) if l is not None else "없음", round(v * 100), " · 최대라 더 못 키움" if capped else "")
