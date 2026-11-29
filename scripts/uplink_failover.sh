#!/bin/bash
# Wi-Fi 상위 회선(ryuspot_d 100GB 라우터·휴대폰 핫스팟)이 '붙어는 있는데 인터넷이 죽거나 아주 느릴 때'
# 기본 경로를 LTE 동글(eth1, 6GB)로 넘기고, Wi-Fi 쪽이 다시 좋아지면 되돌린다. (11-29: 라우터 LTE가 1~8초 응답으로 먹통)
#
# NetworkManager는 Wi-Fi가 '끊길 때만' eth1(metric 100)로 넘어간다. 이 스크립트는 연결은 살아 있는데 WAN이 죽은 경우를 맡는다.
#   - 1분마다(cron, root) wlan0으로만 generate_204를 물어 봄: 실패이거나 3초 넘게 걸리면 '나쁨'
#   - 최근 5번 중 3번 나쁨 + eth1은 정상 → wlan0 기본 경로를 metric 600으로 내림(= eth1이 기본)
#   - 넘긴 뒤 wlan0이 5번 연속 좋음 → metric 50으로 되돌림
#   - 넘기기·되돌리기는 텔레그램 + Home Mini 음성(07~22시; 넘긴 동안 30분마다 최대 4번 '라우터 다시 꽂기' 안내, 사용자 11-29).
#     LAN 기기는 eth1에서 farmhut-wan-guard 한도를 받는다(TV 30MB/일 등).
# 설치: sudo bash ~/smart-cabin/scripts/install_uplink_failover.sh   기록: /var/log/uplink_failover.log
# 상태: uplink_failover.sh status
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
WIFI=wlan0; LTE=eth1
GOOD_METRIC=50; BAD_METRIC=600
SLOW=3; WIN=5; BAD_NEED=3; GOOD_NEED=5
URL=http://connectivitycheck.gstatic.com/generate_204
ST=/var/lib/farmhut/uplink_failover; mkdir -p "$(dirname "$ST")"
LOG=/var/log/uplink_failover.log
REPO=/home/ryuch/smart-cabin

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
notify() {
  sudo -u ryuch python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import telegram_notify as t; t.send(sys.argv[2])' \
    "$REPO/notify" "$1" >/dev/null 2>&1 || true
}
say() {     # Home Mini 음성(07~22시만, 백그라운드). 문장은 tts_cache에 미리 만들어 둬서 회선이 나빠도 바로 나옴
  local h; h=$(date +%-H)
  [ "$h" -ge 7 ] && [ "$h" -lt 22 ] || return 0
  ( cd "$REPO" && timeout 120 sudo -u ryuch -H /home/ryuch/cast-venv/bin/python "$REPO/notify/cast_say.py" "$1" --repeat 2 \
      >/dev/null 2>&1 ) &
}
say_fail() {
  if [ "$ssid" = ryuspot_d ]; then
    say "백 기가 라우터 인터넷이 안 됩니다. 라우터 전원을 뺐다가 다시 꽂아 주세요. 지금은 육 기가 동글로 통신합니다."
  else
    say "와이파이 인터넷이 안 됩니다. 핫스팟이나 공유기를 확인해 주세요. 지금은 육 기가 동글로 통신합니다."
  fi
}
probe() {   # $1 장치 → "코드 초"
  curl -s -o /dev/null -m 6 --interface "$1" -w "%{http_code} %{time_total}" "$URL" 2>/dev/null || echo "000 9"
}
good() {    # "코드 초" → 0(좋음)/1(나쁨)
  set -- $1
  [ "$1" = 204 ] && awk -v t="$2" -v s="$SLOW" 'BEGIN{exit !(t < s)}'
}

hist=""; mode=normal; said=0; said_n=0
[ -f "$ST" ] && . "$ST"
save() { printf 'hist="%s"\nmode=%s\nsaid=%s\nsaid_n=%s\n' "$hist" "$mode" "$said" "$said_n" > "$ST"; }

if [ "${1:-}" = status ]; then
  echo "모드 $mode · 최근(1=나쁨) $hist"; ip -4 route show default; exit 0
fi

gw=$(ip -4 route show default dev "$WIFI" | awk '{print $3; exit}')
src=$(ip -4 route show default dev "$WIFI" | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
if [ -z "$gw" ]; then            # Wi-Fi가 아예 끊김 → NM이 이미 eth1로 넘김. 기록만 비움
  [ "$mode" = failover ] && log "Wi-Fi 끊김(상태 초기화)"
  hist=""; mode=normal; save; exit 0
fi
ssid=$(iw dev "$WIFI" link 2>/dev/null | awk -F': ' '/SSID/{print $2; exit}')
[ -z "$ssid" ] && ssid=$(nmcli -t -f NAME,DEVICE con show --active 2>/dev/null | awk -F: -v d="$WIFI" '$2==d{print $1; exit}')

r=$(probe "$WIFI")
if good "$r"; then b=0; else b=1; fi
hist=$(echo "${hist}${b}" | tail -c $WIN)
bad=$(echo -n "$hist" | tr -cd 1 | wc -c)

set_metric() {   # $1 metric — wlan0 기본 경로를 그 metric 하나만 남김
  ip -4 route show default dev "$WIFI" | while read -r line; do ip route del $line 2>/dev/null; done
  ip route add default via "$gw" dev "$WIFI" proto dhcp ${src:+src $src} metric "$1" 2>/dev/null
}

if [ "$mode" = normal ]; then
  if [ ${#hist} -ge $WIN ] && [ "$bad" -ge $BAD_NEED ]; then
    l=$(probe "$LTE")
    if good "$l"; then
      set_metric $BAD_METRIC; mode=failover
      log "넘김 → $LTE (Wi-Fi $ssid 최근 $hist, 마지막 $r · LTE $l)"
      tip=""; [ "$ssid" = ryuspot_d ] && tip="라우터 전원을 뺐다 다시 꽂아 주세요. "
      notify "📶 회선 전환: Wi-Fi($ssid)는 붙어 있지만 인터넷이 안 됨/느림(최근 5분 중 ${bad}번) → 6GB 동글로 넘김. TV 등 기기는 동글 한도 적용. ${tip}Wi-Fi가 5분 연속 좋아지면 되돌림"
      say_fail; said=$(date +%s); said_n=1
    else
      log "Wi-Fi 나쁨($hist, $r)인데 LTE도 나쁨($l) — 그대로"
    fi
  fi
else
  # 넘긴 상태 유지: NM이 DHCP 갱신으로 metric 50 경로를 다시 넣으면 다시 내림
  if ip -4 route show default dev "$WIFI" | grep -q "metric $GOOD_METRIC"; then set_metric $BAD_METRIC; fi
  if [ "$said_n" -lt 4 ] && [ $(( $(date +%s) - said )) -ge 1800 ]; then   # 30분마다 다시 안내(최대 4번)
    say_fail; said=$(date +%s); said_n=$((said_n + 1))
  fi
  if [ "$hist" = "$(printf '0%.0s' $(seq 1 $GOOD_NEED))" ]; then
    set_metric $GOOD_METRIC; mode=normal
    log "되돌림 → $WIFI ($ssid, 5번 연속 좋음, 마지막 $r)"
    notify "📶 회선 복귀: Wi-Fi($ssid) 인터넷이 5분 연속 정상 → 다시 Wi-Fi로(동글 데이터 아낌)"
    say "와이파이 인터넷이 돌아왔습니다."; said=0; said_n=0
  fi
fi
save
