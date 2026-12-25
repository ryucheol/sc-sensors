#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""난방(comfort) 과열/환기 음성알림 — Home Mini(캐스트) 우선, 안 되면 3.5mm 잭 백업 스피커(ALERT_OUTPUT=local 이면 잭만).
 엔진: gTTS(온라인, 영구캐시) → espeak 폴백(오프라인/실패). piper는 추후 연구(USE_PIPER).
 온라인(인터넷O): 기상청 예보 + 지금 바깥 → 명령.  오프라인: 바깥·1층·다락 센서 차례 → 명령만.
 - 26°C↑  : "문 여세요"(첫회 전체). 변화 없으면 5분마다 반복, 온도가 내려가기 시작하면(문 열어 반응) 반복 중지
   겨울 햇빛(바깥 < 10°C + 히터 꺼짐): 28°C↑에서 "덥다면 다락 창을 잠깐 여세요", 30분 반복 — 공짜 열을 버리지 않게(11-21)
 - 25.5°C↑로 데워졌다가 '닫기선' 아래로 + 15분 1°C↑ 하락 : "문 닫으세요"(+하락량, 26 도달 불필요). 변화 없으면 5분 반복, 온도가 올라가기 시작하면 중지
   닫기선 = 25°C, 단 난방 설정이 그 근처(끄기 ≥ 24.5)면 '켜기 − 0.5'(히터 정상 사이클의 자연 냉각에 울리지 않게, 11-20 오경보)
 - 급락(15분 2°C↑, 문 상태 아닐 때): "N도 떨어졌습니다, 문 닫으세요" — 5분 반복(총 하락량), 최저점 대비 상승하면 중지
 - 난방진단: 플러그 통신끊김 / 난방정체(설정 아래 30분 안 오름=다이얼 과소)
 - 급상승은 생략(26°C 알림이 대체). 급락만 음성. 모두 comfort·센서 신선할 때만.
 - 시보: 재실(comfort)·07~22시에 정각·30분마다 "오후 세 시 삼십 분입니다. 일층 N도."
 CLI: alert_sound.py say "문장"  /  chime(시보 즉시 시험)  /  demo
 유닛은 /usr/bin/python3로 실행돼도 아래 re-exec 심이 piper-venv 파이썬으로 재진입."""
import os, sys

USE_PIPER = False  # 엔진: gTTS(온라인,자연스러움,영구캐시) → espeak(오프라인/폴백). piper(KSS)는 추후 연구(코드·모델 보존).

# ---- piper 쓸 때만 piper-venv 파이썬으로 재진입(espeak 전용이면 시스템 python 그대로) ----
VENV_PY = "/home/ryuch/piper-venv/bin/python"
if USE_PIPER and os.path.exists(VENV_PY) and not os.environ.get("ALERT_VENV"):
    os.environ["ALERT_VENV"] = "1"
    try:
        os.execv(VENV_PY, [VENV_PY, os.path.abspath(__file__)] + sys.argv[1:])
    except Exception:
        pass

import json, time, subprocess, shutil, wave, datetime, socket, hashlib
BASE = os.path.expanduser("~/smart-cabin")
CARD = "plughw:Headphones,0"
ON_T = 26.0; OFF_T = 25.0; CLOSE_ARM = 25.5; REPEAT = 300; LEAD = 1.0; VOL = "80%"
CHANGE_EPS = 0.05  # 직전 알림 대비 원하는 방향(여세요=하강)으로 0.1°C↑ 변하면 반복 중지(문 열어 반응 시작)
# 닫기(문 열어 식음)는 두 조건을 함께: 닫기선 아래 + 15분(DROP_WIN) 하락 ≥ CLOSE_FAST.
#   자연 냉각은 ~2.5°C/h(15분 0.6) — 11-20 21:10 설정 25/25.5에서 사이클마다 오경보 → 추가.
CLOSE_MARGIN = 0.5; CLOSE_FAST = 1.0
# 겨울 햇빛 과열: 바깥 < WINTER_OUT_C 이고 히터 꺼짐이면 열기 경고를 WINTER_ON_T·WINTER_REPEAT·부드러운 문구로.
#   11-21 맑은 날 히터 없이 1층 26.4°C(바깥 3°C) — 문 열면 저장될 햇빛 열을 버리고 저녁 히터만 일찍 켜짐(1°C ≈ 0.67 kWh).
WINTER_OUT_C = 10.0; WINTER_ON_T = 28.0; WINTER_REPEAT = 1800
# 급락 감지(실측 보정: 자연 최대 ~3°C/h → 15분 2°C=8°C/h로 안전 분리)
DROP_T = 2.0; DROP_WIN = 900
# 난방 정체(다이얼 과소): 난방 '켠 뒤' STALL_WIN 지나도 상승 ≤ STALL_RISE면 경고.
#   STALL_WIN=1800(30분): 실측상 1790W로 켜도 첫 상승까지 ~6~9분 지연 + 센서 0.5°C 단위 보고 →
#   정상 히터면 30분엔 ~1°C 이상 오르므로(0.2 임계 충분 초과) 오경보 없이 진짜 정체만 잡음.
STALL_WIN = 1800; STALL_RISE = 0.2; STALL_MARGIN = 0.3; STALL_REPEAT = 900
# 신선도 가드
FRESH_SENSOR = 180; FRESH_STATUS = 150; FAULT_REPEAT = 900
# 시보(재실 comfort 모드에서만): CHIME_EVERY분 간격(정각 기준) "오후 세 시 이십 분입니다. 일층 N도."
#   Home Mini(캐스트)는 무음 자동꺼짐이 없어 30분(정각·30분). 옛 블루투스 스피커 시절엔 20분이었음. 0이면 끔.
#   CHIME_START~CHIME_END시(끝 포함 시간대)만. 취침(sleep)·동파(frost) 모드에선 말하지 않음.
CHIME_FILE = os.path.join(os.path.expanduser("~/smart-cabin"), "chime.json")   # {"on": false} → 시보 끔(명령 '시보 끔')
CHIME_EVERY = 30; CHIME_START = 7; CHIME_END = 22
# 시보 미리 시작(초): 캐스트는 기기 찾기 ~5 s + 재생 준비로 소리가 ~10 s 늦게 나온다(11-21 실측: 찾기 5.0 s).
#   예전엔 20 s 루프가 정각을 '지난 뒤' 알아채서 평균 +10 s가 더해져 ~15 s 늦었음(사용자 11-21).
#   이제 정각 lead초 전에 깨어나 말하기 시작 → 첫 소리가 정각 근처. chime.json {"lead_s": N}으로 조정.
CHIME_LEAD_S = 10
LOOP_S = 20
FORECAST = os.path.join(BASE, "forecast.json"); LATEST = os.path.join(BASE, "latest.json")
STATE = os.path.join(BASE, "heater_state.json"); STATUS = os.path.join(BASE, "heater_status.json")
CACHE = os.path.join(BASE, "tts_cache")  # gTTS 영구 캐시(문구당 1회 다운로드 → 오프라인 재사용)
try:
    os.makedirs(CACHE, exist_ok=True)
except Exception:
    pass
ALOG = os.path.join(BASE, "alert.log")   # 알림 진단 로그(발화·억제·상태)


def logline(msg):
    try:
        with open(ALOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


DEVNULL = subprocess.DEVNULL
GTTS_GEN = "import sys;from gtts import gTTS;gTTS(sys.argv[1], lang='ko').save(sys.argv[2])"
PDIR = os.path.join(BASE, "piper")
PMODEL = os.path.join(PDIR, "piper-kss-korean.onnx"); PCFG = os.path.join(PDIR, "piper-kss-korean.onnx.json")
TTS = shutil.which("espeak-ng") or shutil.which("espeak")
SPEECH = "/tmp/alert_speech.wav"; PLAY = "/tmp/alert_play.wav"
SKY = {1: "맑음", 2: "구름 조금", 3: "구름 많음", 4: "흐림"}
PTY = {0: "", 1: "비", 2: "비 또는 눈", 3: "눈", 4: "소나기"}
_U = ["", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구"]
_T = ["", "십", "이십", "삼십", "사십", "오십", "육십", "칠십", "팔십", "구십"]

# ---- piper 로드(USE_PIPER일 때만) ----
PIPER = False
try:
    if not USE_PIPER:
        raise RuntimeError("piper disabled")
    import numpy as np
    import onnxruntime as ort
    from pygoruut.pygoruut import Pygoruut
    _cfg = json.load(open(PCFG)); PM = _cfg["phoneme_id_map"]; SR = _cfg["audio"]["sample_rate"]
    _inf = _cfg["inference"]; NS, LS, NW = _inf["noise_scale"], _inf["length_scale"], _inf["noise_w"]
    SESS = ort.InferenceSession(PMODEL, providers=["CPUExecutionProvider"])
    GORUUT = Pygoruut()
    PIPER = True
except Exception:
    PIPER = False


def num2kr(n):
    n = int(round(n))
    if n < 0:
        return "영하 " + num2kr(-n)
    if n == 0:
        return "영"
    if n < 10:
        return _U[n]
    if n < 100:
        return _T[n // 10] + _U[n % 10]
    return str(n)


def dec1(x):
    """소수 한 자리 한글: 2.0→'이', 1.5→'일 점 오', -1.2→'영하 일 점 이'."""
    neg = x < 0
    x = abs(x); i = int(x); f = int(round((x - i) * 10))
    if f >= 10:
        i += 1; f = 0
    s = num2kr(i) if f == 0 else "%s 점 %s" % (num2kr(i), _U[f])
    return ("영하 " + s) if neg else s


_HOUR = ["열두", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한"]


def time_kr(dt):
    """시각 한글(시는 고유어, 분은 한자어): 15:20→'오후 세 시 이십 분', 7:00→'오전 일곱 시', 12:40→'낮 열두 시 사십 분'."""
    h, m = dt.hour, dt.minute
    ampm = "오전" if h < 12 else ("낮" if h == 12 else "오후")
    if h == 0:
        ampm = "밤"
    s = "%s %s 시" % (ampm, _HOUR[h % 12])
    return s + (" %s 분" % num2kr(m) if m else "")


def chime_slot(dt, mode, every=None, start=None, end=None):
    """시보 슬롯 키(같은 슬롯은 한 번만 말함) 또는 None(말하지 않음). 순수 함수."""
    every = CHIME_EVERY if every is None else every
    start = CHIME_START if start is None else start
    end = CHIME_END if end is None else end
    if not every or mode != "comfort" or not (start <= dt.hour <= end):
        return None
    return dt.strftime("%Y%m%d%H") + "%02d" % (dt.minute // every * every)


def chime_plan(now_dt, mode, lead_s, horizon_s, every=None):
    """다가오는 시보(순수): 다음 정각·30분 경계까지 남은 시간이 horizon_s+lead_s 이내면
    (슬롯 키, 경계 시각 dt, 기다릴 초=경계−lead−지금(0 이상)), 아니면 None."""
    every = CHIME_EVERY if every is None else every
    if not every: return None
    base = now_dt.replace(second=0, microsecond=0, minute=now_dt.minute // every * every)
    nb = base + datetime.timedelta(minutes=every)
    left = (nb - now_dt).total_seconds()
    slot = chime_slot(nb, mode, every)
    if slot is None or left > horizon_s + lead_s:
        return None
    return slot, nb, max(0.0, left - lead_s)


def chime_lead(path=None):
    try:
        return float(json.load(open(path or CHIME_FILE)).get("lead_s", CHIME_LEAD_S))
    except Exception:
        return float(CHIME_LEAD_S)


def chime_enabled(path=None):
    """시보 켜짐 여부(파일 없거나 깨지면 켜짐)."""
    try:
        return bool(json.load(open(path or CHIME_FILE)).get("on", True))
    except Exception:
        return True


def chime_texts(dt, t_in, every=None):
    """시보 문장(시각은 슬롯 시작 시각으로 반올림해 캐시 재사용). 시각·온도 두 문장으로 나눠 캐시 적중률↑."""
    every = CHIME_EVERY if every is None else every
    m = dt.minute // every * every if every else dt.minute
    out = [time_kr(dt.replace(minute=m)) + "입니다."]
    if t_in is not None:
        out.append("일층 %s도." % dec1(t_in))
    return out


def online():
    for host in ("apihub.kma.go.kr", "1.1.1.1"):
        try:
            s = socket.create_connection((host, 443), 2.5); s.close(); return True
        except Exception:
            pass
    return False


def temp(d, key):
    try:
        return round(d[key]["temp"])
    except Exception:
        return None


def stall_ref(d, fan_on):
    """(순수) 정체 판정에 쓸 센서(사용자 12-26): 선풍기가 돌면 공기가 섞이니 1층, 꺼져 있으면 열이 먼저 닿는 다락.
    → (이름, 온도|None). 12-26 06시: 취침→난방 전환 직후 status.t_ctl이 아직 다락(21.9)이라 기준점이 다락으로 잡혀
    '상승 −2.5'로 잘못 경고 — 기준점을 latest.json의 같은 센서에서 직접 읽어 막는다."""
    name = "내부1층" if fan_on else "다락"
    return name, tempf(d, name)


def stall_text(status):
    """(순수) 정체 경고 문구 — 메인이 최대 단계로 실제 가열 중이면 다이얼 탓이 아니므로 다른 말."""
    st = status or {}
    if (st.get("stage") or 0) >= 3 and (st.get("watt") or 0) >= 1500:
        return "히터는 최대로 돌고 있지만 추워서 천천히 오릅니다. 빨리 데우려면 보조 히터를 켜세요.", True
    return "난방 중인데 온도가 오르지 않습니다. 히터 다이얼을 확인하세요.", False


def tempf(d, key):
    try:
        return float(d[key]["temp"])
    except Exception:
        return None


def forecast_text():
    s = ""
    try:
        fc = json.load(open(FORECAST)); now = time.time() * 1000
        hrs = fc.get("hourly") or []
        cur = min(hrs, key=lambda h: abs(h["ms"] - now)) if hrs else {}
        p = ["기상청 예보"]
        if SKY.get(cur.get("sky")):
            p.append(SKY[cur["sky"]])
        if PTY.get(cur.get("pty", 0)):
            p.append(PTY[cur["pty"]])
        dd = fc.get("daily", {}).get(datetime.date.today().strftime("%Y%m%d"), {})
        tmx, tmn = dd.get("tmx"), dd.get("tmn")
        if tmx is not None and tmn is not None:
            p.append("오늘 최고 %s도 최저 %s도" % (num2kr(tmx), num2kr(tmn)))
        elif tmx is not None:
            p.append("오늘 최고 %s도" % num2kr(tmx))
        s = ", ".join(p) + ". "
    except Exception:
        s = ""
    return s


def full_text(d, t, verb):
    if online():
        s = forecast_text(); o = tempf(d, "바닥외부")
        if o is not None:
            s += "지금 바깥 %s도. " % dec1(o)
        return s + "실내 %s도. %s" % (dec1(t), verb)
    parts = []
    for key, label in (("바닥외부", "바깥"), ("내부1층", "실내"), ("다락", "다락")):
        v = tempf(d, key)
        if v is not None:
            parts.append("%s %s도" % (label, dec1(v)))
    return (", ".join(parts) + ". " if parts else "") + verb


def _write_wav(path, pcm_bytes, framerate):
    sil = b"\x00" * (int(framerate * LEAD) * 2)
    w = wave.open(path, "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(framerate)
    w.writeframes(sil + pcm_bytes); w.close()


def piper_synth(text, out):
    res = GORUUT.phonemize(language="Korean", sentence=text)
    phon = " ".join(w.Phonetic for w in res.Words)
    ids = list(PM["^"]) + list(PM["_"])
    for ch in phon:
        if ch in PM:
            ids += PM[ch]; ids += PM["_"]
    ids += PM["$"]
    feed = {"input": np.array([ids], dtype=np.int64),
            "input_lengths": np.array([len(ids)], dtype=np.int64),
            "scales": np.array([NS, LS, NW], dtype=np.float32)}
    audio = SESS.run(None, feed)[0].squeeze().astype(np.float32)
    audio = audio / (np.max(np.abs(audio)) + 1e-9)
    pcm = (audio * 32767 * 0.9).astype("<i2").tobytes()
    _write_wav(out, pcm, SR)


def setvol():
    try:
        subprocess.run(["amixer", "-c", "Headphones", "set", "PCM", VOL],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _aplay(path):
    subprocess.run(["aplay", "-q", "-D", CARD, path], timeout=45)


def _espeak(text):
    if not TTS:
        return
    subprocess.run([TTS, "-v", "ko", "-a", "200", "-s", "145", "-p", "42", "-g", "4", "-w", SPEECH, text],
                   timeout=25, stdout=DEVNULL, stderr=DEVNULL)
    w = wave.open(SPEECH, "rb"); p = w.getparams(); fr = w.readframes(w.getnframes()); w.close()
    _write_wav(PLAY, fr, p.framerate)
    _aplay(PLAY)


def _gtts_to_cache(text, wav):
    """gTTS(구글, 온라인) → mp3 → ffmpeg로 wav(앞 1초 무음) 캐시 저장."""
    mp3 = "/tmp/tts_dl.mp3"
    subprocess.run([VENV_PY, "-c", GTTS_GEN, text, mp3], timeout=25, check=True,
                   stdout=DEVNULL, stderr=DEVNULL)
    tmp = wav + ".tmp.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ar", "48000", "-ac", "1",
                    "-af", "adelay=1000", tmp], timeout=25, check=True)
    os.replace(tmp, wav)   # 원자적 — 부분파일 캐시 방지


# ---- 출력 경로: Home Mini(캐스트) 먼저, 실패하면 Pi 3.5mm 잭(백업 스피커) ----
#  OUTPUT="cast" → 캐스트 시도 후 실패 시 잭 / "local" → 잭만. 캐스트가 실패하면 CAST_BACKOFF초 동안은
#  바로 잭으로(매번 검색 10~25초 기다리면 경보가 늦어짐). 캐스트 venv·스크립트가 없으면 잭만.
OUTPUT = os.environ.get("ALERT_OUTPUT", "cast")
CAST_PY = os.path.expanduser("~/cast-venv/bin/python")
CAST_SCRIPT = os.path.join(BASE, "notify", "cast_say.py")
CAST_TIMEOUT = 75; CAST_BACKOFF = 600; CAST_VOLUME = "0.6"
_cast_fail_until = 0.0


def route(now, output, fail_until, cast_available):
    """이번 발화를 어디로 보낼지(순수): 'cast' 또는 'local'."""
    if output != "cast" or not cast_available:
        return "local"
    return "local" if now < fail_until else "cast"


class CastBusy(Exception):
    """Home Mini가 다른 앱(유튜브 뮤직 등) 재생 중이라 시보를 건너뜀."""


def _cast(text, if_idle=False):
    r = subprocess.run([CAST_PY, CAST_SCRIPT, text, "--volume", CAST_VOLUME] + (["--if-idle"] if if_idle else []),
                       timeout=CAST_TIMEOUT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode == 3:
        raise CastBusy((r.stdout or b"").decode("utf-8", "replace").strip())
    if r.returncode != 0:
        raise RuntimeError((r.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or "rc=%d" % r.returncode)


def say(text, low=False):
    global _cast_fail_until
    now = time.time()
    if route(now, OUTPUT, _cast_fail_until, os.path.exists(CAST_PY) and os.path.exists(CAST_SCRIPT)) == "cast":
        try:
            _cast(text, if_idle=low); return
        except CastBusy as e:
            logline("시보 생략: %s" % e); return          # 음악 중엔 시보만 건너뜀(잭으로도 안 냄, 백오프 없음)
        except Exception as e:
            _cast_fail_until = now + CAST_BACKOFF
            logline("캐스트 실패 → 잭 스피커로 (%d분간 캐스트 생략): %s" % (CAST_BACKOFF // 60, e))
    say_local(text)


def say_local(text):
    # (추후 연구) piper 우선
    if PIPER:
        try:
            piper_synth(text, PLAY); _aplay(PLAY); return
        except Exception:
            pass
    # gTTS 캐시 재생 → 온라인이면 생성·캐시 → espeak 최후
    try:
        wav = os.path.join(CACHE, hashlib.md5(text.encode("utf-8")).hexdigest() + ".wav")
        if os.path.exists(wav) and os.path.getsize(wav) > 0:
            _aplay(wav); return
        if online():
            _gtts_to_cache(text, wav); _aplay(wav); return
    except Exception:
        pass
    try:
        _espeak(text)
    except Exception:
        pass


def open_rule(t_out, relay_on):
    """열기 경고 규칙(순수) → (기준°C, 반복초, 첫 문구, 반복 문구). 겨울 햇빛(바깥 < 10, 히터 꺼짐)이면 28°C·30분·부드럽게."""
    if t_out is not None and t_out < WINTER_OUT_C and relay_on is False:
        return WINTER_ON_T, WINTER_REPEAT, "덥다면 다락 창을 잠깐 여세요.", "덥다면 다락 창을 잠깐 여세요."
    return ON_T, REPEAT, "문을 여세요.", "문을 여세요."


def read_status():
    try:
        s = json.load(open(STATUS))
        age = (datetime.datetime.now() - datetime.datetime.strptime(s["updated"], "%Y-%m-%d %H:%M:%S")).total_seconds()
        s["_age"] = age
        return s
    except Exception:
        return None


def floor_fresh(d, status):
    """1층 센서가 신선하고 정상인가(얼어붙은 값 반복 방지)."""
    try:
        if (time.time() * 1000 - d["내부1층"]["time_ms"]) / 1000.0 > FRESH_SENSOR:
            return False
        if status is not None and status.get("sensor_ok", {}).get("내부1층") is False:
            return False
        return True
    except Exception:
        return False


def close_line(on_th, off_th):
    """닫기 경고 기준 온도(순수). 난방 설정 밴드가 OFF_T와 겹치면 켜기 − CLOSE_MARGIN, 아니면 OFF_T."""
    try:
        if off_th is not None and on_th is not None and float(off_th) >= OFF_T - CLOSE_MARGIN:
            return min(OFF_T, float(on_th) - CLOSE_MARGIN)
    except (TypeError, ValueError):
        pass
    return OFF_T


def drop_15m(fhist, now, t):
    """DROP_WIN(15분) 전 대비 하락량(순수). 이력이 모자라면 0."""
    old = [x for x in fhist if now - x[0] >= DROP_WIN]
    return (old[-1][1] - t) if old else 0.0


def close_fire(t, on_th, off_th, fhist, now):
    """닫기 경고 첫 발화 조건(순수): 닫기선 아래 + 15분 1°C 이상 하락."""
    return t < close_line(on_th, off_th) and drop_15m(fhist, now, t) >= CLOSE_FAST


def loop():
    setvol()
    over = False; close_armed = False; last = 0.0
    repeating = False; alert_temp = None   # 열기 반복 중 여부 + 직전 알림 온도(하강 감지)
    closing = False; close_temp = None     # 닫기 반복 중 여부 + 직전 알림 온도(상승 감지)
    peak = None                       # close_armed 동안 최고 1층 온도(하락량 계산)
    fhist = []                        # [(ts, t_floor)] 급락용(~20분)
    dropping = False; drop_base = None; drop_low = None; last_d = 0.0   # 급락: 시작점·최저점·반복시각
    stall_last = 0.0; fault_last = 0.0; hb_last = 0.0; gate_warned = False; prev_comfort = False
    adv_last = None; adv_t = 0.0   # 단수 조언(heater_status.advice) 발화 추적
    heat_since = None; heat_tctl0 = None   # 난방 '시작' 시점·그때 온도(정체 판정 기준점)
    heat_ref = None; stall_max_said = False  # 기준 센서 이름(바뀌면 기준점 다시), 최대 단계 문구는 난방 한 번에 1회
    # 시보: 시작 직후의 현재 슬롯은 건너뜀(재시작마다 말하지 않도록) — 모드와 무관하게 슬롯 키만 기억
    chime_last = chime_slot(datetime.datetime.now(), "comfort")
    logline("서비스 시작")
    while True:
        try:
            st = json.load(open(STATE)); d = json.load(open(LATEST)); status = read_status()
            t = d["내부1층"]["temp"]; n = round(t); comfort = (st.get("mode") == "comfort")
            now = time.time(); fresh = floor_fresh(d, status)
            stat_fresh = (status is not None and status.get("_age", 1e9) <= FRESH_STATUS)
            # (C) 히터 단수 조언: 제어기가 heater_status.advice 에 쓴 문장을 재실 모드에서만 말한다(30분 반복).
            #     동파모드 조언(예열 불가 등)은 사람이 없으니 말하지 않고 히터점검·로그에서 보여준다.
            adv = (status.get("advice") if stat_fresh else None)
            if adv and st.get("mode") in ("comfort", "sleep") and (adv != adv_last or now - adv_t >= 1800):
                say(status.get("advice_say") or adv); adv_last = adv; adv_t = now
                logline("단수조언 발화: " + adv)
            elif not adv:
                adv_last = None
            # (D) 시보: 재실 모드·낮 시간대에 CHIME_EVERY분마다 1회(블루투스 스피커 자동 꺼짐 방지 겸)
            #     다음 경계가 이번 대기(LOOP_S) 안에 오면 lead초 전까지 자고 미리 말하기 시작(캐스트 지연 보정)
            plan = chime_plan(datetime.datetime.now(), st.get("mode"), chime_lead(), LOOP_S + 2)
            if plan and plan[0] != chime_last and chime_enabled():
                time.sleep(plan[2])
                for s in chime_texts(plan[1], t if fresh else None):
                    say(s, low=True)
                chime_last = plan[0]; logline("시보 %s 실내%.1f fresh=%s (미리 %.0fs)" % (plan[0], t, fresh, chime_lead()))
            slot = chime_slot(datetime.datetime.now(), st.get("mode"))
            if slot and slot != chime_last and not chime_enabled():
                chime_last = slot                     # 꺼 둔 동안의 슬롯은 넘김(켜도 지난 슬롯을 몰아서 말하지 않음)
            if slot and slot != chime_last:
                for s in chime_texts(datetime.datetime.now(), t if fresh else None):
                    say(s, low=True)
                chime_last = slot; logline("시보 %s 실내%.1f fresh=%s" % (slot, t, fresh))
            # 이력 적재(신선할 때만)
            if fresh:
                fhist.append((now, t)); fhist[:] = [x for x in fhist if now - x[0] <= 1200]

            # 10분마다 상태 한 줄(살아있음·무엇을 보는지) — "왜 안 울렸나" 진단용
            if now - hb_last >= 600:
                logline("상태 실내%.1f mode=%s fresh=%s online=%s" % (t, st.get("mode"), fresh, online()))
                hb_last = now
            # 26도↑인데 알림이 억제되는 경우(comfort/fresh 게이트) 진입 시 1회 기록
            if t >= ON_T and not (comfort and fresh):
                if not gate_warned:
                    logline("26도↑(%.1f) 알림억제: comfort=%s fresh=%s" % (t, comfort, fresh)); gate_warned = True
            elif t < ON_T:
                gate_warned = False

            if comfort and fresh:
                # ---- 26°C 환기(열기): 변화없으면 5분 반복, 온도 하강 시작하면 중지 ----
                #      겨울 햇빛(바깥 < 10 + 히터 꺼짐)이면 28°C·30분 반복·부드러운 문구(open_rule)
                on_t, rep_s, ph1, ph2 = open_rule(tempf(d, "바닥외부"),
                                                  (bool(status.get("relay")) if stat_fresh else None))
                if t >= on_t:
                    if not over:
                        say(full_text(d, t, ph1)); over = True; repeating = True; last = now; alert_temp = t
                        logline("열기 발화(첫) 실내%.1f 기준%.0f" % (t, on_t))
                    elif repeating:
                        if t <= alert_temp - CHANGE_EPS:        # 하강 시작(문 열어 반응) → 반복 중지
                            repeating = False; logline("열기 반복중지(하강시작) 실내%.1f" % t)
                        elif now - last >= rep_s:               # 변화 없으면 5분(겨울 햇빛 30분)마다 상기
                            say("실내 %s도. %s" % (dec1(t), ph2)); last = now; alert_temp = t
                            logline("열기 반복 실내%.1f" % t)
                    close_armed = True; closing = False; peak = t if peak is None else max(peak, t)
                else:
                    over = False; repeating = False
                    if t >= CLOSE_ARM:
                        close_armed = True; closing = False; peak = t if peak is None else max(peak, t)
                    # ---- 25°C 닫기(열렸다 식음): 변화없으면 5분 반복, 온도 상승 시작하면 중지 ----
                    if close_armed and not closing and close_fire(t, st.get("on"), st.get("off"), fhist, now):
                        drop = (peak - t) if peak else 0.0
                        extra = ("%s도 내렸습니다. " % dec1(drop)) if drop >= 1.0 else ""
                        say(full_text(d, t, extra + "문을 닫으세요."))
                        closing = True; last = now; close_temp = t
                        logline("닫기 발화(첫) 실내%.1f 하락%.1f" % (t, drop))
                    elif closing:
                        if t >= close_temp + CHANGE_EPS or t >= CLOSE_ARM:   # 상승 시작(문 닫음) 또는 재가온 → 중지
                            closing = False; close_armed = False; peak = None
                            logline("닫기 반복중지(상승시작) 실내%.1f" % t)
                        elif now - last >= REPEAT:
                            say("실내 %s도. 문을 닫으세요." % dec1(t)); last = now; close_temp = t
                            logline("닫기 반복 실내%.1f" % t)

                # ---- 급락 감지: 5분 반복, 최저점 대비 상승 시작하면 중지 (환기상태 아닐 때만) ----
                #   반복 발화는 '급락 시작점 대비 총 하락량'(계속 커짐). 낮은 값에 머물면 올라갈 때까지 계속.
                if not over and not close_armed:
                    old = [x for x in fhist if now - x[0] >= DROP_WIN]
                    drop = drop_15m(fhist, now, t)   # 15분 전 대비 하락
                    if not dropping:
                        if drop >= DROP_T:
                            say("실내 온도가 %s도 떨어졌습니다. 문을 닫으세요." % dec1(drop))
                            dropping = True; last_d = now; drop_base = old[-1][1]; drop_low = t
                            logline("급락 발화(첫) 실내%.1f 하락%.1f" % (t, drop))
                    else:
                        drop_low = min(drop_low, t)
                        if t >= drop_low + CHANGE_EPS:        # 최저점 대비 상승 시작(문 닫음) → 중지
                            dropping = False; logline("급락 중지(상승시작) 실내%.1f" % t)
                        elif now - last_d >= REPEAT:          # 안 올라가면 5분마다 상기(총 하락량)
                            say("실내 온도가 %s도 떨어졌습니다. 문을 닫으세요." % dec1(drop_base - t)); last_d = now
                            logline("급락 반복 실내%.1f 총하락%.1f" % (t, drop_base - t))
                else:
                    dropping = False

                # ---- 난방 문제 진단 ----
                if stat_fresh:
                    on_sp = st.get("on")
                    tctl = status.get("t_ctl")
                    relay_on = bool(status.get("relay"))
                    # 난방 '시작' 시점 추적: 플러그 ON + 설정보다 추운(=가열 수요) 동안만 시계가 간다.
                    # 수요 없음/꺼짐/설정 도달 시 리셋 → STALL_WIN은 '난방 켠 뒤 경과'로만 쌓임.
                    ref_name, ref_t = stall_ref(d, os.path.exists(os.path.join(BASE, "fan_on")))
                    if (relay_on and on_sp is not None and tctl is not None and tctl < on_sp - STALL_MARGIN
                            and ref_t is not None):
                        if heat_since is None or ref_name != heat_ref:
                            heat_since = now; heat_tctl0 = ref_t; heat_ref = ref_name
                    else:
                        heat_since = None; heat_tctl0 = None; heat_ref = None; stall_max_said = False
                    # (A) 플러그 통신 끊김
                    if (status.get("heater_ok") is False) or (status.get("status_fail_streak", 0) >= 3):
                        if now - fault_last >= FAULT_REPEAT:
                            say("난방 플러그 연결이 끊겼습니다. 확인하세요."); fault_last = now
                            logline("플러그 통신끊김 발화 heater_ok=%s streak=%s" % (status.get("heater_ok"), status.get("status_fail_streak")))
                    # (B) 난방 정체(다이얼 과소): 난방 켠 지 STALL_WIN(워밍업 지연 감안) 지나도 거의 안 오름
                    elif (heat_since is not None and now - heat_since >= STALL_WIN
                          and (ref_t - heat_tctl0) <= STALL_RISE and now - stall_last >= STALL_REPEAT):
                        msg, at_max = stall_text(status)
                        if not (at_max and stall_max_said):
                            say(msg)
                            logline("난방정체 발화 %s=%.1f on=%s 경과%.0f분 상승%.1f 최대단계=%s"
                                    % (ref_name, ref_t, on_sp, (now - heat_since) / 60, ref_t - heat_tctl0, at_max))
                        stall_last = now; stall_max_said = stall_max_said or at_max
            elif not comfort:
                # comfort 모드를 벗어날 때만(취침/동파 등) 전체 초기화.
                # comfort인데 센서만 '일시 stale'이면 상태를 보존한다 — 특히 close_armed·peak.
                # (stale 깜빡임에 무장이 풀려 '문 닫으세요'를 놓치던 버그 방지)
                over = False; close_armed = False; closing = False; peak = None; dropping = False; repeating = False
                if prev_comfort:
                    logline("comfort 종료 → 상태 초기화")
            # else: comfort인데 센서 stale → 이번 틱은 건너뜀(상태 보존)
            prev_comfort = comfort
        except Exception:
            pass
        time.sleep(LOOP_S)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "say":
        setvol(); say(" ".join(sys.argv[2:]) or "테스트입니다."); sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "chime":   # 시보 즉시 시험(모드·시간대 무시)
        setvol()
        try:
            t_in = tempf(json.load(open(LATEST)), "내부1층")
        except Exception:
            t_in = None
        for s in chime_texts(datetime.datetime.now(), t_in):
            print(s); say(s)
        sys.exit(0)
    if len(sys.argv) >= 2 and sys.argv[1] == "demo":
        setvol(); d = json.load(open(LATEST)); t = tempf(d, "내부1층") or 26.2
        print("PIPER:", PIPER, "| online:", online())
        print("여세요:", full_text(d, t, "문을 여세요."))
        print("닫으세요:", full_text(d, t, "%s도 내렸습니다. 문을 닫으세요." % dec1(1.5)))
        print("급락:", "실내 온도가 %s도 떨어졌습니다. 문을 닫으세요." % dec1(2.3))
        print("플러그:", "난방 플러그 연결이 끊겼습니다. 확인하세요.")
        print("정체:", "난방 중인데 온도가 오르지 않습니다. 히터 다이얼을 확인하세요.")
        print("dec1 2.0/1.5/0.5:", dec1(2.0), "/", dec1(1.5), "/", dec1(0.5)); sys.exit(0)
    loop()
