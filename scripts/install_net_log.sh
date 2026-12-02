#!/bin/bash
# 기기별 인터넷 접속 기록(notify/net_log.py) 설치(한 번, sudo): sudo bash ~/smart-cabin/scripts/install_net_log.sh
# 1) tcpdump·conntrack 설치  2) conntrack 바이트·시간 세기 켜기(sysctl, 재부팅 유지)
# 3) net-log 서비스: 사용자 권한 + 패킷 보기 권한(CAP_NET_RAW·CAP_NET_ADMIN)만. 아무것도 막지 않음.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "sudo로 실행하세요"; exit 1; }
USER_NAME="${SUDO_USER:-ryuch}"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
REPO="$HOME_DIR/smart-cabin"
apt-get install -y -q tcpdump conntrack
cat > /etc/sysctl.d/90-farmhut-netlog.conf <<'S'
net.netfilter.nf_conntrack_acct = 1
net.netfilter.nf_conntrack_timestamp = 1
S
sysctl -q -p /etc/sysctl.d/90-farmhut-netlog.conf || true
cat > /etc/systemd/system/net-log.service <<EOF2
[Unit]
Description=Ryufarm device internet access log (DNS queries + finished connections, no blocking)
After=network-online.target NetworkManager.service
[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$REPO
ExecStart=/usr/bin/python3 $REPO/notify/net_log.py run
AmbientCapabilities=CAP_NET_RAW CAP_NET_ADMIN
CapabilityBoundingSet=CAP_NET_RAW CAP_NET_ADMIN
NoNewPrivileges=yes
Restart=always
RestartSec=30
Nice=10
[Install]
WantedBy=multi-user.target
EOF2
systemctl daemon-reload
systemctl enable --now net-log.service
sleep 2; systemctl --no-pager --lines=5 status net-log.service || true
echo "설치 완료. 기록: $REPO/netlog/  확인: python3 notify/net_log.py report TV"
