# 집 Pi (`rbp-home`, Tailscale `home-pi`) — 집에서 농막 보기

검색어: 집 Pi, rbp-home, home-pi, 날씨 시계, 집 TV, 캐스트, 크롬캐스트, Cheol's GTV, home_dash, home_keep, Tailscale, 한글 설정, Claude Code

2026-12-02 집에 Raspberry Pi(Raspberry Pi OS 64비트, Debian 13)를 새로 두었다. 집 LAN 192.168.0.163.
**농막 Pi(`smartcabin`)와 헷갈리지 않게 프롬프트의 호스트 이름을 확인할 것.** 아래 것들은 농막 Pi에 설치하지 않는다(집 기기에 닿지 않고, LTE를 쓴다).

| 역할 | 코드·서비스 | 자세히 |
|---|---|---|
| 스마트 시계 갱신(농막·날씨 화면, 맥 대신) | cron 5분 `smartclock/smartclock_push.py --farm-url --weather` | [smartclock/README.md](../smartclock/README.md) '지금 운영' |
| 집 TV 대시보드 서버 | `dashboard/home_dash.py`, user 서비스 `home-dash`(:8080) | 파일 머리말, `systemd/home-dash.service` |
| 집 TV 자동 캐스트 | `dashboard/home_keep.py`, user 서비스 `home-keep` | 파일 머리말, `systemd/home-keep.service` |
| 원격 접속 | Tailscale `--ssh` | — |

## 1. 기본 설정
- Tailscale: `curl -fsSL https://tailscale.com/install.sh | sh` → `sudo tailscale up --hostname=home-pi --ssh` → 관리 화면에서 key expiry 끄기.
- 한글: `ko_KR.UTF-8` 로캘(`/etc/locale.gen` 주석 해제 → `locale-gen` → `update-locale LANG=ko_KR.UTF-8`), 글꼴 `fonts-noto-cjk`, 화면에서 직접 입력하면 `fcitx5-hangul`.
- Claude Code: `curl -fsSL https://claude.ai/install.sh | bash`(`~/.local/bin/claude`), 첫 실행에서 Claude 계정으로 로그인, `claude doctor`. 12-03 새벽의 `home_dash`·`home_keep` 커밋은 집 Pi의 Claude Code에서 만들었다(커밋 작성자 "Raspberry Pi OS").

## 2. 집 TV 대시보드 요약 (자세한 동작은 두 파일 머리말)
```
집 TV(Cheol's GTV) ──http://192.168.0.163:8080/──> home_dash.py ──Tailscale(30초마다)──> 농막 Pi tv_dash.py /api/status
                                                     └─ 라디오: 집 인터넷으로 직접(농막 LTE 안 씀)
home_keep.py: TV가 켜지거나 화면보호기 뒤면 대시보드를 다시 캐스트, 사람이 다른 앱을 열면 '쉼'
```
- 히터·메뉴를 바꾸는 요청(`/api/menu*`, `/api/timer/ack`, POST)은 받지 않는다(집 TV에서 농막을 건드리지 않음).
- 리모컨: 확인 짧게 = 밤 시계, 확인 길게 = 모드 바꾸기, ◀/▶ = 라디오 방송 앞뒤.
- 끄기: `touch ~/smart-cabin/home_keep_off`(다시: `rm`). 기록 `home_keep.log`, `home_dash.log`.

## 3. 확인할 점: 농막 LTE
`home_dash.py`의 `refresher()`는 **TV를 보든 안 보든 30초마다** 농막 Pi의 `/api/status`를 받아 둔다(하루 2,880번).
상태 JSON에는 24시간 그래프(5분 간격)와 예보가 들어 있어 한 번에 수 KB~수십 KB일 수 있다. 그러면 농막 LTE를 **하루 수십 MB**
쓸 수 있다(Tailscale 포장 포함, 추정). 농막 데이터 가드의 `top`에서 집 Pi의 Tailscale 주소(또는 DERP 중계) 몫이 늘었는지 확인하고,
크면 "최근 몇 분 안에 화면 요청이 있을 때만 받기"로 바꾼다.

12-02 같은 기능을 클라우드 세션에서도 따로 만들었다가(`home_view.py`, 읽기 전용 캐시 중계) 이미 있는 `home_dash.py`와 겹쳐 되돌렸다(되돌림 커밋 df41a2b).
