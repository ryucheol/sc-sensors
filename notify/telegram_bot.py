#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""텔레그램 수신기(봇): 허락된 사람(@ryucheol)이 보낸 명령을 Pi에서 실행하고 결과를 답장. 설정: docs/TELEGRAM.ko.md

- 롱폴링(getUpdates)이라 Pi 쪽에 열린 포트·고정 IP가 필요 없다(핫스팟·LTE 그대로).
- **허락된 숫자 id만** 받는다(telegram.env 의 TELEGRAM_CHAT_ID, 추가로 TELEGRAM_ALLOWED_IDS=1,2).
  대화방 id와 보낸 사람 id가 둘 다 허락 목록에 있어야 한다(그룹에서 쓰려면 그룹 id와 내 id를 모두 넣음).
  사용자 이름(@ryucheol)은 바뀔 수 있어 인증에 쓰지 않고, 처음 한 번 `bind ryucheol` 로 숫자 id를 찾아 저장한다.
  허락되지 않은 사람에게는 답하지 않고 로그만 남긴다.
- 명령은 구글 시트 '명령' 탭과 똑같다(heater/sheet_cmd_poll.run 재사용):
    난방 [ON] [OFF] · 동파 [ON] · 취침 [ON] · 도착 HH:MM [내일|날짜] [목표°C] · 도착 취소 · 상태 · 점검 · 기상
  추가: 경보(지금 켜진 경보) · 도움.  /status /heat /frost /sleep /arrive /check /weather /alarms /help 도 된다.
- 오프라인 동안 쌓인 명령은 연결 뒤 한꺼번에 오는데, CMD_TTL_MIN(60분) 넘은 제어 명령은 실행하지 않고 '만료'로 답한다
  (상태·경보·도움은 언제든 답함).

실행: python3 notify/telegram_bot.py              # 상시 수신(systemd telegram-bot.service)
      python3 notify/telegram_bot.py bind ryucheol # 봇에게 말을 건 @ryucheol 의 chat_id를 telegram.env에 저장
"""
import os, sys, json, time, fcntl, re

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(REPO, "heater"))
import telegram_notify as tg   # noqa: E402

BASE = tg.BASE
OFFSET = os.path.join(BASE, "telegram_bot_offset.json")
LOG = os.path.join(BASE, "telegram_bot.log")
CMD_LOCK = os.path.join(REPO, ".sheet_cmd.lock")      # 시트 명령 폴러와 같은 잠금 파일(동시 실행 방지)
CMD_TTL_MIN = 60
POLL_TIMEOUT = 50                                     # 롱폴링 대기(초)
ALWAYS_OK = ("상태", "경보", "도움", "현황", "센서", "사용량", "접속")                   # 오래된 메시지여도 답하는 명령

SLASH = {"start": "도움", "help": "도움", "status": "상태", "heat": "난방", "frost": "동파", "sleep": "취침",
         "arrive": "도착", "check": "점검", "weather": "기상", "alarms": "경보", "alarm": "경보",
         "fan": "선풍기", "share": "공유", "sensors": "센서", "aux": "보조", "wake": "아침", "chime": "시보", "light": "다락등", "lights": "불", "tv": "TV", "radio": "라디오", "clock": "시계", "timer": "타이머", "dash": "대시보드", "usage": "사용량", "net": "접속"}
WORDS = {"도움": "도움", "도움말": "도움", "help": "도움", "?": "도움", "경보": "경보", "알람": "경보", "tv": "TV", "티비": "TV", "radio": "라디오"}
BOT_COMMANDS = [("status", "지금 상태"), ("sensors", "센서 온도·습도"), ("alarms", "켜진 경보"), ("heat", "난방 [ON] [OFF]"),
                ("frost", "동파 [ON]"), ("sleep", "취침 [ON]"), ("arrive", "도착 HH:MM [내일] / 도착 취소"),
                ("fan", "선풍기 켜|꺼 [1시간]|자동"), ("aux", "보조히터 켜|꺼|자동"), ("wake", "아침 난방 예약 06:00 [온도] / 끔"), ("share", "공유 [1시간] [100MB] / 끔 / 상태"), ("chime", "시보 켜|끔"), ("light", "다락등 켜|꺼"), ("lights", "불 켜|꺼 <등|1층|전체> / 불 상태"), ("tv", "TV 대시보드 켜|끔"), ("radio", "TV 라디오: 방송 버튼판·목록·끔"), ("clock", "TV 시계 [베타] [60|30|10|끔 = 시보 간격]"), ("timer", "타이머 20 [설거지] / 타이머 끔 — 시간 되면 Home Mini가 말함"), ("dash", "대시보드 주소(휴대폰에서 누르면 열림)"), ("usage", "기기별 인터넷 사용량 [오늘|지난달]"), ("net", "접속 기록 [기기] [오늘|어제]"),
                ("check", "히터 점검"), ("weather", "기상청 → 시트 갱신"), ("help", "도움말")]

HELP = """🏠 동지집 봇 명령 (Pi 터미널에서도 같음. 시트 '명령' 탭은 캘린더 도착 중계만)
• 상태 / 현황 — 모드·온도·히터·전력·선풍기
• 센서 (온도·습도) — 모든 센서 온도·습도·배터리·수신 시각
• 경보 — 지금 켜진 경보(과열·히터 오류·동파)
• 난방 / 난방 25 / 난방 25 27 — 난방 모드(1층 기준)
• 동파 / 동파 7 — 동파 모드
• 취침 / 취침 19 — 취침 모드(다락 기준)
• 아침 / 아침 06:30 / 아침 06:30 24 / 아침 끔 — 취침 중이면 그 시각에 난방으로(1층 미리 데움)
• 도착 16:00 / 도착 내일 07:00 / 도착 16:00 24 / 도착 취소
• 점검 — 히터 자가점검(1~2분)
• 기상 — 기상청 → 시트 즉시 갱신
• 선풍기 / 선풍기 켜·꺼(4시간) / 선풍기 자동
• 보조 / 보조 켜·꺼(2시간) / 보조 자동 — 600W 보조 히터(시끄러움: 자동은 동파 위험·무인 예열·메인 고장 때만)
• 공유 — Ryufarm 기기 인터넷 잠깐 열기(기본 1시간·합계 100MB, 넘으면 자동 차단). 한도를 다 쓴 기기(TV 등)도 열린 동안 공유 몫으로 계속 씀
  예: 공유 2시간 / 공유 1시간 500MB / 공유 끔 / 공유 상태(한도 사용량)
• 사용량 / 사용량 오늘 / 사용량 지난달 — 기기별(TV·노트북·Home Mini…) 인터넷 사용량, 동글/핫스팟·LTE 따로
• 접속 / 접속 TV / 접속 TV 어제 — 언제·어디(도메인)에 접속했는지, 시간대별 사용량, 많이 물은 이름(막힌 시도 포함)
• 다락등 / 다락등 켜 / 다락등 꺼 — 다락등2(Tuya 스위치, Google Home 음성·리모컨과 같은 등)
• 불 / 불 켜 싱크대등 / 불 꺼 1층 / 불 꺼(전체) / 불 목록 — 433 MHz 전등 + 다락등. 동파(떠날 때)면 모두 끔
  불 기록 <등> — 리모컨 켜기→끄기 버튼을 눌러 코드 저장 · 불 학습 <등> — 수신기 학습 버튼 3번 직후 보내기
• TV / TV 끔 — 거실 TV(구글 TV)에 난방 대시보드 캐스트 / 닫기 (TV가 꺼져 있으면 실패)
• TV 라디오 / TV 라디오 끔 — 대시보드에 클래식 라디오 소리 함께(시간당 60~85MB)
• TV 자동 켜|끔 — TV를 켜서 홈 화면이 뜨면 대시보드 자동 캐스트(기본 켜짐)
• 시계 / 시계 베타 — TV에 내 시계(clock-cdafab.gitlab.io, /beta/) 띄우기 (대시보드로 돌아가려면 TV)
• 시계 60|30|10|끔 (= /clock 10, 시계 시보 30, 시계 베타 60) — 시계를 그 시보 간격으로 다시 띄움
• 라디오 — 방송 버튼판 열기(누르면 바로 바뀜) / 라디오 목록 / 라디오 3 / 라디오 YTN / 라디오 다음 / 라디오 끔
  (클래식 1~4: KBS·WQXR·Venice·Classique, 한국 뉴스 5~8: KBS1라디오·MBC표준·YTN·CBS표준,
   해외 뉴스 9~11: WNYC·NHK 일본어·中国之声 중국어, 경제 12~13: Bloomberg·CNBC)
• 대시보드 (= /dash) — 휴대폰에서 누르면 열리는 대시보드 주소(Tailscale 켜 둘 것, 라디오 소리는 TV에서만)
• 라디오 음량 / 라디오 음량 크게|작게|3 — 지금 방송의 음량 보정(dB, 방송마다 저장. 리모컨 메뉴 '라디오 음량'도)
• 타이머 20 설거지 / 타이머 / 타이머 끔 — N분 뒤 Home Mini "일어나서 설거지 하세요" + TV 알림(리모컨 메뉴 '타이머'도)
• 시보 / 시보 켜 / 시보 끔 — Home Mini 시각·실내온도 안내(난방 모드 07~22시 정각·30분)
• 조리 / 환기 — 열모델 학습에서 뺄 구간 기록(기본 조리 60분·환기 20분)
  예: 조리 40분 / 조리 끝 / 환기 12:30~12:50(지난 구간) / 조리 목록
/로 시작해도 됩니다: /status /sensors /heat 25 /arrive 16:00 /fan /aux /wake /share /chime /light /lights /tv /radio /clock /timer /dash /usage /net"""


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception:
        pass


def allowed_ids():
    _, cid = tg.config()
    extra = os.environ.get("TELEGRAM_ALLOWED_IDS") or tg._read_env_file().get("TELEGRAM_ALLOWED_IDS", "")
    ids = set()
    for x in [cid] + extra.split(","):
        x = (x or "").strip()
        if re.fullmatch(r"-?\d+", x): ids.add(int(x))
    return ids


def normalize(text):
    """'/heat@MyBot 25' → '난방 25', '상태' → '상태'. 빈 문자열이면 ''."""
    t = (text or "").strip()
    if t.startswith("/"):
        head, _, rest = t[1:].partition(" ")
        head = head.split("@", 1)[0].lower()
        t = (SLASH.get(head, head) + " " + rest).strip()
    first, _, rest = t.partition(" ")
    if first.lower() in WORDS: t = (WORDS[first.lower()] + " " + rest).strip()
    return t


def alarms_text():
    try:
        import cabin_watch as cw
        cfg, state, status, latest, fc, fc_mtime = cw.gather()
        dec = cw.evaluate(time.time(), cfg, state, status, latest, fc, fc_mtime)
        on = [dec[k][1] for k in cw.ALARMS if k in dec and dec[k][0]]
        return "\n".join(on) if on else "✅ 켜진 경보 없음"
    except Exception as e:
        return "경보 확인 실패: %s" % e


_SCP = {"mod": None, "mtime": None}


def load_scp():
    """sheet_cmd_poll 모듈. 봇은 계속 떠 있으므로, git pull로 파일이 바뀌면 다시 읽는다(재시작 없이 반영, 11-22)."""
    import importlib
    import sheet_cmd_poll as scp
    try:
        mt = os.path.getmtime(scp.__file__)
    except OSError:
        mt = None
    if _SCP["mod"] is not None and mt is not None and _SCP["mtime"] is not None and mt != _SCP["mtime"]:
        scp = importlib.reload(scp)
    _SCP.update(mod=scp, mtime=mt)
    return scp


DASH_URLS = ("http://pi.tail7f038b.ts.net:8080/", "http://100.119.0.27:8080/")   # Tailscale 이름 · IP
CAST_PY = os.path.expanduser("~/cast-venv/bin/python")
TV_CAST = os.path.join(REPO, "dashboard", "tv_cast.py")
TV_OFF = ("끔", "꺼", "끄기", "off", "닫기", "중지")


def tv_args(cmd):
    """'TV' / 'TV 켜' → [] (띄우기), 'TV 끔' → ['--stop'] (순수)."""
    rest = cmd.split(" ", 1)[1].strip().lower() if " " in cmd else ""
    if rest.startswith("시계") or rest.startswith("clock"):
        toks = rest.split()[1:]
        args = ["--clock"] + (["beta"] if any(t in ("베타", "beta", "b") for t in toks) else [])
        for t in toks:                                   # '시계 30', '/clock 10', '시계 시보 끔', '시계 베타 60'
            v = "off" if t in TV_OFF else t.rstrip("분m")
            if v in ("10", "30", "60", "off"):
                args += ["--chime", v]
                break
        return args
    if rest.startswith("라디오") or rest.startswith("radio"):
        sub = rest.split(" ", 1)[1].strip() if " " in rest else ""
        first = sub.split(" ", 1)[0] if sub else ""
        return ["--radio", "off" if first in TV_OFF else (sub or "on")]
    if rest in ("목록", "list", "기기"):                  # 찾은 캐스트 기기 목록(예전엔 대시보드를 띄워 버림)
        return ["--list"]
    return ["--stop"] if rest in TV_OFF else []


class Reply(str):
    """답장 글자 + 텔레그램 reply_markup(버튼판). str처럼 쓰이고 poll_once가 markup을 붙여 보낸다."""
    markup = None


def with_markup(text, markup):
    r = Reply(text); r.markup = markup
    return r


def radio_keyboard():
    try:
        sys.path.insert(0, os.path.join(REPO, "dashboard"))
        import radio_stations as rs
        return rs.keyboard()
    except Exception:
        return None


AUTO_OFF = os.path.join(REPO, "tv_autostart_off")


def tv_auto(cmd):
    """'TV 자동' 상태 / 'TV 자동 켜|끔' — TV를 켜면 대시보드 자동 캐스트(dashboard/tv_autostart.py)."""
    rest = cmd.split()[2:] if len(cmd.split()) > 2 else []
    if rest and rest[0] in TV_OFF:
        open(AUTO_OFF, "w").write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
        return "✅ TV 자동 대시보드 끔 — TV를 켜도 그대로"
    if rest and rest[0] in ("켜", "켬", "on", "켜기"):
        try: os.remove(AUTO_OFF)
        except OSError: pass
        return "✅ TV 자동 대시보드 켬 — TV를 켜서 홈 화면이 뜨면 대시보드를 띄움"
    return "TV 자동 대시보드: %s ('TV 자동 켜|끔')" % ("꺼짐" if os.path.exists(AUTO_OFF) else "켜짐")


def radio_volume_cmd(cmd):
    """'라디오 음량 [N|크게|작게]' — 지금 방송의 음량 보정(dB, 저장됨). TV는 3초 안에 반영."""
    sys.path.insert(0, os.path.join(REPO, "dashboard"))
    import radio_stations as rs, radio_gain as rg
    try:
        sid = rs.parse_flag(open(os.path.join(REPO, "tv_radio_on"), encoding="utf-8").read())
    except OSError:
        return "라디오가 꺼져 있음 — 방송을 켠 뒤 '라디오 음량 크게|작게|숫자'"
    toks = cmd.split()[2:]
    if toks:
        a, cur = toks[0], rg.user_db(sid)
        if a in ("크게", "+", "업", "up"): rg.set_user_db(sid, cur + 1)
        elif a in ("작게", "-", "다운", "down"): rg.set_user_db(sid, cur - 1)
        else:
            try: rg.set_user_db(sid, float(a.replace("dB", "").replace("db", "")))
            except ValueError: return "⚠ 예: 라디오 음량 크게 / 작게 / 3 / -2 / 0 (dB, %d~%+d)" % (rg.USER_MIN, rg.USER_MAX)
    return rg.describe(sid, rs.STATIONS[sid]["name"])


def radio_status_text():
    """'라디오' 답장: 지금 방송(파일만 읽음, TV는 건드리지 않음)."""
    try:
        sys.path.insert(0, os.path.join(REPO, "dashboard"))
        import radio_stations as rs
        try:
            sid = rs.parse_flag(open(os.path.join(REPO, "tv_radio_on"), encoding="utf-8").read())
        except OSError:
            sid = None
        now = ("지금 %s" % rs.STATIONS[sid]["name"]) if sid else "지금 꺼짐"
    except Exception:
        now = "상태 모름"
    return "📻 라디오 — %s. 버튼을 누르면 그 방송으로(대시보드가 없으면 띄움). 'TV 라디오' = 마지막 방송 켜기" % now


def tv_cast(cmd, run=None):
    """TV 대시보드 캐스트/닫기. tv_cast.py 출력 마지막 줄을 답장으로."""
    import subprocess
    run = run or subprocess.run
    try:
        # 대시보드는 검색 12 + 대기 10 + 닫기 3 + 열림 확인 최대 3×20초 ≈ 85초 → 넉넉히 120초(11-29)
        r = run([CAST_PY, TV_CAST] + tv_args(cmd), capture_output=True, text=True, timeout=120, cwd=REPO)
        lines = (r.stdout or "").strip().splitlines() or [""]
        out = "\n".join(lines) if tv_args(cmd)[:1] in (["--radio"], ["--list"]) else lines[-1]   # 라디오·기기 목록은 전부
        if r.returncode == 0: return "✅ " + (out or "완료") + ("" if tv_args(cmd) else "\n화면: http://10.42.0.1:8080")
        return "⚠ TV " + (out or ("실패(코드 %s)" % r.returncode))
    except Exception as e:
        return "⚠ TV 캐스트 실패: %s" % e


def execute(cmd):
    """명령 실행 → 답장 문구. 히터 명령은 시트 폴러와 같은 잠금 안에서."""
    verb = cmd.split(" ", 1)[0]
    if verb == "도움": return HELP
    if verb == "경보": return alarms_text()
    if verb == "⌨":                                 # 라디오 버튼판 닫기
        return with_markup("버튼을 닫았습니다. 다시 열려면 '라디오'", {"remove_keyboard": True})
    if verb in ("대시보드", "화면"):                  # 휴대폰(Tailscale)에서 누르면 열리는 대시보드 주소(사용자 11-29)
        return with_markup("📊 대시보드 — Tailscale이 켜진 휴대폰·PC에서 열림(화면만, 라디오 소리는 TV에서만)\n"
                           + DASH_URLS[0] + "\n" + DASH_URLS[1],
                           {"inline_keyboard": [[{"text": "📊 대시보드 열기", "url": DASH_URLS[0]}],
                                                [{"text": "IP 주소로 열기", "url": DASH_URLS[1]}]]})
    if verb == "타이머":                             # '타이머 20 설거지' / '타이머' / '타이머 끔' (notify/timer.py)
        import timer
        return timer.command(cmd)
    if verb in ("🔉", "🔊"):                         # 버튼판 V−/V+ → 지금 방송 음량 ∓1 dB, 버튼판 유지
        out = radio_volume_cmd("라디오 음량 " + ("작게" if verb == "🔉" else "크게"))
        kb = radio_keyboard()
        return with_markup(out, kb) if kb else out
    if cmd.startswith("라디오 음량"):                 # 지금 방송 음량 보정: '라디오 음량' / '라디오 음량 3' / '라디오 음량 크게|작게'
        return radio_volume_cmd(cmd)
    if cmd.strip() == "라디오":                      # 그냥 '라디오'(= /radio)는 버튼판만 — 켜지 않음(11-29). 켜기는 'TV 라디오'·번호
        kb = radio_keyboard()
        return with_markup(radio_status_text(), kb) if kb else radio_status_text()
    if verb in ("라디오", "시계"):                   # '라디오 3 Venice', '시계 베타' → 'TV 라디오 …', 'TV 시계 …'
        cmd = "TV " + cmd; verb = "TV"
    if verb.upper() == "TV" and len(cmd.split()) > 1 and cmd.split()[1] == "자동":
        return tv_auto(cmd)
    if verb.upper() == "TV":
        out = tv_cast(cmd)
        if tv_args(cmd)[:1] == ["--radio"]:
            kb = radio_keyboard()
            if kb: return with_markup(out, kb)
        return out
    scp = load_scp()
    with open(CMD_LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            status, result = scp.run(cmd)
        except Exception as e:
            status, result = "오류", str(e)
    return ("✅ " if status == "완료" else "⚠ ") + result


def handle(update, allowed, now, runner=execute):
    """update 하나 → (chat_id, 답장) 또는 None(무시). 순수에 가깝게: 실행은 runner."""
    m = update.get("message") or update.get("edited_message")
    if not m: return None
    chat = (m.get("chat") or {}).get("id"); frm = (m.get("from") or {})
    if chat not in allowed or frm.get("id") not in allowed:      # 대화방과 보낸 사람 둘 다 허락돼야 함
        log("허락되지 않은 발신 무시: chat=%s from=%s @%s 내용=%r"
            % (chat, frm.get("id"), frm.get("username", ""), (m.get("text") or "")[:40]))
        return None
    text = m.get("text")
    if not text: return chat, "글자로 된 명령만 받습니다. '도움'을 보내 보세요."
    cmd = normalize(text)
    if not cmd: return chat, HELP
    age_min = (now - m.get("date", now)) / 60.0
    if age_min > CMD_TTL_MIN and cmd.split(" ", 1)[0] not in ALWAYS_OK:
        return chat, "⏰ 만료: %.0f분 전에 보낸 '%s'는 실행하지 않았습니다(Pi 오프라인이었음). 필요하면 다시 보내 주세요." % (age_min, cmd)
    reply = runner(cmd)
    log("명령 %r → %s" % (cmd, reply.replace("\n", " | ")[:200]))
    return chat, reply


# ── 롱폴링 루프 ──────────────────────────────────────────────────

def load_offset():
    try:
        with open(OFFSET) as f: return int(json.load(f).get("offset", 0))
    except Exception:
        return 0


def save_offset(off):
    tmp = OFFSET + ".tmp"
    with open(tmp, "w") as f: json.dump({"offset": off}, f)
    os.replace(tmp, OFFSET)


def poll_once(tok, allowed, offset, urlopen=None, runner=execute, timeout=POLL_TIMEOUT):
    """getUpdates 한 번 → 새 offset. 각 update는 처리 직후 offset을 저장(재시작 시 중복 실행 방지)."""
    ups = tg._call(tok, "getUpdates", {"offset": offset, "timeout": timeout,
                                       "allowed_updates": json.dumps(["message", "edited_message"])},
                   urlopen, timeout=timeout + 15) or []
    for u in ups:
        offset = u["update_id"] + 1
        save_offset(offset)                # 실행 '전에' 저장: 명령이 죽거나 재시작돼도 두 번 실행하지 않음
        try:
            r = handle(u, allowed, time.time(), runner)
        except Exception as e:
            log("처리 오류: %s" % e); r = None
        if r and getattr(r[1], "markup", None):
            try: tg._call(tok, "sendMessage", {"chat_id": r[0], "text": str(r[1])[:4000],
                                               "reply_markup": json.dumps(r[1].markup, ensure_ascii=False)}, urlopen)
            except Exception as e: log("답장 실패: %s" % tg._mask(e, tok))
        elif r:
            try: tg._send_now(tok, r[0], r[1], urlopen=urlopen)
            except Exception as e: log("답장 실패: %s" % tg._mask(e, tok))
    return offset


def run_forever():
    tok, _ = tg.config()
    allowed = allowed_ids()
    if not tok or not allowed:
        log("telegram.env에 TELEGRAM_BOT_TOKEN·TELEGRAM_CHAT_ID 필요 — `bind <사용자이름>` 먼저"); return 1
    try:
        tg._call(tok, "deleteWebhook", {})            # 웹훅이 걸려 있으면 getUpdates가 409로 막힘
        tg._call(tok, "setMyCommands", {"commands": json.dumps(
            [{"command": c, "description": d} for c, d in BOT_COMMANDS], ensure_ascii=False)})
    except Exception as e:
        log("시작 설정 실패(계속 진행): %s" % tg._mask(e, tok))
    log("수신 시작(허락 %d명)" % len(allowed))
    tg.send("🟢 동지집 Pi 봇 시작 (%s) — '도움'으로 명령 보기" % time.strftime("%m/%d %H:%M"),
            silent=True, key="bot_start", min_interval=3600, queue=False)
    offset = load_offset(); backoff = 5
    ka = tg.KeepAlive()                               # 연결 재사용(12-02: 폴링마다 TLS 새로 맺어 LTE 낭비)
    while True:
        try:
            offset = poll_once(tok, allowed, offset, urlopen=ka)
            backoff = 5
        except Exception as e:
            msg = tg._mask(e, tok)
            if "409" in msg: log("다른 곳에서 같은 봇을 수신 중(409) — 하나만 실행할 것")
            elif "연결 실패" not in msg: log("수신 오류: %s" % msg)
            time.sleep(backoff); backoff = min(backoff * 2, 120)


def bind(username, urlopen=None):
    """봇에게 말을 건 @username 의 private chat id를 telegram.env에 저장."""
    tok, _ = tg.config()
    if not tok: print("telegram.env에 TELEGRAM_BOT_TOKEN을 먼저 넣으세요"); return 1
    want = username.lstrip("@").lower()
    found = None
    for u in tg._call(tok, "getUpdates", {"timeout": "0"}, urlopen) or []:
        m = u.get("message") or {}
        c, f = m.get("chat") or {}, m.get("from") or {}
        if c.get("type") == "private" and (f.get("username") or "").lower() == want:
            found = c["id"]
    if not found:
        print("@%s 의 메시지를 찾지 못했습니다 — 텔레그램에서 봇에게 아무 말이나 보낸 뒤 다시 실행하세요" % want); return 1
    lines = []
    try:
        with open(tg.ENV_FILE, encoding="utf-8") as f: lines = f.read().splitlines()
    except FileNotFoundError:
        pass
    lines = [l for l in lines if not l.strip().startswith("TELEGRAM_CHAT_ID=")] + ["TELEGRAM_CHAT_ID=%s" % found]
    tmp = tg.ENV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600); os.replace(tmp, tg.ENV_FILE)
    print("@%s → TELEGRAM_CHAT_ID=%s 저장(%s)" % (want, found, tg.ENV_FILE)); return 0


def main(argv):
    if len(argv) >= 3 and argv[1] == "bind": return bind(argv[2])
    if len(argv) >= 2 and argv[1] in ("-h", "--help"): print(__doc__); return 0
    return run_forever() or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
