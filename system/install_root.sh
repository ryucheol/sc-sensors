#!/bin/sh
# sudo sh ~/smart-cabin/system/install_root.sh
set -e
D=$(cd "$(dirname "$0")" && pwd)
# 1) 저널을 디스크에(라즈베리 기본 40-rpi-volatile-storage.conf 의 Storage=volatile 을 덮어씀)
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/99-persistent.conf <<'C'
[Journal]
Storage=persistent
SystemMaxUse=200M
SyncIntervalSec=1m
C
mkdir -p /var/log/journal
systemd-tmpfiles --create --prefix /var/log/journal
systemctl restart systemd-journald
journalctl --flush
# 2) Wi-Fi 지킴이
install -m 755 "$D/wifi_watchdog.sh" /usr/local/sbin/wifi_watchdog.sh
cat > /etc/systemd/system/wifi-watchdog.service <<'C'
[Unit]
Description=Home Pi Wi-Fi watchdog
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/wifi_watchdog.sh
C
cat > /etc/systemd/system/wifi-watchdog.timer <<'C'
[Unit]
Description=Home Pi Wi-Fi watchdog every 2 min
[Timer]
OnBootSec=3min
OnUnitActiveSec=2min
[Install]
WantedBy=timers.target
C
systemctl daemon-reload
systemctl enable --now wifi-watchdog.timer
journalctl --list-boots | tail -2
systemctl list-timers wifi-watchdog.timer --no-pager
