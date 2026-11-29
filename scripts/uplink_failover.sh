#!/bin/bash
# Wi-Fi 상위 회선(ryuspot_d 100GB 라우터·휴대폰 핫스팟)이 '붙어는 있는데 인터넷이 죽거나 아주 느릴 때'
# 기본 경로를 LTE 동글(eth1, 6GB)로 넘기고, Wi-Fi 쪽이 다시 좋아지면 되돌린다. (11-29: 라우터 LTE가 1~8초 응답으로 먹통)
#
# NetworkManager는 Wi-Fi가 '끊길 때만' eth1(metric 100)로 넘어간다. 이 스크립트는 연결은 살아 있는데 WAN이 죽은 경우를 맡는다.
#   - 1분마다(cron, root) wlan0으로만 generate_204를 물어 봄: 실패이거나 3초 넘게 걸리면 '나쁨'
#   - 최근 5번 중 3번 나쁨 + eth1은 정상 → wlan0 기본 경로를 metric 600으로 내림(= eth1이 기본)
#   - 넘긴 뒤 wlan0이 3번 연속 좋음 → metric 50으로 되돌림(되돌린 지 30분 안에 또 넘어왔으면 5번 연속)
#   - 넘기기·되돌리기는 텔레그램 + Home Mini 음성(07~22시; 넘긴 동안 30분마다 최대 4번 '라우터 다시 꽂기' 안내, 사용자 11-29).
#     LAN 기기는 eth1에서 farmhut-wan-guard 한도를 받는다(TV 30MB/일 등).
#   - Wi-Fi가 아예 사라짐(라우터 전원 빠짐 등, 사용자 11-29): NM이 이미 eth1로 넘김 → 안내만(mode=gone).
#     다시 붙으면 곧바로 wlan0을 600으로 내려 동글을 유지하고, 라우터 인터넷이 3분 연속 정상이면 복귀 안내와 함께 되돌림
#     (라우터는 와이파이가 먼저 켜지고 LTE는 늦게 붙어서, 붙자마자 넘기면 잠깐 끊김).
#   - NM 디스패처(wlan0 up/down)가 바로 불러 1분을 기다리지 않음. cron과 겹치지 않게 flock.
# 설치: sudo bash ~/smart-cabin/scripts/install_uplink_failover.sh   기록: /var/log/uplink_failover.log
# 상태: uplink_failover.sh status
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin
exec 9>/run/uplink_failover.lock; flock -w 50 9 || exit 0
WIFI=wlan0; LTE=eth1
GOOD_METRIC=50; BAD_METRIC=600
SLOW=3; WIN=5; BAD_NEED=3
GOOD_NEED=3          # 되돌림: 3분 연속 정상(11-29 시험 뒤 5→3. 1분은 반쯤 살아난 라우터에서 1분마다 왔다 갔다 할 위험)
GOOD_NEED_FLAP=5     # 되돌린 지 FLAP_S 안에 다시 넘어오면 다음 되돌림은 5분 연속 정상일 때
FLAP_S=1800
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
  [ -f /run/uplink_failover_test ] && return 0      # 시험 중(test_uplink_failover.sh)엔 음성 안 냄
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
say_back() {   # 복귀 안내(사용자 11-29: '와이파이가 돌아왔다'만으론 무슨 일인지 알기 어려움 → 동글로 쓰다가 돌아온다고)
  local mins=$(( ( $(date +%s) - ${failed_at:-0} ) / 60 ))
  if [ "$ssid" = ryuspot_d ]; then
    notify "📶 회선 복귀: 그동안(${mins}분) 6GB 동글로 통신 → 100GB 라우터 인터넷이 ${need}분 연속 정상이라 다시 100GB 라우터로 통신합니다(동글 데이터 아낌)"
    say "백 기가 라우터 인터넷이 정상으로 돌아왔습니다. 그동안은 육 기가 동글로 통신했고, 이제 다시 백 기가 라우터로 통신합니다."
  else
    notify "📶 회선 복귀: 그동안(${mins}분) 6GB 동글로 통신 → Wi-Fi($ssid) 인터넷이 ${need}분 연속 정상이라 다시 Wi-Fi로 통신합니다(동글 데이터 아낌)"
    say "와이파이 인터넷이 정상으로 돌아왔습니다. 그동안은 육 기가 동글로 통신했고, 이제 다시 와이파이로 통신합니다."
  fi
}
probe() {   # $1 장치 → "코드 초"
  local o; o=$(curl -s -o /dev/null -m 6 --interface "$1" -w "%{http_code} %{time_total}" "$URL" 2>/dev/null)
  echo "${o:-000 9}"     # 실패해도 curl이 '000 6.0'을 찍으므로 뒤에 덧붙이지 않음(기록이 '000 6.0000 9'로 겹치던 것)
}
lte_ok() {  # 동글 상태는 IP로 직접(라우터 DNS가 죽어 있어도 판정되게): ping 2곳 중 하나라도 응답
  ping -c 2 -W 2 -I "$LTE" 1.1.1.1 >/dev/null 2>&1 || ping -c 2 -W 2 -I "$LTE" 8.8.8.8 >/dev/null 2>&1
}
good() {    # "코드 초" → 0(좋음)/1(나쁨)
  set -- $1
  [ "$1" = 204 ] && awk -v t="$2" -v s="$SLOW" 'BEGIN{exit !(t < s)}'
}

hist=""; mode=normal; said=0; said_n=0; restored=0; failed_at=0; last_ssid=""
[ -f "$ST" ] && . "$ST"
save() { printf 'hist="%s"\nmode=%s\nsaid=%s\nsaid_n=%s\nrestored=%s\nfailed_at=%s\nlast_ssid="%s"\n' \
           "$hist" "$mode" "$said" "$said_n" "$restored" "$failed_at" "$last_ssid" > "$ST"; }
say_gone() {
  if [ "$last_ssid" = ryuspot_d ]; then
    say "백 기가 라우터 와이파이가 꺼졌습니다. 지금은 육 기가 동글로 통신합니다. 라우터 전원을 확인해 주세요."
  else
    say "와이파이 연결이 끊겼습니다. 지금은 육 기가 동글로 통신합니다."
  fi
}

if [ "${1:-}" = status ]; then
  echo "모드 $mode · 최근(1=나쁨) $hist"; ip -4 route show default; exit 0
fi

gw=$(ip -4 route show default dev "$WIFI" | awk '{print $3; exit}')
src=$(ip -4 route show default dev "$WIFI" | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
if [ -z "$gw" ]; then            # Wi-Fi가 아예 끊김 → NM이 이미 eth1로 넘김. 안내(처음 한 번 + 30분마다 최대 4번)
  case "$mode" in
    normal)
      mode=gone; failed_at=$(date +%s); hist=""; date +%s > /run/uplink_switch; chmod 644 /run/uplink_switch 2>/dev/null
      log "Wi-Fi 끊김(${last_ssid:-?}) → $LTE"
      notify "📶 Wi-Fi(${last_ssid:-?}) 연결 끊김(라우터 꺼짐 등) → 6GB 동글로 통신. 다시 붙으면 인터넷이 3분 연속 정상인지 보고 돌아감"
      say_gone; said=$(date +%s); said_n=1 ;;
    failover)                    # 인터넷 죽음으로 이미 넘겨 안내한 뒤 와이파이까지 사라짐 → 조용히 gone으로
      mode=gone; hist=""; log "Wi-Fi 끊김(이미 동글 사용 중)" ;;
    gone)
      if [ "$said_n" -lt 4 ] && [ $(( $(date +%s) - said )) -ge 1800 ]; then say_gone; said=$(date +%s); said_n=$((said_n + 1)); fi ;;
  esac
  save; exit 0
fi
ssid=$(iw dev "$WIFI" link 2>/dev/null | awk -F': ' '/SSID/{print $2; exit}')
[ -z "$ssid" ] && ssid=$(nmcli -t -f NAME,DEVICE con show --active 2>/dev/null | awk -F: -v d="$WIFI" '$2==d{print $1; exit}')
[ -n "$ssid" ] && last_ssid="$ssid"

r=$(probe "$WIFI")
if good "$r"; then b=0; else b=1; fi
hist="${hist}${b}"                             # 최근 WIN번(11-29 고침: echo|tail -c는 줄바꿈까지 세어 4칸뿐 → 영영 안 넘어갔음)
[ ${#hist} -gt $WIN ] && hist="${hist:${#hist}-$WIN}"   # (WIN보다 짧을 때 ${hist: -5}는 빈 글자라 길이 확인 후 자름)
bad=$(echo -n "$hist" | tr -cd 1 | wc -c)

switched() { date +%s > /run/uplink_switch; chmod 644 /run/uplink_switch 2>/dev/null; }   # TV 라디오 중계가 새 회선으로 바로 다시 열게
set_metric() {   # $1 metric — wlan0 기본 경로를 그 metric 하나만 남김
  ip -4 route show default dev "$WIFI" | while read -r line; do ip route del $line 2>/dev/null; done
  ip route add default via "$gw" dev "$WIFI" proto dhcp ${src:+src $src} metric "$1" 2>/dev/null
  switched
}

if [ "$mode" = gone ]; then      # 와이파이가 다시 붙음 → 동글 유지(600으로 내림), 인터넷 3분 연속 정상이면 아래 failover 분기가 되돌림
  set_metric $BAD_METRIC; mode=failover; hist="$b"; said=$(date +%s); said_n=1
  log "Wi-Fi 다시 붙음($ssid) → 동글 유지, 인터넷 확인 중(이번 $r)"
fi

if [ "$mode" = normal ]; then
  if [ ${#hist} -ge $WIN ] && [ "$bad" -ge $BAD_NEED ]; then
    if lte_ok; then l="ping ok"; else l="ping 실패"; fi
    if [ "$l" = "ping ok" ]; then
      set_metric $BAD_METRIC; mode=failover; failed_at=$(date +%s)
      log "넘김 → $LTE (Wi-Fi $ssid 최근 $hist, 마지막 $r · LTE $l)"
      tip=""; [ "$ssid" = ryuspot_d ] && tip="라우터 전원을 뺐다 다시 꽂아 주세요. "
      notify "📶 회선 전환: Wi-Fi($ssid)는 붙어 있지만 인터넷이 안 됨/느림(최근 5분 중 ${bad}번) → 6GB 동글로 넘김. TV 등 기기는 동글 한도 적용. ${tip}Wi-Fi가 다시 좋아지면(3분 연속, 들락날락하면 5분) 되돌림"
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
  need=$GOOD_NEED                                    # 되돌린 지 30분 안에 다시 넘어온 거면(들락날락) 5분 연속 정상을 요구
  [ $(( $(date +%s) - restored )) -lt "$FLAP_S" ] && need=$GOOD_NEED_FLAP
  zeros=$(printf '0%.0s' $(seq 1 "$need"))
  if [ ${#hist} -ge "$need" ] && [ "${hist:${#hist}-$need}" = "$zeros" ]; then
    set_metric $GOOD_METRIC; mode=normal; restored=$(date +%s)
    log "되돌림 → $WIFI ($ssid, ${need}번 연속 좋음, 마지막 $r)"
    say_back; said=0; said_n=0
  fi
fi
save
