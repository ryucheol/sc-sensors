# -*- coding: utf-8 -*-
"""기상청 초단기실황(지금 기온·습도·바람·강수) + 초단기예보(하늘 상태) → dict. 스마트 시계 날씨 화면용.

실황에는 하늘 상태(SKY)가 없어 초단기예보의 가장 가까운 시각 값을 쓴다. 인증키·격자는 forecast_fetch.py와 같다.
집 Pi에서 집 인터넷으로 받으므로 농막 LTE를 쓰지 않는다.
사용: python3 weather/kma_now.py      # 받은 값 출력(인증키는 출력하지 않음)
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from forecast_fetch import NX, NY, auth_key  # noqa: E402

URL = "https://apihub.kma.go.kr/api/typ02/openApi/VilageFcstInfoService_2.0/"
NCST = {"T1H": "t", "REH": "rh", "WSD": "wsd", "PTY": "pty", "RN1": "rn1"}


def bases(now, minute, delay):
    """발표시각(매시 minute분, delay분 뒤 제공) 최신 2개."""
    t = (now - timedelta(minutes=minute + delay)).replace(minute=0, second=0, microsecond=0) + timedelta(minutes=minute)
    return [t, t - timedelta(hours=1)]


def get(op, key, base, rows):
    q = urllib.parse.urlencode({"authKey": key, "numOfRows": rows, "pageNo": 1, "dataType": "JSON", "nx": NX, "ny": NY,
                                "base_date": base.strftime("%Y%m%d"), "base_time": base.strftime("%H%M")})
    with urllib.request.urlopen(URL + op + "?" + q, timeout=15) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        resp = json.loads(raw)["response"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("기상청 응답이 JSON이 아님(인증키·활용신청 확인)") from None
    code = resp.get("header", {}).get("resultCode")
    if code == "03":     # 아직 없음 → 이전 발표로
        return []
    if code != "00":
        raise ValueError(f"기상청 오류 {code}")
    return resp["body"]["items"]["item"]


def latest(op, key, cands, rows):
    for b in cands:
        items = get(op, key, b, rows)
        if items:
            return b, items
    return None, []


def value(v):
    """숫자로. 결측(±900 이상)·글자는 None."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if abs(v) >= 900 else v


def fetch(key, now=None):
    now = now or datetime.now()
    base, items = latest("getUltraSrtNcst", key, bases(now, 0, 10), 20)
    if not base:
        raise ValueError("초단기실황 자료 없음")
    out = {NCST[i["category"]]: value(i["obsrValue"]) for i in items if i["category"] in NCST}
    if out.get("pty") is not None:
        out["pty"] = int(out["pty"])
    out["ms"] = int(base.timestamp() * 1000)
    try:                 # 하늘을 못 받아도 실황은 쓴다
        _, fc = latest("getUltraSrtFcst", key, bases(now, 30, 15), 60)
        sky = [(abs(datetime.strptime(i["fcstDate"] + i["fcstTime"], "%Y%m%d%H%M") - now), int(i["fcstValue"]))
               for i in fc if i["category"] == "SKY"]
        out["sky"] = min(sky)[1] if sky else None
    except (OSError, ValueError, KeyError):
        out["sky"] = None
    return out


if __name__ == "__main__":
    k = auth_key()
    if not k:
        sys.exit("인증키 없음: ~/smart-cabin/kma.env 에 KMA_AUTH_KEY=… 필요")
    print(json.dumps(fetch(k), ensure_ascii=False))
