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
# Wi-Fi가 붙거나 끊기는 순간 바로 판단(1분 기다리지 않게): 끊김 안내, 다시 붙으면 곧바로 동글 유지
cat > /etc/NetworkManager/dispatcher.d/50-uplink-failover <<'EOF'
#!/bin/sh
[ "$1" = wlan0 ] || exit 0
case "$2" in up|down) (sleep 2; /usr/local/sbin/uplink-failover) >/dev/null 2>&1 & ;; esac
exit 0
EOF
chown root:root /etc/NetworkManager/dispatcher.d/50-uplink-failover
chmod 0755 /etc/NetworkManager/dispatcher.d/50-uplink-failover
touch /var/log/uplink_failover.log
/usr/local/sbin/uplink-failover; /usr/local/sbin/uplink-failover status
echo "설치 완료 — 1분마다 확인, 기록: /var/log/uplink_failover.log"
