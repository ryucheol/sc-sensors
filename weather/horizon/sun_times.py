# 날짜별 일출·일몰(평지)과 지형을 반영한 해 듦·직사광 끝 — horizon_profile.txt 사용. python3 sun_times.py
import math, datetime
LAT, LON = 36.27116, 126.77980
hz = {}
for ln in open(__import__('os').path.join(__import__('os').path.dirname(__file__), 'horizon_profile.txt')).readlines()[1:]:
    p = ln.split(); hz[int(p[0])] = float(p[1])
def horizon(az):
    a0 = int(az) % 360; a1 = (a0+1) % 360; f = az - int(az)
    return hz[a0]*(1-f) + hz[a1]*f
def sunpos(dt_kst):
    dt = dt_kst - datetime.timedelta(hours=9)
    jd = (dt - datetime.datetime(2000,1,1,12)).total_seconds()/86400.0
    g = math.radians((357.529 + 0.98560028*jd) % 360)
    q = (280.459 + 0.98564736*jd) % 360
    L = math.radians((q + 1.915*math.sin(g) + 0.020*math.sin(2*g)) % 360)
    e = math.radians(23.439 - 0.00000036*jd)
    ra = math.atan2(math.cos(e)*math.sin(L), math.cos(L)); dec = math.asin(math.sin(e)*math.sin(L))
    gmst = (18.697374558 + 24.06570982441908*jd) % 24
    ha = math.radians((gmst*15 + LON) - math.degrees(ra))
    lat = math.radians(LAT)
    alt = math.asin(math.sin(lat)*math.sin(dec) + math.cos(lat)*math.cos(dec)*math.cos(ha))
    az = math.atan2(-math.sin(ha), math.tan(dec)*math.cos(lat) - math.sin(lat)*math.cos(ha))
    a = math.degrees(alt); a += 1.02/math.tan(math.radians(a + 10.3/(a+5.11)))/60 if a > -1 else 0
    return a, math.degrees(az) % 360
def day(d):
    t = datetime.datetime(d.year, d.month, d.day, 4, 0)
    rise = sset = srise_flat = sset_flat = None; prev = False; prevf = False; az_end = None
    while t.hour < 21:
        a, az = sunpos(t); up = a > horizon(az); upf = a > -0.833 + 0.6
        if a > -0.833: upf = True
        else: upf = False
        if upf and not prevf: srise_flat = t
        if prevf and not upf: sset_flat = t
        if up and not prev and t.hour < 12: rise = (t, az)
        if prev and not up and t.hour >= 12: sset = (t, az)
        prev, prevf = up, upf; t += datetime.timedelta(minutes=1)
    return srise_flat, sset_flat, rise, sset
print("날짜   일출  일몰 | 해 듦(방위)  직사광 끝(방위, 능선°) 일몰 전 분 | 직사광 시간")
for m, dd in [(12,1),(12,21),(1,21),(2,21),(3,21),(4,21),(5,21),(6,21),(7,21),(8,21),(9,21),(10,15),(10,21),(11,7),(11,21),(11,27)]:
    y = 2027 if m < 10 or (m==12 and False) else 2026
    if m == 12: y = 2026
    d = datetime.date(y, m, dd)
    r, s, hr, hs = day(d)
    print("%02d-%02d %s %s | %s(%3.0f°) %s(%3.0f°, %.1f°) %3d분 | %.1f시간" % (m, dd, r.strftime('%H:%M'), s.strftime('%H:%M'),
          hr[0].strftime('%H:%M'), hr[1], hs[0].strftime('%H:%M'), hs[1], horizon(hs[1]), (s-hs[0]).seconds//60, (hs[0]-hr[0]).seconds/3600))
