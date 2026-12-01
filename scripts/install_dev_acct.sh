#!/bin/bash
# 기기별 사용량 계측 설치(한 번, sudo): sudo bash ~/smart-cabin/scripts/install_dev_acct.sh
# 1) /usr/local/sbin/farmhut-dev-acct (root 소유)   2) sudoers: 사용자가 이 스크립트만 비밀번호 없이
# 3) farmhut-dev-acct.service: 부팅 때 계측 표 적용  4) 사용자 cron: notify/dev_usage.py 10분마다(아래 줄을 crontab -e에)
#    */10 * * * * cd ~/smart-cabin && /usr/bin/python3 notify/dev_usage.py >> dev_usage.log 2>&1
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "sudo로 실행하세요"; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="${SUDO_USER:-ryuch}"
install -o root -g root -m 0755 "$HERE/farmhut-dev-acct" /usr/local/sbin/farmhut-dev-acct
TMP=$(mktemp)
echo "$USER_NAME ALL=(root) NOPASSWD: /usr/local/sbin/farmhut-dev-acct" > "$TMP"
visudo -cf "$TMP" >/dev/null
install -o root -g root -m 0440 "$TMP" /etc/sudoers.d/farmhut-dev-acct
rm -f "$TMP"
cat > /etc/systemd/system/farmhut-dev-acct.service <<'EOF'
[Unit]
Description=Ryufarm per-device traffic accounting (nftables counters, no blocking)
After=network-pre.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/farmhut-dev-acct apply
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now farmhut-dev-acct.service
/usr/local/sbin/farmhut-dev-acct apply
echo "설치 완료. 이제 crontab -e 에 다음 줄을 넣으세요:"
echo "*/10 * * * * cd ~/smart-cabin && /usr/bin/python3 notify/dev_usage.py >> dev_usage.log 2>&1"
