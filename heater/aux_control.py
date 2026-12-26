#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""보조 히터(Tuya 'Secondary heater', 실측 약 470 W, 시끄러움) 자동 제어 — cron 매분, 메인 히터 제어기와 독립.

시끄러우니 사람이 있을 땐 손으로만 쓰고, 자동은 '무인일 때의 예비·보강'에 쓴다.
우선순위:
  1) 동파 위험: 1층 ≤ frost_on_c(2.5) → 켬, ≥ frost_off_c(4.0) → 끔.  (메인 3/5 아래 한 단계 — 메인 고장·한파 백업)
     모든 모드, 수동 '끄기'보다도 우선(동파가 소음보다 중요).
  2) 수동: '보조 켜|꺼|자동' (manual_hold_h 시간 유지 후 자동).
  3) 무인 예열 보강: 도착 예약으로 시작된 난방(source=arrival)에서 1층이 목표−boost_gap_c(1.0) 미만이면 켬,
     목표−boost_off_gap_c(0.0) 이상이면 끔 → 사람이 오기 전 빨리 데움. (11-22: 목표−0.3에서 끄면 영하에선 메인 혼자
     손실을 겨우 넘겨 마지막 0.3°C에 몇 시간 — 2노드 계산 13.1h vs 끝까지 켜면 7.3h. 무인이라 소음 무관 → 목표까지)
  4) 메인 고장 백업: 동파 모드인데 메인 플러그가 켜져 있으나 가열 안 됨(heater_ok=false)·통신 끊김이면 1층 < frost_off_c 동안 켬.
  3b) 재실 난방 보강(12-26): comfort(도착 예열 아님)에서 메인이 assist_after_min(12)분 이상 연속 가동 중, 1층 < 켬 기준이고
     최근 12분 추세(temp_rate)가 ≤ assist_rate_c(0, 하락·정체)이거나, 1층 ≤ 기준−assist_far_c(1.0)인데 회복이
     assist_slow_rate_c(+0.5°C/h)보다 느리면 켬. 추세를 못 구하면 assist_fallback_min(30)분 + 기준 아래로 대신.
     끔 기준(설정 off)에 닿거나 메인이 꺼지면 끔 — 메인은 heater_control assist_hold로 계속 돈다(12-26). 12-24~26 40주기 백테스트: 12분 규칙 헛켜짐 0
     (10분이면 4회). 1층 ≤ 기준−assist_hard_c(0.5)면 가동 시간·추세와 무관하게 바로 켬. 'assist': false로 끔.
  그 밖(취침, 동파 평시)엔 끔.
자가 점검(11-20): 도착 예약이 있고 아직 예열 전(동파 모드)이며 도착까지 selftest_before_h(14) 안이면, 그 예약에 한 번
         최대 selftest_s(90)초 켜서 전력을 잰다(5초마다, 넘으면 조기 종료)(재실·수동 끄기 중엔 안 함). 켜진 동안의 실측도 반영(≥ok_w 정상, <bad_w가 2분 → 안 됨).
         결과 heat_ok(True/False/None)를 aux_status.json에 쓰고, 메인 제어기는 heat_ok=False면 예열 계산에서 보조를 뺀다
         (본체 스위치만 꺼 두고 떠나도 늦게 데워지지 않게). 14h = 예열 최대 선행 12h보다 앞서야 예열 시작 전에 점검된다
         (11-22: 12h였을 때 01:30 예열 시작과 겹쳐 점검이 건너뛰어지고, 11-20의 '가열 안 됨'이 남아 보조가 계산에서 빠짐).
데드맨: 켜 둔 동안 Tuya 카운트다운(DP9)을 30분으로 5분마다 다시 걸어, Pi가 죽으면 30분 뒤 스스로 꺼짐
         (Pi 없을 때의 동파는 Shelly 가드가 메인 히터로 맡는다).
설정: heater_config.json "aux": {"enabled":true,"frost_on_c":2.5,"frost_off_c":4.0,"boost_gap_c":1.0,
                                  "manual_hold_h":2,"deadman_s":1800,"sensor_stale_min":15}
실행: ~/tuya-venv/bin/python heater/aux_control.py [--dry-run]   테스트: cd heater && python3 -m unittest test_aux_control
"""
import os, sys, json, time, datetime

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
P = {k: os.path.join(BASE, v) for k, v in {
    "cfg": "heater_config.json", "keys": "tuya_keys.json", "state": "heater_state.json", "status": "heater_status.json",
    "latest": "latest.json", "cmd": "aux_cmd.json", "mine": "aux_state.json", "out": "aux_status.json",
    "log": "aux.log", "presence": "presence_state.json"}.items()}
DEFAULTS = {"enabled": True, "frost_on_c": 2.5, "frost_off_c": 4.0, "boost_gap_c": 1.0, "boost_off_gap_c": 0.0, "manual_hold_h": 2,
            "assist": True, "assist_after_min": 12, "assist_rate_c": 0.0, "assist_far_c": 1.0, "assist_slow_rate_c": 0.5,
            "assist_fallback_min": 30, "assist_hard_c": 0.5,
            "deadman_s": 1800, "sensor_stale_min": 15,
            "selftest_before_h": 14, "selftest_s": 90, "ok_w": 100, "bad_w": 50, "bad_after_s": 120}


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
    c.update((load(P["cfg"], {}) or {}).get("aux") or {})
    return c


def floor_temp(latest, now, stale_min):
    e = (latest or {}).get("내부1층") or {}
    t, ms = e.get("temp"), e.get("time_ms")
    return t if (t is not None and ms and now - ms / 1000.0 <= stale_min * 60) else None


def status_fresh(status, now, stale_min):
    """heater_status.json 'updated'(로컬 시각 문자열)가 stale_min 안인지(순수). 없거나 못 읽으면 False."""
    try:
        ts = time.mktime(time.strptime(str(status.get("updated")), "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError, OverflowError):
        return False
    return now - ts <= stale_min * 60


def decide(now, c, state, status, t1, cmd, cur_on, rate=None):
    """순수 판단 → (켤까, 이유). t1 = 1층(신선할 때만, 아니면 None). rate = 1층 최근 12분 추세 °C/h(없으면 None)."""
    state, status, cmd = state or {}, status or {}, cmd or {}
    # 1) 동파 위험(최우선)
    if t1 is not None:
        if t1 <= c["frost_on_c"] or (cur_on and t1 < c["frost_off_c"]):   # 켜진 뒤엔 frost_off_c까지 유지
            return True, "동파 위험: 1층 %.1f°C (켬≤%.1f / 끔≥%.1f)" % (t1, c["frost_on_c"], c["frost_off_c"])
    # 2) 수동
    m, ts = cmd.get("mode"), cmd.get("ts", 0)
    if m in ("on", "off") and now - ts < c["manual_hold_h"] * 3600:
        return m == "on", "수동 %s(%.0f분 남음)" % ("켜기" if m == "on" else "끄기", (c["manual_hold_h"] * 3600 - (now - ts)) / 60)
    mode, src = state.get("mode"), state.get("source")
    # 3) 무인 예열 보강
    if mode == "comfort" and src == "arrival" and t1 is not None:
        target = state.get("on", 23)
        on = t1 < target - c["boost_off_gap_c"] if cur_on else t1 < target - c["boost_gap_c"]
        return on, "예열 보강(무인): 1층 %.1f°C, 목표 %.1f" % (t1, target)
    # 3b) 재실 난방 보강(12-26 사용자: "메인 자력으로 오르거나 유지되면 보조는 끄자"): 메인이 assist_after_min 연속
    #     가동했는데도 1층이 켬 기준 아래면 켬, 메인이 꺼지면(끔 기준 도달) 끔 → 다음 주기는 메인 혼자 먼저 시도.
    if mode == "comfort" and c.get("assist", True) and t1 is not None:
        on_th = state.get("on", 23)
        relay = bool(status.get("relay")) and status_fresh(status, now, c["sensor_stale_min"])
        onm = status.get("on_minutes") or 0
        off_th = state.get("off", on_th + 0.5)
        if relay and cur_on and t1 < off_th:      # 12-26: 끔 기준에서 보조만 끄고 메인은 계속(heater_control assist_hold)
            return True, "난방 보강: 끔 기준 %.1f°C까지, 1층 %.1f°C" % (off_th, t1)
        if t1 <= on_th - c["assist_hard_c"]:      # 12-26 사용자: 기준−0.5 이하면 무조건 메인+보조
            return True, "난방 보강: 1층 %.1f°C ≤ 기준−%.1f → 메인+보조 전력" % (t1, c["assist_hard_c"])
        if relay and t1 < on_th:
            if rate is not None and onm >= c["assist_after_min"]:
                if rate <= c["assist_rate_c"]:
                    return True, "난방 보강: 메인 %d분에도 1층 %.1f°C < %.1f, %+.2f°C/h(하락·정체)" % (onm, t1, on_th, rate)
                if t1 <= on_th - c["assist_far_c"] and rate < c["assist_slow_rate_c"]:
                    return True, "난방 보강: 1층 %.1f°C(기준−%.1f 이하), 회복 %+.2f°C/h 느림" % (t1, c["assist_far_c"], rate)
            elif rate is None and onm >= c["assist_fallback_min"]:
                return True, "난방 보강: 메인 %d분 연속에도 1층 %.1f°C < %.1f(추세 없음)" % (onm, t1, on_th)
    # 4) 메인 고장 백업(동파 모드)
    if mode == "frost" and t1 is not None and t1 < c["frost_off_c"] + 1:
        bad = (status.get("relay") and status.get("heater_ok") is False) or (status.get("status_fail_streak") or 0) >= 3
        if bad:
            return True, "메인 히터 이상 백업: 1층 %.1f°C" % t1
    return False, "자동: %s 모드 평시(보조는 무인 예비·보강용)" % ({"comfort": "난방", "sleep": "취침", "frost": "동파"}.get(mode, mode or "?"))


def selftest_due(now, c, state, cmd, present, mine):
    """자가 점검을 지금 할지(순수). 도착 예약이 있고, 아직 예열 전(comfort 아님), 도착까지 selftest_before_h 안,
       이 예약에 대해 아직 안 함, 재실 아님, 수동 '끄기' 유지 중 아님."""
    arr = (state or {}).get("arrival") or {}
    ts = arr.get("ts")
    if not ts or (state or {}).get("mode") == "comfort" or present:
        return False
    if not (0 < ts - now <= c["selftest_before_h"] * 3600):
        return False
    cmd = cmd or {}
    if cmd.get("mode") == "off" and now - cmd.get("ts", 0) < c["manual_hold_h"] * 3600:
        return False
    return (mine or {}).get("selftest_for") != ts


def observe(now, c, actual_on, watt, mine):
    """켜진 동안의 실측으로 heat_ok 갱신(순수, mine을 고쳐 반환). ≥ok_w면 정상, <bad_w가 bad_after_s 이어지면 안 됨."""
    mine = dict(mine or {})
    if not actual_on:
        mine.pop("low_since", None); return mine
    if watt >= c["ok_w"]:
        mine.update(heat_ok=True, heat_ok_ts=now); mine.pop("low_since", None)
    elif watt < c["bad_w"]:
        ls = mine.setdefault("low_since", now)
        if now - ls >= c["bad_after_s"]:
            mine.update(heat_ok=False, heat_ok_ts=now)
    return mine


def device():
    devs = load(P["keys"], []) or []
    dev = next((d for d in devs if d.get("name") == "Secondary heater"), None)
    if not dev:
        return None
    from shelly_plug import make_device
    d = make_device(dev)
    try:
        d.set_socketTimeout(5); d.set_socketRetryLimit(2)
    except Exception:
        pass
    return d


def aux_log(on, watt, path=None):
    """매분 한 줄(ts,on,watt) → aux_log.csv. gateway/sheet_summary.py가 시간별 보조 kWh·가동 분으로 묶는다(11-28)."""
    path = path or os.path.join(BASE, "aux_log.csv")
    try:
        new = not os.path.exists(path)
        with open(path, "a") as f:
            if new: f.write("ts,on,watt\n")
            f.write("%s,%d,%.0f\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 1 if on else 0, watt or 0))
    except Exception:
        pass


def main(argv):
    dry = "--dry-run" in argv
    c = cfg()
    if not c.get("enabled", True):
        return 0
    now = time.time()
    dev = device()
    if dev is None:
        log("tuya_keys.json에 'Secondary heater' 없음"); return 1
    try:
        s = dev.status() or {}
        dps = s.get("dps") or {}
        cur = dps.get("1")
    except Exception as e:
        s, dps, cur = {"Error": str(e)}, {}, None
    if cur is None:
        log("보조 히터 플러그 응답 없음: %s" % s.get("Error"))
        import plug_alert; plug_alert.check("보조 히터", False, "동파 백업·무인 예열 보강이 안 됨")
        return 1
    import plug_alert; plug_alert.check("보조 히터", True)
    t1 = floor_temp(load(P["latest"], {}), now, c["sensor_stale_min"])
    rate = None
    try:
        import temp_rate
        ri = temp_rate.floor_rate_info(now, window_min=12)
        rate = ri.get("rate") if ri else None
    except Exception as e:
        log("1층 추세 계산 실패: %s" % e)
    want, why = decide(now, c, load(P["state"], {}), load(P["status"], {}), t1, load(P["cmd"], {}), bool(cur), rate)
    if dry:
        print("now=%s want=%s | %s" % (cur, want, why)); return 0
    mine = load(P["mine"], {}) or {}
    actual = bool(cur)
    try:
        if want and not actual:
            dev.turn_on(); actual = True; log("보조 히터 켬 — %s" % why)
        elif not want and actual:
            dev.turn_off(); actual = False; log("보조 히터 끔 — %s" % why)
        if actual and now - mine.get("dm_ts", 0) >= 300:      # 데드맨: 30분 카운트다운을 5분마다 다시
            dev.set_value(9, int(c["deadman_s"])); mine["dm_ts"] = now
        elif not actual and dps.get("9"):
            dev.set_value(9, 0); mine["dm_ts"] = 0             # 꺼져 있을 땐 카운트다운 해제(혼자 켜지지 않게)
    except Exception as e:
        log("보조 히터 제어 실패: %s" % e)
    w = (dps.get("19") or 0) / 10.0
    state = load(P["state"], {}) or {}
    present = (load(P["presence"], {}) or {}).get("present")
    if not actual and not want and selftest_due(now, c, state, load(P["cmd"], {}), present, mine):
        mine["selftest_for"] = (state.get("arrival") or {}).get("ts")
        try:
            # Tuya 전력값(DP19)은 켠 뒤 수십 초 늦게 갱신됨(11-22 01:30 20초 측정 0W 오판, 14:19 실측 ~55초 뒤 520W)
            # → 5초마다 읽어 ok_w 넘으면 바로 끝, 최대 selftest_s초. 최댓값으로 판정
            dev.turn_on(); t0 = time.time(); w_t = 0.0
            while time.time() - t0 < c["selftest_s"]:
                time.sleep(5)
                try:
                    v = ((dev.status() or {}).get("dps") or {}).get("19")
                    w_t = max(w_t, (v or 0) / 10.0)
                except Exception:
                    pass
                if w_t >= c["ok_w"]:
                    break
            dev.turn_off()
            ok = w_t >= c["ok_w"]
            mine.update(heat_ok=ok, heat_ok_ts=time.time(), selftest_w=w_t)
            log("보조 히터 자가 점검(도착 예약 전): %.0fW → %s" % (w_t, "정상" if ok else "가열 안 됨 — 예열 계산에서 제외(본체 스위치·콘센트 확인)"))
            if not ok:
                try:
                    sys.path.insert(0, os.path.join(BASE, "notify"))
                    import telegram_notify as tg
                    tg.send("보조 히터 자가 점검: 켜도 %.0fW — 본체 스위치가 꺼져 있는 듯합니다. 도착 예열은 메인 히터만으로 계산해 더 일찍 시작합니다." % w_t,
                            key="aux_selftest", min_interval=6 * 3600)
                except Exception:
                    pass
        except Exception as e:
            try: dev.turn_off()
            except Exception: pass
            log("보조 히터 자가 점검 실패: %s" % e)
    else:
        mine = observe(now, c, actual, w, mine)
    json.dump(mine, open(P["mine"], "w"))
    aux_log(actual, w)
    json.dump({"updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "on": actual, "why": why, "watt": w,
               "heat_ok": mine.get("heat_ok"), "heat_ok_ts": mine.get("heat_ok_ts")},
              open(P["out"], "w", encoding="utf-8"), ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
