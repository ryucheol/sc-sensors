# Smart Cabin — A Cabin That Keeps Itself Warm

**[📑 Talk slides (PDF, English)](docs/smart-cabin-talk.pdf)** · iATER 특강 "A Cabin That Keeps Itself Warm" (RYU Cheol, ETRI, Nov 2026)

> **For students:** the real system behind the talk. A Raspberry Pi listens to cheap Bluetooth thermometers in an empty farm cabin, decides when the heater should run, and switches it through a smart plug — no internet needed for the decision. Hardware about **US$150**. Start with the PDF, then follow the table in §2.

## 1. 한눈에

| | |
|---|---|
| **문제** | 겨울에 비어 있는 농막(부여)의 **동파 방지**, 방문 때 **따뜻하게 도착**, **인터넷 없이도** 동작 |
| **구성** | BLE 온습도계 3개([pvvx](docs/PVVX_B16_FLASH.ko.md)) → Raspberry Pi 4 → 스마트플러그([Shelly](docs/SHELLY_PLUG.ko.md)) → PTC 히터 1.8 kW + 보조 히터·선풍기 · 기록은 [Google Sheets](docs/SHEET_LAYOUT.ko.md) |
| **원칙** | Sense → Think → Act 를 전부 **로컬**에서, 인터넷은 기록·알림용. 고장을 전제로 설계(동파 모드는 fail-ON) |
| **쓰는 법** | [텔레그램](docs/TELEGRAM.ko.md)·시트 `명령` 탭·SMS·[음성](docs/GOOGLE_HOME.ko.md)·[TV 리모컨](docs/TV_DASHBOARD.ko.md) |

```
 센서 3개 ──BLE──▶ Raspberry Pi ──▶ 제어기 ──Wi-Fi(LAN)──▶ 스마트플러그 ──▶ 히터
 (1층·다락·바깥)    게이트웨이        (히스테리시스·예열·안전)
                      │ 인터넷 있을 때만 ▶ Google Sheets · 텔레그램      기상청 예보/관측 ◀── Pi (매시)
```

### TV 현황판

농막 TV에 온도·히터·그래프·일정·예보를 띄우고 리모컨으로 난방을 조작한다. → **[docs/TV_DASHBOARD.ko.md](docs/TV_DASHBOARD.ko.md)**

![TV 현황판 (2026-12-27, 일정 칸은 가림)](docs/tv_dashboard.png)

![다른 앱을 볼 때 — 오른쪽 위 한 줄 오버레이 (집에서 찍은 동영상)](docs/tv_overlay_home.png)

## 2. 발표 순서로 보는 저장소

| # | 슬라이드 | 코드 · 문서 |
|---|---|---|
| 2 | The problem | [HEATER.md](HEATER.md) |
| 3 | The cabin | [docs/SENSOR_GUIDE.ko.md](docs/SENSOR_GUIDE.ko.md) |
| 4 | Sense, think, act | [gateway/passive_gateway.py](gateway/passive_gateway.py) · [heater/heater_control.py](heater/heater_control.py) |
| 5 | What changed since the first talk | [docs/WORKLOG_2026-11-15.ko.md](docs/WORKLOG_2026-11-15.ko.md) |
| 6 | How the devices talk today | [NETWORK_MIGRATION.md](NETWORK_MIGRATION.md) · [docs/LTE_DONGLE.ko.md](docs/LTE_DONGLE.ko.md) |
| 7 | Living on 6 GB a month | [notify/](notify/) · [scripts/farmhut-wan-guard](scripts/farmhut-wan-guard) |
| 8 | The cabin knows when you are there | [gateway/passive_gateway.py](gateway/passive_gateway.py) |
| 9 | Cheap sensors, quietly listening | [docs/SENSOR_GUIDE.ko.md](docs/SENSOR_GUIDE.ko.md) |
| 10 | Every reading lands in a Google Sheet | [sheets/Code.gs](sheets/Code.gs) · [docs/SHEET_LAYOUT.ko.md](docs/SHEET_LAYOUT.ko.md) |
| 11 | A smarter plug switches the heater | [heater/shelly_plug.py](heater/shelly_plug.py) · [docs/SHELLY_PLUG.ko.md](docs/SHELLY_PLUG.ko.md) |
| 12 | Three modes, one simple rule | [heater_config.json](heater_config.json) · [heater/heater_cmd.py](heater/heater_cmd.py) |
| 13 | Warm on arrival | [docs/THERMAL_MODEL.ko.md](docs/THERMAL_MODEL.ko.md) §11 |
| 14 | Assume that things will fail | [heater/shelly_hb.sh](heater/shelly_hb.sh) · [heater/heater_selftest.py](heater/heater_selftest.py) |
| 15 | Four ways in, four ways out | [docs/TELEGRAM.ko.md](docs/TELEGRAM.ko.md) · [heater/sheet_cmd_poll.py](heater/sheet_cmd_poll.py) |
| 16 | A $3 clock shows the cabin at home | [smartclock/](smartclock/README.md) |
| 17 | Using the public forecast | [weather/](weather/) · [docs/KMA_SHEET_PUSH.ko.md](docs/KMA_SHEET_PUSH.ko.md) |
| 18 | Teaching the sensors to speak every minute | [docs/PVVX_B16_FLASH.ko.md](docs/PVVX_B16_FLASH.ko.md) |
| 19 | Let the cabin learn its own physics | [docs/THERMAL_MODEL.ko.md](docs/THERMAL_MODEL.ko.md) · [heater/predict_log.py](heater/predict_log.py) |
| 21 | Parts and budget | [docs/REPO_GUIDE.ko.md](docs/REPO_GUIDE.ko.md#4-부품과-비용) |

## 3. 문서

| 주제 | 문서 |
|---|---|
| 저장소 안내(센서·운영·부품·파일·시트 탭·보안·실측) | [docs/REPO_GUIDE.ko.md](docs/REPO_GUIDE.ko.md) |
| 제어기 · 운영 · 설치 · 네트워크 | [HEATER.md](HEATER.md) · [OPERATIONS.md](OPERATIONS.md) · [PI_SETUP.md](PI_SETUP.md) · [NETWORK_MIGRATION.md](NETWORK_MIGRATION.md) |
| 센서 | [SENSOR_GUIDE](docs/SENSOR_GUIDE.ko.md) ([EN](docs/SENSOR_GUIDE.md)) · [pvvx 펌웨어 전환](docs/PVVX_B16_FLASH.ko.md) |
| 열·에너지 | [열모델](docs/THERMAL_MODEL.ko.md) · [전력 절약](docs/ENERGY_SAVINGS.ko.md) · [해 듦](docs/SUN_HORIZON.ko.md) · [환기](docs/VENTILATION.ko.md) · [벽 외풍](docs/WALL_HEATING.ko.md) |
| 기기 | [Shelly 플러그](docs/SHELLY_PLUG.ko.md) · [LTE 동글](docs/LTE_DONGLE.ko.md) · [전등](docs/LIGHTS.ko.md) · [Google Home](docs/GOOGLE_HOME.ko.md) · [Matter 온도조절](docs/MATTER_THERMOSTAT.ko.md) |
| 화면 | [TV 현황판](docs/TV_DASHBOARD.ko.md) · [TV 기기](docs/TV.ko.md) · [시트 대시보드](docs/DASHBOARD.ko.md) · [집 Pi·집 TV](docs/HOME_PI.ko.md) · [책상 시계](smartclock/README.md) |
| 명령·기상 | [텔레그램](docs/TELEGRAM.ko.md) · [기상청 → 시트](docs/KMA_SHEET_PUSH.ko.md) · [시트 탭 정리](docs/SHEET_LAYOUT.ko.md) |
| 작업 일지 | [11-08](docs/WORKLOG_2026-11-08.ko.md) · [11-09~13](docs/WORKLOG_2026-11-13.ko.md) · [11-15](docs/WORKLOG_2026-11-15.ko.md) · [특강 원본](docs/talk/) |

## 4. 이 프로젝트의 선택

- **클라우드·HA·MQTT 없음** — 파이썬이 시트로 직접. 시트가 저장소·뷰·공유·차트.
- **오프라인 우선** — 로컬 SQLite가 진실원천, 인터넷 될 때만 전송.
- **고장 전제** — 센서 끊기면 켬, 플러그 데드맨(fail-ON), 전력계 고장 감지, 떠나기 전 자가점검.
- **측정 먼저, 알고리즘 나중** — 예측제어를 만들었다 되돌렸다. 센서 지연을 없애자 문제가 사라졌다.

비밀(키·SECRET)은 커밋하지 않는다(gitignore, 코드엔 `CHANGE-ME`). 관련 프로젝트: [pvvx/ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer) · [BTHome](https://bthome.io) · [Theengs/decoder](https://github.com/theengs/decoder) · [MiTemperature2](https://github.com/JsBergbau/MiTemperature2) · [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor)
