# -*- coding: utf-8 -*-
"""라디오 방송별 음량 측정(EBU R128 통합 음량, LUFS) → radio_loudness.json에 누적.
실행: ~/cast-venv/bin/python dashboard/radio_loudness.py [초=60]   (방송 11개 동시에, 약 1분 + 접속 시간)
여러 번 재면 방송별로 기록이 쌓이고, 보정값은 그 평균으로 계산한다(클래식은 곡마다 음량이 달라서).
"""
import json, os, re, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import radio_stations as rs   # noqa: E402
import tv_dash as td          # noqa: E402

OUT = os.path.join(BASE, "radio_loudness.json")


def measure(sid, secs):
    st = rs.STATIONS[sid]
    for url in [None] + list(st.get("alt") or []):
        try:
            u = url or td.stream_url(st)
            r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-t", str(secs), "-i", u, "-vn",
                                "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True, timeout=secs + 60)
            m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
            lra = re.findall(r"LRA:\s+([\d.]+) LU", r.stderr)
            if m and float(m[-1]) > -70:
                return {"lufs": float(m[-1]), "lra": float(lra[-1]) if lra else None}
        except Exception:
            pass
    return None


def main():
    secs = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    res = {}
    ths = [threading.Thread(target=lambda s=s: res.__setitem__(s, measure(s, secs))) for s in rs.ORDER]
    for t in ths: t.start()
    for t in ths: t.join()
    try:
        data = json.load(open(OUT, encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    now = time.strftime("%Y-%m-%d %H:%M")
    for sid in rs.ORDER:
        v = res.get(sid)
        print("%-10s %s" % (sid, ("%.1f LUFS (LRA %s)" % (v["lufs"], v["lra"])) if v else "측정 실패"))
        if v:
            data.setdefault(sid, []).append(dict(v, at=now))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
