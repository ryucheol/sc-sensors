#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tuya 스마트 플러그 연결 감시 → 텔레그램.

12-20: 선풍기 플러그가 11-29 21:30 Wi-Fi에서 떨어져 3주 동안 '켬' 상태로 멈춰 있었는데(약 20 kWh)
fan.log 에만 '응답 없음'이 쌓이고 아무도 몰랐다. 그래서 세 플러그(선풍기·보조 히터·다락등)를 따로 지켜본다.

방법: tuya_keys.json 의 이름·IP만 읽고(키는 안 씀) Tuya 로컬 포트 6668에 TCP 연결을 시도한다.
  - 연결이 down_min(기본 30분) 넘게 계속 안 되면 한 번 알림(마지막으로 알던 켬/끔 상태와 할 일 포함).
  - 다시 연결되면 '돌아옴' 알림 한 번.
  - 플러그 제어 프로그램과 따로 돌아서, 제어 쪽이 멈춰도 알림은 온다.
cron 5분마다. 상태: plug_watch_state.json, 기록: plug_watch.log
설정: heater_config.json 의 "plug_watch" 로 덮어쓰기 {"down_min": 30, "port": 6668}
실행: python3 notify/plug_watch.py            # 1회 확인·판단·전송
      python3 notify/plug_watch.py --dry-run  # 확인·판단만 출력
"""
import os, sys, json, time, socket

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import telegram_notify as tg   # noqa: E402

BASE = tg.BASE
CFG = os.path.join(BASE, "heater_config.json")
KEYS = os.path.join(BASE, "tuya_keys.json")
STATE = os.path.join(BASE, "plug_watch_state.json")
LOG = os.path.join(BASE, "plug_watch.log")

# tuya_keys.json 의 name → (한국어 이름, 마지막 상태 파일, 상태 꺼내는 함수, 끊겼을 때 위험 설명)
PLUGS = {
    "Fan": ("선풍기", "fan_status.json", lambda d: d.get("on"),
            "켜진 채 끊기면 계속 돕니다(41 W, 하루 약 1 kWh)"),
    "Secondary heater": ("보조 히터", "aux_status.json", lambda d: d.get("on"),
                         "끊긴 동안은 예열 보강·동파 백업을 못 합니다"),
    "Attic light": ("다락등", "lights_state.json", lambda d: (d.get("다락등2") or {}).get("on"),
                    "음성·Pi로 켜고 끌 수 없습니다"),
}
DEFAULTS = {"down_min": 30, "port": 6668, "timeout_s": 3}


def log(msg):
    try:
        lines = open(LOG, encoding="utf-8").readlines()[-299:] if os.path.exists(LOG) else []
        lines.append("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        open(LOG, "w", encoding="utf-8").writelines(lines)
    except Exception:
        pass


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def cfg():
    c = dict(DEFAULTS)
    c.update((load(CFG, {}) or {}).get("plug_watch") or {})
    return c


def devices():
    """[(tuya 이름, ip)] — 감시 대상 세 개만. 키는 읽지 않는다."""
    out = []
    for d in load(KEYS, []) or []:
        if d.get("name") in PLUGS and d.get("ip"):
            out.append((d["name"], d["ip"]))
    return out


def reachable(ip, port, timeout):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def last_state(name):
    _, path, get, _ = PLUGS[name]
    try:
        v = get(load(os.path.join(BASE, path), {}) or {})
    except Exception:
        v = None
    return {True: "켬", False: "끔"}.get(v, "모름")


def _hm(sec):
    m = int(sec // 60)
    return "%d시간 %d분" % (m // 60, m % 60) if m >= 60 else "%d분" % m


def decide(name, ok, st, now, down_min, last="모름"):
    """(순수) 한 플러그 판단 → (새 상태, 보낼 메시지 또는 None).
    st = {"down_since": ts|None, "alerted": bool}"""
    st = dict(st or {})
    label, _, _, risk = PLUGS[name]
    if ok:
        msg = None
        if st.get("alerted"):
            msg = "✅ %s 플러그 다시 연결됨 (끊김 %s)" % (label, _hm(now - (st["down_since"] if st.get("down_since") is not None else now)))
        return {"down_since": None, "alerted": False}, msg
    if st.get("down_since") is None:
        st["down_since"] = now
    st.setdefault("alerted", False)
    msg = None
    if not st["alerted"] and now - st["down_since"] >= down_min * 60:
        st["alerted"] = True
        tip = " 선풍기가 켜진 채 멈췄을 수 있습니다." if (name == "Fan" and last == "켬") else ""
        msg = ("⚠️ %s 플러그 %s째 응답 없음 (마지막 상태: %s)\n%s.%s\n"
               "→ 콘센트에서 뽑았다가 10초 뒤 다시 꽂아 주세요(버튼 길게 누르면 초기화되니 주의)."
               % (label, _hm(now - st["down_since"]), last, risk, tip))
    return st, msg


def run(dry=False, now=None):
    now = now or time.time()
    c = cfg()
    state = load(STATE, {}) or {}
    for name, ip in devices():
        ok = reachable(ip, int(c["port"]), float(c["timeout_s"]))
        new, msg = decide(name, ok, state.get(name), now, float(c["down_min"]), last_state(name))
        if dry:
            print(name, ip, "연결" if ok else "끊김", new, msg or "")
            continue
        if (state.get(name) or {}).get("down_since") is None and new.get("down_since"):
            log("%s(%s) 응답 없음 시작" % (PLUGS[name][0], ip))
        if msg:
            log(msg.splitlines()[0])
            tg.send(msg, key="plug_" + name)
        state[name] = new
    if not dry:
        tmp = STATE + ".tmp"
        json.dump(state, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, STATE)
    return 0


if __name__ == "__main__":
    sys.exit(run(dry="--dry-run" in sys.argv[1:]))
