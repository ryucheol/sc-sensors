#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""알림 타이머 — "20분 뒤 일어나서 설거지" 같은 것(사용자 11-29: 대시보드 멍하니 보다가 일어나게).

맞추기: TV 리모컨 메뉴 '타이머'(5~60분) · 텔레그램 '타이머 20 [설거지]' / '타이머' (남은 시간) / '타이머 끔'
울리기: cron 1분마다 `timer.py check` — 1분 안에 끝나면 그 초까지 기다렸다가
        Home Mini 음성("20분 지났습니다. 일어나서 설거지 하세요.") + 텔레그램 + 대시보드 큰 알림(확인 누르면 닫힘).
        5분 지나도 TV에서 확인을 안 누르면(또는 '타이머 끔' 안 하면) 한 번 더 말함.
상태: ~/smart-cabin/timer.json {"due", "minutes", "what", "fired", "acked", "again"}
"""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.realpath(__file__))
BASE = os.path.dirname(HERE)
FILE = os.path.join(BASE, "timer.json")
DEFAULT_WHAT = "설거지"
CHOICES = (5, 10, 15, 20, 30, 45, 60)
AGAIN_S = 300
MAX_MIN = 240


def load(path=FILE):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def save(t, path=FILE):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False)
    os.replace(tmp, path)


def active(t, now):
    """(순수) 기다리는 중이거나, 울렸는데 아직 확인 안 함."""
    return bool(t.get("due")) and not t.get("acked") and (not t.get("fired") or now - t["fired"] < 3600)


def set_timer(minutes, what=None, now=None, path=FILE):
    now = now or time.time()
    m = float(minutes)
    if not (0 < m <= MAX_MIN):
        raise ValueError("1~%d분" % MAX_MIN)
    t = {"due": now + m * 60, "minutes": m, "what": (what or DEFAULT_WHAT).strip()[:30], "set": now}
    save(t, path)
    return t


def cancel(path=FILE):
    t = load(path)
    if t.get("due") and not t.get("acked"):
        t["acked"] = time.time(); save(t, path)
        return True
    return False


def left_text(t, now):
    s = max(0, int(t["due"] - now))
    return "%d분 %02d초" % (s // 60, s % 60) if s < 600 else "%d분" % round(s / 60)


def mins_word(m):
    m = float(m)
    return ("%d분" % m) if m == int(m) else ("%g분" % m)


def phrase(t, again=False):
    """(순수) Home Mini가 말할 문장."""
    w = t.get("what") or DEFAULT_WHAT
    head = "다시 알려 드립니다. " if again else "%s 지났습니다. " % mins_word(t.get("minutes", 0))
    return head + "일어나서 %s 하세요." % w


def status_text(t, now):
    if not t.get("due") or t.get("acked"):
        return "⏰ 타이머 없음 — '타이머 20 설거지'처럼 맞추기(리모컨 메뉴 '타이머'도 됨)"
    if t.get("fired"):
        return "⏰ %s: 울림(%s) — TV에서 확인 또는 '타이머 끔'" % (t.get("what"), time.strftime("%H:%M", time.localtime(t["fired"])))
    return "⏰ %s: %s 남음 (%s에 울림)" % (t.get("what"), left_text(t, now), time.strftime("%H:%M", time.localtime(t["due"])))


def command(cmd, now=None, path=FILE):
    """텔레그램·리모컨 명령 '타이머 …' → 답장."""
    now = now or time.time()
    toks = cmd.split()[1:]
    if not toks:
        return status_text(load(path), now)
    if toks[0] in ("끔", "꺼", "끄기", "취소", "off", "중지", "확인"):
        return "✅ 타이머 끔" if cancel(path) else "타이머 없음"
    num = toks[0].rstrip("분m")
    try:
        t = set_timer(num, " ".join(toks[1:]) or None, now, path)
    except ValueError:
        return "⚠ 예: 타이머 20 설거지 / 타이머 / 타이머 끔 (1~%d분)" % MAX_MIN
    return "✅ 타이머 %s — %s에 '%s' 알림" % (mins_word(t["minutes"]), time.strftime("%H:%M", time.localtime(t["due"])), t["what"])


def decide(t, now):
    """(순수) 이번 확인에서 할 일: ('fire', 기다릴 초) | ('again', 0) | None."""
    if not t.get("due") or t.get("acked"):
        return None
    if not t.get("fired"):
        wait = t["due"] - now
        return ("fire", max(0.0, wait)) if wait < 60 else None
    if not t.get("again") and now - t["fired"] >= AGAIN_S and now - t["fired"] < 3600:
        return ("again", 0)
    return None


def speak(text):
    subprocess.run([os.path.expanduser("~/cast-venv/bin/python"), os.path.join(HERE, "cast_say.py"), text, "--repeat", "2"],
                   cwd=BASE, capture_output=True, timeout=150)


def check(now=None, path=FILE):
    t = load(path)
    act = decide(t, now or time.time())
    if not act:
        return None
    kind, wait = act
    if wait:
        time.sleep(wait)
        t = load(path)                       # 기다리는 사이 꺼졌거나 바뀌었으면 다시 판단
        if decide(t, time.time()) is None or t.get("fired"):
            return None
    again = kind == "again"
    t["again" if again else "fired"] = time.time(); save(t, path)
    msg = phrase(t, again)
    try:
        sys.path.insert(0, HERE)
        import telegram_notify as tg
        tg.send("⏰ " + msg + ("" if again else " (TV에서 확인 또는 '타이머 끔')"))
    except Exception:
        pass
    try:
        speak(msg)
    except Exception:
        pass
    return kind


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        check()
    else:
        print(command(" ".join(["타이머"] + sys.argv[1:])))
