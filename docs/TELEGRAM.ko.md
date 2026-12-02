# Pi ↔ 텔레그램 (송신·수신)

| 파일 | 역할 | 서비스 |
|---|---|---|
| `notify/telegram_notify.py` | **송신기**: 메시지 보내기(오프라인 큐·중복 억제) | (라이브러리·CLI) |
| `notify/telegram_bot.py` | **수신기**: @ryucheol 이 보낸 명령을 실행하고 답장 | `telegram-bot` |
| `notify/cabin_watch.py` | 자동 경보: 과열·히터 오류·동파 위험 → 송신기 | `cabin-watch` |
| `notify/power_watch.py` | Pi 전원 저전압(4~6초짜리도) 기록 `power_log.csv` + 알림(30분에 한 번, 그사이 횟수 합산). 설치: `sudo cp systemd/power-watch.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now power-watch` · 확인 `python3 notify/power_watch.py --test` | `power-watch` |

표준 라이브러리만 쓰므로 설치할 패키지가 없다.

## 1. 동작 원칙
- **알림 때문에 다른 프로그램이 멈추지 않는다.** `send()`는 어떤 경우에도 예외를 던지지 않고 성공 여부(True/False)만 돌려준다.
- **오프라인이면 큐에 보관.** 전송에 실패하면 `~/smart-cabin/telegram_queue.jsonl`에 넣었다가, 다음 `send()` 때 또는 인터넷이 붙을 때(디스패처) 순서대로 보낸다. 늦게 간 메시지에는 `[지연 11/11 19:57]`처럼 원래 시각이 붙는다. 3일 넘은 메시지와 200건 넘는 오래된 메시지는 버린다.
- **같은 경보 반복 억제.** `key`와 `min_interval`(초)을 주면 같은 key는 그 간격 안에 다시 보내지 않는다.
- **토큰은 로그·오류에 찍지 않는다**(`***`로 가림). 로그: `~/smart-cabin/telegram.log`.

## 2. 처음 설정 (한 번)
1. 텔레그램에서 **@BotFather** → `/newbot` → 이름·아이디 입력 → **토큰**(`123456:ABC…`)을 받는다.
2. 만든 봇과 대화방을 열고 **아무 말이나 한 번 보낸다**(봇은 먼저 말을 걸 수 없음). 그룹으로 받으려면 봇을 그룹에 초대하고 그룹에서 한 번 말한다.
3. Pi에서:
   ```sh
   cd ~/smart-cabin && git pull
   cp telegram.env.example telegram.env && chmod 600 telegram.env
   nano telegram.env                               # TELEGRAM_BOT_TOKEN=받은 토큰
   python3 notify/telegram_bot.py bind ryucheol    # @ryucheol 의 숫자 id를 찾아 TELEGRAM_CHAT_ID로 저장
   python3 notify/telegram_notify.py test          # 봇 이름 확인 + 시험 메시지가 오면 송신 OK
   ```
   - 인증은 사용자 이름이 아니라 **숫자 id**로 한다(이름은 바꿀 수 있으므로). `bind`는 처음 한 번만.
   - `bind`가 못 찾으면 봇에게 말을 다시 보내고 재실행. (수신 서비스가 이미 돌고 있으면 메시지를 먼저 가져가므로 잠시 `sudo systemctl stop telegram-bot` 후 실행)
4. 수신기 설치(명령 받기):
   ```sh
   sudo cp systemd/telegram-bot.service /etc/systemd/system/ && sudo systemctl daemon-reload
   sudo systemctl enable --now telegram-bot
   ```
   텔레그램에 "🟢 동지집 Pi 봇 시작"이 오고, 봇에게 `상태`를 보내면 답이 온다.
5. 연결될 때 큐 보내기(선택, 권장) — **루트 소유·755 필수**:
   ```sh
   sudo install -o root -g root -m 755 systemd/91-telegram-flush /etc/NetworkManager/dispatcher.d/91-telegram-flush
   ```

## 3. 쓰는 법
명령줄:
```sh
python3 notify/telegram_notify.py send "동지집 바깥 -8°C, 동파 주의"
python3 notify/telegram_notify.py send --silent "새벽 기록 정상"     # 무음
echo -e "여러 줄\n보고" | python3 notify/telegram_notify.py send -
python3 notify/telegram_notify.py flush       # 큐 수동 재전송
```

파이썬 프로그램 안에서:
```python
import os, sys
sys.path.insert(0, os.path.expanduser("~/smart-cabin/notify"))
import telegram_notify as tg

tg.send("다락 26°C — 문 여세요")
tg.send("플러그 통신 끊김", key="plug_down", min_interval=1800)   # 30분에 한 번만
tg.send("지금만 의미 있는 안내", queue=False)                     # 실패해도 보관 안 함
```

## 3-1. 수신기: 텔레그램으로 명령 보내기 (`notify/telegram_bot.py`)
봇 대화방에 아래처럼 보내면 Pi가 실행하고 결과를 답장한다. 명령은 구글 시트 '명령' 탭과 같다(같은 실행 코드 `heater/sheet_cmd_poll.py`를 쓰고, 같은 잠금으로 동시 실행을 막는다).

| 보내기 | 하는 일 |
|---|---|
| `상태` (`/status`) | 모드·제어온도·히터(단·W)·오늘 전력량·도착 예약 |
| `경보` (`/alarms`) | 지금 켜진 경보(§4 cabin_watch 판단) |
| `난방` · `난방 25` · `난방 25 27` (`/heat`) | 난방 모드(1층 기준) |
| `동파` · `동파 7` (`/frost`) | 동파 모드 |
| `취침` · `취침 19` (`/sleep`) | 취침 모드(다락 기준) |
| `도착 16:00` · `도착 내일 07:00` · `도착 16:00 24` · `도착 취소` (`/arrive`) | 도착 시각에 맞춰 자동 예열 |
| `점검` (`/check`) | 히터 자가점검(1~2분) |
| `기상` (`/weather`) | 기상청 → 시트 즉시 갱신 |
| `도움` (`/help`, `/start`) | 명령 목록 |

- **허락된 사람만**: `TELEGRAM_CHAT_ID`(+`TELEGRAM_ALLOWED_IDS`)의 숫자 id만 받는다. 다른 사람이 봇을 찾아 말을 걸어도 답하지 않고 `telegram_bot.log`에만 남는다. 그룹에서 쓰려면 그룹 id와 내 id를 모두 허락 목록에 넣는다(둘 다 맞아야 실행).
- **오래된 명령은 실행 안 함**: Pi가 오프라인일 때 보낸 명령은 연결 뒤 한꺼번에 도착한다. 60분 넘은 제어 명령은 "⏰ 만료"로 답하고 실행하지 않는다(`상태`·`경보`·`도움`은 답함). 텔레그램은 받지 못한 메시지를 최대 24시간 보관한다.
- **두 번 실행 안 함**: 받은 메시지 번호를 실행 전에 저장(`telegram_bot_offset.json`)하므로 재시작해도 같은 명령을 다시 실행하지 않는다.
- 롱폴링 방식이라 Pi에 열린 포트·고정 IP가 필요 없다. 같은 봇 토큰으로 수신기를 두 군데서 돌리면 텔레그램이 409 오류를 낸다(하나만 실행).
- 시작할 때 무음으로 "🟢 봇 시작"을 보낸다(1시간에 한 번까지) → Pi 재부팅·복구를 알 수 있다.

## 4. 자동 경보: `notify/cabin_watch.py` (서비스 `cabin-watch`)
히터 제어기·음성 경보 코드는 건드리지 않고, 그들이 남기는 파일(`heater_status.json`·`heater_state.json`·`latest.json`·`forecast.json`)을 **1분마다 읽어** 판단한다. 이 서비스가 죽어도 히터 제어에는 영향이 없다. 음성 경보는 재실(난방) 모드에서만 울리지만 텔레그램은 **모든 모드**(특히 아무도 없는 동파 모드)에서 보낸다.

| 분류 | 경보 | 켜지는 조건(기본값) | 다시 알림 |
|---|---|---|---|
| 과열 | 🔥 과열 | 1층 ≥ 28°C 또는 다락 ≥ 32°C (모든 모드) | 30분 |
| 과열 | 🔥 동파 모드인데 히터 안 꺼짐 | 동파 모드, 제어온도 ≥ 동파 꺼짐 기준+4°C(=9°C)인데 히터가 100W 이상 사용 | 1시간 |
| 히터 오류 | ⚠ 히터 가열 안 됨 | 제어기의 `heater_ok=false`(플러그 켜짐인데 전력 없음 5분) | 3시간 |
| 히터 오류 | ⚠ 플러그 통신 끊김 | 상태조회 5회 연속 실패 | 3시간 |
| 히터 오류 | 🛑 제어기 응답 없음 | `heater_status.json`이 10분 넘게 갱신 안 됨 | 3시간 |
| 히터 오류 | 📡 실내 센서 수신 끊김 | 1층·다락 중 하나라도 45분(`stale_temp_min`) 넘게 새 값 없음 | 6시간 |
| 동파 | 🥶 실내 저온 | 1층 ≤ 동파 켜짐 기준−1°C(=2°C) | 1시간 |
| 동파 | ❄ 동파 주의/위험 예보 | 48시간 예보 최저 ≤ −5°C → 주의. 예보 최저+히터 현재 단 W÷UA(=실내 최저 추정)가 동파 켜짐+2°C 미만 → **위험**(단 올리기 안내) | 12시간 |

- 처음 켜질 때 한 번, 계속되면 "(계속)"을 붙여 위 간격마다, 풀리면 "✅ … 복귀/해소"를 보낸다. 상태는 `cabin_watch_state.json`에 저장돼 재시작해도 중복되지 않는다.
- 판단 자료가 없으면(예: 제어기가 멈춰 상태가 낡음) 그 경보는 상태를 유지한다(거짓 "복귀"를 보내지 않음).
- 오프라인이면 텔레그램 큐에 쌓였다가 연결되면 `[지연 시각]`과 함께 간다.
- 기준값 바꾸기: `heater_config.json`에 `"notify"` 키를 넣으면 즉시 반영(넣은 항목만 덮어씀). 예:
  ```json
  "notify": {"overheat_c": {"내부1층": 27}, "forecast_frost_c": -7, "remind_min": {"overheat": 15}}
  ```
  끄기: `"notify": {"enabled": false}`.
- 확인(보내지 않고 판단만 출력): `python3 notify/cabin_watch.py --once`

설치(텔레그램 설정 §2를 마친 뒤):
```sh
sudo cp systemd/cabin-watch.service /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now cabin-watch
journalctl -u cabin-watch -n 20        # "감시 시작" 확인. 로그: ~/smart-cabin/cabin_watch.log
```

## 5. 문제 해결
| 증상 | 원인·조치 |
|---|---|
| `getid`·`bind`가 못 찾음 | 봇에게 먼저 말을 보내지 않았거나, 수신 서비스가 메시지를 먼저 가져감. `sudo systemctl stop telegram-bot` → 봇에게 말 → 다시 실행 |
| 명령에 답이 없음 | `journalctl -u telegram-bot -n 30`, `telegram_bot.log`. "허락되지 않은 발신"이면 `bind` 다시 |
| `다른 곳에서 같은 봇을 수신 중(409)` | 노트북 등에서 수신기를 함께 돌리는 중. 하나만 |
| `API 오류 401 Unauthorized` | 토큰 오타. `telegram.env` 확인 |
| `API 오류 400 … chat not found` | chat_id 오타, 또는 그 대화방에서 봇에게 말한 적 없음 |
| `API 오류 403 … bot was blocked` | 텔레그램에서 봇을 차단함. 차단 해제 |
| `API 오류 429 … retry_after` | 너무 자주 보냄. `key`·`min_interval`로 줄이기 |
| 메시지가 늦게 옴 | 오프라인 큐. `telegram.log`에서 "큐 재전송" 확인 |

테스트: `cd notify && python3 -m unittest test_telegram_notify test_telegram_bot test_cabin_watch` (인터넷·토큰 불필요)

## 데이터 사용량 감시 (2026-11-13, `notify/data_watch.py`)
- 농막 회선은 tplus 6GB다. 동영상 한 번이면 끝나므로 10분마다 사용량을 읽어 **50/70/85/95%**에서 한 번씩, **최근 1시간 200MB 이상**이면 즉시 텔레그램으로 알린다.
- 읽는 곳: E3372 HiLink 관리 API(`192.168.8.1`, 이번 달 다운+업로드). 동글을 못 읽으면 Pi 기본 경로 인터페이스의 rx+tx를 직접 누적한다(재부팅에도 이어 셈).
- 결과는 `data_usage.json`(사용량·%·최근 1시간)에 남는다. 설정은 `heater_config.json`의 `"data_watch"`: `limit_gb`, `cycle_day`(과금 시작일), `levels`, `burst_mb_per_h`.
- ⚠ **개통 첫 달(11-11 개통)은 데이터가 일할 지급**일 수 있다. tplus 앱에서 11월 제공량을 확인하고 그달만 `limit_gb`를 낮춘다.
- 동글 관리 화면에도 월 한도(DataLimit) 설정이 있다. 같은 값으로 맞춰 두면 동글 화면과 텔레그램 숫자가 일치한다.
- 다음 단계(보류): 95% 이상이면 Pi(공유기)가 Home Mini 등 LAN 기기의 인터넷 전달을 막고 시트·텔레그램만 남기기(iptables, sudo 설정 필요).
- 데이터 절약: 휴대폰은 Ryufarm에 붙이지 않는다(사진 백업·업데이트). Pi 자동 업데이트(unattended-upgrades)는 끈다. Home Mini 펌웨어 업데이트는 집에서 미리 한다.

## 기기별 사용량 (2026-12-01, `notify/dev_usage.py`, 명령 `사용량`)
- 왜: tplus 100G 동글 11월 사용량 44GB 중 TV(대시보드 라디오·유튜브) 몫을 따로 알고 싶었다. 기존 WAN 가드는 **LTE(eth1)로 나가는 것만** 세므로 동글/핫스팟(wlan0) 쪽은 기기별 숫자가 없었다.
- 계측: `scripts/farmhut-dev-acct`가 nftables 표 `inet farmhut_acct`를 만든다. **아무것도 막지 않는 계측 전용**이며, forward 훅 priority 100에서 Ryufarm 기기 IP × 회선(wlan0 = 동글/핫스팟, eth1 = LTE)마다 올림·내림 바이트를 센다. WAN 가드가 막은 패킷은 세지 않는다. Pi 자신의 바깥 통신(시트·텔레그램·라디오 중계)은 output/input 훅에서 키 `10.42.0.1`(표에서 'Pi')로 따로 센다. TV 라디오는 Pi가 받아 TV로 넘기므로 **TV 줄이 아니라 Pi 줄에 잡힌다**. TV 줄은 유튜브·앱 업데이트 등 TV가 직접 쓴 것이다. Pi ↔ Ryufarm 기기, Tailscale 통신은 세지 않는다.
- 수집: cron이 10분마다 `notify/dev_usage.py`를 돌려 카운터 증가분을 날짜별로 `dev_usage.json`에 쌓는다(70일 보관). 재부팅 등으로 카운터가 0이 되면 그 값 전부를 증가분으로 친다.
- 이름: `/etc/NetworkManager/dnsmasq-shared.d/farmhut-static.conf`의 고정 IP 이름을 쓴다(tcl-tv → TV, homemini → Home Mini 등). 이름이 없으면 IP로 나온다.
- 명령(텔레그램 `/usage`, Pi 터미널 `python3 notify/dev_usage.py report [오늘|이번달|지난달]`):
  `사용량`(이번 달) · `사용량 오늘` · `사용량 지난달` — 많이 쓴 기기부터, 회선별로 나눠 표시. 월표에서는 1MB 미만 기기를 뺀다.
- 설치(Pi, 한 번):
  ```bash
  cd ~/smart-cabin && git pull
  sudo bash scripts/install_dev_acct.sh       # /usr/local/sbin 복사 + sudoers(이 스크립트만) + 부팅 서비스
  crontab -e   # 추가: */10 * * * * cd ~/smart-cabin && /usr/bin/python3 notify/dev_usage.py >> dev_usage.log 2>&1
  python3 notify/dev_usage.py && python3 notify/dev_usage.py report 오늘
  ```
  root 소유 사본이라 스크립트를 고친 뒤에는 `git pull`만으로 반영되지 않는다. 설치 스크립트를 다시 돌려야 한다.
- 시험: 네트워크 네임스페이스에서 가짜 TV(10.42.0.14) → 라우터(eth0 → wlan0)로 1,000바이트 ping 5번 → 올림·내림 각 5,140바이트, 정확히 일치(12-01). Pi 자신의 ping 2번(528바이트) → Pi 줄 1,056바이트, Pi → TV(LAN)는 안 셈.

## 접속 기록 (2026-12-02, `notify/net_log.py`, 서비스 `net-log`, 명령 `접속`)
- 왜: TV가 아무도 없는 새벽(12-02 02:30)에 LTE 하루 한도 30MB를 다 썼다. 무엇을, 언제, 어디서 받는지 알기 위해 만들었다.
- **기록 두 가지(아무것도 막지 않음):**
  1. **DNS 질의**: eth0의 udp 53을 엿봐(tcpdump) 어떤 기기가 언제 어떤 이름을 물었는지 남긴다. WAN 가드에 막힌 기기도 이름은 계속 물으므로 **막힌 시도**까지 보인다.
  2. **끝난 연결**: conntrack DESTROY 이벤트로 상대 IP·포트, 올림·내림 바이트, 연결 시간, 나간 회선(동글/핫스팟·LTE)을 남긴다. 상대 IP에는 바로 앞 DNS 답으로 도메인 이름을 붙인다. 가드가 막은 연결은 여기에 안 나온다.
- 파일: `netlog/YYYY-MM-DD-dns.csv`, `netlog/YYYY-MM-DD-flow.csv`(31일 보관, git 제외, Pi에만 있음).
- 명령: `접속`(오늘 전체, 기기별 한 줄 + 요약) · `접속 TV` · `접속 TV 어제` · `접속 10.42.0.97 2026-12-01`. 텔레그램 `/net`. 기기 이름은 고정 IP 이름표(farmhut-static.conf)를 쓴다.
- 요약 내용: 실제 사용량과 연결 수, 시간대별 사용량, 많이 받은 곳(도메인 끝 세 마디로 묶음), 이름 질의 수와 처음·마지막 시각, 많이 물은 이름. 질의만 있고 연결이 없으면 "가드에 막혔거나 연결 실패"로 표시한다.
- 한계: 기기가 암호화 DNS(DoH·DoT, 예: 안드로이드 '개인 DNS')를 쓰면 이름 없이 IP만 남는다. Pi 자신의 통신(라디오 중계 등)은 기록하지 않는다.
- 설치(Pi, 한 번):
  ```bash
  cd ~/smart-cabin && git pull
  sudo bash scripts/install_net_log.sh    # tcpdump·conntrack 설치, conntrack 바이트 세기 켜기, net-log 서비스(사용자 권한 + 패킷 보기 권한만)
  sudo systemctl restart telegram-bot     # /net 명령·도움말 반영
  ```
- 시험(12-02): 네트워크 네임스페이스에 가짜 TV(10.42.0.14), Pi 역할(eth0·wlan0, dnsmasq, NAT), 바깥 서버를 두고 확인했다. DNS 질의 2건, 연결 2건(올림 544 B, 내림 20,079 B, 도메인 이름 붙음, 회선 '동글/핫스팟')이 기록됐다. 권한: CAP_NET_RAW·CAP_NET_ADMIN이 있으면 일반 사용자로 tcpdump·conntrack이 동작하고, 없으면 거부되는 것까지 확인했다.
