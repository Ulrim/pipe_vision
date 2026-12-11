#!/usr/bin/env bash
# =============================================================================
# AIVIS 통합 조작 메뉴 — 현장 담당자용 (리눅스 명령을 몰라도 번호만 누르면 됨)
# ---------------------------------------------------------------------------
# 사용:
#   bash scripts/aivis.sh              # 번호 선택 메뉴
#   bash scripts/aivis.sh <명령>       # 자동화/원격용 직접 실행
#
# 명령: start | stop | restart | status | monitor | update | logs | urls | backup | restore | doctor |
#       password | selftest | autoupdate | help
#
# 환경변수(선택 — 안 주면 /etc/aivis/standalone.env 에 적힌 값을, 그것도 없으면 기본값을 쓴다):
#   AIVIS_HOME=/var/lib/aivis   데이터 루트(로그·PID 저장)
#   API_PORT=8000  HMI_PORT=5173  DASHBOARD_PORT=5174
#   AIVIS_ENV_FILE=/etc/aivis/standalone.env   설정·비밀값 파일(scripts/aivis-secrets.sh 가 만든다)
#
# systemd 서비스(scripts/aivis-install-service.sh 로 등록)가 있으면 자동으로
# systemctl 을 쓰고, 없으면 scripts/aivis-standalone.sh 를 직접 띄운다.
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"

# --- 환경파일 읽기 ------------------------------------------------------------
# 서비스는 /etc/aivis/standalone.env 의 값으로 돈다. 이 메뉴가 그 값을 모르면 포트·데이터 폴더를 바꾼
# 현장에서 엉뚱한 곳을 본다(종전에는 기본값만 봤다). 파일 형식은 systemd 것(KEY=값)이라 셸로 실행하지
# 않고 한 줄씩 읽는다. 이미 환경변수로 준 값이 우선이다.
#   load_env_file all        → 전부(직접 실행 모드로 런처를 띄울 때 — 서비스와 같은 환경)
#   load_env_file KEY KEY…   → 적은 키만
SYSTEMD_DIR="${AIVIS_SYSTEMD_ROOT:-/etc/systemd}/system"
# 워커 전용 파이(2호기 이상·클라우드 연결 — aivis-vision.service)인가. 그 파이에서 이 메뉴가 독립형
# 런처를 띄우면 같은 카메라를 두 프로그램이 열게 된다. 그래서 서비스 이름을 그쪽으로 맞춘다.
WORKER_ONLY=false
SERVICE_NAME="${AIVIS_SERVICE_NAME:-aivis-standalone.service}"
if [ -z "${AIVIS_SERVICE_NAME:-}" ] && [ ! -f "$SYSTEMD_DIR/aivis-standalone.service" ]; then
  for _u in aivis-vision.service aivis-vision-pi.service; do
    if [ -f "$SYSTEMD_DIR/$_u" ]; then SERVICE_NAME="$_u"; WORKER_ONLY=true; break; fi
  done
fi
if $WORKER_ONLY; then ENV_FILE="${AIVIS_ENV_FILE:-/etc/aivis/worker.env}"
else ENV_FILE="${AIVIS_ENV_FILE:-/etc/aivis/standalone.env}"; fi
load_env_file() {
  [ -r "$ENV_FILE" ] || return 0
  local line k v want=" $* "
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    case "$line" in ''|'#'*) continue ;; esac
    [[ "$line" == *=* ]] || continue
    k="${line%%=*}"; v="${line#*=}"
    k="${k%"${k##*[![:space:]]}"}"
    [[ "$k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
    if [[ "$v" == \"*\" ]] || [[ "$v" == \'*\' ]]; then v="${v:1:${#v}-2}"; fi
    [ -n "${!k+x}" ] && continue
    if [ "$1" = "all" ] || [[ "$want" == *" $k "* ]]; then export "$k=$v"; fi
  done < "$ENV_FILE"
}
load_env_file AIVIS_HOME API_PORT HMI_PORT DASHBOARD_PORT MES_PORT AIVIS_ADMIN_PASSWORD AIVIS_BACKUP_DIR \
              AIVIS_BACKUP_KEEP AIVIS_DB_PATH AIVIS_MES_DB_PATH AIVIS_AUTO_UPDATE

AIVIS_HOME="${AIVIS_HOME:-/var/lib/aivis}"
API_PORT="${API_PORT:-8000}"
HMI_PORT="${HMI_PORT:-5173}"
DASHBOARD_PORT="${DASHBOARD_PORT:-5174}"
MES_PORT="${MES_PORT:-8100}"
export AIVIS_HOME API_PORT HMI_PORT DASHBOARD_PORT MES_PORT

# 로그/PID 저장 위치(데이터 루트가 안 되면 /tmp 로 대체 — 권한 때문에 멈추지 않게)
STATE_DIR="$AIVIS_HOME"
if ! mkdir -p "$STATE_DIR/logs" 2>/dev/null || [ ! -w "$STATE_DIR" ]; then
  STATE_DIR="${TMPDIR:-/tmp}/aivis"
  mkdir -p "$STATE_DIR/logs" 2>/dev/null || true
fi
PIDFILE="$STATE_DIR/aivis-standalone.pid"
LOGFILE="$STATE_DIR/logs/standalone.log"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31;1m'; C_B=$'\033[36m'; C_D=$'\033[2m'; C_0=$'\033[0m'
else
  C_G=""; C_Y=""; C_R=""; C_B=""; C_D=""; C_0=""
fi
say()  { echo "$*"; }
ok()   { echo "${C_G}[성공]${C_0} $*"; }
warn() { echo "${C_Y}[주의]${C_0} $*"; }
err()  { echo "${C_R}[실패]${C_0} $*" >&2; }

PY="${AIVIS_PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || PY="python"

# --- systemd 사용 가능 여부 ---------------------------------------------------
has_systemd() {
  command -v systemctl >/dev/null 2>&1 && [ -f "$SYSTEMD_DIR/$SERVICE_NAME" ]
}
sctl() { # 권한이 있으면 그대로, 없으면 sudo
  if systemctl "$@" 2>/dev/null; then return 0; fi
  sudo systemctl "$@"
}

# --- 직접 실행 모드 보조 -----------------------------------------------------
direct_pid() {
  [ -f "$PIDFILE" ] || return 1
  local pid; pid="$(cat "$PIDFILE" 2>/dev/null)"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  echo "$pid"
}

start_direct() {
  local pid
  if pid="$(direct_pid)"; then
    warn "이미 실행 중입니다 (PID $pid)."
    return 0
  fi
  # 직접 실행 모드의 로그 파일은 끝없이 붙는다(검사 1건마다 몇 줄). 20MB 를 넘으면 한 벌만 남기고 새로 쓴다.
  if [ -f "$LOGFILE" ] && [ "$(stat -c %s "$LOGFILE" 2>/dev/null || echo 0)" -gt 20971520 ]; then
    mv -f "$LOGFILE" "$LOGFILE.1" 2>/dev/null || true
  fi
  say "AIVIS 를 백그라운드로 시작합니다… (로그: $LOGFILE)"
  load_env_file all   # 서비스로 돌 때와 같은 설정·비밀값으로 띄운다
  if command -v setsid >/dev/null 2>&1; then
    setsid nohup bash "$SCRIPT_DIR/aivis-standalone.sh" >>"$LOGFILE" 2>&1 </dev/null &
  else
    nohup bash "$SCRIPT_DIR/aivis-standalone.sh" >>"$LOGFILE" 2>&1 </dev/null &
  fi
  local newpid=$!
  echo "$newpid" > "$PIDFILE"
  say "시작 신호를 보냈습니다 (PID $newpid). 준비될 때까지 최대 60초 기다립니다…"
  local i
  for i in $(seq 1 60); do
    if api_alive; then ok "시작 완료 — 검사 시스템이 응답합니다."; show_urls; return 0; fi
    if ! kill -0 "$newpid" 2>/dev/null; then
      rm -f "$PIDFILE"
      err "시작 도중 종료되었습니다. 원인 로그(마지막 20줄):"
      tail -n 20 "$LOGFILE" 2>/dev/null | sed 's/^/    /'
      err "전체 로그: $LOGFILE"
      return 1
    fi
    sleep 1
  done
  warn "60초 안에 API 응답이 없습니다. 로그를 확인하세요:  bash scripts/aivis.sh logs"
  return 1
}

stop_direct() {
  local pid
  if ! pid="$(direct_pid)"; then
    warn "실행 중이 아닙니다."
    rm -f "$PIDFILE"
    return 0
  fi
  say "중지 중… (PID $pid)"
  # setsid 로 띄웠으면 pid == 프로세스그룹 → 자식(api/워커/화면)까지 함께 종료
  kill -TERM -"$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
  local i
  for i in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$pid" 2>/dev/null; then
    warn "정상 종료에 응답하지 않아 강제 종료합니다."
    kill -KILL -"$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null
  fi
  rm -f "$PIDFILE"
  ok "중지 완료"
}

api_alive() {
  "$PY" - "$API_PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
try:
    urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=2)
except Exception:
    sys.exit(1)
PY
}

# --- 명령 구현 ---------------------------------------------------------------
cmd_start() {
  if has_systemd; then
    say "서비스 시작: $SERVICE_NAME"
    sctl start "$SERVICE_NAME" && ok "시작 명령 완료" || { err "시작 실패 — journalctl -u $SERVICE_NAME -n 50"; return 1; }
    sleep 3; show_urls
  else
    start_direct
  fi
}

cmd_stop() {
  if has_systemd; then
    say "서비스 중지: $SERVICE_NAME"
    sctl stop "$SERVICE_NAME" && ok "중지 완료" || { err "중지 실패"; return 1; }
  else
    stop_direct
  fi
}

cmd_restart() {
  if has_systemd; then
    say "서비스 재시작: $SERVICE_NAME"
    sctl restart "$SERVICE_NAME" && ok "재시작 완료" || { err "재시작 실패 — journalctl -u $SERVICE_NAME -n 50"; return 1; }
    sleep 3; show_urls
  else
    stop_direct; start_direct
  fi
}

cmd_status() {
  echo "==============================================================="
  echo "  AIVIS 상태"
  echo "==============================================================="
  if has_systemd; then
    if sctl is-active --quiet "$SERVICE_NAME"; then
      ok "부팅 자동시작 서비스: 실행 중 ($SERVICE_NAME)"
    else
      warn "부팅 자동시작 서비스: 멈춤 ($SERVICE_NAME) → 시작하려면 메뉴 1번"
    fi
    systemctl status "$SERVICE_NAME" --no-pager -n 5 2>/dev/null | sed 's/^/    /'
  else
    local pid
    if pid="$(direct_pid)"; then
      ok "직접 실행 모드로 동작 중 (PID $pid)"
    else
      warn "실행 중이 아닙니다 (직접 실행 모드). 시작하려면 메뉴 1번"
    fi
    say "${C_D}부팅 자동시작을 원하면:  sudo bash scripts/aivis-install-service.sh${C_0}"
  fi
  echo
  if $WORKER_ONLY; then
    say "이 파이는 워커 전용입니다 — 검사 결과·화면은 서버(1호기/클라우드)에서 봅니다."
    say "$(autoupdate_brief)"
    say "${C_D}서버 연결·토큰까지 한 번에 보려면:  bash scripts/aivis.sh doctor${C_0}"
    return 0
  fi
  if api_alive; then ok "API 응답 정상 (http://127.0.0.1:$API_PORT)"; else err "API 응답 없음 (http://127.0.0.1:$API_PORT)"; fi
  say "$(autoupdate_brief)"
  say "${C_D}무엇이 잘못됐는지 한 번에 보려면:  bash scripts/aivis.sh doctor${C_0}"
  echo
  "$PY" "$SCRIPT_DIR/aivis-monitor.py" --once --url "http://127.0.0.1:$API_PORT" || true
}

cmd_monitor() {
  say "실시간 모니터를 시작합니다. 종료하려면 Ctrl+C."
  sleep 1
  "$PY" "$SCRIPT_DIR/aivis-monitor.py" --url "http://127.0.0.1:$API_PORT" "$@"
}

cmd_update() {
  bash "$SCRIPT_DIR/aivis-update.sh" "$@"
}

# 자동 업데이트(2026-12-11) — 매일 새벽 타이머가 scripts/aivis-autoupdate.sh 를 부른다.
#   on|off  켜기·끄기(끄면 $AIVIS_HOME/update/auto.off 가 생긴다 — 대시보드에서 끈 것과 같다)
#   status  마지막 결과   check  지금 적용할 것이 있는지 보기만   now  지금 적용(sudo 필요)
# 메뉴·상태 화면에 한 줄로: "자동 업데이트: 켜짐(매일 03:30) · 마지막 12-11 03:31 — 이미 최신 버전입니다."
autoupdate_brief() {
  local state last="" st="$AIVIS_HOME/update/auto.json"
  if [ ! -f "$SYSTEMD_DIR/aivis-autoupdate.timer" ]; then state="${C_Y}등록 안 됨${C_0}"
  elif [ -f "$AIVIS_HOME/update/auto.off" ]; then state="${C_Y}꺼짐${C_0}"
  else
    case "${AIVIS_AUTO_UPDATE:-on}" in
      off|OFF|false|0|no) state="${C_Y}꺼짐(환경파일)${C_0}" ;;
      *) if systemctl is-active --quiet aivis-autoupdate.timer 2>/dev/null; then state="${C_G}켜짐(매일 03:30)${C_0}"; else state="${C_Y}타이머 멈춤${C_0}"; fi ;;
    esac
  fi
  if [ -f "$st" ]; then
    last="$("$PY" - "$st" <<'PY' 2>/dev/null
import json, sys, time
d = json.load(open(sys.argv[1], encoding="utf-8"))
t = time.strftime("%m-%d %H:%M", time.localtime(d.get("last_run_at") or 0))
print(f'마지막 {t} — {str(d.get("message", ""))[:70]}')
PY
)"
  fi
  echo "자동 업데이트: $state${last:+ · $last}"
}

cmd_autoupdate() {
  local sub="${1:-status}" off="$AIVIS_HOME/update/auto.off"
  case "$sub" in
    on)  rm -f "$off" 2>/dev/null || sudo rm -f "$off"; ok "자동 업데이트를 켰습니다."
         [ -f "$SYSTEMD_DIR/aivis-autoupdate.timer" ] || warn "타이머가 설치되어 있지 않습니다:  sudo bash scripts/aivis-install-service.sh --autoupdate-only" ;;
    off) mkdir -p "$AIVIS_HOME/update" 2>/dev/null; { date > "$off"; } 2>/dev/null || sudo sh -c "date > '$off'"
         ok "자동 업데이트를 껐습니다. 수동 업데이트(메뉴·대시보드)는 그대로 됩니다." ;;
    status) say "$(autoupdate_brief)"
            bash "$SCRIPT_DIR/aivis-autoupdate.sh" --status
            if command -v systemctl >/dev/null 2>&1; then systemctl list-timers aivis-autoupdate.timer --no-pager 2>/dev/null | sed -n '1,3p' || true; fi
            return 0 ;;
    check) bash "$SCRIPT_DIR/aivis-autoupdate.sh" --check ;;
    now)   shift || true
           if [ "$(id -u)" = "0" ]; then bash "$SCRIPT_DIR/aivis-autoupdate.sh" "$@"
           else
             # `sudo -E` 는 환경 보존을 지원하지 않는 sudo(sudo-rs 등)에서 무시된다 — 필요한 설정만 골라 직접 넘긴다.
             local kv; local -a envs=()
             while IFS= read -r kv; do envs+=("$kv"); done < <(env | grep -E '^(AIVIS_[A-Z0-9_]+|NO_COLOR)=' || true)
             sudo env "${envs[@]}" bash "$SCRIPT_DIR/aivis-autoupdate.sh" "$@"
           fi ;;
    *) err "사용법: aivis.sh autoupdate on|off|status|check|now"; return 2 ;;
  esac
}

# 자체 점검(2026-12-03) — 검사기 + MES 를 임시 폴더·다른 포트에 따로 띄워 수주부터 출하까지 돌려 본다.
# 운영 DB·운영 포트·카메라는 건드리지 않는다(시뮬레이터). 업데이트 뒤에 한 번 돌려 보면 된다.
cmd_selftest() {
  python3 "$SCRIPT_DIR/aivis-selftest.py" "$@"
}

cmd_logs() {
  if has_systemd; then
    say "로그를 표시합니다(최근 100줄 + 실시간). 종료하려면 Ctrl+C."
    sleep 1
    journalctl -u "$SERVICE_NAME" -n 100 -f 2>/dev/null || sudo journalctl -u "$SERVICE_NAME" -n 100 -f
  else
    if [ ! -f "$LOGFILE" ]; then
      warn "로그 파일이 없습니다: $LOGFILE  (아직 한 번도 시작하지 않았을 수 있습니다)"
      return 0
    fi
    say "로그: $LOGFILE (종료하려면 Ctrl+C)"
    sleep 1
    tail -n 100 -f "$LOGFILE"
  fi
}

primary_ip() {
  local ip=""
  ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  if [ -z "$ip" ] && command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')"
  fi
  [ -n "$ip" ] || ip="$(hostname 2>/dev/null)"
  [ -n "$ip" ] || ip="localhost"
  echo "$ip"
}

show_urls() {
  if $WORKER_ONLY; then
    say "이 파이는 워커 전용입니다 — 화면은 서버(1호기 또는 클라우드) 주소에서 엽니다."
    return 0
  fi
  local ip; ip="$(primary_ip)"
  echo
  echo "==============================================================="
  echo "  ${C_B}사무실 PC 브라우저에서 아래 주소로 접속하세요${C_0}"
  echo "  (파이와 같은 네트워크에 연결되어 있어야 합니다)"
  echo "---------------------------------------------------------------"
  echo "   작업자 화면 (HMI)   ${C_B}http://$ip:$HMI_PORT${C_0}"
  echo "   관리자 대시보드      ${C_B}http://$ip:$DASHBOARD_PORT${C_0}"
  echo "   API/문서             ${C_B}http://$ip:$API_PORT${C_0}   (문서: /docs)"
  echo "   MES(품질·생산실적)   ${C_B}http://$ip:$MES_PORT${C_0}   (화면은 대시보드 메뉴 'MES …')"
  echo "---------------------------------------------------------------"
  echo "   로그인   아이디: ${C_B}admin${C_0}   비밀번호: 설치 때 안내된 값  ${C_D}(다시 보기: bash scripts/aivis.sh password)${C_0}"
  echo "   ${C_D}파이 화면에서 직접 볼 때는 http://localhost:$HMI_PORT${C_0}"
  echo "==============================================================="
  echo
}

usage() {
  cat <<TXT
AIVIS 통합 조작

  bash scripts/aivis.sh              번호 선택 메뉴(사람이 직접 조작할 때)
  bash scripts/aivis.sh <명령>       직접 실행(자동화용)

명령:
  start     시스템 시작
  stop      시스템 중지
  restart   재시작
  status    상태 보기(1회 요약)
  monitor   실시간 모니터(Ctrl+C 종료)
  update    프로그램 업데이트 (scripts/aivis-update.sh)
  autoupdate on|off|status|check|now   자동 업데이트(매일 새벽 — 검사 중이면 건너뜀, 실패하면 되돌림)
  logs      로그 보기(실시간)
  urls      접속 주소 표시
  backup    검사 DB 백업(지금 1회). 보관 위치 AIVIS_BACKUP_DIR(기본 $AIVIS_HOME/backups)
  restore [파일|--latest]   백업에서 검사 DB 되살리기(목록에서 고른다 — 중지·되살리기·시작까지)
  doctor [--full]   설치 점검 — 빠진 것·잘못된 것을 PASS/주의/FAIL 로 한 번에(아무것도 안 바꿈)
  password [reset]  관리자(admin) 초기 비밀번호 보기 · reset = 새 비밀번호 만들기(잊었을 때, sudo)
  selftest  자체 점검 — 검사기+MES 를 따로 띄워 수주~출하를 돌려 본다(운영 데이터·카메라 안 건드림, 약 1분)
  menu      번호 선택 메뉴 강제 실행
  help      이 도움말

예)  bash scripts/aivis.sh urls
     bash scripts/aivis.sh update --restart
TXT
}

# 검사 DB(독립형 sqlite) 온라인 백업 — 2026-10-10 점검 보완("파이 단독 DB 백업 없음").
# 검사 중에도 안전하다(sqlite 백업 API). SD 카드 고장 대비로 AIVIS_BACKUP_DIR 을
# USB 메모리/NAS 로 두기를 권한다. 매일 자동: deploy/aivis-backup.timer.
cmd_backup() {
  if $WORKER_ONLY; then say "이 파이는 워커 전용이라 검사 DB 가 없습니다 — 백업은 서버(1호기)에서 합니다."; return 0; fi
  local db="${AIVIS_DB_PATH:-$AIVIS_HOME/db/aivis.db}"
  local out="${AIVIS_BACKUP_DIR:-$AIVIS_HOME/backups}"
  local keep="${AIVIS_BACKUP_KEEP:-14}"
  if [ ! -f "$db" ]; then
    err "DB 파일이 없습니다: $db (AIVIS_DB_PATH 로 지정)"
    return 1
  fi
  say "검사 DB 백업: $db → $out (최근 ${keep}개 보관)"
  python3 "$REPO/services/api/tools/backup_sqlite.py" --db "$db" --out "$out" --keep "$keep" || return 1
  # MES DB(수주·작업지시·출하·클레임 — 손으로 넣은 기록, docs/MES.md). 있으면 함께.
  local mesdb="${AIVIS_MES_DB_PATH:-$AIVIS_HOME/db/mes.db}"
  if [ -f "$mesdb" ]; then
    say "MES DB 백업: $mesdb → $out"
    python3 "$REPO/services/api/tools/backup_sqlite.py" --db "$mesdb" --out "$out" \
      --keep "$keep" --prefix mes_
  fi
}

# 백업에서 되살리기(2026-12-11). 정전·SD 카드 오류로 DB 가 깨졌을 때 쓴다.
#   aivis.sh restore            목록에서 번호로 고른다
#   aivis.sh restore --latest   가장 최근 백업
#   aivis.sh restore <파일>     그 파일
# 프로그램을 멈추고 → 되살리고 → 다시 시작한다. 지금 DB 는 지우지 않고 옆에 비켜 둔다(scripts/restore.sh).
# 같은 시각에 뜬 MES 백업이 있으면 함께 되살린다(--no-mes 로 끔). 백업 뒤에 한 검사는 사라진다
# (아직 서버에 못 올리고 파이에 쌓여 있던 결과는 다시 올라온다).
cmd_restore() {
  if $WORKER_ONLY; then say "이 파이는 워커 전용이라 검사 DB 가 없습니다 — 되살리기는 서버(1호기)에서 합니다."; return 0; fi
  local out="${AIVIS_BACKUP_DIR:-$AIVIS_HOME/backups}" pick="" with_mes=true yes=false a
  for a in "$@"; do
    case "$a" in
      --latest) pick="latest" ;;
      --no-mes) with_mes=false ;;
      --yes|-y) yes=true ;;
      -*) err "알 수 없는 옵션: $a"; return 2 ;;
      *) pick="$a" ;;
    esac
  done
  local -a files=()
  mapfile -t files < <(ls -t "$out"/aivis_*.db.gz 2>/dev/null)
  if [ -z "$pick" ] || [ "$pick" = "latest" ]; then
    if [ "${#files[@]}" -eq 0 ]; then
      err "백업이 없습니다: $out  (다른 곳에 있으면  bash scripts/aivis.sh restore <파일>)"
      return 1
    fi
  fi
  if [ "$pick" = "latest" ]; then
    pick="${files[0]}"
  elif [ -z "$pick" ]; then
    [ -t 0 ] || { err "어느 백업인지 알려 주세요:  bash scripts/aivis.sh restore --latest  또는  restore <파일>"; return 2; }
    say "되살릴 백업을 고르세요(위가 최근):"
    local i n=${#files[@]}; [ "$n" -gt 15 ] && n=15
    for i in $(seq 1 "$n"); do
      printf '  %2d) %s  (%s)\n' "$i" "$(basename "${files[$((i-1))]}")" "$(du -h "${files[$((i-1))]}" 2>/dev/null | cut -f1)"
    done
    printf "  번호(그만두려면 Enter): "
    local choice; read -r choice || choice=""
    [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "$n" ] || { say "그만둡니다. 아무것도 바꾸지 않았습니다."; return 0; }
    pick="${files[$((choice-1))]}"
  fi
  [ -f "$pick" ] || { err "백업 파일이 없습니다: $pick"; return 1; }

  # 같은 회차의 MES 백업(이름의 시각이 같거나 몇 초 뒤). 두 DB 를 같은 시점으로 맞춰야 연계가 어긋나지 않는다.
  local mes="" stamp base; base="$(basename "$pick")"
  if $with_mes && [[ "$base" =~ ^aivis_([0-9]{8}_[0-9]{4}) ]]; then
    stamp="${BASH_REMATCH[1]}"
    mes="$(ls -t "$(dirname "$pick")"/mes_"${stamp}"*.db.gz 2>/dev/null | tail -1)"
  fi

  say "되살릴 백업: $pick"
  [ -n "$mes" ] && say "함께(MES):   $mes"
  if ! $yes; then
    [ -t 0 ] || { err "확인이 필요합니다 — 사람이 직접 실행하거나 --yes 를 붙이세요."; return 2; }
    printf "프로그램을 잠시 멈추고 이 백업 시점으로 되돌립니다. 그 뒤에 한 검사 기록은 사라집니다. 계속할까요? [y/N] "
    local ans; read -r ans || ans=""
    case "$ans" in y|Y|yes|YES|ㅇ) : ;; *) say "그만둡니다. 아무것도 바꾸지 않았습니다."; return 0 ;; esac
  fi

  cmd_stop || { err "프로그램을 멈추지 못해 그만둡니다. 아무것도 바꾸지 않았습니다."; return 1; }
  sleep 2
  local rc=0
  bash "$SCRIPT_DIR/restore.sh" --sqlite "$pick" --target "${AIVIS_DB_PATH:-$AIVIS_HOME/db/aivis.db}" --yes || rc=1
  if [ $rc -eq 0 ] && [ -n "$mes" ]; then
    bash "$SCRIPT_DIR/restore.sh" --sqlite "$mes" --target "${AIVIS_MES_DB_PATH:-$AIVIS_HOME/db/mes.db}" --yes \
      || warn "MES DB 는 되살리지 못했습니다(검사 DB 는 되살렸습니다)."
  fi
  [ $rc -eq 0 ] || err "되살리지 못했습니다 — 위 메시지를 그대로 개발사에 알려 주세요. 프로그램은 다시 시작합니다."
  cmd_start || true
  return $rc
}

# 설치 점검(2026-12-11) — 현장 전화 지원용. 아무것도 바꾸지 않는다.
cmd_doctor() {
  bash "$SCRIPT_DIR/aivis-doctor.sh" "$@"
}

# 관리자 비밀번호(2026-12-11). 설치 때 장비마다 무작위로 만든 값이 환경파일에 있다.
cmd_password() {
  case "${1:-show}" in
    show)
      if [ -r "$ENV_FILE" ]; then
        if [ -n "${AIVIS_ADMIN_PASSWORD:-}" ]; then
          say "관리자 로그인   아이디: admin   처음 비밀번호: $AIVIS_ADMIN_PASSWORD"
          say "${C_D}(나중에 바꿨다면 바꾼 값이 맞습니다. 잊었으면:  bash scripts/aivis.sh password reset)${C_0}"
        else
          say "이 설치에는 처음 비밀번호 기록이 없습니다(2026-12-11 이전 설치 — 처음 값은 aivis1234 였습니다)."
          warn "그 값 그대로면 같은 네트워크의 누구나 관리자로 들어올 수 있습니다. 바꾸기:  bash scripts/aivis.sh password reset"
        fi
      elif [ -e "$ENV_FILE" ]; then
        say "환경파일을 읽을 권한이 없습니다. 이렇게 보세요:  sudo bash scripts/aivis-secrets.sh --show"
      else
        say "환경파일이 없습니다($ENV_FILE) — 처음 값은 aivis1234 입니다."
        warn "공개된 기본값입니다. 무작위 값으로 바꾸기:  sudo bash scripts/aivis-secrets.sh  →  bash scripts/aivis.sh password reset"
      fi ;;
    reset)
      if [ "$(id -u)" = "0" ] || [ -w "$ENV_FILE" ]; then AIVIS_HOME="$AIVIS_HOME" bash "$SCRIPT_DIR/aivis-secrets.sh" --reset-admin-password
      else sudo env AIVIS_ENV_FILE="$ENV_FILE" AIVIS_HOME="$AIVIS_HOME" bash "$SCRIPT_DIR/aivis-secrets.sh" --reset-admin-password --user "$(id -un)"; fi ;;
    *) err "사용법: aivis.sh password [reset]"; return 2 ;;
  esac
}

# 끝없이 붙는 로그 파일을 잘라 둔다(매일 백업 타이머가 함께 부른다 — deploy/aivis-backup.service).
# 5MB 를 넘으면 마지막 1MB 만 남긴다. 쓰고 있는 프로그램이 있어도 안전하게 내용만 바꾼다.
cmd_trimlogs() {
  local f size
  for f in "$AIVIS_HOME/update/auto.log" "$STATE_DIR/logs/standalone.log"; do
    [ -f "$f" ] && [ -w "$f" ] || continue
    size="$(stat -c %s "$f" 2>/dev/null || echo 0)"
    [ "$size" -gt 5242880 ] || continue
    if tail -c 1048576 "$f" > "$f.trim" 2>/dev/null && cat "$f.trim" > "$f"; then
      say "로그 정리: $f ($((size / 1048576))MB → 1MB)"
    fi
    rm -f "$f.trim"
  done
  # 되살리기 때 비켜 둔 옛 DB 는 30일 뒤 지운다(크다 — 그대로 두면 디스크를 먹는다).
  find "$AIVIS_HOME/db" -maxdepth 1 -name '*.before-restore-*' -mtime +30 -delete 2>/dev/null || true
  return 0
}

menu() {
  while true; do
    echo
    echo "==============================================================="
    echo "            ${C_B}AIVIS 검사 시스템 조작${C_0}"
    echo "==============================================================="
    echo "   1) 시스템 시작          2) 시스템 중지"
    echo "   3) 재시작               4) 상태 보기"
    echo "   5) 실시간 모니터        6) 프로그램 업데이트"
    echo "   7) 로그 보기            8) 접속 주소 표시"
    echo "   9) 검사 DB 백업(지금)  10) 설치 점검(문제 찾기)"
    echo "  11) 자동 업데이트 상태   12) 백업에서 되살리기"
    echo "  13) 관리자 비밀번호 보기"
    echo "   0) 종료"
    echo "---------------------------------------------------------------"
    echo "   $(autoupdate_brief)"
    echo "==============================================================="
    printf "  번호를 입력하고 Enter: "
    local choice
    read -r choice || { echo; return 0; }
    case "$choice" in
      1) cmd_start ;;
      2) cmd_stop ;;
      3) cmd_restart ;;
      4) cmd_status ;;
      5) cmd_monitor ;;
      6) cmd_update ;;
      7) cmd_logs ;;
      8) show_urls ;;
      9) cmd_backup ;;
      10) cmd_doctor ;;
      11) cmd_autoupdate status ;;
      12) cmd_restore ;;
      13) cmd_password show ;;
      0|q|Q) say "종료합니다."; return 0 ;;
      "") ;;
      *) warn "1~13 또는 0 을 입력하세요." ;;
    esac
    if [ -t 0 ]; then
      printf "  ${C_D}계속하려면 Enter…${C_0}"
      read -r _ || true
    fi
  done
}

# --- 진입점 ------------------------------------------------------------------
CMD="${1:-}"
[ $# -gt 0 ] && shift
case "$CMD" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  restart) cmd_restart ;;
  status)  cmd_status ;;
  monitor) cmd_monitor "$@" ;;
  update)  cmd_update "$@" ;;
  logs)    cmd_logs ;;
  urls)    show_urls ;;
  backup)  cmd_backup ;;
  restore) cmd_restore "$@" ;;
  doctor)  cmd_doctor "$@" ;;
  password) cmd_password "$@" ;;
  trim-logs) cmd_trimlogs ;;
  selftest) cmd_selftest "$@" ;;
  autoupdate) cmd_autoupdate "$@" ;;
  menu)    menu ;;
  help|-h|--help) usage ;;
  "")
    if [ -t 0 ]; then
      menu
    else
      # 파이프/스크립트에서 인자 없이 실행 — 메뉴 대신 사용법
      usage
      exit 0
    fi
    ;;
  *) err "알 수 없는 명령: $CMD"; echo; usage; exit 2 ;;
esac
