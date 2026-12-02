# 집 Pi (`rbp-home`) — 집에서 농막 보기

검색어: 집 Pi, rbp-home, home-pi, 날씨 시계, 집 TV, 캐스트, 크롬캐스트, 읽기 전용 중계, Tailscale, 한글 설정, Claude Code

2026-12-02 집에 Raspberry Pi(Raspberry Pi OS 64비트, Debian 13)를 새로 두었다. 집 LAN 192.168.0.163, Tailscale 이름 `home-pi`.
**농막 Pi(`smartcabin`)와 헷갈리지 않게 프롬프트의 호스트 이름을 확인할 것.** 농막 Pi에는 아래 것들을 설치하지 않는다(집 기기에 닿지 않고, LTE를 쓴다).

| 역할 | 내용 | 문서 |
|---|---|---|
| 날씨 시계 갱신 | 5분 cron `smartclock_push.py --farm-url`(맥 대신) | [smartclock/README.md](../smartclock/README.md) '지금 운영' |
| 집 TV에 농막 대시보드 | `dashboard/home_view.py` 읽기 전용 중계 + `tv_cast.py` | 아래 |
| 원격 접속 | Tailscale(`sudo tailscale up --hostname=home-pi --ssh`) | — |

## 1. 기본 설정
- Tailscale: `curl -fsSL https://tailscale.com/install.sh | sh` → `sudo tailscale up --hostname=home-pi --ssh` → 관리 화면에서 key expiry 끄기.
- 한글: `ko_KR.UTF-8` 로캘(`/etc/locale.gen` 주석 해제 → `locale-gen` → `update-locale LANG=ko_KR.UTF-8`), 글꼴 `fonts-noto-cjk`, 화면에서 직접 입력하면 `fcitx5-hangul`.
- Claude Code: `curl -fsSL https://claude.ai/install.sh | bash`(`~/.local/bin/claude`), 첫 실행에서 Claude 계정으로 로그인(헤드리스면 주소를 다른 기기 브라우저에서 열고 코드 붙여 넣기), `claude doctor`.

## 2. 집 TV에 농막 대시보드 (12-02)
집 TV(구글 TV·크롬캐스트)는 Tailscale에 없어서 농막 대시보드(`http://pi:8080`)에 바로 못 간다. 집 Pi가 집 LAN에서 대신 열어 준다.
```
집 TV ──http://192.168.0.163:8080/──> 집 Pi home_view.py ──Tailscale──> 농막 Pi tv_dash.py(:8080)
```
- **읽기 전용**: 화면(tv.html, 1시간 캐시)과 상태(`/api/status`, 60초 캐시)만 넘긴다. 라디오는 늘 꺼짐으로 답하고(`/radio.aac` 막음 — 라디오 중계는 농막 LTE로 시간당 수십 MB), 리모컨 메뉴·라디오 바꾸기·타이머 확인처럼 상태를 바꾸는 요청은 모두 403. 집에서 농막 기기를 건드릴 일이 없다.
- **LTE**: TV가 30초마다 상태를 물어도 농막에는 분당 한 번 이하(캐시). 상태 JSON이 수 KB라 하루 종일 켜 두면 대략 하루 수 MB(Tailscale 포장 포함) — `STATUS_TTL`을 늘리면 더 준다. 농막 Pi가 안 닿으면 마지막 값을 보여 준다.
- 비콘(`/api/beacon`)은 `tv_dash_beacon.log`에 남겨 `tv_cast.py`가 "화면 열림 확인"을 할 수 있게 한다.

설치(집 Pi):
```bash
cd ~/smart-cabin && git pull
mkdir -p ~/.config/systemd/user && cp systemd/home-view.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now home-view
sudo loginctl enable-linger $USER          # 로그인 안 해도 부팅 때 켜지게
curl -s localhost:8080/api/status | head -c 300; echo
```
캐스트 준비(한 번):
```bash
python3 -m venv ~/cast-venv && ~/cast-venv/bin/pip install pychromecast
~/cast-venv/bin/python dashboard/tv_cast.py --list          # 집 TV 이름 확인
```
캐스트/닫기:
```bash
TV_DASH_URL=http://192.168.0.163:8080/ TV_CAST_NAME=<TV 이름 일부> ~/cast-venv/bin/python dashboard/tv_cast.py
TV_CAST_NAME=<TV 이름 일부> ~/cast-venv/bin/python dashboard/tv_cast.py --stop
```
- 화면 아래 라디오·리모컨 메뉴는 집에서는 동작하지 않는다(읽기 전용). 시계 표시와 상태 갱신은 그대로.
- 시험(저장소): `python3 -m unittest dashboard/test_home_view.py` — 길 나누기, 라디오 끄기, 캐시(5번 물어도 농막에는 1번), 농막이 안 닿을 때 지난 값, 막힌 경로 403.
