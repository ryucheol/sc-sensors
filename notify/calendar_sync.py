#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""구글 기본 캘린더 → TV 대시보드 '일정' 칸 + 시작 시각 음성 안내(사용자 11-29: 식사·청소·책읽기·영화 같은 개인 시간 계획).

  calendar_sync.py sync   cron 5분마다: Code.gs(v18) mode:events 로 지금-1시간 ~ +24시간 일정을 받아 calendar.json에 저장
                          (실패하면 예전 파일 그대로 → 회선이 끊겨도 마지막 일정 표시)
  calendar_sync.py say    cron 1분마다: 1분 안에 시작하는 일정이 있으면 그 초까지 기다렸다가 Home Mini로
                          "책읽기 시간입니다." 한 번(일정마다 한 번만, calendar_said.json). 종일 일정·'동지집 도착'·동파(떠남) 모드는 말 안 함.
  calendar_sync.py        지금 받은 일정 보기
웹앱 주소·SECRET은 heater/sheet_cmd_poll.py 와 같은 gateway.env 를 쓴다.
"""
import json, os, sys, time

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
FILE = os.path.join(BASE, "calendar.json")
SAID = os.path.join(BASE, "calendar_said.json")
SKIP_WORDS = ("동지집 도착",)        # 난방 도착 예약용 일정은 말하지 않음


def _load(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(p, d):
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


def sync(hours=24):
    sys.path.insert(0, os.path.join(BASE, "heater"))
    import sheet_cmd_poll as sp
    url, secret = sp.load_env()
    if not url:
        return "웹앱 주소 없음"
    r = sp.post(url, {"secret": secret, "mode": "events", "hours": hours})
    if not r.get("ok"):
        return "실패: %s" % (r.get("error") or r)
    if "events" not in r:                     # 옛 Code.gs(v17 이하)는 mode:events를 몰라 빈 응답 → 덮어쓰지 않음
        return "Code.gs v18 배포 필요(지금 %s)" % (r.get("version") or "옛 버전")
    _save(FILE, {"fetched": time.time(), "version": r.get("version"), "events": r.get("events") or []})
    return "일정 %d개" % len(r.get("events") or [])


def upcoming(d, now, hours=24, limit=8):
    """(순수) 끝나지 않았고 hours 안에 시작하는 일정, 시작 순."""
    out = [e for e in (d.get("events") or [])
           if e.get("end", 0) / 1000.0 > now and e.get("start", 0) / 1000.0 < now + hours * 3600]
    out.sort(key=lambda e: (not e.get("allDay"), e.get("start", 0)))
    return out[:limit]


def phrase(title):
    """(순수) Home Mini 문장. '시간'으로 끝나면 그대로."""
    t = (title or "").strip()
    return (t + "입니다.") if t.endswith("시간") else (t + " 시간입니다.")


def due(d, said, now):
    """(순수) 1분 안에 시작하고 아직 말하지 않은 일정 [(기다릴 초, 일정)]."""
    out = []
    for e in d.get("events") or []:
        if e.get("allDay") or any(w in (e.get("title") or "") for w in SKIP_WORDS):
            continue
        wait = e.get("start", 0) / 1000.0 - now
        if -90 < wait < 60 and e.get("id") not in said:
            out.append((max(0.0, wait), e))
    return sorted(out, key=lambda x: x[0])


def away():
    st = _load(os.path.join(BASE, "heater_state.json"), {}) or {}
    return st.get("mode") == "frost"


def say():
    d = _load(FILE, {}) or {}
    said = _load(SAID, {}) or {}
    now = time.time()
    said = {k: v for k, v in said.items() if now - v < 3 * 86400}
    todo = due(d, said, now)
    if not todo:
        _save(SAID, said); return None
    import subprocess
    for wait, e in todo:
        if wait:
            time.sleep(max(0.0, e["start"] / 1000.0 - time.time()))
        said[e["id"]] = time.time(); _save(SAID, said)
        if away():
            continue
        subprocess.run([os.path.expanduser("~/cast-venv/bin/python"), os.path.join(HERE, "cast_say.py"),
                        phrase(e.get("title")), "--repeat", "1"], cwd=BASE, capture_output=True, timeout=120)
    return len(todo)


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else ""
    if a == "sync":
        print(sync())
    elif a == "say":
        say()
    else:
        d = _load(FILE, {}) or {}
        for e in upcoming(d, time.time()):
            print(time.strftime("%m-%d %H:%M", time.localtime(e["start"] / 1000)), "종일" if e.get("allDay") else "", e["title"])
