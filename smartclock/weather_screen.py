"""농막 날씨 240x240 화면 (기상청 예보 + 농막 바깥 센서).

입력은 대시보드 /api/status 의 JSON. 초단기실황·초단기예보가 붙으면 status["kma_now"]에
{"t","rh","wsd","pty","rn1","sky","ms"} 로 넣는다(없으면 단기예보의 지금 시각 값을 쓴다).
"""
from datetime import datetime, timedelta
from PIL import Image, ImageDraw
from farm_screen import S, BG, CARD, FG, SUB, RED, ORANGE, BLUE, CYAN, font as _f, temp_color

SKY = {1: "맑음", 3: "구름많음", 4: "흐림"}
PTY = {1: "비", 2: "비/눈", 3: "눈", 4: "소나기", 5: "빗방울", 6: "빗방울·눈날림", 7: "눈날림"}
SNOW, MIX = (3, 7), (2, 6)
SUN, MOON, CLOUD, DARK = "#ffc94d", "#f3e3a1", "#c3ced9", "#8494a4"
SENSOR_STALE = timedelta(minutes=30)
KMA_NOW_STALE = timedelta(minutes=100)
FCST_STALE = timedelta(hours=7)      # 3시간마다 발표 → 두 번 넘게 놓치면 지연


def icon(size, sky, pty=0, night=False):
    """날씨 그림(투명 배경). 8배로 그려 줄여서 가장자리를 부드럽게."""
    k = size * 8 / 64
    im = Image.new("RGBA", (size * 8, size * 8), (0, 0, 0, 0))
    g = ImageDraw.Draw(im)
    el = lambda x, y, r, c: g.ellipse([(x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k], fill=c)

    def sun(x, y, r):
        import math
        for i in range(8):
            a = math.pi * i / 4
            g.line([((x + math.cos(a) * r * 1.35) * k, (y + math.sin(a) * r * 1.35) * k),
                    ((x + math.cos(a) * r * 1.8) * k, (y + math.sin(a) * r * 1.8) * k)], fill=SUN, width=int(4 * k))
        el(x, y, r, SUN)

    def moon(x, y, r):
        el(x, y, r, MOON)
        el(x + r * .5, y - r * .35, r * .85, (0, 0, 0, 0))

    def cloud(x, y, c):
        el(x - 13, y + 3, 10, c); el(x, y - 5, 14, c); el(x + 14, y + 2, 11, c)
        g.rounded_rectangle([(x - 23) * k, (y + 1) * k, (x + 25) * k, (y + 13) * k], radius=6 * k, fill=c)

    if pty:
        cloud(31, 24, DARK if pty in (1, 4) else CLOUD)
        for i, x in enumerate((18, 32, 46)):
            if pty in SNOW or (pty in MIX and i % 2):
                el(x, 47, 3.6, "#ffffff"); el(x - 5, 57, 3.6, "#ffffff")
            else:
                g.line([((x + 2) * k, 42 * k), ((x - 4) * k, 57 * k)], fill=BLUE, width=int(4.5 * k))
    elif sky == 1:
        (moon if night else sun)(32, 32, 20 if night else 15)
    elif sky == 3:
        (moon if night else sun)(42, 21, 12 if night else 10)
        cloud(29, 38, CLOUD)
    elif sky == 4:
        cloud(38, 24, DARK); cloud(28, 36, CLOUD)
    return im.resize((size, size), Image.LANCZOS)


def _dt(ms):
    return datetime.fromtimestamp(ms / 1000) if ms else None


def parse(status, now=None, outside=None):
    """outside=(온도, 습도, 측정 시각): 농막 화면이 쓴 바깥 값. 오래되지 않았으면 이것을 써서 두 화면 온도를 맞춘다."""
    now = now or datetime.now()
    fc = status.get("forecast") or {}
    hourly = [(datetime.strptime(h["dt"], "%Y-%m-%d %H:%M"), h) for h in fc.get("hourly") or []]
    this = now.replace(minute=0, second=0, microsecond=0)
    cur = next((h for t, h in hourly if t == this), {})
    kn = status.get("kma_now") or {}
    if not kn.get("ms") or now - _dt(kn["ms"]) > KMA_NOW_STALE:
        kn = {}
    s = (status.get("sensors") or {}).get("바닥외부") or {}
    ts = _dt(s.get("time_ms"))
    fresh = bool(ts and now - ts <= SENSOR_STALE and s.get("temp") is not None)
    if outside and outside[0] is not None and outside[2] and now - outside[2] <= SENSOR_STALE:
        s, ts, fresh = {"temp": outside[0], "hum": outside[1]}, outside[2], True
    pick = lambda k, fk: kn[k] if kn.get(k) is not None else cur.get(fk)
    if fresh:
        t, rh, src, at = s["temp"], s.get("hum"), "실측", ts
    elif kn.get("t") is not None:
        t, rh, src, at = kn["t"], kn.get("rh"), "기상청", _dt(kn["ms"])
    else:
        t, rh, src, at = cur.get("tmp"), cur.get("reh"), "예보", this if cur else None
    try:
        base = datetime.strptime(fc.get("base") or "", "%Y%m%d %H%M")
    except ValueError:
        base = None
    daily = fc.get("daily") or {}
    days = [(lab, daily.get((now + timedelta(days=n)).strftime("%Y%m%d")) or {}) for n, lab in ((1, "내일"), (2, "모레"))]
    return {"t": t, "rh": rh, "src": src, "at": at, "sky": pick("sky", "sky"), "pty": pick("pty", "pty") or 0,
            "wsd": pick("wsd", "wsd"), "rn1": kn.get("rn1"), "base": base,
            "stale": base is None or now - base > FCST_STALE,
            "next": [(tt, h) for tt, h in hourly if tt > this][2::3][:4], "days": days}


def _night(t):
    return t.hour < 7 or t.hour >= 18


def render(d, now=None):
    now = now or datetime.now()
    img = Image.new("RGB", (S, S), BG)
    g = ImageDraw.Draw(img)

    def paste(ic, x, y):
        img.paste(ic, (int(x), int(y)), ic)

    g.text((12, 18), "농막 날씨", font=_f(22), fill=FG, anchor="lm")
    g.text((S - 12, 18), f"{d['at']:%H:%M} {d['src']}" if d["at"] else "자료 없음", font=_f(16, bold=not d["at"]),
           fill=SUB if d["at"] else RED, anchor="rm")

    # 지금
    g.rounded_rectangle([8, 36, S - 8, 104], radius=8, fill=CARD)
    paste(icon(52, d["sky"], d["pty"], _night(now)), 13, 44)
    g.text((70, 70), "--" if d["t"] is None else f"{d['t']:.1f}°", font=_f(33), fill=temp_color(d["t"]), anchor="lm")
    g.text((S - 16, 52), PTY.get(d["pty"]) or SKY.get(d["sky"], ""), font=_f(16), fill=FG, anchor="rm")
    line2 = f"{d['rn1']:g}mm" if d["rn1"] else "" if d["rh"] is None else f"습도 {d['rh']:.0f}%"
    g.text((S - 16, 72), line2, font=_f(14, bold=False), fill=BLUE if d["rn1"] else SUB, anchor="rm")
    if d["wsd"] is not None:
        g.text((S - 16, 90), f"바람 {d['wsd']:.0f}m/s", font=_f(14, bold=False), fill=ORANGE if d["wsd"] >= 9 else SUB, anchor="rm")

    # 3시간 간격 4칸
    w = (S - 16) / 4
    for i, (tt, h) in enumerate(d["next"]):
        x = 8 + w * (i + .5)
        g.text((x, 116), f"{tt.hour}시", font=_f(14, bold=False), fill=SUB, anchor="mm")
        paste(icon(30, h.get("sky"), h.get("pty") or 0, _night(tt)), x - 15, 125)
        t = h.get("tmp")
        g.text((x + 2, 166), "--" if t is None else f"{t:.0f}°", font=_f(19), fill=temp_color(t), anchor="mm")
        pop = h.get("pop")
        g.text((x, 184), "" if pop is None else f"{pop}%", font=_f(13, bold=False), fill=BLUE if (pop or 0) >= 60 else SUB, anchor="mm")

    # 내일·모레
    for i, (lab, v) in enumerate(d["days"]):
        x0 = 8 + i * 114
        g.rounded_rectangle([x0, 195, x0 + 110, 219], radius=7, fill=CARD)
        g.text((x0 + 8, 207), lab, font=_f(14, bold=False), fill=SUB, anchor="lm")
        hi, lo = v.get("tmx"), v.get("tmn")
        f = _f(16); x = x0 + 103
        for txt, c in ((("--" if hi is None else f"{hi:.0f}°"), temp_color(hi)), ("/", SUB),
                       (("--" if lo is None else f"{lo:.0f}°"), temp_color(lo))):
            g.text((x, 207), txt, font=f, fill=c, anchor="rm")
            x -= g.textlength(txt, font=f) + 2
    b = d["base"]
    g.text((S / 2, 230), ("예보 지연 · " if d["stale"] else "") + (f"기상청 {b.month}/{b.day} {b:%H}시 발표" if b else "예보 없음"),
           font=_f(12, bold=d["stale"]), fill=RED if d["stale"] else SUB, anchor="mm")
    return img
