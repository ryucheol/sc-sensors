# 농막 히터 제어 (동파방지 + 난방)

> **2026-11-08 디렉토리 재편**: 스크립트는 `gateway/`·`heater/`·`alert/`·`weather/`·`sheets/`·`systemd/`·`scripts/` 아래로 옮겼다(데이터·설정·비밀 파일은 루트 그대로). 아래 본문의 파일명은 그 폴더 안에서 찾을 것. 구조는 [README §7](README.md#7-디렉토리와-파일).


빈 농막의 **겨울 동파를 막고**, 방문 시 **난방**하기 위해, 라즈베리파이가 **Tuya WiFi 스마트플러그**로 **2kW PTC 히터**를 온도기반 on/off 제어한다. 센서 게이트웨이([README](README.md))와 **독립된 별도 systemd 서비스**이며, 인터넷 없이 **로컬(LAN)** 로 동작한다(동파방지의 핵심 — 지금은 LTE 상시회선이 있지만 끊겨도 제어는 그대로).

> PTC 히터는 자기제한(self-limiting)이라 무인 환경에 비교적 안전하다. 그래도 **히터 자체 온도다이얼을 최대(안전상한)로** 두어 SW 오류 시 하드웨어 백스톱으로 삼는다.

---

## 아키텍처

두 개의 **독립 프로세스**(각각 systemd, `Restart=always`). 자원 충돌 없음(게이트웨이=블루투스, 제어기=WiFi/Tuya). **`latest.json` 파일 하나로 단방향 결합**:

```
 [BLE 센서]──▶ passive_gateway.py ──▶ latest.json ──▶ heater_control.py ──▶ [Tuya 플러그]──▶ [히터]
   (블루투스)   (farmhut-gateway)     (현재온도)       (heater-control)      (WiFi/LAN)
                     │
                     └──▶ Google Sheets (인터넷 될 때)
```

- 게이트웨이가 죽어도 제어기는 계속 돌고, 반대도 마찬가지.
- 게이트웨이가 멈춰 `latest.json`이 **stale(기본 30분↑)** 이 되면 → 제어기는 "온도 미상"으로 보고 **동파 모드에선 안전가동(ON)** 하여 얼지 않게 한다.

### 네트워크 토폴로지

```
 폰 핫스팟(Ryuspot) ──wlan0── [ Raspberry Pi ] ──eth0(10.42.0.1, NAT+DHCP, ipv4.method shared)──
   (인터넷·SSH)                  smartcabin        └ 랜선 ─ 버팔로 WZR-HP-G300NH2(브리지/AP) ── WiFi「Ryufarm」(WPA2) ── Tuya 플러그(10.42.0.185)
```

- Pi가 작은 라우터: 폰 핫스팟의 인터넷을 eth0 쪽(버팔로 WiFi)으로 NAT 중계. 플러그·아이패드가 여기 붙는다.
- **플러그 제어는 Pi→버팔로→플러그 전부 로컬(LAN)** — 인터넷 불필요.
- ~~무인기간엔 폰이 떠나 Pi 인터넷이 끊긴다~~ → **해결(2026-11)**: KT 유선 대신 Pi에 LTE 동글 + 6 GB 요금제(월 1,900원)로 상시 인터넷. SSH(Tailscale)·시트·텔레그램 경보가 무인기간에도 된다. 제어는 여전히 로컬이라 LTE가 끊겨도 정상 동작. 절차 [docs/LTE_DONGLE.ko.md](docs/LTE_DONGLE.ko.md), 데이터 한도 `scripts/farmhut-wan-guard`.
- (KT 유선 전환 계획은 [NETWORK_MIGRATION.md](NETWORK_MIGRATION.md)에 기록으로 남김 — 지금은 필요 없음.)
- 버팔로 WiFi: SSID `Ryufarm`, WPA2-PSK/AES(비번은 비밀). WiFi를 바꾸면 **플러그를 재페어링**해야 하고 로컬키가 바뀐다(아래 "Tuya 플러그" 참고).

---

## 파일

| 파일 | 역할 | git |
|---|---|---|
| `heater_control.py` | **제어 데몬**: 온도 히스테리시스 + 예열 + 계측. systemd `heater-control` | ✅ |
| `heater_cmd.py` | 모드 전환 명령(`난방`/`동파`/`취침`), 상태파일 갱신 | ✅ |
| `test_heater_logic.py` | 판단 로직 단위테스트(하드웨어·tinytuya 불필요): `python3 -m unittest -v test_heater_logic` | ✅ |
| `heater_selftest.py` | 떠나기 전 자가점검(플러그 펄스→전력 PASS/FAIL) | ✅ |
| `heater_probe.py` | 플러그 실측 전력 샘플링(기본 180초)으로 **가동 비율·서모스탯 개입 진단**(읽기 전용, venv로 실행) | ✅ |
| `heater_config.json` | 설정(임계값·예열·열모델·고장). **저장 즉시 반영(핫리로드)** | ✅ |
| `heater-control.service` | systemd 유닛 | ✅ |
| `heater_aliases.sh` | 셸 별칭(`~/.bashrc`에서 source) | ✅ |
| `tuya_keys.json` | 플러그 id/로컬키/ip/version (**비밀 · gitignore `*_keys.json`**) | ❌ |
| `heater_state.json` | 현재 모드·임계값·릴레이(명령/제어가 갱신, **런타임**) | ❌ |
| `heater_status.json` | 계측 스냅샷(전력량·전압·고장, **서비스만 기록, 런타임**) | ❌ |
| `heater_energy.csv` | 시간별 열모델 원시데이터(오프라인 피팅용, **런타임**) | ❌ |
| `heater.log` | 로그 (`*.log` gitignore) | ❌ |
| `latest.json` | 게이트웨이가 쓰는 현재온도(제어 입력, **런타임**) | ❌ |

---

## 데이터 파일 형식

### `latest.json` (게이트웨이 → 제어기, 입력)
```json
{"내부1층": {"temp": 25.1, "hum": 46.2, "time_ms": 1793544184304}, "...": {}}
```
키=센서위치명, `temp`°C, `hum`%, `time_ms`=epoch ms — **그 센서의 마지막 비콘 수신 시각**(2026-11-04부터. 이전엔 파일을 쓴 시각이라 하트비트가 옛 값에 새 시각을 찍어, 센서 단독 고장을 stale로 못 잡았다).

### `heater_config.json` (설정, 핫리로드)
```json
{
  "sensor": "내부1층",                      // 기본 제어센서(동파·난방)
  "frost":   {"on": 3,  "off": 5},          // 동파: 3°C 켜짐 / 5°C 꺼짐
  "comfort": {"on": 23, "off": 23.5},       // 난방: 23 / 23.5 (2026-11-04 밴드 1.0→0.5)
  "sleep":   {"on": 22, "off": 23, "sensor": "다락"},  // 취침: 다락 센서로 제어(22/23, 11-16 사용자 변경)
  "preheat": {
    "enabled": true, "weekday": 4,          // 0=월 … 4=금
    "target_hour": 20, "target_min": 0,     // 도착 시각(그때 target_temp 되도록 선행가열)
    "target_temp": 23,
    "noshow_hour": 24,                       // 이 시각까지 '난방' 없으면 동파복귀(24=토 00:00)
    "outdoor_sensor": "바닥외부",
    "tau_hours": 9.16, "ua_w_per_k": 47,    // 열시정수 τ=C/UA, 열손실계수
    "heater_watts": 1740,                    // 실측 ON 전력(예열 선행시간 계산용)
    "margin": 1.25, "max_lead_hours": 10
  },
  "backstop_comfort_hours": 36,             // 난방 상태로 이 시간 무신호 → 동파복귀
  "stale_temp_min": 45,                     // 온도 이보다 오래되면 고장으로 봄(센서 방송 ~10분 주기 고려)
  "poll_sec": 60,
  "fault_min_watt": 100,                    // 켜짐인데 이 미만이면 가열실패 의심
  "fault_grace_sec": 300                    // 이만큼 지속되면 고장 판정
}
```

### `heater_state.json` (현재 제어상태; `heater_cmd.py`·제어기가 갱신)
```json
{"mode":"frost|comfort|sleep","on":3,"off":5,"source":"default|cmd|preheat|noshow|backstop","since":<epoch>,"last_cmd_ts":<epoch>,"relay":false}
```
- **제어센서는 state에 저장하지 않고 `mode`에서 유도**한다(`sleep`→`sleep.sensor`=다락, 그 외→`sensor`=내부1층). 백스톱/노쇼 등으로 mode가 바뀌면 센서도 자동 복귀 — `sleep` 상태가 36h 백스톱으로 `frost`가 되면 **동파 3/5는 다시 1층 기준**으로 판정된다(다락은 1층 수관보다 따뜻하므로 다락 기준 동파판정은 위험).

### `heater_status.json` (계측 스냅샷; 서비스만 기록)
```json
{"updated":"YYYY-MM-DD HH:MM:SS","mode":"frost","relay":false,"watt":0.0,"volt":223.6,
 "hw_kwh":2.26,"today_kwh":1.147,"total_kwh":1.15,"heater_ok":true,"status_fail_streak":0,
 "day_wh":1147.0,"total_wh":1147.0,"day_date":"2026-11-01"}
```
- `hw_kwh` = **플러그 하드웨어 누적**(DP17, 드리프트·다운타임 누락 없음 — 전력량 기준값)
- `today_kwh`/`total_kwh` = 소프트웨어 적분(보조). `heater_ok` = 가열실패 아님.

### `heater_energy.csv` (시간별 열모델 원시데이터, 오프라인 UA/C 피팅용)
```
hour,Wh,mean_Tin,mean_Tout,Tin_start,Tin_end,on_fraction
2026-11-01 23:00,1147.0,25.1,9.2,24.1,25.1,0.67
```

---

## 제어 로직 (`heater_control.py`, 매 `poll_sec`초)

1. `latest.json`에서 **계측용** 기준센서 온도(`t_in`=1층)·외기(`t_out`) 읽고 신선도 판정. 스케줄 처리 뒤 `mode`에서 **제어센서**를 유도해 **제어용** `t_ctl`·`ctl_stale`를 따로 구한다(취침=다락, 그 외=1층). 계측(전력량·열모델 CSV)은 항상 `t_in`(1층)을 써서 데이터 일관성을 지킨다.
2. **스케줄**:
   - **금요일 적응형 예열**: 금 `target_hour`에 `target_temp` 되도록, 외기 보고 **선행시간**을 계산해 미리 `comfort`로 전환. 선행시간 = `τ·ln((T_eq−T_in)/(T_eq−target))·margin`, `T_eq=T_out+P/UA` (상한 `max_lead_hours`).
   - **노쇼 복귀**: 예열(source=preheat)이 시작된 날 0시 + `noshow_hour`(=토 00:00) 이후에도 `난방` 명령이 없으면 → 동파. (요일 블록 밖에서 판정)
   - **안전 백스톱**: `comfort`/`sleep`+source=cmd가 `backstop_comfort_hours`(36h) 무신호 → 동파(재실모드 공통).
     - **36시간의 근거**(2026-11-06 정리): 시트 `재실기록`의 실제 체류가 20~26시간(2026-10-22~11-02, 3건)이라 최대 체류의 약 1.4배 여유를 두어 평소 체류 중에는 끊기지 않게 하면서, `동파`로 돌려놓는 걸 잊어도 난방이 무한정 이어지지 않게 막는다. 잊었을 때 추가 난방은 체류 종료 후 약 10~14 kWh 수준(추정: UA 47 W/K, 외기 5°C 가정). 금요일 20시 도착이면 일요일 08시에 만료되므로 그보다 오래 머물면 `난방`을 다시 실행(명령 시각부터 36시간을 다시 센다).
3. **실측 플러그 상태 읽기(자가보정)**: 매 주기 `status()`로 실제 relay/W/V/누적(DP17)을 읽어, 앱·수동·정전으로 어긋난 기록을 ≤60초 내 교정.
4. **히스테리시스**(제어센서 `t_ctl` 기준): `t_ctl < on` → ON, `t_ctl > off` → OFF, 밴드 내 → 유지. `ctl_stale`면 동파는 안전가동(ON)/그 외는 현상유지.
5. **계측(제어와 분리된 try/except — 여기서 예외가 나도 제어엔 영향 없음)**: 전력량 적분(dt 상한·재시작 리셋), 시간별 CSV, **가열실패 감지**(기대가열인데 `<fault_min_watt`가 `fault_grace_sec` 지속→`heater_ok=false` 로그), `heater_status.json` 기록(누적치는 여기에만 — `heater_state.json`은 명령이 read-modify-write 하므로 경합 회피).

---

### 센서 이중화 (1층 ↔ 다락)

실내 센서가 둘(내부1층·다락)이라 한쪽이 죽어도 다른 쪽으로 제어를 이어간다. 순수함수 `sensor_ok`·`update_delta`·`fuse_control`(테스트 `test_heater_logic.py`).

- **센서 방송 주기**: LYWSD03MMC 순정 펌웨어는 온·습도를 **약 10분에 한 번**, 배터리는 1시간에 한 번 방송한다. 여기에 게이트웨이 파일 갱신(최대 10분)과 비콘 누락 1회를 더하면 약 31분 → `stale_temp_min` 45분.
- **정상 판정**(`sensor_ok`): 값 있음 + `stale_temp_min` 이내 수신 + −30~60°C 범위. 게이트웨이가 센서별 수신시각을 쓰므로 **센서 단독 고장(배터리·전파)** 도 잡힌다.
- **차이 학습**(`update_delta`): 둘 다 정상일 때 `delta = 다락 − 1층`을 지수이동평균(`tau_min` 60분)으로 학습. 재시작해도 `heater_status.json`에서 이어간다. 두 값이 `disagree_c`(5°C) 넘게 어긋나면 학습을 멈춘다(고장값이 스며들지 않게).
  - 실측(2026-10-26, 11-01~02 시간평균): 난방 중 다락이 약 1.6~2.5°C, 난방 끈 밤엔 약 3.4~4.2°C 더 따뜻 → 초기값 `delta_init` 3.0.
- **제어온도 결정**(`fuse_control`, 출처는 로그·`heater_status.json`의 `ctl_src`):

| 상황 | 쓰는 온도 | 출처 |
|---|---|---|
| 둘 다 정상 | 제어센서 실측 | `primary` |
| 제어센서만 정상 | 제어센서 실측 | `primary-only` (다른 쪽 이상 경고) |
| 제어센서 고장 | 다른 센서 + delta (**동파는 −1.5°C 여유**) | `fallback` |
| 둘 다 정상인데 5°C↑ 어긋남 | 동파: 둘 중 **더 추운 추정** / 그 외: 제어센서 | `disagree-min` / `disagree` |
| 둘 다 고장 | 없음 → 동파 안전가동(ON), 그 외 현상유지 | `none` |

- 원칙: **동파모드에선 항상 더 춥게 보는 쪽(=더 일찍 켜는 쪽)으로 치우친다.** 다락은 1층(수관)보다 따뜻하므로 다락만으로 동파를 판정할 때 여유를 둔다.
- 예열 판단(`t_in`)도 1층이 죽으면 다락+delta 추정을 쓴다. 단, **전력량·열모델 CSV는 1층 실측만** 기록(추정값으로 피팅 데이터를 오염시키지 않음).
- 외기 센서도 같은 기준으로 판정해, 오래된 값이면 예열에 쓰지 않는다(0°C 가정).
- **다락 센서는 2026-11-04부터 다락에 고정.** 그 전엔 들고 다녀 시간별 이력에 한 시간 새 ~10°C 튀는 구간이 있다(10/21·22 등) — delta 분석·피팅 때 제외. 다시 들고 다니면 불일치 판정이 동파모드 히터를 쓸데없이 켤 수 있으니, 그땐 다락을 불일치 판정에서 빼야 한다.
- **난방 밴드 0.5°C(23/23.5)의 근거**(2026-11-04 모의: 가열 +3.5°C/h, 냉각 −1.4°C/h, 센서 ~10분 주기): 23/24는 실제 22.7~24.7(폭 2.0)·하루 32회 전환, 23/23.5는 22.7~24.2(폭 1.5)·43회·최소간격 11분. 센서가 ~10분마다만 갱신되므로 밴드를 좁혀도 전환 간격은 10분 밑으로 안 내려가고, 고정 기준 on/off라 출렁임이 커지지 않는다(샤워실의 바보 없음). 0.2 이하는 0.1°C 잡음에 반응하므로 비권장.
- 한계: 값이 한 숫자에 **멈춘 채 비콘은 계속 오는** 고장은 직접 못 잡는다(다른 센서와 5°C 어긋나야 잡힘).

### 데드맨 (fail-on) — Pi·공유기 고장 대비

Pi가 멈추면 플러그는 마지막 상태로 굳는다. 동파모드에선 대부분 **꺼짐**(외기 0°C면 가동률 ~10%)이라, 그대로면 Pi 고장 = 동파방지 정지. 공유기 고장도 같다(Pi가 플러그에 못 닿음).

- **방식**: 플러그 카운트다운(DP9)은 끝나면 현재 상태를 뒤집는다(2026-11-04 대전 집 플러그로 앱 시험: 꺼짐→1분 뒤 켜짐, 삭제·재설정 가능). 그래서 **꺼져 있는 동안 30분 카운트다운을 5분마다 다시 걸어 계속 미룬다.** Pi가 살아 있으면 안 터지고, Pi·공유기가 죽으면 **25~30분 뒤 플러그가 스스로 켜진다.** 히터 다이얼(최대)이 켜짐 고착 시 상한.
- **켤 때는 지운다**: 켜짐 상태에 카운트다운이 남으면 30분 뒤 꺼져 버리므로, 켜짐이면 0을 써서 지운다.
- 모든 모드에 적용(난방 중 Pi가 죽고 떠나는 경우까지). 앱에서 지우거나 플러그가 재부팅돼 0이 보고되면 즉시 다시 건다.
- **왜 30분**: Pi가 죽은 순간 실내가 3°C를 겨우 넘었어도, 외기 −19°C 냉각(~2.4°C/h)에서 약 1.8°C에 다시 켜진다. 짧아도 손해가 없다 — 30분 넘게 플러그에 못 닿으면 어차피 제어 불능이니 켜지는 게 맞다. 재부팅·업데이트는 몇 분.
- **잘못 켜진 대가**는 전기요금(월요일 고장→금요일 발견해도 ~1.5만 원), **잘못 꺼진 대가**는 배관 파열 → 동파방지는 켜짐 쪽으로 실패하게 한다.
- 순수함수 `deadman_action`(테스트 있음). 설정 `deadman`(`enabled`, `dp`, `sec`, `rearm_sec`). `heater_status.json`의 `deadman_armed`·`countdown_s`로 확인. 설정 실패는 30분마다 `⚠ 데드맨 설정 실패` 로그.
- 대전 집 플러그와 농막 플러그는 **같은 제품**(사용자 확인 2026-11-04) → 카운트다운 반전 동작 동일로 봄. 현장에선 `heater.log`의 "데드맨 작동"과 `countdown_s`(1500~1800)로 최종 확인. 필요하면 `plug_countdown_test.py`.
- 한계: 플러그 자체 고장·정전은 못 막는다(정전 복구 시엔 DP38 memory로 마지막 상태 → Pi 재기동 후 정상화).

### 히터 기계식 서모스탯 (하드웨어 과열 상한)

히터 본체에 **자체 기계식 서모스탯 다이얼**이 있다(2026-11-06 확인: 딸깍 컷, 전력 0W↔1740W로 검증). **눈금 숫자 없는 상대 다이얼.**

- **로컬 감지 주의**: 히터 **주변 공기**를 방 센서(1층)보다 **~2°C 높게** 느낀다. 그래서 다이얼을 낮게 두면 방이 목표에 닿기 전에 로컬 과열로 끊겨 **혼자 자가사이클**하고 소프트웨어 제어를 덮어쓴다 → **다이얼은 주제어로 쓰지 않는다.**
- **용도 = 과열 천장 failsafe**: 다이얼을 **높게**(평소 작동 24°C보다 위, 목표 상한 ~28°C) 두면 정상 운전엔 간섭 0, **Pi 보드 사망 → 플러그 ON 고착** 시에만 **방을 상한에서 컷**해 40~50°C 폭주를 막는다(데드맨이 과열 쪽으로 실패시키는 것의 하드웨어 상한).
- **교정법(눈금 없음 대응)**: **방이 원하는 상한온도일 때 다이얼을 천천히 내려 딸깍(컷) 지점을 찾아 그대로 둔다.** 그 순간의 실제 방온도로 맞추므로 +2°C 로컬오프셋이 자동 보정된다. 한낮 일사로 방이 자연히 더울 때가 교정 기회.
- 현재: 23°C 컷 지점 점표시, 다이얼 임시로 중간(23 이상); 한낮 교정으로 ~28°C 상한 확정 예정.
- **사례 — 2026-11-07 새벽, 다이얼이 낮아 히터가 자가사이클**(위 "주제어로 쓰지 않는다"의 실제 발생):
  - 증상: 취침 모드(다락 20/21°C)에서 03:32부터 플러그는 ON인데 **다락이 19.5°C에서 약 3시간 정체**. `heater_status.json`에 `relay: true, watt: 0.0`이 찍혔다.
  - 측정(`heater_probe.py`, 06:24~06:28, 방 1층 약 15.7°C): **가열 비율 51%, 평균 901 W**(가열 중 1,751 W), 약 **1분 ON / 1분 OFF** 반복. 소프트웨어 전력량 적분으로 본 03:32 이후 평균 가동도 약 68%였다. 같은 날 **다이얼을 최대로 돌린 뒤 3분 측정은 100%, 1,788 W**, 전환 0회.
  - 원인 판단: 다이얼 설정이 낮아(임시 중간) 히터가 **로컬 감지 온도로 끊었다 켰다** 함 → 실효 출력이 절반(약 0.9 kW)이 되어 외기 0~1°C의 건물 열손실(약 0.6~0.9 kW)과 비겼다. 11/6 저녁(18:51~20:19)에는 같은 설정에서 끊김이 없었으므로(가동 100%, 전력 1,721~1,748 W) 그 뒤 다이얼이 조정되었을 가능성이 있다(미확인).
  - **놓친 이유**: 가열 실패 경고는 **0 W가 5분 연속**(`fault_grace_sec`)이어야 뜬다. 1분 간격 개폐는 평균 출력만 낮출 뿐 경고가 없다. `히터점검`(5초)도 가열 구간에 걸리면 통과한다.
  - 추정(미검증): 히터가 **메자닌 아래 구석**에 있어 더운 공기가 정체하면 히터 주변이 방(1층 센서)보다 **+2°C보다 훨씬 높게** 느껴질 수 있다.
  - **운영 규칙**: 교정 전에는 다이얼을 **최대**로 두고 표시를 해 둔다. 다이얼을 만진 뒤에는 **방이 목표보다 낮을 때**(예: 방 < 목표−3°C, 릴레이 ON) `heater_probe.py`를 3분 돌려 **가열 비율 ≥ 97%** 인지 확인한다(판정 "서모스탯 개입 없음"). 97% 미만이면 다이얼을 더 올리거나 히터 위치·통풍구를 점검한다.
  ```bash
  ~/tuya-venv/bin/python ~/smart-cabin/heater_probe.py            # 180초, 5초 간격
  ~/tuya-venv/bin/python ~/smart-cabin/heater_probe.py --secs 300 --every 3
  ```
  - 보강 계획: [TODO.md](TODO.md) 6번(평균 전력 저하 경고, 히터점검 강화).

## 안전 계층 (defense in depth) — 똑똑한 소프트웨어 + 튼튼한 하드웨어

제어는 **역할이 다른 3층**으로 겹쳐, 서로의 약점을 덮는다. 소프트웨어는 똑똑하지만 Pi·전원에 의존해 죽을 수 있고, 하드웨어 failsafe는 멍청하지만 안 죽는다 → **똑똑함(평소) + 안 죽음(최후)** 을 둘 다 얻는다.

| 계층 | 성격 | 역할 | 약점 |
|---|---|---|---|
| **소프트웨어**(heater_control) | 똑똑함 | 평소 제어 — 모드(동파/난방/취침), 다중센서+이중화, 적응형 예열·예보, 효율 최적화, 로그·고장감지 | Pi·네트워크·전원 의존(죽을 수 있음) |
| **데드맨**(플러그 DP9) | 멍청·튼튼 | **동파 바닥 failsafe** — Pi 죽어 플러그가 꺼진 채 굳으면 ≤30분 뒤 스스로 ON | 플러그 자체 고장·정전엔 무력 |
| **히터 서모스탯**(기계식 다이얼) | 멍청·튼튼 | **과열 천장 failsafe** — Pi 죽어 플러그 ON 고착 시 방을 상한에서 컷(폭주 방지) | 단일 설정·로컬감지(정밀 제어 불가) |

**상호 보완의 핵심**:
- 기계식 서모스탯만으로도 **동파는 막을 수 있다**(다이얼을 ~5°C로 낮게 두면 됨). 하지만 모드 전환·예측·효율·가시성이 없어 **똑똑하지 못하다**(비면 낭비, 올 땐 추움, 도는지 모름). → 그래서 **평소 제어는 소프트웨어**가 맡는다.
- 소프트웨어는 똑똑하지만 Pi가 죽으면 무력 → 그 순간 **데드맨(바닥)·서모스탯(천장)** 이 받친다.
- 그래서 서모스탯은 평소 **높게(과열 천장)** 둔다. **Pi가 완전히 죽어 못 고치는 비상시**엔 다이얼을 **낮게(~5°C) 내려 "단독 동파방지 전용"** 으로 전환할 수 있다 — 똑똑함은 잃지만 배관은 지키는 최후의 수동 fallback.
- 못 막는 공통 구멍: **정전(전기 자체 없음)** 과 **무인 중 고장경보 부재**(→ LTE 상시회선·텔레그램으로 해결). 정전은 선제 동파 밴드 상향(열질량 버팀시간↑)으로 완화.

## 명령 · 별칭 (Pi SSH 셸)

`~/.bashrc`에 `[ -f ~/smart-cabin/heater_aliases.sh ] && source ~/smart-cabin/heater_aliases.sh`.

| 별칭 | 동작 |
|---|---|
| `난방` / `난방 25` / `난방 25 27` | comfort 모드(1층 기준). 기본(23/23.5) / ON25·OFF25+밴드(0.5) / ON25·OFF27 |
| `동파` / `동파 7` | frost 모드(1층 기준). 기본(3/5) / ON7·OFF7+밴드 |
| `취침` / `취침 19` / `취침 19 20` | **다락 센서** 기준. 기본(22/23) / ON19·OFF19+밴드 / ON19·OFF20. 다락에서 잘 때. |
| `도착 16:00` / `도착 내일 07:00` / `도착 2026-11-14 20:00 24` / `도착 11-20 19:00` / `도착 11월 20일 19:00` / `도착 취소` | 도착 예약: (현재 1층 온도, 지금~도착 사이 예보 최저 외기, 인식된 히터 단 W)로 선행시간을 **매분 역산**해 그 시각에 난방 시작. 도착 후 `난방`이면 예약 정리, `arrival_noshow_hours`(3h) 내 명령 없으면 동파 복귀 |
| `히터점검` (`heater-check`) | 자가점검: 플러그 5초 켜 전력 측정 → PASS(≥500W)/FAIL(<100W)/WARN |
| `heater-state` | 현재 모드·임계값(`heater_state.json`) |
| `heater-status` | 계측 스냅샷(`heater_status.json`) |
| `heater-log` | 실시간 로그(`tail -f`) |

> 명령 반영은 최대 `poll_sec`(기본 60초). 별칭은 시스템 `python3`로 `heater_cmd.py`(stdlib만) 실행, `히터점검`은 tinytuya가 필요해 **venv** `~/tuya-venv/bin/python`로 실행.
> **운용**: 도착 `난방`, 떠남 `동파`. 금요일 예열은 자동(도착하면 `난방`으로 확정, 안 오면 자동 동파복귀).
> **구글 시트에서도 같은 명령**(Code.gs v9): 시트 `명령` 탭 A열에 `도착 내일 16:00`·`난방`·`동파`·`취침`·`상태`·`점검`을 적으면 Pi의 cron(`heater/sheet_cmd_poll.py`, 매분)이 `mode:cmd_pull`로 가져가 `heater_cmd.py`로 실행하고 `mode:cmd_ack`로 B 상태·C 처리시각·D 결과(명령 출력 + 현재 상태 한 줄)를 채운다. `onEdit`가 E 입력시각을 찍고, 입력 후 12시간이 지나도록 Pi가 못 받은 행은 실행하지 않고 `만료`로 표시한다(오프라인 보호). 첫 토큰만 허용 목록과 대조하므로 임의 명령 실행은 불가. 로그 `sheet_cmd.log`.
>
> **연결 지속형(12-23)**: `systemd/sheet-cmd.service`(`sheet_cmd_poll.py --daemon`)가 구글(script.google.com·googleusercontent) HTTPS 연결을 열어 둔 채 **5분마다** 확인한다(연결 재사용이면 한 번에 수 KB). 5분 쉬는 사이 구글이 연결을 닫아 버리면 **10분 간격으로 1시간** 돌다가 다시 5분을 시험한다. 재실+Wi-Fi 동글이면 2분. 데몬이 살아 있으면(`sheet_cmd_daemon.json` 하트비트) cron은 쉬고, 데몬이 죽으면 cron 매시 7분으로 돌아간다. `git pull`로 파일이 바뀌면 데몬이 스스로 끝나고 systemd가 새 코드로 다시 띄운다. 재사용 통계: `sheet_cmd_daemon.json`의 `opened`·`reused`.
> 설치(한 번): `sudo cp ~/smart-cabin/systemd/sheet-cmd.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now sheet-cmd`
> **캘린더 연동**(Code.gs v10): 구글 기본 캘린더에 제목 `동지집 도착, 희망온도 24도` 일정을 만들면, Pi의 `cmd_pull` 때(10분마다 검사) 시작 시각으로 `도착 YYYY-MM-DD HH:MM 24`가 `명령` 탭에 자동 기입(F 출처=캘린더)돼 평소처럼 실행된다. 종일 일정은 19:00, 온도 표기가 없으면 23.5°C. 일정 시각을 옮기면 새 명령으로 교체, 일정을 지우면 마지막 도착 명령이 캘린더 출처일 때만 `도착 취소`(직접 쓴 도착은 보존). 시작이 지나도 3h 동안은 유지(노쇼 창과 일치). 상수 `CAL_KEYWORD`·`CAL_DEFAULT_HHMM`·`CAL_DEFAULT_TEMP`.
> **예열에 보조 히터 포함**(2026-11-20, `preheat_power`): 도착 예열 선행시간을 메인 단 W에 보조 히터 W(`aux.watts`, 기본 470)를 더해 계산한다(보조 플러그가 15분 안에 응답했을 때만, `aux.preheat_boost:false`로 끔). 무인 예열은 시끄러워도 되므로 함께 돌려 예열을 짧게 → 덜 일찍 시작해 데우는 동안 새는 열이 준다. 11-20 조건(1층 8.8°C, 예보 −3°C, 23.5°C 목표)에서 선행 9.6h → 6.0h. **보조 자가 점검**(`aux_control.selftest_due`): 도착 예약 12시간 전부터(예열 전·무인·수동 끄기 아님) 예약마다 한 번 보조를 20초 켜서 전력을 잰다 → 100 W 미만이면 `heat_ok=false`(텔레그램 알림), 메인 제어기는 보조를 빼고 계산(본체 스위치만 꺼 두고 떠난 경우). 켜진 동안의 실측도 반영.
> **열모델 재보정**(2026-11-20, 시트 `농막_시간요약`): 식은 집을 데울 때는 히터 열의 일부가 벽·가구로 들어가 공기가 느리게 오른다 — 11-20 예열(1층 8.8→19.0°C/6h, 바닥외부 0~1.8°C, 1.82 kW)에 맞춰 `heat_eff` 0.62(유효 출력 비율)·`heat_tau_hours` 6.3h, 안전 여유 `margin` 1.25→1.1. 밤 식는 시정수는 10번 측정 중앙값 12h(`tau_hours`, 이전 9.16). 결과: 바깥 0°C 근처·실내 9°C에서 메인만으론 10h 안에 23.5°C 불가(최대 선행), 보조 포함 약 8h. 예열 한 번으로 맞춘 값이라 다음 예열들로 다시 확인.
> **2노드 예열 모델 — 그림자 운영**(2026-11-22, `preheat_lead_hours2`, 연구 `docs/THERMAL_MODEL.ko.md` §11): 1노드(`heat_eff` 0.62)는 바깥 0°C 아래면 "도달 불가"로 보고 12h 상한을 써서, 11-21 아침(실제 2h)·11-22 새벽(실제 6.5h, 보조 켬)에 12h 전부터 데웠다. 2노드는 공기(+가까운 표면) 0.31 kWh/K ↔ 가구·내장재 0.36 kWh/K(결합 175 W/K), 손실 48+10 W/K. 가구 온도는 1층 실측으로 매분 추정(`mass_step`, `heater_status.json t_mass`)하고, 메인+보조(목표−1 아래 켬·−0.3 끔)를 켰을 때 목표에 닿는 시간을 시뮬레이션해 × `two_node.margin` 1.3 × 학습 계수. `preheat.model`: `1node`(기존) / `shadow`(결정은 1노드, 2노드 선행은 `arrival_lead2_h`·예열 기록 `preheat_hist`에 남김 — **현재값**) / `2node`(2노드가 결정). 도착 예약 답장에 "(비교) 2노드 모델이면 …" 줄이 붙는다.
> **2노드로 결정 전환**(2026-11-22 오후): `preheat.model` `"2node"`. 보조 477W를 넣어 재피팅(Ca 0.32·Cm 0.37 kWh/K, Hao 45·Ham 192·Hmo 16 W/K), `two_node.margin` 1.1, 학습 계수는 2노드 전용 `preheat_k2`. 보조 예열 보강은 **목표까지** 켬(`aux.boost_off_gap_c` 0.0, 이전 목표−0.3 — 영하에서 마지막 0.3°C가 몇 시간 걸림). 보조 '가열 안 됨'은 24시간만 믿고(그 뒤 다시 포함), 자가 점검은 도착 14시간 전부터(최대 선행 12h와 안 겹치게). 보조를 빼고 계산하면 로그 "⚠ 도착 예열 계산에서 보조 히터 제외". 자세히 `docs/THERMAL_MODEL.ko.md` §11-1.
> **실내 예측 기록장**(2026-11-25, `heater/predict_log.py`): 매일 18:05 2노드로 내일 07시 1층 온도·밤 최저(히터 없이)·동파 히터 켜짐과 kWh·도착 예열 예고를 `predict_log.jsonl`에 남기고, 09:10 실측과 비교해 시트 `농막_실내예측검증`으로 보낸다(Code.gs v17). 12-23부터 사람이 읽는 `농막_예측성적표` 탭과, 실측 바깥 기온으로 다시 계산한 값(틀린 게 예보 탓인지 모델 탓인지)도 남긴다(Code.gs v19). 결정에는 쓰지 않는 기록용. 바깥 보정 `OUTDOOR_OFFSET` 0.8°C는 기록이 쌓이면 다시 맞춘다. 자세히 `docs/THERMAL_MODEL.ko.md` §11-3.
> **떠날 때 물 동파 점검**(2026-11-19, `heater/depart_check.py`): `동파` 명령 때 앞으로 7일 예보 최저(단기 `forecast.json` + 중기 `mid_forecast.json`, 후자는 `weather/kma_sync.py`가 중기 발표마다 저장)가 2°C 이하이면 답장(텔레그램·시트·셸)에 "P트랩 마개 풀기(배수구 막기) · 급수 잠그고 물 빼기 · 변기 물탱크 비우기"를 붙인다. 직전 모드가 난방·취침(=머물다 떠나는 중)이면 Home Mini로도 말한다. 실내는 히터가 지키지만 바닥 밑 배관은 바깥과 같기 때문. 설정(선택) `heater_config.json` `"depart_check": {"tmin": 2, "days": 7, "items": [...], "voice": true}`. 문자 답장은 40자로 잘려 첫 줄만 간다. 시험: `python3 heater/depart_check.py`.
> **취침**: 다락에서 잘 때 `취침`. 다락 센서로 제어하므로 열성층화(위가 2~3°C 더움)를 보정해 **잘 때 과열을 막는다**. 아침에 `난방`/`동파`로 되돌리거나, 깜빡해도 36h 백스톱이 동파로 복귀시킨다. 다락 센서가 죽으면 1층+학습차로 대신한다(위 "센서 이중화").

---

## Tuya 플러그 (로컬 제어)

- 제어: `~/tuya-venv`(venv)의 **tinytuya**, `OutletDevice`, 프로토콜 **v3.5**. 기기정보는 `tuya_keys.json`(비밀):
  ```json
  [{"name":"Main heater","id":"<device id>","key":"<local key>","ip":"10.42.0.185","version":3.5,"mac":"e4:ae:e4:fa:ee:bd"}]
  ```
- **DP맵**: `1`=스위치, `17`=누적전력(0.01kWh), `18`=전류(mA), `19`=전력(0.1W), `20`=전압(0.1V), `38`=정전복구(`memory`), `39`=표시등, `9`=카운트다운(초, 끝나면 **현재 상태 반전** — 데드맨에 사용).
- **WiFi 바꾸면 재페어링 필요** → **로컬키가 바뀐다**. 재페어링은 **아이패드(같은 Smart Life 계정)** 로 — 폰은 핫스팟 유지해야 함(폰이 Ryufarm에 붙으면 SSH·터널 끊김, 단일 라디오).
- **로컬키 재추출**(repo 밖 폴더에서 — 출력에 키가 들어감):
  ```bash
  mkdir -p ~/tuya-wizard && cd ~/tuya-wizard && ~/tuya-venv/bin/python -m tinytuya wizard
  #  API Key: <Access ID>  / API Secret: <iot.tuya.com 프로젝트 Access Secret>
  #  Device ID: 앱 기기정보의 현재 id  / Region: us (Western America)
  # → devices.json 에서 MAC e4:ae:e4:fa:ee:bd 로 매칭해 key 를 tuya_keys.json 에 반영(id·ip 유지됨)
  ```
  (Tuya IoT 프로젝트는 **삭제 금지** — 재추출에 필요.)

---

## 테스트

판단 로직(`schedule_step`·`decide_relay`·`control_sensor`·`preheat_lead_hours`)은 순수 함수라 Pi·플러그 없이 검증된다: `python3 -m unittest -v test_heater_logic`. 코드 수정 후 재배포 전에 실행.

---

## 배포 · 운영

```bash
# 설치(최초 1회, sudo)
sudo cp ~/smart-cabin/heater-control.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now heater-control

# 코드 수정 후 재배포(비밀번호 없이)
~/tuya-venv/bin/python -m py_compile heater_control.py   # 먼저 문법검증(크래시 루프 방지)
pkill -f '[h]eater_control.py'                            # systemd가 10초 뒤 자동 재시작
systemctl is-active heater-control
```
- venv로 실행(service `ExecStart=/home/ryuch/tuya-venv/bin/python …`). `After/Wants=farmhut-gateway`.
- `pkill -f '[h]eater_control.py'`의 대괄호는 **자기 명령줄 자기매칭 방지**(안 하면 원격 셸까지 죽음).

### 버팔로 관리페이지 접근(유선 터널)
관리IP `192.168.11.100`은 **무선에선 안 닿고 유선(Pi eth0)에서만** 접근된다. 로그인=HTTP 기본인증 **`root`/빈 비번**.
```bash
# Pi
sudo ip addr add 192.168.11.3/24 dev eth0     # 임시(재부팅 시 소멸)
# 노트북
ssh -N -L 8080:192.168.11.100:80 ryuch@<pi>   # → 브라우저 http://localhost:8080
```

---

## 보안

- **커밋 금지**: 로컬키(`tuya_keys.json`)·WiFi 비번·Tuya Access Secret·GitHub PAT. `*_keys.json`은 gitignore.
- 런타임 생성물(`heater_state.json`·`heater_status.json`·`heater_energy.csv`·`heater.log`)도 gitignore.
- Claude/자동화는 비밀번호를 입력란에 넣지 않음 — 사용자가 직접(SSH/sudo/WiFi/GitHub 인증).

---

## 알려진 제약 / 향후

- **무인기간 Pi 인터넷 없음**(폰 핫스팟이 떠남) → 고장경보·전력량이 **농막 밖으로 못 나감**(로컬 로그·파일에만 축적). → **해결**: LTE 상시회선 후 시트(`농막_시간요약`, Code.gs v13)·텔레그램 경보로 노출.
- 겨우내 `heater_energy.csv`·`heater_status.json`에 데이터가 쌓임 → LTE로 원격 수집해 **UA·C 피팅**(→ 2노드 모델, THERMAL_MODEL §10·§11)으로 예열 정확도 개선 예정(현재 `ua_w_per_k=47`는 추정치).
- 히터 자체 다이얼은 **교정 전 임시로 최대**, 교정 후엔 과열 천장(→ 「히터 기계식 서모스탯」). 다이얼이 낮으면 히터가 **자가사이클**해 소프트웨어 제어를 덮어쓰니(2026-11-07 사례), 다이얼을 만진 뒤엔 `heater_probe.py`로 확인. 자가점검이 FAIL이면 히터 스위치·다이얼·**콘센트 접점** 확인.
- **기상청 예보로 예열·동파 모드 개선**(LTE 상시회선으로 예보 자동 수집 중) — 계획과 설계 원칙은 [TODO.md](TODO.md) 1번 참조. 예보는 보수적인 방향으로만 쓰고 기존 안전장치는 유지한다.

## 열설계 근거

농막 **UA≈47 W/K** → 5°C 유지에 외기 −10°C서 ~700W, −15°C서 ~940W. 실측 강난방 ~1740W면 유지 여유 + 빠른 회복. 약난방(~900W)은 외기 −14°C 밑에서 동파(5°C) 유지 실패·외기 4°C 밑에서 23°C 도달 불가 → **강 유지 권장**.

### 수동 우선 시간 (2026-11-13, `manual_decide`)

사람이 플러그 버튼·앱으로 켜거나 끄면 제어기가 그 뜻을 **2시간(`manual_override.hold_min`) 존중**한다. 전에는 온도가 띠 밖이면 1분 안에 되돌렸다.

- **감지**: Pi 명령은 즉시 `heater_state.json`의 `relay`에 반영된다. 그래서 다음 상태 읽기에서 실제 플러그 상태가 `relay`와 다르면 바깥(버튼·앱·정전복구)이 바꾼 것으로 본다. 플러그 종류와 무관(투야·Shelly 모두). 제어기 시작 후 첫 읽기는 제외한다(Pi가 꺼진 동안 가드·데드맨이 바꾼 것을 오인하지 않게).
- **예외(안전 우선)**: 실내가 동파 기준(`frost.on`, 3 °C) 이하인데 수동 끔이면 → 켜고 수동 해제. 동파 모드에서 온도를 모를 때 수동 끔이면 → 켬. 수동 켬이 `max_temp`(27 °C)에 닿으면 → 끄고 해제.
- **해제**: 2시간이 지나거나, 그 뒤 `난방`·`동파`·`취침`·`도착` 명령을 내리면(명령이 더 나중의 뜻).
- **표시**: `heater.log`에 "수동 조작 감지 / 수동 우선 종료 / 시간 끝", `heater_status.json`의 `manual: {state, left_min}`.
- 설정: `"manual_override": {"enabled": true, "hold_min": 120, "max_temp": 27}`. 테스트 `ManualOverride` 11개.
- 플러그 내장 가드는 바꾸지 않았다. Pi가 살아 있으면 가드는 손대지 않고, Pi가 죽었을 때는 동파 띠(3~5 °C) 밖에서만 움직이므로 버튼 조작을 오래 뒤집지 않는다.
- 참고(11-13 실측): 손으로 바꾸면 Shelly의 `toggle_after` 예약이 취소된다. Pi가 살아 있으면 5분마다 다시 걸지만, Pi가 죽은 뒤의 버튼 조작은 데드맨을 없앤다 → 하트비트 가드가 필요한 이유.

## Shelly 플러그로 교체 (2026-11-12, `heater/shelly_plug.py`)

투야 대신 Shelly Gen2/Gen3 플러그(Plug M Gen3 등)를 쓸 수 있다. 제어 로직은 그대로이고 장치만 바뀐다.

- **드라이버**: `shelly_plug.py`는 tinytuya.OutletDevice 흉내다. 켜기·끄기, 상태(dps 1/17/19/20/9, 투야와 같은 단위), `set_value(9, 초)` 데드맨을 지원한다.
  통신은 LAN HTTP JSON-RPC(`/rpc`)라 클라우드나 로컬 키가 필요 없다. 비밀번호를 걸었으면 SHA-256 Digest로 자동 처리된다.
- **데드맨**: 꺼짐이면 `Switch.Set{on:false, toggle_after:1800}`을 5분마다 다시 보내 미룬다. 켜짐이면 `toggle_after` 없이 Set을 보내 해제한다. 남은 초는 `timer_started_at + timer_duration − sys.unixtime`로 계산하고, 플러그가 시각을 모르면(NTP 없음) "보고 없음"으로 처리해 Pi 쪽 경과시간으로 연장한다.
- **⚠ 교체 전 확인(문서에 없는 동작)**: 빈 플러그나 전등으로 `python3 heater/shelly_check.py --ip <IP> --timer-test`를 실행한다. A 타이머 생김, B 재전송 시 연장, C 해제, D 시간이 다 되면 스스로 켜짐이 모두 ✅여야 한다.
- **Shelly 앱 설정**: Matter 끔(스크립트를 쓰려면), 정전 뒤 상태 `initial_state=on`(fail-on), `power_limit` 약 2000W, 고정 IP.
- **전환**: `tuya_keys.json`(gitignore)의 "Main heater" 항목을 `{"name":"Main heater","type":"shelly","ip":"<IP>","password":""}`로 바꾸고 `sudo systemctl restart heater-control`을 실행한다. 되돌리려면 투야 항목을 복원한다.
  `heater.log` 시작 줄에 `Shelly`가 보이고, 꺼짐 동안 `countdown_s`가 1500~1800 사이를 오가면 정상이다.
- `heater_selftest.py`, `heater_probe.py`, `plug_countdown_test.py`는 아직 투야 전용이다(Shelly 점검은 `shelly_check.py`).

### 플러그 내장 동파 가드 (2026-11-13, `heater/shelly_frost_guard.js`, 시험 모드)

> 기능 조사·실측·설치·교훈을 한곳에 모은 독립 문서: [docs/SHELLY_PLUG.ko.md](docs/SHELLY_PLUG.ko.md). 아래는 요약.

Pi와 독립된 마지막 안전망을 플러그 안의 스크립트로 둔다. 사용자 설계: "Pi가 카운터를 늘리지 않으면 죽었다고 보고, Qingping 온도로 동파 방지".

- **동작**: 30초마다 판단한다.
  1. Pi 하트비트가 10분 안에 있으면 아무것도 안 한다(Pi가 제어).
  2. 하트비트가 없고 Qingping 온도가 30분 안에 있으면 3 °C 미만 켬, 5 °C 초과 끔.
  3. 둘 다 없으면 켠다(히터 기계식 서모스탯이 과열을 막음).
- **입력**: Qingping CGP22C BLE 광고(서비스데이터 0xFDCD, TLV 0x01 온습도, 0x13 CO₂, 암호화 없음). 광고는 업로드 주기(10분)마다라 동파 판단에 충분하다. pvvx 센서는 Mi 암호화라 플러그 스크립트가 못 읽는다.
- **하트비트**: Pi가 매분 `GET http://<플러그>/script/1/hb`. 메모리에만 기록해 플래시 마모가 없다. 상태는 `GET /script/1/status`.
- **설치**: `BLE.SetConfig{enable:true}` → `Script.Create` → `Script.PutCode`(주석 없는 ASCII, 900바이트씩 append) → `Script.SetConfig{enable:true}`(부팅 자동 시작) → `Script.Start`. 한글이 섞이면 PutCode가 "bad argument 'code'"로 거절한다.
- **시험(11-13, 집)**: Plug M Gen3 fw 1.8.99(Matter 켜진 채로도 동작), 스크립트 메모리 약 2 KB/여유 23 KB. Qingping 22.7 °C·CO₂ 1,161 ppm 수신(RSSI −59), 하트비트 1회 뒤 10분이 지나자 `frost` 모드로 넘어가 `DRY OFF t=22.7` 판단. `ACT:false`라 실제 스위치는 그대로.
- **남은 일(농막)**: 히터에 연결, 농막 Wi-Fi 재등록, `heater_control`이 매분 hb 호출, `ACT:true`, Pi를 일부러 멈춰 10분 뒤 인계되는지 현장 시험. 하트비트 가드가 확인되면 `toggle_after` 데드맨(무조건 켬)은 예비로 남기거나 끈다. 둘을 함께 둬도 충돌하지 않는다(타이머가 켜면 가드가 온도로 다시 판단).

#### 가드 v2: 1층·바닥외부 pvvx + 외기 예측 (2026-11-13)

- **센서**: Qingping(평문) + pvvx 1층·바닥외부(Mi 암호화, 아래 해독기를 가드에 내장). 실내 온도는 살아 있는 실내 센서(1층, Qingping) 중 **낮은 값**.
- **외기 예측**: 외기가 있으면 1시간 뒤 실내를 뉴턴 냉각으로 예측한다. `T_pred = T_out + (T_in − T_out)·exp(−60/550)`(τ 550분 ≈ 9.2시간, 열모델 학습 전 잠정값). `T_in < 3` 또는 `T_pred < 3`이면 켬, `T_in > 5`이고 `T_pred ≥ 3`이면 끔. 예) 1층 4 °C·외기 −10 °C → 예측 2.6 °C라 **3 °C가 되기 전에 미리 켬**. 1층 6 °C·외기 −10 °C → 예측 4.3 °C라 끔.
- **센서 빠짐**: 실내 없음·외기만 → 외기 < 5 °C면 켬, 아니면 끔. 전부 없음 → 켬.
- **기상청 예보(플러그가 직접)**: 1시간마다 초단기예보를 부른다(`pageNo=5&numOfRows=6` → 기온 T1H 6시간만, 약 1 KB, 0.8초). 인증키는 플러그 KVS `kma_key`에만(사용자가 브라우저로 `KVS.Set`), 응답·상태에 키를 싣지 않는다. 외기 = min(바닥외부 센서, 6시간 예보 최저), 센서가 없으면 예보만. 3시간 넘은 예보는 버린다. 해외 서버(구글 등)에서는 기상청 허브가 잘 응답하지 않아 국내에 있는 플러그가 부르는 구조다. 11-13 집에서 예보 8→15 °C 수신, 센서 없이 `out-only` 판단 확인. 시나리오 시험 13개 OK.
- **키**: bindkey는 플러그 KVS(`mbkey_floor1`, `mbkey_out`)에만. `python3 heater/shelly_guard_setup.py <IP>`가 Pi의 `sensor_keys.json`에서 읽어 넣고(출력 안 함) 스크립트를 올린다. `--act` 실제 동작, `--status` 상태.
- **검증**: `python3 heater/test_shelly_frost_guard.py <IP>` — 임시 스크립트에 시험 키 프레임을 주입해 10개 시나리오(예측 켬/끔, 띠 안 유지, Qingping 낮은 값, 외기만, 센서 없음, 변조 프레임 무시) 확인. 11-13 전부 OK.

#### pvvx(Mi 암호화) 직접 해독 (2026-11-13, `heater/shelly_mibeacon.js`)

- Gen3 펌웨어 1.6.0+의 `AES.encrypt(buf, key, {mode:"ECB"})`가 FIPS-197 시험값과 일치한다. 펌웨어에 CCM 모드는 없어서, ECB로 AES-CCM(태그 4, 논스 12, L=3, AAD 0x11)을 조립했다. 논스 배치는 `gateway/passive_gateway.py`의 `decrypt_mibeacon`과 같다.
- 메시지가 16바이트 이하라 블록 3~4번 계산이면 끝난다. 태그를 검증하므로 변조·틀린 키는 `null`.
- 검증: `python3 heater/test_shelly_mibeacon.py <플러그IP>` — 무작위 시험 키로 만든 프레임 4종(온도 −12.3, 습도, 배터리, 온습도 0x100D)과 변조 프레임을 플러그에서 해독해 비교하고, 임시 스크립트를 지운다(11-13 전부 OK).
- 쓸모: pvvx 센서를 지금 설정(Mi 암호화) 그대로 두고 플러그 가드가 직접 읽는다. bindkey는 저장소에 넣지 말고 플러그 KVS에만 둔다(`KVS.Set`). 가드 통합은 농막에서.
- ⚠ **운영 중인 스크립트에서 `Script.Eval`로 실험하지 말 것.** 잡히지 않은 예외 한 번에 스크립트가 멈추고 저절로 다시 켜지지 않는다(11-13 가드가 이렇게 멈춤). 운영 시에는 Pi가 `Script.GetStatus`의 `running`을 감시해 멈추면 `Script.Start` 하고 경보를 보낸다.

### Shelly를 Google Home에 연결하기 (2026-11-13 집에서 시도)

**클라우드 연동 방식 (권장, 허브 불필요)**
1. Shelly 웹 화면에서 **Cloud가 켜져 있는지** 확인한다. 위쪽 구름 아이콘에 화살표가 보여야 한다.
2. **Shelly Smart Control 앱 → 해당 플러그 → 설정 → Voice assistants(Alexa & Google Home) → 켜기.**
   ⚠ 이 단계를 빠뜨리면 Google Home에서 Shelly를 연결해도 "등록할 기기가 없음"이 나온다. 메뉴 이름은 앱 버전마다 다를 수 있다. 계정 설정의 Integrations에 있을 수도 있다.
3. Google Home 앱 → ➕ → 기기 → **Works with Google Home** → 검색창에 `Shelly` 입력 → 지금 쓰는 앱과 같은 이름(Shelly Smart Control)을 골라 로그인한다.
4. 이미 연결했는데 기기가 안 보이면 **연결 해제 후 다시 연결**하거나, 스피커에 "기기 동기화해 줘"라고 말한다.

**Matter 방식 (보류)**
- Google Home에서 "Matter-enabled device"를 고르면 Home Mini(H0A)가 허브 목록에 있는데도 "허브가 필요하다"고 나왔다(원인 미확인).
  후보 원인: 스피커가 다른 집(Home)이나 다른 계정 소유, 스피커 펌웨어가 오래됨, 지역 제한.
- **Shelly에서 Matter를 켜면 스크립트를 못 쓴다**(`shelly_frost_guard.js` 정지). 그래서 Matter는 쓰지 않는다.

**주의**
- **히터용 Shelly는 Google Home에 연결하지 않는다.** 음성으로 켜고 끄면 Pi 제어가 되돌리고, 데드맨 타이머(toggle_after)와 꼬일 수 있다. 전등 같은 다른 용도에만 연결한다.
- 구글 연동은 Shelly 클라우드를 거친다. Pi의 로컬 HTTP 제어와는 무관하다.
