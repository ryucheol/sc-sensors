#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""선풍기 제어(Tuya 플러그 + 기계식 선풍기 약 41 W, 위로 향하게) — cron 매분, 히터 제어기와 독립.

자동: 난방(comfort) 모드에서만, 다락−1층 온도차가 on_delta(1.0) 이상이면 켬, off_delta(0.3) 이하면 끔(띠 제어).
      히터가 꺼진 동안에도 돈다(실측: 히터가 꺼져 있을 때 성층이 더 큼 — 중앙값 0.9 vs 가동 중 0.6, 선풍기로 0.4).
      도착 예열(무인 comfort)에도 돌아 1층이 빨리 목표에 닿고 천장 쪽 열손실이 준다.
      취침: 온도차가 아주 클 때만 sleep_on_delta(2.0) 이상 켬, sleep_off_delta(1.0) 이하 끔(사용자 11-29: 소음보다
      다락 더위로 깨는 게 문제). sleep_on_delta를 null로 두면 예전처럼 취침에선 끔. 동파(무인, 히터 거의 안 돎)에선 끔. require_heater=true 면 히터 가동(+run_after_min분) 중만.
더위: 재실(presence_state.json, 휴대폰 핫스팟 감지)이고 히터가 꺼져 있을 때 1층 hot_on_c(28) 이상이면 켬,
      hot_off_c(27) 이하면 끔. 모든 모드(취침 포함) — 여름 밤 더위용. 무인일 땐 안 돎(선풍기는 공기를 식히지 않음).
여름·냉방 혼합: 재실이고 바깥(바닥외부)이 summer_out_c(22) 이상이면 모드와 무관하게(취침 포함) 성층 해소 규칙을 적용
      — 에어컨 냉기는 1층에 고이고 다락은 더우니 섞어 준다(에어컨 상태는 아직 모름 → 온도차로 판단).
동파 섞기(사용자 12-22): 동파 모드(무인)에서 1층이 frost_mix_floor_c(8) 아래이고 다락−1층이 frost_on_delta(1.5) 이상이면 켬,
      차가 frost_off_delta(0.5) 이하이거나 1층이 8°C 이상이면 끔. 떠난 날 밤 다락에 남은 열을 1층으로 내려 동파 히터(1.8 kW)를 늦춘다.
      12-22 새벽: 차 3.3°C, 수동으로 4시간 돌리자 1층 식는 속도 0.83→0.5°C/h. 계속 돌렸으면 07시 히터(1 kWh)를 피했을 것.
      frost_mix_floor_c를 null로 두면 끔.
수동: 텔레그램/시트 '선풍기 켜|꺼|자동' → fan_cmd.json. 켜/꺼는 manual_hold_h 시간(또는 '선풍기 켜 1시간|30분'의 시간) 유지 후 자동으로 돌아감.
기록: 실제로 켜져 있으면 fan_on 파일을 만든다(열모델 로그의 fan 열이 이것을 읽음), 상태는 fan_status.json.
자체 꺼짐 타이머(사용자 12-20): 켜 둘 때 플러그의 카운트다운(DP 9)을 countdown_min(30)분으로 걸고 10분마다 다시 건다.
      Pi가 죽거나 연락이 끊기면 플러그가 스스로 꺼진다(11-29 Pi 재부팅 뒤 3주간 켜진 채 남은 사례). 0이면 안 씀.
      DP 9의 남은 시간은 늦게 반영될 때가 있어(건 직후엔 건 값 그대로) 마지막으로 건 시각(fan_state.json cd_ts)으로 판단. 꺼져 있을 때 타이머가
      남아 있으면 0으로 지운다(꺼진 상태에서 끝나면 오히려 켜지므로).
취침 1층 하한(사용자 12-26): 취침 모드에서 1층이 sleep_floor_on_c(18) 아래이고 다락이 1층보다 sleep_floor_delta(1.0) 이상
      따뜻하면 켬(수동 '끄기'보다 우선), 1층이 sleep_floor_off_c(19) 이상이면 이 규칙은 풀림. 히터는 그대로 다락 기준.
      12-26 새벽: 다락 기준 취침(22/23)에서 히터가 2시간 꺼진 사이 선풍기도 수동 끔 → 1층 23.7→15.3°C(다락과 6.5°C 차),
      06시 난방 전환 뒤 1층 회복이 매우 느렸음. null이면 끔.
버튼 꺼짐 감지(사용자 12-25): 플러그는 켰는데 idle_min(3)분 넘게 idle_w(5) W 미만이면 선풍기 본체 버튼이 꺼진 것으로 본다
      (한파 밤에 다락 열을 지키려고 본체 버튼을 끈 사례 — 로그는 '켬'인데 실제로는 안 돎). 텔레그램 한 번, 다시 돌면 '복구' 한 번.
      그동안 fan_on 표시는 만들지 않고(열모델 로그가 속지 않게) fan_status.json에 "idle": true.
기기: tuya_keys.json 의 name "Fan"(type shelly 도 가능 — shelly_plug.make_device).
설정: heater_config.json "fan": {"enabled":true,"on_delta":1.0,"off_delta":0.3,"require_heater":false,"run_after_min":5,
                                  "modes":["comfort"],"manual_hold_h":4,"sensor_stale_min":10}
실행: ~/tuya-venv/bin/python heater/fan_control.py [--dry-run]   테스트: cd heater && python3 -m unittest test_fan_control
"""
import os, sys, json, time, datetime

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
P = {k: os.path.join(BASE, v) for k, v in {
    "cfg": "heater_config.json", "keys": "tuya_keys.json", "status": "heater_status.json", "latest": "latest.json",
    "cmd": "fan_cmd.json", "state": "fan_state.json", "out": "fan_status.json", "flag": "fan_on", "log": "fan.log",
    "presence": "presence_state.json"}.items()}
DEFAULTS = {"enabled": True, "on_delta": 1.0, "off_delta": 0.3, "require_heater": False, "run_after_min": 5,
            "modes": ["comfort"], "manual_hold_h": 4, "sensor_stale_min": 10,
            "hot_on_c": 28.0, "hot_off_c": 27.0, "hot_need_presence": True, "summer_out_c": 22.0,
            "sleep_on_delta": 2.0, "sleep_off_delta": 1.0, "countdown_min": 30, "countdown_refresh_min": 10,
            "frost_mix_floor_c": 8.0, "frost_on_delta": 1.5, "frost_off_delta": 0.5,
            "idle_w": 5.0, "idle_min": 3,
            "sleep_floor_on_c": 18.0, "sleep_floor_off_c": 19.0, "sleep_floor_delta": 1.0}
CD_DP = 9   # Tuya countdown_1(초). 끝나면 릴레이를 뒤집음


def load(path, default=None):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(P["log"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def cfg():
    c = dict(DEFAULTS)
    c.update((load(P["cfg"], {}) or {}).get("fan") or {})
    return c


def decide(now, c, status, temps, cmd, st, cur_on, present=None):
    """순수 판단 → (want_on, 이유, 새 상태). temps: {"floor": °C|None, "attic": °C|None} (오래된 값은 None).
    우선순위: 수동 > 더위(재실) > 성층 해소(난방 모드)."""
    st = dict(st or {})
    status = status or {}
    if status.get("relay"):
        st["heater_on_ts"] = now
    cmd = cmd or {}
    # 취침 1층 하한: 수동 '끄기'보다 우선(1층이 너무 식으면 다락 열을 내린다)
    lo = c.get("sleep_floor_on_c")
    f1, a1 = temps.get("floor"), temps.get("attic")
    lift = False
    if lo is not None and (status.get("mode") == "sleep") and f1 is not None and a1 is not None:
        warm = round(a1 - f1, 1) >= c.get("sleep_floor_delta", 1.0)
        lift = warm and (f1 < c.get("sleep_floor_off_c", lo + 1.0) if st.get("floor_lift") else f1 < lo)
    st["floor_lift"] = lift
    if lift:
        return True, "자동(취침 1층 하한): 1층 %.1f°C, 다락 %.1f°C (켬<%.0f / 끔≥%.0f)" % (
            f1, a1, lo, c.get("sleep_floor_off_c", lo + 1.0)), st
    m, ts = cmd.get("mode"), cmd.get("ts", 0)
    hold_s = cmd.get("hold_s") or c["manual_hold_h"] * 3600   # '선풍기 켜 1시간'처럼 시간을 주면 그만큼
    if m in ("on", "off") and now - ts < hold_s:
        left = (hold_s - (now - ts)) / 60.0
        return m == "on", "수동 %s(%.0f분 남음)" % ("켜기" if m == "on" else "끄기", left), st
    # 더위: 사람이 있고 히터가 꺼져 있을 때 1층이 hot_on_c 이상이면 켬, hot_off_c 이하면 끔(모든 모드, 취침 포함)
    f0 = temps.get("floor")
    hot = False
    if f0 is not None and not status.get("relay") and (present or not c.get("hot_need_presence", True)):
        hot = f0 > c["hot_off_c"] if st.get("hot") else f0 >= c["hot_on_c"]
    st["hot"] = hot
    if hot:
        return True, "자동(더위): 1층 %.1f°C (켬≥%.1f / 끔≤%.1f, 재실)" % (f0, c["hot_on_c"], c["hot_off_c"]), st
    mode = status.get("mode")
    o = temps.get("out")
    summer = bool(present) and o is not None and o >= c["summer_out_c"]   # 여름 재실(에어컨 냉기가 1층에 고임)
    sleep_mix = mode == "sleep" and c.get("sleep_on_delta") is not None and mode not in c["modes"]
    frost_mix = mode == "frost" and c.get("frost_mix_floor_c") is not None and mode not in c["modes"] and not summer
    if mode not in c["modes"] and not summer and not sleep_mix and not frost_mix:
        return False, "자동: %s 모드라 끔" % (mode or "?"), st
    f, a = temps.get("floor"), temps.get("attic")
    if f is None or a is None:
        return False, "자동: 센서 값 없음/오래됨 → 끔", st
    d = round(a - f, 1)   # 센서 분해능 0.1°C — 부동소수 오차로 띠 경계가 흔들리지 않게
    if c.get("require_heater"):
        heat = bool(status.get("relay")) or (now - st.get("heater_on_ts", 0) <= c["run_after_min"] * 60)
        if not heat:
            return False, "자동: 히터 꺼짐(%d분 넘음), 차 %.1f" % (c["run_after_min"], d), st
    on_d, off_d, tag = c["on_delta"], c["off_delta"], ""
    if frost_mix:
        lim = c["frost_mix_floor_c"]
        on_d, off_d = c.get("frost_on_delta", 1.5), c.get("frost_off_delta", 0.5)
        on = (d > off_d if cur_on else d >= on_d) and f < lim
        return on, "자동(동파 섞기): 다락−1층 %.1f°C, 1층 %.1f°C (켬: 1층<%.0f°C·차≥%.1f / 끔: 차≤%.1f·1층≥%.0f°C)" % (
            d, f, lim, on_d, off_d, lim), st
    if summer and mode not in c["modes"]:
        tag = "(여름·냉방 혼합)"
    elif sleep_mix:
        on_d, off_d, tag = c["sleep_on_delta"], c.get("sleep_off_delta", 1.0), "(취침, 큰 온도차만)"
    if cur_on:
        on = d > off_d
    else:
        on = d >= on_d
    return on, "자동%s: 다락−1층 %.1f°C (켬≥%.1f / 끔≤%.1f)" % (tag, d, on_d, off_d), st


def countdown_plan(actual_on, cd_now, cd_ts, now, c):
    """(순수) 플러그 자체 꺼짐 타이머에 쓸 값(초) 또는 None(그대로).
    켜짐: 타이머가 없거나 마지막으로 건 지 refresh분 넘었으면 다시 건다. 꺼짐: 남은 타이머는 0으로 지운다."""
    m = c.get("countdown_min") or 0
    if actual_on:
        if m <= 0:
            return None
        if not cd_now or now - (cd_ts or 0) >= c.get("countdown_refresh_min", 10) * 60:
            return int(m * 60)
        return None
    return 0 if cd_now else None


def idle_check(st, on_read, watt, now, c):
    """(순수) 버튼 꺼짐 감지 → (새 st, 보낼 문구|None, idle 여부).
    on_read: 이번에 읽은 플러그 상태가 켜짐(방금 켠 분은 False로 넘겨 판단을 미룸). watt: DP 19 /10.
    알림 표시(idle_alerted)는 플러그가 꺼져도 유지 — 버튼이 꺼진 채면 자동 제어가 켜고 끌 때마다 다시 알리지 않게."""
    st = dict(st or {})
    if not on_read or watt is None:
        st.pop("low_since", None)
        return st, None, False
    if watt >= c.get("idle_w", 5.0):
        st.pop("low_since", None)
        if st.pop("idle_alerted", None):
            return st, "✅ 선풍기 다시 돎(%.0f W)" % watt, False
        return st, None, False
    st.setdefault("low_since", now)
    idle = now - st["low_since"] >= c.get("idle_min", 3) * 60
    msg = None
    if idle and not st.get("idle_alerted"):
        st["idle_alerted"] = now
        msg = ("⚠ 선풍기 플러그는 켰는데 %.0f W — 선풍기 본체 버튼이 꺼져 있습니다. "
               "자동 순환을 쓰려면 본체 버튼을 켜 두세요(한파 밤 다락 보온용으로 일부러 껐다면 무시)" % watt)
    return st, msg, idle


def temps_from(latest, now, stale_min):
    out = {}
    for k, name in (("floor", "내부1층"), ("attic", "다락"), ("out", "바닥외부")):
        e = (latest or {}).get(name) or {}
        t, ms = e.get("temp"), e.get("time_ms")
        out[k] = t if (t is not None and ms and now - ms / 1000.0 <= stale_min * 60) else None
    return out


def device():
    devs = load(P["keys"], []) or []
    dev = next((d for d in devs if d.get("name") == "Fan"), None)
    if not dev:
        return None
    from shelly_plug import make_device
    d = make_device(dev)
    try:
        d.set_socketTimeout(5); d.set_socketRetryLimit(2)
    except Exception:
        pass
    return d


def main(argv):
    dry = "--dry-run" in argv
    c = cfg()
    if not c.get("enabled", True):
        return 0
    now = time.time()
    dev = device()
    if dev is None:
        log("tuya_keys.json에 'Fan' 없음"); return 1
    try:
        s = dev.status() or {}
        cur = (s.get("dps") or {}).get("1")
    except Exception as e:
        s, cur = {"Error": str(e)}, None
    if cur is None:
        log("선풍기 플러그 응답 없음: %s" % s.get("Error"))
        import plug_alert; plug_alert.check("선풍기", False)
        # 상태를 모르면 fan_on 표시를 지운다 — 남겨 두면 열모델 로그·시간요약에 '선풍기 60분'이 계속 찍힘(11-29~12-01 실제 사례)
        if os.path.exists(P["flag"]):
            os.remove(P["flag"])
        return 1
    import plug_alert; plug_alert.check("선풍기", True)
    st = load(P["state"], {}) or {}
    want, why, st2 = decide(now, c, load(P["status"], {}), temps_from(load(P["latest"], {}), now, c["sensor_stale_min"]),
                            load(P["cmd"], {}), st, bool(cur),
                            present=(load(P["presence"], {}) or {}).get("present"))
    if dry:
        print("now=%s want=%s | %s" % (cur, want, why)); return 0
    actual = bool(cur)
    if want != actual:
        try:
            dev.turn_on() if want else dev.turn_off()
            actual = want
            log("선풍기 %s — %s" % ("켬" if want else "끔", why))
        except Exception as e:
            log("선풍기 %s 실패: %s" % ("켜기" if want else "끄기", e))
    cd_now = (s.get("dps") or {}).get(str(CD_DP))
    if actual and want != bool(cur):
        cd_now = 0                                   # 방금 켰으면 바로 건다
    v = countdown_plan(actual, cd_now, st2.get("cd_ts"), now, c)
    if v is not None and hasattr(dev, "set_value"):      # Shelly(make_device)에는 없음
        try:
            r = dev.set_value(CD_DP, v)
            if isinstance(r, dict) and r.get("Error"):
                raise RuntimeError(r.get("Error"))
            st2["cd_ts"] = now if v else None
        except Exception as e:
            log("선풍기 자체 꺼짐 타이머 %s 실패: %s" % ("설정" if v else "해제", e))
    watt = (s.get("dps") or {}).get("19")
    watt = watt / 10.0 if isinstance(watt, (int, float)) else None
    st2, imsg, idle = idle_check(st2, actual and bool(cur), watt, now, c)
    if imsg:
        log(imsg)
        plug_alert.notify(imsg)
    if actual and not idle:
        open(P["flag"], "a").close()
    elif os.path.exists(P["flag"]):
        os.remove(P["flag"])
    json.dump(st2, open(P["state"], "w", encoding="utf-8"))
    json.dump({"updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "on": actual, "why": why,
               "watt": watt, "idle": idle},
              open(P["out"], "w", encoding="utf-8"), ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
