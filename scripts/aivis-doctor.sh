#!/usr/bin/env bash
# =============================================================================
# AIVIS 설치 점검 — 빠진 것·잘못된 것을 한 번에 PASS / 주의 / FAIL 로 보여 준다 (2026-12-11)
# ---------------------------------------------------------------------------
# 현장 전화 지원용이다. 담당자가 이 화면을 그대로 캡처해 보내면 된다.
#
#     bash scripts/aivis.sh doctor          # 또는 bash scripts/aivis-doctor.sh
#     bash scripts/aivis.sh doctor --full   # 검사 DB 전체 무결성 검사까지(DB 가 크면 몇 분)
#
# 아무것도 바꾸지 않는다(읽기만 한다). 검사가 도는 중에 돌려도 된다.
# 보는 것: 프로그램 파일 · 파이썬 환경 · 화면 빌드 · 설정과 비밀값(권한 600, 공개된 기본값 여부) ·
#          부팅 자동시작과 매일 타이머(백업·자동 업데이트) · 포트 응답 · 디스크 · 검사 DB · 백업 ·
#          시계(인터넷 시각·시간대) · 카메라 · 전원/온도.
# 각 줄 아래 '→' 가 고치는 방법이다.
#
# 종료 코드: 0 = FAIL 없음, 1 = FAIL 있음.
# 환경변수: AIVIS_ENV_FILE(기본 /etc/aivis/standalone.env) · AIVIS_HOME · API_PORT 등(환경파일 값을 읽는다)
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
FULL=false
for a in "$@"; do
  case "$a" in
    --full) FULL=true ;;
    -h|--help) sed -n '3,/^# =\{10,\}/p' "${BASH_SOURCE[0]}" | sed 's/^#\( \|$\)//;s/^# \{0,1\}//'; exit 0 ;;
    *) echo "알 수 없는 옵션: $a"; exit 2 ;;
  esac
done

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31;1m'; C_B=$'\033[1m'; C_0=$'\033[0m'
else
  C_G=""; C_Y=""; C_R=""; C_B=""; C_0=""
fi
PASS=0; WARN=0; FAIL=0
section() { echo; echo "${C_B}── $* ──${C_0}"; }
pass() { PASS=$((PASS + 1)); echo "${C_G}[PASS]${C_0} $1"; }
warn() { WARN=$((WARN + 1)); echo "${C_Y}[주의]${C_0} $1"; [ -n "${2:-}" ] && echo "       → $2"; return 0; }
fail() { FAIL=$((FAIL + 1)); echo "${C_R}[FAIL]${C_0} $1"; [ -n "${2:-}" ] && echo "       → $2"; return 0; }
note() { echo "       $1"; }

# --- 어떤 설치인가 ------------------------------------------------------------------
SYSTEMD_DIR="${AIVIS_SYSTEMD_ROOT:-/etc/systemd}/system"
HAVE_SYSTEMCTL=false; command -v systemctl >/dev/null 2>&1 && HAVE_SYSTEMCTL=true
UNIT=""; KIND="direct"
if [ -f "$SYSTEMD_DIR/aivis-standalone.service" ]; then UNIT="aivis-standalone.service"; KIND="standalone"
else
  for u in aivis-vision.service aivis-vision-pi.service; do
    [ -f "$SYSTEMD_DIR/$u" ] && { UNIT="$u"; KIND="worker"; break; }
  done
fi
unit_get() { sed -n "s/^$1=//p" "$SYSTEMD_DIR/$UNIT" 2>/dev/null | head -1; }
SVC_USER=""; [ -n "$UNIT" ] && SVC_USER="$(unit_get User)"
[ -n "$SVC_USER" ] || SVC_USER="$(stat -c %U "$REPO" 2>/dev/null || id -un)"

# --- 설정 읽기(환경파일 → 없으면 기본값). 이미 환경변수로 준 값이 우선 ---------------
if [ "$KIND" = "worker" ]; then ENV_FILE="${AIVIS_ENV_FILE:-/etc/aivis/worker.env}"
else ENV_FILE="${AIVIS_ENV_FILE:-/etc/aivis/standalone.env}"; fi
env_file_get() { # KEY → 값(없으면 빈 값)
  [ -r "$ENV_FILE" ] || return 0
  sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$ENV_FILE" | tail -1 | sed -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}
conf() { # KEY 기본값 — 환경변수 > 환경파일 > 기본값
  local v="${!1:-}"
  [ -n "$v" ] || v="$(env_file_get "$1")"
  echo "${v:-$2}"
}
AIVIS_HOME="$(conf AIVIS_HOME /var/lib/aivis)"
API_PORT="$(conf API_PORT 8000)"
MES_PORT="$(conf MES_PORT 8100)"
HMI_PORT="$(conf HMI_PORT 5173)"
DASHBOARD_PORT="$(conf DASHBOARD_PORT 5174)"
RUN_MES="$(conf AIVIS_RUN_MES true)"
CAMERA="$(conf AIVIS_CAMERA picam)"
DB_PATH="$(conf AIVIS_DB_PATH "$AIVIS_HOME/db/aivis.db")"
BACKUP_DIR="$(conf AIVIS_BACKUP_DIR "$AIVIS_HOME/backups")"
API_PY="$(conf AIVIS_API_VENV "$REPO/services/api/.venv-api/bin/python")"
WORKER_PY="$(conf AIVIS_WORKER_VENV "$REPO/services/vision/.venv/bin/python")"
PY="python3"; command -v "$PY" >/dev/null 2>&1 || PY="python"

http_code() { # URL [JSON 본문] → HTTP 코드(연결 실패 000)
  "$PY" - "$@" <<'PY' 2>/dev/null || echo 000
import sys, urllib.request, urllib.error
url = sys.argv[1]
data = sys.argv[2].encode() if len(sys.argv) > 2 else None
req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
try:
    with urllib.request.urlopen(req, timeout=5) as r:
        print(r.status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("000")
PY
}

echo "==============================================================="
echo "  ${C_B}AIVIS 설치 점검${C_0}   $(date '+%Y-%m-%d %H:%M:%S %Z')   $(hostname 2>/dev/null)"
case "$KIND" in
  standalone) echo "  구성: 독립형(이 파이에 검사·화면·DB 전부)   서비스 계정: $SVC_USER" ;;
  worker)     echo "  구성: 워커 전용(2호기 이상 또는 클라우드 연결) — $UNIT   서비스 계정: $SVC_USER" ;;
  *)          echo "  구성: 부팅 자동시작 미등록(직접 실행)" ;;
esac
echo "==============================================================="

# =============================================================================
section "1. 프로그램"
if command -v git >/dev/null 2>&1 && git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
  pass "저장소 $REPO — $(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null) $(git -C "$REPO" log -1 --format='%h (%cd) %s' --date=format:'%m-%d %H:%M' 2>/dev/null | cut -c1-70)"
  DIRTY="$(git -C "$REPO" status --porcelain --untracked-files=no 2>/dev/null | wc -l)"
  [ "$DIRTY" -gt 0 ] && warn "저장소에 손댄 파일이 ${DIRTY}개 있습니다(업데이트 때 따로 보관됩니다)." "무엇인지 보기:  git -C $REPO status --short"
else
  fail "git 저장소가 아닙니다: $REPO — 업데이트를 받을 수 없습니다." "docs/OPERATIONS_PI.md §1-2 의 '폴더가 이미 있다면' 참조"
fi
MISSING=""
for f in scripts/aivis.sh scripts/aivis-standalone.sh scripts/aivis-update.sh scripts/aivis-autoupdate.sh scripts/serve-spa.py \
         services/api/main.py services/vision/worker/__main__.py services/api/tools/backup_sqlite.py; do
  [ -e "$REPO/$f" ] || MISSING="$MISSING $f"
done
if [ -z "$MISSING" ]; then pass "필수 파일 있음"; else fail "필수 파일이 없습니다:$MISSING" "최신으로 맞추기:  cd $REPO && git fetch origin main && git checkout -B main origin/main"; fi

# =============================================================================
section "2. 파이썬 환경"
if [ -x "$WORKER_PY" ]; then
  if ERR="$("$WORKER_PY" -c 'import numpy, cv2, httpx, aivis_types' 2>&1)"; then pass "검사 워커 환경(numpy·opencv·httpx·공용 스키마)"
  else fail "검사 워커 환경이 불완전합니다: $(echo "$ERR" | tail -1 | cut -c1-100)" "bash scripts/aivis-install.sh --no-build  (다시 실행하면 고칩니다)"; fi
  if "$WORKER_PY" -c 'import picamera2' >/dev/null 2>&1; then pass "카메라 라이브러리(picamera2)"
  elif [ "$CAMERA" = "picam" ]; then fail "카메라 라이브러리(picamera2)가 없습니다 — 실제 촬영이 안 됩니다." "sudo apt install -y python3-picamera2  → bash scripts/aivis-install.sh --no-build"
  else warn "카메라 라이브러리(picamera2) 없음 — 지금은 AIVIS_CAMERA=$CAMERA 라 괜찮습니다."; fi
else
  fail "검사 워커 파이썬 환경이 없습니다: $WORKER_PY" "bash scripts/aivis-install.sh"
fi
if [ "$KIND" != "worker" ]; then
  if [ -x "$API_PY" ]; then
    if ERR="$("$API_PY" -c 'import uvicorn, fastapi, sqlalchemy, aivis_types, reportlab, openpyxl' 2>&1)"; then pass "API 환경(fastapi·sqlalchemy·리포트)"
    else fail "API 환경이 불완전합니다: $(echo "$ERR" | tail -1 | cut -c1-100)" "bash scripts/aivis-install.sh --no-build"; fi
  else
    fail "API 파이썬 환경이 없습니다: $API_PY" "bash scripts/aivis-install.sh"
  fi

  section "3. 화면"
  for pair in "작업자 화면:apps/hmi/dist/index.html" "관리자 대시보드:apps/dashboard/dist/index.html"; do
    if [ -f "$REPO/${pair#*:}" ]; then pass "${pair%%:*} 빌드 있음"
    else warn "${pair%%:*} 빌드가 없습니다 — 그 화면이 열리지 않습니다(검사는 됩니다)." "bash scripts/aivis-install.sh  (화면 만들기 단계)"; fi
  done
fi

# =============================================================================
section "4. 설정 · 비밀값"
if [ ! -e "$ENV_FILE" ]; then
  if [ "$KIND" = "worker" ]; then fail "환경파일이 없습니다: $ENV_FILE" "docs/OPERATIONS_PI.md §10-3"
  else fail "환경파일이 없습니다: $ENV_FILE — 관리자 비밀번호·토큰 서명키가 공개된 기본값일 수 있습니다." "sudo bash scripts/aivis-secrets.sh  → bash scripts/aivis.sh restart"; fi
else
  MODE="$(stat -c %a "$ENV_FILE" 2>/dev/null)"; OWNER="$(stat -c %U "$ENV_FILE" 2>/dev/null)"
  if [ "$MODE" = "600" ] || [ "$MODE" = "400" ]; then pass "환경파일 $ENV_FILE (주인 $OWNER, 권한 $MODE)"
  else fail "환경파일 권한이 $MODE 입니다 — 다른 계정이 비밀값을 읽을 수 있습니다: $ENV_FILE" "sudo chmod 600 $ENV_FILE"; fi
  if [ -r "$ENV_FILE" ]; then
    if [ "$KIND" != "worker" ]; then
      JWT="$(env_file_get JWT_SECRET)"
      if [ -n "$JWT" ] && [ "$JWT" != "aivis-standalone-secret-change-me" ] && [ "$JWT" != "change-me" ] && [ "${#JWT}" -ge 24 ]; then pass "토큰 서명키(JWT_SECRET) 설정됨"
      elif [ -s "$AIVIS_HOME/secrets/jwt_secret" ] && { [ -z "$JWT" ] || [ "$JWT" = "aivis-standalone-secret-change-me" ]; }; then pass "토큰 서명키 — 프로그램이 만든 값 사용 중($AIVIS_HOME/secrets/jwt_secret)"
      else fail "토큰 서명키(JWT_SECRET)가 없거나 공개된 기본값·너무 짧은 값입니다." "sudo bash scripts/aivis-secrets.sh  → bash scripts/aivis.sh restart"; fi
    fi
    TOK="$(env_file_get AIVIS_SERVICE_TOKEN)"
    if [ -n "$TOK" ] && [ "$TOK" != "change-me-service-token" ]; then pass "워커 토큰(AIVIS_SERVICE_TOKEN) 설정됨"
    elif [ "$TOK" = "change-me-service-token" ]; then fail "워커 토큰이 예시 값 그대로입니다." "1호기(또는 클라우드)의 값으로 바꾸세요"
    elif [ "$KIND" = "worker" ]; then warn "워커 토큰이 없습니다 — 1호기에 토큰이 있으면 결과가 거부됩니다(401)." "1호기에서 sudo bash scripts/aivis-secrets.sh --show → 같은 값을 $ENV_FILE 에"
    else warn "워커 토큰이 없습니다 — 같은 네트워크의 누구나 검사 결과를 써 넣을 수 있습니다." "sudo bash scripts/aivis-secrets.sh  (카메라가 여러 대면 --service-token, 안내를 따르세요)"; fi
  else
    warn "환경파일을 읽을 권한이 없어 비밀값은 확인하지 못했습니다." "서비스 계정($OWNER)으로 실행하거나:  sudo bash scripts/aivis-doctor.sh"
  fi
fi

# =============================================================================
section "5. 부팅 자동시작 · 매일 타이머"
if ! $HAVE_SYSTEMCTL; then
  warn "이 시스템에는 systemd 가 없습니다 — 부팅 자동시작·타이머를 쓸 수 없습니다."
elif [ -z "$UNIT" ]; then
  fail "부팅 자동시작이 등록돼 있지 않습니다 — 전원을 껐다 켜면 검사가 시작되지 않습니다." "sudo bash scripts/aivis-install-service.sh"
else
  EXEC="$(unit_get ExecStart)"; WD="$(unit_get WorkingDirectory)"
  if [ "$KIND" = "standalone" ] && ! echo "$EXEC" | grep -qF "$REPO/scripts/aivis-standalone.sh"; then
    fail "등록된 서비스가 다른 폴더를 가리킵니다: $EXEC" "폴더를 옮겼다면 다시 등록:  sudo bash scripts/aivis-install-service.sh"
  elif [ "$KIND" = "worker" ] && [ -n "$WD" ] && [ ! -d "$WD" ]; then
    fail "등록된 서비스의 폴더가 없습니다: $WD" "$SYSTEMD_DIR/$UNIT 의 WorkingDirectory·ExecStart 를 실제 위치로"
  else pass "서비스 등록됨: $UNIT"; fi
  if systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then pass "부팅 때 자동 시작(enabled)"
  else fail "부팅 때 자동으로 시작하지 않습니다(disabled)." "sudo systemctl enable $UNIT"; fi
  if systemctl is-active --quiet "$UNIT" 2>/dev/null; then
    pass "지금 실행 중(active)"
    NR="$(systemctl show -p NRestarts --value "$UNIT" 2>/dev/null || echo 0)"
    [ "${NR:-0}" -ge 3 ] 2>/dev/null && warn "켠 뒤로 ${NR}번 저절로 다시 시작했습니다 — 무언가 반복해서 죽고 있습니다." "원인 보기:  journalctl -u $UNIT -n 80 --no-pager | grep -i -E 'error|실패|ERROR'"
  else
    fail "지금 실행 중이 아닙니다." "bash scripts/aivis.sh start   (안 되면 journalctl -u $UNIT -n 50)"
  fi
  if [ "$KIND" = "standalone" ]; then
    for other in aivis-vision.service aivis-vision-pi.service; do
      systemctl is-enabled --quiet "$other" 2>/dev/null && fail "워커 전용 서비스($other)도 켜져 있습니다 — 카메라 충돌·중복 검사." "sudo systemctl disable --now $other"
    done
  fi
  # 타이머
  TIMERS="aivis-autoupdate.timer:자동 업데이트:sudo bash scripts/aivis-install-service.sh --autoupdate-only"
  [ "$KIND" = "standalone" ] && TIMERS="aivis-backup.timer:매일 DB 백업:sudo bash scripts/aivis-install-service.sh --backup-only
$TIMERS"
  while IFS=: read -r t label fix; do
    [ -n "$t" ] || continue
    if [ ! -f "$SYSTEMD_DIR/$t" ]; then warn "$label 타이머가 등록돼 있지 않습니다." "$fix"
    elif systemctl is-active --quiet "$t" 2>/dev/null; then
      NEXT="$(systemctl show -p NextElapseUSecRealtime --value "$t" 2>/dev/null)"
      pass "$label 타이머 동작 중${NEXT:+ (다음: $NEXT)}"
    else warn "$label 타이머가 꺼져 있습니다." "sudo systemctl enable --now $t"; fi
  done <<<"$TIMERS"
  if [ -f "$AIVIS_HOME/update/auto.off" ] || [ "$(conf AIVIS_AUTO_UPDATE on)" = "off" ]; then note "자동 업데이트는 '꺼짐' 으로 설정돼 있습니다(켜기: bash scripts/aivis.sh autoupdate on)."; fi
  if [ -f "$AIVIS_HOME/update/auto.json" ]; then
    AU="$("$PY" - "$AIVIS_HOME/update/auto.json" <<'PY' 2>/dev/null
import json, sys, time
d = json.load(open(sys.argv[1], encoding="utf-8"))
t = time.strftime("%m-%d %H:%M", time.localtime(d.get("last_run_at") or 0))
print(f'{d.get("result","?")}|{t} — {str(d.get("message",""))[:90]}')
PY
)"
    case "${AU%%|*}" in
      failed|rolled_back) warn "마지막 자동 업데이트가 실패했습니다: ${AU#*|}" "로그:  tail -40 $AIVIS_HOME/update/auto.log" ;;
      "") : ;;
      *) note "마지막 자동 업데이트: ${AU#*|}" ;;
    esac
  fi
fi
# 카메라 접근 그룹(video). 서비스 유닛이 그룹을 직접 주면(Group=/SupplementaryGroups=) 계정이 그 그룹에
# 없어도 된다. 유닛이 이름을 적은 그룹이 시스템에 없으면 서비스가 아예 뜨지 않는다(217/GROUP).
UNIT_GROUPS=""
[ -n "$UNIT" ] && UNIT_GROUPS="$(unit_get Group) $(unit_get SupplementaryGroups)"
for g in $UNIT_GROUPS; do
  [ "$g" = "$SVC_USER" ] && continue
  getent group "$g" >/dev/null 2>&1 || fail "서비스가 쓰는 그룹 '$g' 가 이 시스템에 없습니다 — 서비스가 시작되지 않습니다." "sudo groupadd $g  → sudo systemctl restart $UNIT"
done
if getent group video >/dev/null 2>&1; then
  if echo " $UNIT_GROUPS " | grep -q " video "; then pass "카메라 접근 그룹(video) — 서비스 설정으로 부여됨"
  elif [ "$SVC_USER" = "root" ] || id -nG "$SVC_USER" 2>/dev/null | tr ' ' '\n' | grep -qx video; then pass "서비스 계정 $SVC_USER 가 카메라에 접근할 수 있음(video 그룹)"
  else fail "서비스 계정 $SVC_USER 가 video 그룹에 없습니다 — 카메라를 열지 못합니다." "sudo usermod -aG video $SVC_USER  → 재부팅"; fi
fi

# =============================================================================
section "6. 응답(포트)"
if [ "$KIND" = "worker" ]; then
  API_URL="$(env_file_get AIVIS_API_URL)"
  if [ -z "$API_URL" ]; then warn "AIVIS_API_URL 을 읽지 못했습니다($ENV_FILE)."
  else
    CODE="$(http_code "${API_URL%/}/health")"
    if [ "$CODE" = "200" ]; then pass "서버 응답 정상: $API_URL"
    else fail "서버가 답하지 않습니다(코드 $CODE): $API_URL — 결과는 파이에 쌓였다가 연결되면 올라갑니다." "1호기 전원·네트워크·주소(IP) 확인"; fi
  fi
else
  CODE="$(http_code "http://127.0.0.1:$API_PORT/health")"
  API_UP=false
  if [ "$CODE" = "200" ]; then pass "API 응답 정상(:$API_PORT)"; API_UP=true
  else fail "API 가 답하지 않습니다(:$API_PORT, 코드 $CODE)." "bash scripts/aivis.sh restart   (안 되면 bash scripts/aivis.sh logs)"; fi
  if [ "$RUN_MES" = "true" ]; then
    CODE="$(http_code "http://127.0.0.1:$MES_PORT/health")"
    if [ "$CODE" = "200" ]; then pass "MES 응답 정상(:$MES_PORT)"; else warn "MES 가 답하지 않습니다(:$MES_PORT, 코드 $CODE) — 검사는 되지만 MES 화면·연계가 멈춥니다." "bash scripts/aivis.sh logs 에서 'mes' 줄 확인"; fi
  fi
  for pair in "작업자 화면:$HMI_PORT:apps/hmi/dist/index.html" "관리자 대시보드:$DASHBOARD_PORT:apps/dashboard/dist/index.html"; do
    IFS=: read -r label port dist <<<"$pair"
    [ -f "$REPO/$dist" ] || continue
    CODE="$(http_code "http://127.0.0.1:$port/")"
    if [ "$CODE" = "200" ]; then pass "$label 열림(:$port)"; else fail "$label 이 열리지 않습니다(:$port, 코드 $CODE)." "bash scripts/aivis.sh restart"; fi
  done
  if $API_UP; then
    # 공개된 기본 비밀번호로 로그인이 되는가(되면 안 된다).
    LEAK=""
    for pw in aivis1234 admin1234; do
      [ "$(http_code "http://127.0.0.1:$API_PORT/auth/login" "{\"username\":\"admin\",\"password\":\"$pw\"}")" = "200" ] && LEAK="$pw"
    done
    if [ -n "$LEAK" ]; then fail "관리자(admin)가 공개된 기본 비밀번호($LEAK)로 로그인됩니다." "sudo bash scripts/aivis-secrets.sh --reset-admin-password"
    else pass "관리자 비밀번호가 공개된 기본값이 아님"; fi
    # 워커가 살아 있는가(관리자 비밀번호를 읽을 수 있을 때만).
    ADMIN_PW="$(conf AIVIS_ADMIN_PASSWORD "")"
    if [ -n "$ADMIN_PW" ]; then
      WK="$(AIVIS_DOCTOR_PW="$ADMIN_PW" "$PY" - "http://127.0.0.1:$API_PORT" <<'PY' 2>/dev/null
import json, os, sys, urllib.request
base = sys.argv[1]
def call(path, body=None, tok=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok} if tok else {})})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read())
tok = call("/auth/login", {"username": "admin", "password": os.environ["AIVIS_DOCTOR_PW"]})["access_token"]
s = call("/system/status", tok=tok)["services"]
ws = s.get("workers") or []
rank = {"up": 0, "stale": 1, "down": 2}
worst = max([s.get("worker", "?")] + [w.get("state", "?") for w in ws], key=lambda x: rank.get(x, -1))   # 한 대라도 죽었으면 그 상태
print(worst + "|" + ", ".join(f'{w.get("cam_id")}={w.get("state")}' for w in ws))
PY
)"
      WK_DETAIL=""; case "$WK" in *"|"?*) WK_DETAIL=" (${WK#*|})" ;; esac
      case "${WK%%|*}" in
        up) pass "검사 워커 응답 정상$WK_DETAIL" ;;
        stale) warn "검사 워커가 느리게 답합니다(응답지연)$WK_DETAIL." "잠시 뒤 다시 보고, 계속되면 bash scripts/aivis.sh restart" ;;
        down) fail "검사 워커가 멈췄습니다$WK_DETAIL." "bash scripts/aivis.sh logs 로 마지막 오류 확인 → bash scripts/aivis.sh restart" ;;
        *) note "검사 워커 상태는 확인하지 못했습니다(관리자 비밀번호가 바뀌었을 수 있음) — bash scripts/aivis.sh status 로 보세요." ;;
      esac
    fi
  fi
fi

# =============================================================================
section "7. 저장 공간 · 검사 DB · 백업"
if [ -d "$AIVIS_HOME" ]; then
  HOME_OWNER="$(stat -c %U "$AIVIS_HOME" 2>/dev/null)"
  if [ "$HOME_OWNER" = "$SVC_USER" ] || { [ "$(id -un)" = "$SVC_USER" ] && [ -w "$AIVIS_HOME" ]; }; then pass "데이터 폴더 $AIVIS_HOME (주인 $HOME_OWNER)"
  else fail "데이터 폴더 주인이 $HOME_OWNER 입니다 — 서비스 계정($SVC_USER)이 쓰지 못할 수 있습니다: $AIVIS_HOME" "sudo chown -R $SVC_USER: $AIVIS_HOME"; fi
  read -r AVAIL_MB USE_PCT <<<"$(df -Pm "$AIVIS_HOME" 2>/dev/null | awk 'NR==2{gsub("%","",$5); print $4, $5}')"
  if [ -n "${AVAIL_MB:-}" ]; then
    if [ "$AVAIL_MB" -lt 1000 ]; then fail "디스크 여유 ${AVAIL_MB}MB(사용 ${USE_PCT}%) — 저장·업데이트가 실패합니다." "bash scripts/aivis-clean-images.sh  (무엇을 지울지 본 뒤 --yes)"
    elif [ "$AVAIL_MB" -lt 3000 ] || [ "$USE_PCT" -ge 85 ]; then warn "디스크 여유 ${AVAIL_MB}MB(사용 ${USE_PCT}%) — 곧 부족해집니다." "bash scripts/aivis-clean-images.sh   또는 사진 보관일을 줄입니다(docs/OPERATIONS_PI.md §7-2)"
    else pass "디스크 여유 ${AVAIL_MB}MB(사용 ${USE_PCT}%)"; fi
  fi
  IUSE="$(df -Pi "$AIVIS_HOME" 2>/dev/null | awk 'NR==2{gsub("%","",$5); print $5}')"
  [ -n "${IUSE:-}" ] && [ "$IUSE" != "-" ] && [ "$IUSE" -ge 90 ] 2>/dev/null && warn "파일 개수 한도(inode)를 ${IUSE}% 썼습니다 — 용량이 남아도 저장이 실패할 수 있습니다." "bash scripts/aivis-clean-images.sh"
  if [ -d "$AIVIS_HOME/spool" ]; then
    SPOOL_N="$(find "$AIVIS_HOME/spool" -type f -name '*.json' -not -path '*/dead/*' 2>/dev/null | wc -l)"
    DEAD_N="$(find "$AIVIS_HOME/spool/dead" -type f -name '*.json' 2>/dev/null | wc -l)"
    if [ "$SPOOL_N" -gt 200 ]; then warn "아직 서버에 올리지 못한 검사 결과가 ${SPOOL_N}건 쌓여 있습니다." "API 응답이 정상인지 확인(위 6번). 연결되면 저절로 올라갑니다"
    else pass "미전송 검사 결과 ${SPOOL_N}건"; fi
    # 서버가 '거부' 한 결과(401 토큰 불일치·형식 오류)는 다시 보내지 않고 따로 모인다 — 저절로 올라가지 않는다.
    [ "$DEAD_N" -gt 0 ] && warn "서버가 거부한 검사 결과가 ${DEAD_N}건 있습니다($AIVIS_HOME/spool/dead) — 워커 토큰이 서버와 다를 때 생깁니다." "토큰을 맞춘 뒤(위 4번) 개발사에 알려 주세요. 파일은 지우지 마세요"
  fi
elif [ "$KIND" = "direct" ]; then
  warn "데이터 폴더가 아직 없습니다: $AIVIS_HOME (한 번도 시작하지 않음)"
else
  fail "데이터 폴더가 없습니다: $AIVIS_HOME" "bash scripts/aivis.sh start  (처음 시작할 때 만들어집니다)"
fi
if [ "$KIND" != "worker" ]; then
  if [ -f "$DB_PATH" ]; then
    DB_MB=$(( $(stat -c %s "$DB_PATH" 2>/dev/null || echo 0) / 1048576 ))
    if $FULL || [ "$DB_MB" -le 300 ]; then
      DBRES="$("$PY" - "$DB_PATH" <<'PY' 2>&1
import sqlite3, sys
try:
    con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=10)
    res = con.execute("PRAGMA quick_check").fetchone()[0]
    n, last = con.execute("SELECT count(*), max(inspected_at) FROM inspection").fetchone()
    print(f"{res}|검사 {n}건, 마지막 {str(last)[:19] if last else '-'} (UTC)")
except Exception as exc:
    print(f"error|{exc}")
PY
)"
      case "${DBRES%%|*}" in
        ok) pass "검사 DB 정상(${DB_MB}MB) — ${DBRES#*|}" ;;
        error) fail "검사 DB 를 읽지 못했습니다: ${DBRES#*|}" "백업에서 되살리기:  bash scripts/aivis.sh restore" ;;
        *) fail "검사 DB 가 손상됐습니다: $(echo "$DBRES" | head -1 | cut -c1-100)" "백업에서 되살리기:  bash scripts/aivis.sh restore" ;;
      esac
    else
      note "검사 DB ${DB_MB}MB — 커서 무결성 검사는 건너뜁니다(하려면: bash scripts/aivis.sh doctor --full)."
    fi
  else
    warn "검사 DB 가 아직 없습니다: $DB_PATH (한 번도 시작하지 않음)"
  fi
  LATEST="$(ls -t "$BACKUP_DIR"/aivis_*.db.gz 2>/dev/null | head -1)"
  if [ -n "$LATEST" ]; then
    AGE_H=$(( ( $(date +%s) - $(stat -c %Y "$LATEST") ) / 3600 ))
    N_BK="$(ls "$BACKUP_DIR"/aivis_*.db.gz 2>/dev/null | wc -l)"
    if [ "$AGE_H" -le 36 ]; then pass "DB 백업 ${N_BK}개, 가장 최근 ${AGE_H}시간 전 ($BACKUP_DIR)"
    else warn "가장 최근 DB 백업이 ${AGE_H}시간 전입니다 — 매일 백업이 돌지 않고 있습니다." "지금 한 번: bash scripts/aivis.sh backup   타이머: systemctl status aivis-backup.timer"; fi
    if [ -f "$DB_PATH" ] && [ "$(stat -c %d "$BACKUP_DIR" 2>/dev/null)" = "$(stat -c %d "$DB_PATH" 2>/dev/null)" ]; then
      note "백업이 DB 와 같은 디스크(SD 카드)에 있습니다 — 카드가 고장 나면 함께 잃습니다. USB·NAS 권장(AIVIS_BACKUP_DIR)."
    fi
  elif [ -f "$DB_PATH" ]; then
    warn "DB 백업이 하나도 없습니다($BACKUP_DIR) — SD 카드가 고장 나면 검사 이력을 전부 잃습니다." "지금 한 번: bash scripts/aivis.sh backup   매일 자동: sudo bash scripts/aivis-install-service.sh --backup-only"
  fi
fi

# =============================================================================
section "8. 시계"
if command -v timedatectl >/dev/null 2>&1; then
  SYNC="$(timedatectl show -p NTPSynchronized --value 2>/dev/null)"
  TZ_NAME="$(timedatectl show -p Timezone --value 2>/dev/null)"
  case "$SYNC" in
    yes) pass "시계가 인터넷 시각과 맞춰져 있음 ($(date '+%Y-%m-%d %H:%M'))" ;;
    no)  warn "시계가 인터넷 시각과 맞춰지지 않았습니다(현재 $(date '+%Y-%m-%d %H:%M')) — 정전 뒤에는 검사 시각이 틀어집니다." "네트워크 연결 확인. 인터넷이 없는 현장이면 사내 시각 서버를 /etc/systemd/timesyncd.conf 의 NTP= 에 적습니다" ;;
    *)   note "시계 동기 상태를 확인하지 못했습니다." ;;
  esac
  if [ -n "$TZ_NAME" ]; then
    if [ "$TZ_NAME" = "Asia/Seoul" ]; then pass "시간대 Asia/Seoul"
    else warn "시간대가 $TZ_NAME 입니다 — 매일 백업(02:20)·자동 업데이트(03:30)가 한국 시각이 아닌 때에 돕니다." "sudo timedatectl set-timezone Asia/Seoul"; fi
  fi
else
  note "timedatectl 이 없어 시계 동기 상태는 확인하지 못했습니다(현재 $(date '+%Y-%m-%d %H:%M %Z'))."
fi
[ "$(date +%Y)" -lt 2026 ] && fail "시계가 $(date +%Y)년입니다 — 검사 시각이 전부 틀립니다." "네트워크를 연결해 시각을 맞추거나:  sudo date -s '2026-12-11 09:00'"

# =============================================================================
section "9. 장비"
CAM_CMD="$(command -v rpicam-hello 2>/dev/null || command -v libcamera-hello 2>/dev/null || true)"
if [ "$CAMERA" != "picam" ]; then note "AIVIS_CAMERA=$CAMERA — 실제 카메라를 쓰지 않는 설정입니다."
elif [ -n "$CAM_CMD" ]; then
  if "$CAM_CMD" --list-cameras 2>/dev/null | grep -qiE "imx|ov[0-9]|[0-9]+ *: "; then pass "카메라 인식됨"
  else fail "카메라가 인식되지 않습니다." "전원을 완전히 끄고 리본 케이블 방향·체결 확인(docs/OPERATIONS_PI.md §7-1)"; fi
else
  warn "카메라 확인 명령(rpicam-hello)이 없어 카메라 인식은 확인하지 못했습니다."
fi
if command -v vcgencmd >/dev/null 2>&1; then
  THR="$(vcgencmd get_throttled 2>/dev/null | sed 's/.*=//')"
  case "$THR" in
    0x0) pass "전원 정상(저전압·스로틀 기록 없음)" ;;
    "") : ;;
    *) if [ $(( THR & 0x1 )) -ne 0 ]; then fail "지금 전압이 부족합니다($THR)." "정품 5V/3A 어댑터를 파이에 직접 연결(허브·연장선 금지)"
       else warn "켠 뒤로 저전압/스로틀이 있었습니다($THR) — 카메라 오류·SD 카드 손상의 흔한 원인입니다." "정품 5V/3A 어댑터·짧은 케이블 사용"; fi ;;
  esac
fi
if [ -r /sys/class/thermal/thermal_zone0/temp ]; then
  T=$(( $(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo 0) / 1000 ))
  if [ "$T" -ge 80 ]; then fail "CPU 온도 ${T}℃ — 성능이 떨어지고 멈출 수 있습니다." "환기·방열판·팬 확인"
  elif [ "$T" -ge 70 ]; then warn "CPU 온도 ${T}℃ — 높습니다." "환기·방열판 확인"
  elif [ "$T" -gt 0 ]; then pass "CPU 온도 ${T}℃"; fi
fi
MEM_AVAIL="$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo 2>/dev/null)"
if [ -n "${MEM_AVAIL:-}" ]; then
  if [ "$MEM_AVAIL" -lt 300 ]; then warn "쓸 수 있는 메모리 ${MEM_AVAIL}MB — 부족합니다." "bash scripts/aivis.sh restart 후에도 같으면 개발사에 알려 주세요"
  else pass "쓸 수 있는 메모리 ${MEM_AVAIL}MB"; fi
fi
if $HAVE_SYSTEMCTL && [ -d /run/systemd/system ]; then
  if [ -f "${AIVIS_SYSTEMD_ROOT:-/etc/systemd}/journald.conf.d/aivis.conf" ]; then pass "시스템 로그 상한 설정 있음"
  else warn "시스템 로그 상한이 없습니다 — 몇 달 뒤 로그가 SD 카드의 최대 10% 를 차지합니다." "sudo bash scripts/aivis-install-service.sh  (다시 실행하면 넣습니다)"; fi
fi

# =============================================================================
echo
echo "==============================================================="
if [ "$FAIL" -gt 0 ]; then
  echo "  결과: ${C_R}FAIL ${FAIL}${C_0} · 주의 ${WARN} · PASS ${PASS}   — [FAIL] 줄의 '→' 를 위에서부터 따라 하세요."
elif [ "$WARN" -gt 0 ]; then
  echo "  결과: ${C_G}FAIL 없음${C_0} · ${C_Y}주의 ${WARN}${C_0} · PASS ${PASS}   — 검사는 됩니다. [주의] 는 시간 날 때 고치세요."
else
  echo "  결과: ${C_G}모두 PASS (${PASS})${C_0}"
fi
echo "  해결이 안 되면 이 화면을 그대로 캡처해 개발사에 보내 주세요."
echo "==============================================================="
[ "$FAIL" -eq 0 ]
