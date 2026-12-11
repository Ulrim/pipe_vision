#!/usr/bin/env bash
# =============================================================================
# AIVIS 독립형(모드 B) 런처 — 라즈베리파이/단일 호스트 1대에서 전체 스택 원클릭 기동:
#   api(sqlite) + 검사 워커(picam|sim) + HMI 화면(:5173) + 관리자 대시보드(:5174)
# 클라우드/네트워크 불필요. 데이터는 로컬(sqlite + 파일)에 저장.
# 화면 서빙은 scripts/serve-spa.py(표준 라이브러리 SPA 폴백 서버)를 사용한다.
#
# 사용:
#   bash scripts/aivis-standalone.sh          # 포그라운드 실행, Ctrl+C 로 전체 종료
# 주요 환경변수(선택, 기본값 있음):
#   AIVIS_HOME=/var/lib/aivis     데이터 루트(db/images/spool)
#   API_PORT=8000                 api 포트
#   AIVIS_CAMERA=picam            picam(실카메라) | sim(무카메라 테스트)
#   AIVIS_ITEM_CODE=HP12          검사 품목
#   AIVIS_ADMIN_PASSWORD=...      시드 admin 비번(첫 로그인용). 설치기가 무작위로 만들어
#                                 /etc/aivis/standalone.env 에 넣는다(scripts/aivis-secrets.sh)
#   JWT_SECRET=...                토큰 서명키. 없으면 $AIVIS_HOME/secrets/jwt_secret 에 한 번 만들어 계속 쓴다
#   AIVIS_SERVICE_TOKEN=...       워커→API 내부 토큰(있으면 API 가 워커 호출에 이 값을 요구한다)
#   AIVIS_SERVE_HMI=true          HMI 정적 서빙(apps/hmi/dist) on/off
#   AIVIS_SERVE_DASHBOARD=true    대시보드 정적 서빙(apps/dashboard/dist) on/off
#   HMI_PORT=5173 / DASHBOARD_PORT=5174   화면 포트
#   AIVIS_RUN_MES=true / MES_PORT=8100     품질·생산실적 MES(docs/MES.md)
#   AIVIS_API_VENV / AIVIS_WORKER_VENV   각 python 실행경로 오버라이드(고급)
#   AIVIS_HEALTH_FAILS=6 / AIVIS_HEALTH_INTERVAL_S=30   API 가 이만큼 연속으로 답이 없으면 API 를
#                                 끝내고 다시 띄운다(무인 운영 — 기본 3분). 0 이면 보지 않는다
#   AIVIS_CLOCK_WAIT_S=20         부팅 직후 시계(NTP)가 맞춰지기를 기다리는 최대 시간(초). 0 = 안 기다림
#
# 프로세스 감시(2026-12-11): 워커가 죽으면 전체를 내린다 → systemd(Restart=always)가 통째로 다시
# 띄운다. API·MES·화면 서버는 죽으면 그것만 다시 띄운다(검사는 멈추지 않는다 — 결과는 스풀에 쌓인다).
# =============================================================================
set -euo pipefail

# --- 저장소 루트(스크립트 위치 기준) ---
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"

# --- 설정(환경변수 오버라이드 가능) ---
AIVIS_HOME="${AIVIS_HOME:-/var/lib/aivis}"
API_PORT="${API_PORT:-8000}"
AIVIS_CAMERA="${AIVIS_CAMERA:-picam}"
AIVIS_ITEM_CODE="${AIVIS_ITEM_CODE:-HP12}"
# 관리자 초기 비밀번호·토큰 서명키는 설치기가 무작위로 만들어 /etc/aivis/standalone.env(권한 600)에
# 넣는다(scripts/aivis-secrets.sh). 아래 기본 비밀번호는 설치기를 거치지 않은 실행(개발·시험)과
# 2026-12-11 이전 설치용이다 — 그 경우 기동할 때 경고를 남긴다.
LEGACY_ADMIN_PASSWORD="aivis1234"
LEGACY_JWT_SECRET="aivis-standalone-secret-change-me"   # 공개 저장소에 적혀 있던 값 — 더는 쓰지 않는다
AIVIS_ADMIN_PASSWORD="${AIVIS_ADMIN_PASSWORD:-$LEGACY_ADMIN_PASSWORD}"
JWT_SECRET="${JWT_SECRET:-}"
AIVIS_WORKER_INTERVAL_MS="${AIVIS_WORKER_INTERVAL_MS:-1500}"
AIVIS_SERVE_HMI="${AIVIS_SERVE_HMI:-true}"
AIVIS_SERVE_DASHBOARD="${AIVIS_SERVE_DASHBOARD:-true}"
HMI_PORT="${HMI_PORT:-5173}"
DASHBOARD_PORT="${DASHBOARD_PORT:-5174}"
# 품질·생산실적 MES(2026-10-14). 끄려면 AIVIS_RUN_MES=false.
AIVIS_RUN_MES="${AIVIS_RUN_MES:-true}"
MES_PORT="${MES_PORT:-8100}"

IMAGES_DIR="$AIVIS_HOME/images"
SPOOL_DIR="$AIVIS_HOME/spool"
DB_PATH="$AIVIS_HOME/db/aivis.db"

# venv python 경로(오버라이드 가능). 기본: api 는 전용 venv, worker 는
# --system-site-packages venv(picamera2/cv2 상속, docs STEP 3 에서 생성).
API_VENV="${AIVIS_API_VENV:-$REPO/services/api/.venv-api/bin/python}"
WORKER_VENV="${AIVIS_WORKER_VENV:-$REPO/services/vision/.venv/bin/python}"

log() { echo "[standalone] $*"; }

# --- 옛 버전 조기 감지 ------------------------------------------------------
# 현장 운영 도구가 없는 옛 코드를 받아두면 사용자는 "No such file or directory"
# 만 보고 원인을 알 수 없다. 여기서 미리 알려준다(막지는 않는다 — 기동 자체는
# 가능하므로). 지금은 기본 브랜치(main)에 모두 반영돼 있어 main 으로 맞추면 된다.
if [ -z "${AIVIS_SKIP_BRANCH_CHECK:-}" ] && command -v git >/dev/null 2>&1; then
  if [ ! -f "$REPO/scripts/aivis.sh" ] || [ ! -f "$REPO/scripts/aivis-update.sh" ]; then
    _cur_branch="$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
    echo "[standalone] ================================================================"
    echo "[standalone]  주의: 현장 운영 도구가 없는 버전입니다 (브랜치: $_cur_branch)"
    echo "[standalone]  최신으로 맞추려면:"
    echo "[standalone]    cd $REPO"
    echo "[standalone]    git fetch origin main"
    echo "[standalone]    git checkout -B main origin/main"
    echo "[standalone] ================================================================"
  fi
fi

mkdir -p "$IMAGES_DIR" "$SPOOL_DIR" "$(dirname "$DB_PATH")"

# --- 저장 실패 백업 폴더(API 가 DB 에 못 쓴 검사결과를 잠시 두는 곳) ---------------
# 기본값이 저장소 안(services/api/local_queue)이라, 업데이트의 `git stash -u` 가 '이 파이에서 생긴 파일'로 보고
# 치워 버렸다(백업한 검사결과가 stash 속으로 사라진다). 데이터 폴더로 옮기고, 전에 쌓인 것이 있으면 데려온다(2026-12-11).
QUEUE_DIR="${AIVIS_LOCAL_QUEUE_DIR:-$AIVIS_HOME/queue}"
mkdir -p "$QUEUE_DIR"
OLD_QUEUE="$REPO/services/api/local_queue"
if [ "$QUEUE_DIR" != "$OLD_QUEUE" ] && [ -d "$OLD_QUEUE" ]; then
  find "$OLD_QUEUE" -maxdepth 1 -type f -name '*.json' -exec mv -n {} "$QUEUE_DIR"/ \; 2>/dev/null || true
fi
export AIVIS_LOCAL_QUEUE_DIR="$QUEUE_DIR"

# --- 토큰 서명키(JWT_SECRET) -------------------------------------------------
# 종전 기본값은 공개 저장소에 그대로 적혀 있었다 — 그 값으로 서명하면 같은 네트워크의 누구나
# 관리자 로그인 토큰을 만들어 낼 수 있다. 값이 없거나 그 옛 기본값이면 이 장비만의 무작위 값을
# 한 번 만들어 $AIVIS_HOME/secrets/jwt_secret(주인만 읽기)에 두고 계속 쓴다. 처음 바뀔 때
# 로그인해 있던 화면은 한 번 다시 로그인해야 한다(검사·데이터에는 영향 없음).
if [ -z "$JWT_SECRET" ] || [ "$JWT_SECRET" = "$LEGACY_JWT_SECRET" ]; then
  SECRET_FILE="$AIVIS_HOME/secrets/jwt_secret"
  if [ ! -s "$SECRET_FILE" ]; then
    if ( umask 077 && mkdir -p "$(dirname "$SECRET_FILE")" \
         && python3 -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_FILE.tmp" \
         && [ -s "$SECRET_FILE.tmp" ] && mv -f "$SECRET_FILE.tmp" "$SECRET_FILE" ) 2>/dev/null; then
      log "토큰 서명키가 설정돼 있지 않아 새로 만들었습니다: $SECRET_FILE (화면은 한 번 다시 로그인)"
    fi
  fi
  if [ -s "$SECRET_FILE" ]; then
    JWT_SECRET="$(cat "$SECRET_FILE")"
  else
    # 저장하지 못했다(읽기 전용 등) — 이번 실행 동안만 쓰는 값. 재시작하면 다시 로그인해야 한다.
    JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    log "WARN: 토큰 서명키를 $SECRET_FILE 에 저장하지 못했습니다 — 재시작할 때마다 다시 로그인해야 합니다."
  fi
fi

# --- api venv 준비 ---------------------------------------------------------
# 버그수정: 과거엔 .venv-api/bin/python "존재"만 확인해서, venv 는 생겼는데
# pip 설치가 실패/중단된 경우("No module named uvicorn") 그대로 기동 실패했다.
# → venv 가 있어도 핵심 모듈 import 검사에 실패하면 의존 설치를 (재)실행한다.
api_deps_ok() {
  # reportlab/openpyxl 포함: 월간 리포트(M12)가 requirements 에 추가된 뒤
  # 구버전 venv(추가 전 생성)가 이 검사를 통과해 버리면 /kpi/report 가
  # 런타임 500 으로 죽는다 — 핵심 기능 모듈은 전부 import 검사에 넣는다.
  "$API_VENV" -c "import uvicorn, fastapi, sqlalchemy, aivis_types, reportlab, openpyxl" >/dev/null 2>&1
}

install_api_deps() {
  # 설치 로그는 숨기지 않는다(-q 금지) — 실패 지점을 현장에서 바로 볼 수 있게.
  log "api 의존 설치 (재)실행 중… (파이에서 수 분 걸릴 수 있음, 로그 그대로 출력)"
  "$API_VENV" -m pip install --upgrade pip
  "$API_VENV" -m pip install -r "$REPO/services/api/requirements.txt"
  "$API_VENV" -m pip install -e "$REPO/packages/shared-types/python"
}

if [ ! -x "$API_VENV" ]; then
  if [ -n "${AIVIS_API_VENV:-}" ]; then
    log "ERROR: api python 없음: $API_VENV (AIVIS_API_VENV 경로를 확인하라)"
    exit 1
  fi
  log "api venv 생성: $REPO/services/api/.venv-api"
  python3 -m venv "$REPO/services/api/.venv-api"
fi
if ! api_deps_ok; then
  log "api venv 의존 미비 감지(uvicorn/fastapi/sqlalchemy/aivis_types import 실패) → 설치 시작"
  install_api_deps || {
    log "ERROR: api 의존 설치 실패 — 위 pip 로그와 네트워크(오프라인이면 휠 미러) 확인"
    exit 1
  }
  api_deps_ok || {
    log "ERROR: 설치 후에도 import 실패 — venv 재생성 권장: rm -rf $REPO/services/api/.venv-api 후 재실행"
    exit 1
  }
fi
[ -x "$WORKER_VENV" ] || { log "ERROR: worker python 없음: $WORKER_VENV (docs STEP 3 의 --system-site-packages venv 를 만들어라)"; exit 1; }

# --- sqlite 스키마 구버전 감지(다중모드 컬럼) --------------------------------
# 구버전 런처로 만든 DB 에는 inspection.tube_index / expected_count(다중 튜브
# 배치검사) 컬럼이 없어 api 가 500 을 낸다. 자동 삭제는 하지 않는다(데이터 보호).
if [ -f "$DB_PATH" ]; then
  DB_CHECK=0
  python3 - "$DB_PATH" <<'PY' || DB_CHECK=$?
import sqlite3, sys
try:
    cols = [r[1] for r in sqlite3.connect(sys.argv[1]).execute(
        "PRAGMA table_info(inspection)")]
except sqlite3.DatabaseError as exc:
    # 파일이 sqlite 로 열리지 않는다 — 정전·SD 카드 오류로 깨진 경우.
    print(f"[standalone] sqlite: {exc}")
    sys.exit(3)
# 테이블이 아직 없으면(빈 파일 등) api 가 새로 만드므로 통과.
sys.exit(1 if (cols and "tube_index" not in cols) else 0)
PY
  if [ "$DB_CHECK" = "3" ]; then
    # 종전에는 이 경우도 '구버전 스키마' 로 안내해, 깨진 DB 를 두고 엉뚱한 조치(alembic)를 하게 했다.
    log "ERROR: 검사 DB 를 열 수 없습니다(파일 손상 — 정전·SD 카드 오류일 수 있습니다): $DB_PATH"
    log "  · 백업에서 되살리기:  bash $REPO/scripts/aivis.sh restore     (지금 DB 는 지우지 않고 옆에 비켜 둡니다)"
    log "  · 무엇이 잘못됐는지:  bash $REPO/scripts/aivis.sh doctor"
    exit 1
  elif [ "$DB_CHECK" != "0" ]; then
    log "ERROR: 구버전 DB 스키마 감지 — $DB_PATH 의 inspection 테이블에 tube_index(다중모드) 컬럼이 없다."
    log "  · 데이터 보존이 필요 없으면:  rm '$DB_PATH'  후 재실행(새로 생성됨)"
    log "  · 보존이 필요하면: cd $REPO/services/api && DATABASE_URL='sqlite:///$DB_PATH' $API_VENV -m alembic upgrade head"
    exit 1
  fi
fi

# --- 공용 env ---
export AIVIS_STORAGE_BACKEND=local
export AIVIS_IMAGES_DIR="$IMAGES_DIR"
export JWT_SECRET
export AIVIS_SEED_ADMIN_USER=admin
export AIVIS_SEED_ADMIN_PASSWORD="$AIVIS_ADMIN_PASSWORD"

# --- 프로세스 수명주기: Ctrl+C(EXIT/INT/TERM) 시 전 프로세스 정리 ---
# 이름 → PID. 다시 띄운 프로세스는 같은 이름 칸을 덮어쓴다(죽은 PID 를 들고 있지 않는다).
declare -A CHILD=()
SLEEP_PID=""
cleanup() {
  trap - EXIT INT TERM
  log "종료 중… (api/워커/화면 서버 정리)"
  local name
  [ -n "$SLEEP_PID" ] && kill "$SLEEP_PID" 2>/dev/null || true
  for name in "${!CHILD[@]}"; do
    kill "${CHILD[$name]}" 2>/dev/null || true
  done
  # 정상 종료를 10초 기다리고, 그래도 남은 것(멈춘 프로세스는 TERM 을 못 받는다)은 강제로 끝낸다.
  # 여기서 무한정 기다리면 런처가 끝나지 않아 systemd 가 다시 띄우지 못한다.
  local i alive
  for i in $(seq 1 20); do
    alive=false
    for name in "${!CHILD[@]}"; do
      kill -0 "${CHILD[$name]}" 2>/dev/null && alive=true
    done
    $alive || break
    sleep 0.5
  done
  if $alive; then
    for name in "${!CHILD[@]}"; do
      kill -KILL "${CHILD[$name]}" 2>/dev/null || true
    done
  fi
  wait 2>/dev/null || true
  log "전체 종료 완료"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# --- 1) api (sqlite, 시드 admin + 데모 품목) ---
start_api() {
  (
    cd "$REPO/services/api"
    DATABASE_URL="sqlite:///$DB_PATH" \
    AIVIS_SEED_ON_STARTUP=true \
    AIVIS_SEED_DEMO_ITEM=true \
    AIVIS_DEMO_ITEM_CODE="$AIVIS_ITEM_CODE" \
    exec "$API_VENV" -m uvicorn main:app --host 0.0.0.0 --port "$API_PORT" --log-level info
  ) &
  CHILD[api]=$!
}
log "api 기동 :$API_PORT (sqlite=$DB_PATH, images=$IMAGES_DIR)"
start_api

# --- api health 대기 ---
log "api health 대기…"
for i in $(seq 1 40); do
  if "$WORKER_VENV" - "$API_PORT" <<'PY' 2>/dev/null
import sys, urllib.request
try:
    urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=2)
except Exception:
    sys.exit(1)
PY
  then log "api ready"; break; fi
  sleep 1
  [ "$i" = 40 ] && { log "ERROR: api 기동 실패"; exit 1; }
done

# --- 1-b) MES (별도 프로세스·별도 sqlite, AIVIS DB 의 연계 테이블을 폴링) ---
# 같은 api venv 를 쓴다(fastapi·sqlalchemy·jose 가 이미 있다). 로그인은 AIVIS 와 하나
# — 같은 JWT_SECRET 으로 대시보드 토큰을 그대로 검증한다. docs/MES.md
start_mes() {
  (
    cd "$REPO/services/mes"
    MES_DATABASE_URL="sqlite:///$AIVIS_HOME/db/mes.db" \
    MES_AIVIS_DB_URL="sqlite:///$DB_PATH" \
    exec "$API_VENV" -m uvicorn mes_app.main:app --host 0.0.0.0 --port "$MES_PORT" --log-level info
  ) &
  CHILD[mes]=$!
}
MES_URL=""
if [ "$AIVIS_RUN_MES" = "true" ]; then
  log "MES 기동 :$MES_PORT (sqlite=$AIVIS_HOME/db/mes.db, 연계=$DB_PATH)"
  start_mes
  MES_URL="http://localhost:$MES_PORT"
fi

# --- 2) 화면 서빙(HMI/대시보드) — serve-spa.py 백그라운드 ---
HMI_URL=""
DASHBOARD_URL=""
start_spa() { # $1=이름(hmi|dashboard) $2=라벨 $3=dist경로 $4=포트 $5=npm 워크스페이스
  if [ ! -f "$3/index.html" ]; then
    log "WARN: $2 빌드 산출물 없음($3/index.html) → 서빙 건너뜀."
    log "      빌드하려면: npm run build --workspace $5  (이후 재실행)"
    return 1
  fi
  python3 "$SCRIPT_DIR/serve-spa.py" "$3" "$4" &
  CHILD[$1]=$!
  log "$2 서빙 :$4 (pid $!)"
  return 0
}
start_hmi()       { start_spa hmi "HMI" "$REPO/apps/hmi/dist" "$HMI_PORT" "@aivis/hmi"; }
start_dashboard() { start_spa dashboard "대시보드" "$REPO/apps/dashboard/dist" "$DASHBOARD_PORT" "@aivis/dashboard"; }
if [ "$AIVIS_SERVE_HMI" = "true" ]; then
  if start_hmi; then
    HMI_URL="http://localhost:$HMI_PORT"
  fi
fi
if [ "$AIVIS_SERVE_DASHBOARD" = "true" ]; then
  if start_dashboard; then
    DASHBOARD_URL="http://localhost:$DASHBOARD_PORT"
  fi
fi

# --- 시계 확인(경고만) --------------------------------------------------------
# 파이에는 배터리 시계가 없다. 정전 뒤 인터넷 시각(NTP)과 맞춰지기 전에는 '꺼질 때의 시각'으로
# 돌아가 검사 시각·사진 이름이 틀어진다. 부팅 직후(5분 이내)면 잠깐 기다려 보고, 그래도 안 맞으면
# 경고만 남기고 검사는 시작한다(인터넷 없는 현장도 돌아가야 한다).
clock_synced() { [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" != "no" ]; }
if command -v timedatectl >/dev/null 2>&1 && ! clock_synced; then
  UPTIME_S="$(awk '{print int($1)}' /proc/uptime 2>/dev/null || echo 99999)"
  CLOCK_WAIT_S="${AIVIS_CLOCK_WAIT_S:-20}"
  if [ "$UPTIME_S" -lt 300 ] && [ "$CLOCK_WAIT_S" -gt 0 ] 2>/dev/null; then
    log "시계가 아직 인터넷 시각과 맞춰지지 않았습니다 — 최대 ${CLOCK_WAIT_S}초 기다립니다…"
    for _ in $(seq 1 "$CLOCK_WAIT_S"); do clock_synced && break; sleep 1; done
  fi
  if clock_synced; then
    log "시계 맞춤 확인: $(date '+%Y-%m-%d %H:%M:%S %Z')"
  else
    log "WARN: 시계가 인터넷 시각과 맞춰지지 않았습니다(현재 $(date '+%Y-%m-%d %H:%M:%S %Z'))."
    log "      검사 시각이 틀릴 수 있습니다 — 네트워크 연결 확인:  timedatectl status"
  fi
fi

# --- 3) 검사 워커 (picam|sim → localhost api, 로컬 저장 + 오프라인 스풀) ---
log "워커 기동 (camera=$AIVIS_CAMERA, item=$AIVIS_ITEM_CODE)"
(
  cd "$REPO/services/vision"
  AIVIS_CAMERA="$AIVIS_CAMERA" \
  AIVIS_API_URL="http://127.0.0.1:$API_PORT" \
  AIVIS_ITEM_CODE="$AIVIS_ITEM_CODE" \
  AIVIS_CAM_ID="${AIVIS_CAM_ID:-PI-CAM1}" \
  AIVIS_WORKER_INTERVAL_MS="$AIVIS_WORKER_INTERVAL_MS" \
  AIVIS_SPOOL_DIR="$SPOOL_DIR" \
  exec "$WORKER_VENV" -m worker
) &
CHILD[worker]=$!

# --- 기동 요약 ---
log "─────────────────────────────────────────────────────"
log "AIVIS 독립형 기동 완료 (Ctrl+C 로 전체 종료)"
log "  API      → http://localhost:$API_PORT"
[ -n "$HMI_URL" ]       && log "  HMI      → $HMI_URL"
[ -n "$DASHBOARD_URL" ] && log "  대시보드  → $DASHBOARD_URL"
[ -n "$MES_URL" ]       && log "  MES      → $MES_URL  (대시보드 메뉴 'MES …')"
# 비밀번호는 로그에 남기지 않는다(journald 는 오래 보관되고 여러 계정이 읽는다).
log "  로그인    아이디 admin · 비밀번호는 설치 때 안내된 값 (다시 보기: bash scripts/aivis.sh password)"
log "─────────────────────────────────────────────────────"
if [ "$AIVIS_ADMIN_PASSWORD" = "$LEGACY_ADMIN_PASSWORD" ]; then
  log "WARN: 관리자 초기 비밀번호가 공개된 기본값입니다 — 바꾸세요:  sudo bash $REPO/scripts/aivis-secrets.sh --reset-admin-password"
fi

# --- 감시 ---------------------------------------------------------------------
# 종전에는 워커만 기다렸다. 그래서 API 가 죽으면(메모리 부족 등) 런처는 살아 있고 systemd 는
# 정상으로 알아 화면·저장이 사람이 재시작할 때까지 멈췄다(2026-12-11 재현). 이제:
#   · 워커가 끝나면 → 그 종료 코드로 전체 종료(종전과 같다 — systemd 가 통째로 다시 띄운다)
#   · API·MES·화면 서버가 죽으면 → **그것만** 다시 띄운다(간격을 늘려 가며). 검사는 멈추지 않는다 —
#     API 가 없는 동안 워커는 결과를 스풀에 쌓았다가 API 가 돌아오면 올린다.
#   · API 가 살아는 있는데 /health 가 연속으로 답이 없으면(멈춤) → API 를 끝내고 다시 띄운다.
#   · API 가 띄우자마자 죽기를 8번 되풀이하면 → 전체 종료(systemd 가 처음부터 다시 — DB 점검 포함).
api_health() {   # 순수 bash(파이썬을 30초마다 새로 띄우지 않는다)
  (
    exec 8<>"/dev/tcp/127.0.0.1/$API_PORT" || exit 1
    printf 'GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n' >&8
    IFS= read -r -t 5 line <&8 || exit 1
    case "$line" in *" 200"*) exit 0 ;; esac
    exit 1
  ) 2>/dev/null
}
SUPERVISE_POLL_S="${AIVIS_SUPERVISE_POLL_S:-5}"
HEALTH_INTERVAL_S="${AIVIS_HEALTH_INTERVAL_S:-30}"
HEALTH_FAILS_MAX="${AIVIS_HEALTH_FAILS:-6}"
API_QUICK_DEATHS_MAX="${AIVIS_API_QUICK_DEATHS_MAX:-8}"
START_TS="$(date +%s)"
declare -A SUP_START=([api]="$START_TS" [mes]="$START_TS" [hmi]="$START_TS" [dashboard]="$START_TS")
declare -A SUP_TRIES=() SUP_NEXT=()
sup_enabled() {
  case "$1" in
    api)       true ;;
    mes)       [ "$AIVIS_RUN_MES" = "true" ] ;;
    hmi)       [ -n "$HMI_URL" ] ;;
    dashboard) [ -n "$DASHBOARD_URL" ] ;;
  esac
}
alive() { [ -n "${CHILD[$1]:-}" ] && kill -0 "${CHILD[$1]}" 2>/dev/null; }
supervise() {  # $1=이름 — 죽었으면 다시 띄운다
  local name="$1" now delay tries base=15
  sup_enabled "$name" || return 0
  alive "$name" && return 0
  [ "$name" = "api" ] && base=3
  now="$(date +%s)"
  if [ -z "${SUP_NEXT[$name]:-}" ]; then
    # 방금 죽은 것을 알았다. 띄운 지 1분도 안 돼 죽었으면 횟수를 올려 간격을 늘린다(최대 10분).
    tries="${SUP_TRIES[$name]:-0}"
    if [ $(( now - ${SUP_START[$name]:-0} )) -lt 60 ]; then tries=$(( tries + 1 )); else tries=0; fi
    SUP_TRIES[$name]="$tries"
    if [ "$name" = "api" ] && [ "$tries" -ge "$API_QUICK_DEATHS_MAX" ]; then
      log "ERROR: API 가 띄울 때마다 바로 죽습니다(${tries}번) — 전체를 내립니다. 원인은 위 로그의 오류 줄, 점검:  bash $REPO/scripts/aivis.sh doctor"
      exit 1
    fi
    delay=$(( base * (1 << (tries > 6 ? 6 : tries)) )); [ "$delay" -gt 600 ] && delay=600
    SUP_NEXT[$name]=$(( now + delay ))
    log "WARN: $name 프로세스가 종료됐습니다 — ${delay}초 뒤 다시 띄웁니다(검사는 계속됩니다)."
    return 0
  fi
  [ "$now" -ge "${SUP_NEXT[$name]}" ] || return 0
  unset "SUP_NEXT[$name]"
  SUP_START[$name]="$now"
  log "$name 다시 띄우는 중…"
  case "$name" in
    api)       start_api ;;
    mes)       start_mes ;;
    hmi)       start_hmi || true ;;
    dashboard) start_dashboard || true ;;
  esac
}

HEALTH_FAILS=0
LAST_HEALTH="$(date +%s)"
while true; do
  sleep "$SUPERVISE_POLL_S" &
  SLEEP_PID=$!
  # 워커·API 가 끝나면 바로, 아니면 주기마다 깨어난다(이미 죽은 PID 는 기다리는 목록에 넣지 않는다).
  WAIT_PIDS=("${CHILD[worker]}" "$SLEEP_PID")
  alive api && WAIT_PIDS+=("${CHILD[api]}")
  wait -n "${WAIT_PIDS[@]}" 2>/dev/null || true
  kill "$SLEEP_PID" 2>/dev/null || true
  wait "$SLEEP_PID" 2>/dev/null || true
  SLEEP_PID=""

  if ! alive worker; then
    # 워커 종료(오류/AIVIS_WORKER_MAX_ITER) → 그 코드로 전체 정리.
    rc=0; wait "${CHILD[worker]}" 2>/dev/null || rc=$?
    [ "$rc" -eq 0 ] || log "ERROR: 검사 워커가 종료됐습니다(코드 $rc) — 전체를 내립니다(서비스로 등록돼 있으면 곧 다시 시작됩니다)."
    exit "$rc"
  fi
  for name in api mes hmi dashboard; do supervise "$name"; done

  NOW="$(date +%s)"
  if [ "$HEALTH_FAILS_MAX" -gt 0 ] 2>/dev/null && [ $(( NOW - LAST_HEALTH )) -ge "$HEALTH_INTERVAL_S" ]; then
    LAST_HEALTH="$NOW"
    if ! alive api || api_health; then
      HEALTH_FAILS=0          # 죽어 있는 동안은 위 supervise 가 맡는다
    else
      HEALTH_FAILS=$(( HEALTH_FAILS + 1 ))
      log "WARN: API 가 답하지 않습니다(${HEALTH_FAILS}/${HEALTH_FAILS_MAX})."
      if [ "$HEALTH_FAILS" -ge "$HEALTH_FAILS_MAX" ]; then
        log "ERROR: API 가 계속 답하지 않아 API 를 끝내고 다시 띄웁니다(검사는 계속됩니다)."
        kill -TERM "${CHILD[api]}" 2>/dev/null || true
        for _ in 1 2 3 4 5 6 7 8 9 10; do alive api || break; sleep 1; done
        alive api && kill -KILL "${CHILD[api]}" 2>/dev/null || true
        HEALTH_FAILS=0
      fi
    fi
  fi
done
