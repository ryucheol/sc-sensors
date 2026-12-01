# 동지집 지형 지평선(방위 1°마다 올려본각) — Copernicus DEM 30 m(GLO-30, 지표면 모델: 나무·건물 높이 일부 포함)
# 사용: python3 horizon.py Copernicus_DSM_COG_10_N36_00_E126_00_DEM.tif > horizon_profile.txt
# 타일: https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N36_00_E126_00_DEM/Copernicus_DSM_COG_10_N36_00_E126_00_DEM.tif (31 MB, 저장소에 넣지 않음)
import rasterio, numpy as np, math, sys
LAT, LON = 36.27116, 126.77980
EYE = 2.0   # 지면 위 눈높이(창) m
ds = rasterio.open(sys.argv[1]); z = ds.read(1).astype(float)
def h(lat, lon):
    r, c = ds.index(lon, lat)
    # bilinear
    x, y = ~ds.transform * (lon, lat); c0, r0 = int(x - .5), int(y - .5); fx, fy = x - .5 - c0, y - .5 - r0
    a = z[r0:r0+2, c0:c0+2]
    return a[0,0]*(1-fx)*(1-fy)+a[0,1]*fx*(1-fy)+a[1,0]*(1-fx)*fy+a[1,1]*fx*fy
h0 = h(LAT, LON) + EYE
R = 6371000.0
out = []
for az in range(0, 360, 1):
    best = (-90, 0, 0)
    for d in np.arange(30, 15000, 15):
        dlat = d*math.cos(math.radians(az))/111320.0
        dlon = d*math.sin(math.radians(az))/(111320.0*math.cos(math.radians(LAT)))
        e = h(LAT+dlat, LON+dlon) - d*d/(2*R)*0.87  # 지구 곡률+대기 굴절(k=0.13)
        ang = math.degrees(math.atan2(e - h0, d))
        if ang > best[0]: best = (ang, d, e + d*d/(2*R)*0.87, LAT+dlat, LON+dlon)
    out.append((az,)+best)
print("site elev %.1f m" % (h0-EYE))
for row in out:
    print("%3d %5.2f %6.0f %5.0f %.5f %.5f" % row)
