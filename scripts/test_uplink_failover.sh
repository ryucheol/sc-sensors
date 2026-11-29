#!/bin/bash
# 회선 자동 전환 실제 시험: wlan0으로 나가는 통신을 잠깐 막아 'Wi-Fi는 붙었는데 인터넷이 죽은' 상황을 만든다.
#   - 막는 동안(기본 7분) uplink-failover(cron 1분)가 eth1로 넘기는지, 넘긴 뒤 DNS·인터넷이 되는지 1분마다 기록
#   - 시간이 되면 무조건 막기를 풀고(실패해도 원상복구), 5분 연속 정상 → 되돌림까지 7분 더 지켜봄
#   - 텔레그램·Home Mini 음성(07~22시)도 실제처럼 나옴. 음성 없이: sudo QUIET=1 bash …
# 실행: sudo bash ~/smart-cabin/scripts/test_uplink_failover.sh [막는 분, 기본 7]   (백그라운드로 돌고 바로 끝남)
# 결과: /tmp/uplink_test.log  ·  동글 데이터 수 MB 사용
set -u
[ "$(id -u)" = 0 ] || { echo "sudo로 실행하세요"; exit 1; }
BLOCK_MIN=${1:-7}
L=/tmp/uplink_test.log
if [ "${2:-}" != "--run" ]; then
  : > "$L"; chmod 644 "$L"
  QUIET="${QUIET:-0}" nohup bash "$0" "$BLOCK_MIN" --run >/dev/null 2>&1 &
  echo "시험 시작(백그라운드) — 막기 ${BLOCK_MIN}분 + 복귀 관찰 6분. 결과: $L"
  exit 0
fi
log() { echo "$(date +%H:%M:%S) $*" >> "$L"; }
snap() {
  local dns net
  dns=$(timeout 6 getent hosts connectivitycheck.gstatic.com >/dev/null 2>&1 && echo ok || echo 실패)
  net=$(curl -s -o /dev/null -m 6 -w "%{http_code} %{time_total}" http://connectivitycheck.gstatic.com/generate_204 2>/dev/null || echo "000")
  log "$1 | 모드 $(. /var/lib/farmhut/uplink_failover 2>/dev/null; echo "$mode $hist") | 기본경로 $(ip -4 route show default | awk '{print $5"/"$NF}' | tr '\n' ' ')| DNS $dns | 인터넷 $net"
}
unblock() { nft delete table inet uplink_test 2>/dev/null; rm -f /run/uplink_failover_test; }
trap unblock EXIT
[ "${QUIET:-0}" = 1 ] && touch /run/uplink_failover_test   # 기본은 음성까지 시험(넘김 안내·복귀 안내). QUIET=1이면 음성 끔
snap "시작 전"
nft add table inet uplink_test
nft add chain inet uplink_test out '{ type filter hook output priority -10; policy accept; }'
nft add chain inet uplink_test fwd '{ type filter hook forward priority -10; policy accept; }'
nft add rule inet uplink_test out oifname wlan0 udp dport 67 accept
nft add rule inet uplink_test out oifname wlan0 drop
nft add rule inet uplink_test fwd oifname wlan0 drop
log "wlan0 바깥 통신 막음(DHCP만 허용)"
for i in $(seq 1 "$BLOCK_MIN"); do sleep 60; snap "막음 ${i}분"; done
unblock
log "막기 풂"
for i in $(seq 1 6); do sleep 60; snap "풂 ${i}분"; done
tail -5 /var/log/uplink_failover.log | sed 's/^/  기록: /' >> "$L"
log "시험 끝"
