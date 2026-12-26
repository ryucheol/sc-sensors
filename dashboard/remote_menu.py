# -*- coding: utf-8 -*-
"""TV 리모컨 메뉴(대시보드) — 항목 정의(순수). tv_dash.py가 /api/menu로 보여 주고 /api/menu/apply로 실행한다.

리모컨: 확인 = 메뉴 열기/적용, ◀▶ = 항목, ▲▼ = 값, 10초 그대로면 닫힘(적용 안 함). CH▲▼는 메뉴와 상관없이 라디오.
실행은 텔레그램과 같은 execute(명령 글자)로 → 히터 명령 잠금·기록이 텔레그램·시트 명령과 같다.

항목 더하기: ITEMS에 dict 하나를 넣으면 화면 메뉴에 그대로 나온다.
  id      고유 이름(영문)
  label   화면 이름
  options ctx → [(값, 화면 글자), ...]     (고르는 목록. 숫자형이면 number 사용)
  number  {"min", "max", "step", "fmt", "start"}  (options 대신 숫자를 ▲▼로, start = 지금 값 모를 때 첫 값)
  지금 값을 모르는(None) 항목은 ▲▼로 값을 고르기 전엔 확인을 눌러도 실행 안 함(확인 두 번 실수 방지, 11-29).
  current ctx → 지금 값(모르면 None — 화면에 '?' 표시, 처음 고르는 값은 목록 첫째)
  cmd     (값, ctx) → 실행할 명령 글자(텔레그램 명령과 같음). None이면 실행 거부.
ctx = tv_dash.py가 모아 주는 상태 {"heater_state", "fan_cmd", "aux_cmd", "radio", "timer", "now"}.
동파(떠남) 모드로 바꾸는 항목은 일부러 없다 — 리모컨 실수로 난방이 꺼지지 않게(사용자 11-29).
"""
import radio_stations as rs
import radio_gain as rg

MANUAL_HOLD_S = 4 * 3600          # 선풍기·보조 수동 켜/꺼가 유지되는 시간(fan_control·aux_control 기본값)


def _mode(ctx):
    return ((ctx.get("heater_state") or {}).get("mode")) or "?"


def _temp_cur(ctx):
    st = ctx.get("heater_state") or {}
    return st.get("on") if st.get("mode") in ("comfort", "sleep") else None


def _temp_cmd(v, ctx):
    return ("취침 %g" if _mode(ctx) == "sleep" else "난방 %g") % v     # 동파 중이면 '난방 T' = 난방으로 바꾸며 T


def _manual_cur(cmdfile, ctx):
    c = ctx.get(cmdfile) or {}
    m, ts = c.get("mode"), c.get("ts") or 0
    if m in ("on", "off") and ctx.get("now", 0) - ts < MANUAL_HOLD_S:
        return m
    return "auto"


def _timer_running(ctx):
    t = ctx.get("timer") or {}
    return bool(t.get("due")) and not t.get("acked") and not t.get("fired") and t["due"] > ctx.get("now", 0)


def _timer_options(ctx):
    """타이머: 돌고 있으면 맨 앞에 '남은 시간(그대로)', 그다음 5~60분, 끄기."""
    t = ctx.get("timer") or {}
    opts = []
    if _timer_running(ctx):
        s = int(t["due"] - ctx.get("now", 0))
        opts.append(("run", "⏰ %s %d분 %02d초 남음" % (t.get("what") or "", s // 60, s % 60)))
    opts += [(str(m), "%d분 뒤 설거지 알림" % m) for m in (5, 10, 15, 20, 30, 45, 60)]
    opts.append(("off", "타이머 끄기"))
    return opts


def _radio_vol_options(ctx):
    sid = ctx.get("radio")
    if not sid:
        return [("off", "라디오 꺼짐")]
    name = rs.STATIONS[sid]["btn"]
    return [("%d" % d, "%s %+d dB%s" % (name, d, " (자동만)" if d == 0 else "")) for d in range(rg.USER_MIN, rg.USER_MAX + 1)]


ONOFF_AUTO = [("auto", "자동"), ("on", "켜기"), ("off", "끄기")]
KR = {"auto": "자동", "on": "켜", "off": "꺼"}

ITEMS = [
    {"id": "screen", "label": "TV 화면",            # 맨 앞(사용자 12-26: 타이머 대신) — 메뉴 열고 확인 = 바로 시계
     "options": lambda ctx: [("clock", "시계"), ("clock_beta", "시계 베타"), ("dash", "난방 대시보드")],
     "current": lambda ctx: "dash",                   # 이 메뉴는 대시보드에서만 열린다
     "pick": "clock",                                 # 처음 골라 둘 값(지금 값과 달라서 확인 한 번에 적용)
     "cmd": lambda v, ctx: {"dash": None, "clock": "시계", "clock_beta": "시계 베타"}.get(v)},
    {"id": "temp", "label": "목표 온도",
     "number": {"min": 15.0, "max": 27.0, "step": 0.5, "fmt": "%.1f°C", "start": 21.0},   # start = 지금 값 모를 때 첫 ▲▼
     "current": _temp_cur, "cmd": _temp_cmd},
    {"id": "mode", "label": "난방 모드",
     "options": lambda ctx: [("comfort", "난방 (1층 기준)"), ("sleep", "취침 (다락 기준)")],
     "current": lambda ctx: _mode(ctx) if _mode(ctx) in ("comfort", "sleep") else None,
     "cmd": lambda v, ctx: {"comfort": "난방", "sleep": "취침"}.get(v)},
    {"id": "fan", "label": "선풍기",
     "options": lambda ctx: ONOFF_AUTO,
     "current": lambda ctx: _manual_cur("fan_cmd", ctx),
     "cmd": lambda v, ctx: "선풍기 " + KR[v] if v in KR else None},
    {"id": "aux", "label": "보조 히터",
     "options": lambda ctx: ONOFF_AUTO,
     "current": lambda ctx: _manual_cur("aux_cmd", ctx),
     "cmd": lambda v, ctx: "보조 " + KR[v] if v in KR else None},
    {"id": "light", "label": "다락등",
     "options": lambda ctx: [("on", "켜기"), ("off", "끄기")],
     "current": lambda ctx: None,                     # 상태는 Tuya에 물어야 해서 메뉴에선 모름(?)
     "cmd": lambda v, ctx: {"on": "다락등 켜", "off": "다락등 꺼"}.get(v)},
    {"id": "radio", "label": "라디오",
     "options": lambda ctx: [(k, "%d. %s" % (i + 1, rs.STATIONS[k]["name"])) for i, k in enumerate(rs.ORDER)] + [("off", "끄기")],
     "current": lambda ctx: ctx.get("radio") or "off",
     "cmd": lambda v, ctx: "라디오 끔" if v == "off" else ("라디오 %d" % (rs.ORDER.index(v) + 1) if v in rs.STATIONS else None)},
    {"id": "radio_vol", "label": "라디오 음량",          # 지금 방송만, 방송마다 저장(radio_gain.py, 사용자 11-29)
     "options": _radio_vol_options,
     "current": lambda ctx: ("%d" % rg.user_db(ctx["radio"])) if ctx.get("radio") else "off",
     "cmd": lambda v, ctx: ("라디오 음량 %s" % v) if ctx.get("radio") and v != "off" else None},
]
BY_ID = {it["id"]: it for it in ITEMS}


def describe(ctx):
    """화면용 메뉴 목록(순수): [{id, label, cur, options:[{v, t}]} 또는 number 형]."""
    out = []
    for it in ITEMS:
        d = {"id": it["id"], "label": it["label"], "cur": it["current"](ctx)}
        if "pick" in it:
            d["pick"] = it["pick"]
        if "number" in it:
            d["number"] = dict(it["number"])
        else:
            d["options"] = [{"v": v, "t": t} for v, t in it["options"](ctx)]
        out.append(d)
    return out


def command(item_id, value, ctx):
    """(순수) 항목·값 → 명령 글자, 또는 (None, 이유). 목록에 없는 값·범위 밖 숫자는 거부."""
    it = BY_ID.get(item_id)
    if not it:
        return None, "모르는 항목"
    if "number" in it:
        n = it["number"]
        try:
            v = round(float(value) / n["step"]) * n["step"]     # inf → OverflowError, nan → ValueError
        except (TypeError, ValueError, OverflowError):
            return None, "숫자가 아님"
        if not (n["min"] <= v <= n["max"]):
            return None, "범위 밖(%g~%g)" % (n["min"], n["max"])
        return it["cmd"](v, ctx), None
    vals = [v for v, _ in it["options"](ctx)]
    if value not in vals:
        return None, "목록에 없는 값"
    c = it["cmd"](value, ctx)
    return (c, None) if c else (None, "이미 이 화면/바꿀 것 없음")
