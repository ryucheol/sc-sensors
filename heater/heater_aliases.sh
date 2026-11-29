# 농막 히터 제어 별칭 — ~/.bashrc에서 source
alias 난방='python3 ~/smart-cabin/heater/heater_cmd.py 난방'
alias 동파='python3 ~/smart-cabin/heater/heater_cmd.py 동파'
alias 도착='python3 ~/smart-cabin/heater/heater_cmd.py 도착'
alias arrive='python3 ~/smart-cabin/heater/heater_cmd.py 도착'
alias 취침='python3 ~/smart-cabin/heater/heater_cmd.py 취침'
alias heat='python3 ~/smart-cabin/heater/heater_cmd.py 난방'
alias frost='python3 ~/smart-cabin/heater/heater_cmd.py 동파'
alias heater-sleep='python3 ~/smart-cabin/heater/heater_cmd.py 취침'
alias heater-log='tail -f ~/smart-cabin/heater.log'
alias heater-state='cat ~/smart-cabin/heater_state.json; echo'
# 떠나기 전 자가점검(플러그 켜서 실제 전력 확인) — venv python 필요(tinytuya)
alias 히터점검='~/tuya-venv/bin/python ~/smart-cabin/heater/heater_selftest.py'
alias heater-check='~/tuya-venv/bin/python ~/smart-cabin/heater/heater_selftest.py'
# 계측 스냅샷(전력량·전압·고장여부)
alias heater-status='cat ~/smart-cabin/heater_status.json; echo'
# 센서 게이트웨이 로그 라이브 모니터 ([수신] 바닥외부 1층 다락 | 습도, [현재]=시트갱신)
alias 센서='journalctl -fu farmhut-gateway -o cat'
alias sensors='journalctl -fu farmhut-gateway -o cat'

# TV 대시보드 캐스트(구글 TV "1층"): tv / tv 끔 / tv 목록 / tv 라디오 [끔], 또는 cast tv [끔]  (텔레그램 'TV'와 같은 스크립트)
_tv_cast() {
  case "${1:-}" in
    끔|꺼|끄기|off|stop|닫기|중지) ~/cast-venv/bin/python ~/smart-cabin/dashboard/tv_cast.py --stop ;;
    목록|list) ~/cast-venv/bin/python ~/smart-cabin/dashboard/tv_cast.py --list ;;
    시계|clock)   # tv 시계 [베타] [60|30|10|끔]
      shift; local a=(--clock) t
      for t in "$@"; do case "$t" in 베타|beta|b) a+=(beta) ;; esac; done
      for t in "$@"; do case "${t%분}" in 10|30|60) a+=(--chime "${t%분}"); break ;; 끔|off) a+=(--chime off); break ;; esac; done
      ~/cast-venv/bin/python ~/smart-cabin/dashboard/tv_cast.py "${a[@]}" ;;
    라디오|radio) ~/cast-venv/bin/python ~/smart-cabin/dashboard/tv_cast.py --radio "${2:-on}" ;;
    *) ~/cast-venv/bin/python ~/smart-cabin/dashboard/tv_cast.py ;;
  esac
}
tv() { _tv_cast "$@"; }
티비() { _tv_cast "$@"; }
cast() {
  case "${1:-}" in
    tv|TV|티비) shift; _tv_cast "$@" ;;
    *) echo "사용: cast tv [끔|목록]" ;;
  esac
}
