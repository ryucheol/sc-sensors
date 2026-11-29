#!/bin/bash
# Wi-Fi WAN 죽음 → LTE 동글 자동 전환(uplink_failover.sh) 설치. 실행: sudo bash ~/smart-cabin/scripts/install_uplink_failover.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "sudo로 실행하세요"; exit 1; }
install -m 0755 -o root -g root /home/ryuch/smart-cabin/scripts/uplink_failover.sh /usr/local/sbin/uplink-failover
cat > /etc/cron.d/uplink-failover <<'EOF'
# Wi-Fi(ryuspot_d·핫스팟)가 붙어 있어도 인터넷이 죽으면 LTE 동글(eth1)로 — 1분마다
* * * * * root /usr/local/sbin/uplink-failover
EOF
chmod 0644 /etc/cron.d/uplink-failover
touch /var/log/uplink_failover.log
/usr/local/sbin/uplink-failover; /usr/local/sbin/uplink-failover status
echo "설치 완료 — 1분마다 확인, 기록: /var/log/uplink_failover.log"
