#!/bin/sh
# 집 Pi Wi-Fi 지킴이(root, 2분마다 타이머로 실행).
# 게이트웨이와 1.1.1.1 둘 다 3번 잇달아 안 닿으면 Wi-Fi를 껐다 켜고, 6번(약 12분)이면 wlan 모듈을 다시 올림.
# 12-10 13:05~12-14 23:10 동안 Pi는 살아 있었지만 Wi-Fi가 끊긴 채 돌아오지 않았음(push.log 기준).
STATE=/run/wifi_watchdog.fail
GW=$(ip -4 route show default dev wlan0 2>/dev/null | awk '{print $3; exit}')
[ -n "$GW" ] || GW=192.168.0.1
if ping -c2 -W3 -I wlan0 "$GW" >/dev/null 2>&1 || ping -c2 -W3 1.1.1.1 >/dev/null 2>&1; then
  [ -s "$STATE" ] && echo "wifi ok again after $(cat $STATE) failed checks"
  rm -f "$STATE"; exit 0
fi
n=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 )); echo $n > "$STATE"
echo "wifi check failed ($n): gw=$GW $(iw dev wlan0 link 2>&1 | head -1)"
if [ $n -eq 3 ] || [ $n -eq 9 ]; then
  echo "wifi off/on"; nmcli radio wifi off; sleep 3; nmcli radio wifi on
elif [ $n -eq 6 ] || [ $(( n % 30 )) -eq 0 ]; then
  echo "reload brcmfmac"; modprobe -r brcmfmac_wcc brcmfmac 2>/dev/null; sleep 3; modprobe brcmfmac
fi
