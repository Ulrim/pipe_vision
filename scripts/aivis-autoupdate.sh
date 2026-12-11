#!/usr/bin/env bash
# =============================================================================
# AIVIS 자동 업데이트 — 타이머(deploy/aivis-autoupdate.timer)가 매일 새벽에 부른다 (2026-12-11)
# ---------------------------------------------------------------------------
# 사람이 버튼을 누르지 않아도 새 버전을 받아 적용하고, 잘못된 버전이면 스스로 되돌린다.
#
#     sudo bash scripts/aivis-autoupdate.sh            # 지금 한 번(타이머가 하는 일과 같다)
#     bash scripts/aivis-autoupdate.sh --check         # 무엇을 할지 보기만(아무것도 바꾸지 않는다)
#     sudo bash scripts/aivis-autoupdate.sh --force    # 검사 중·CI 확인을 건너뛰고 지금 적용
#     bash scripts/aivis-autoupdate.sh --status        # 마지막 자동 업데이트 결과
#
# 순서:
#   1) 꺼져 있으면 끝(AIVIS_AUTO_UPDATE=off 또는 대시보드에서 끔 → $AIVIS_HOME/update/auto.off)
#   2) 새 버전이 있는지 확인(git fetch). 없으면 끝.
#   3) 전에 적용했다가 되돌린 버전이면 건너뛴다(같은 실패를 매일 반복하지 않는다).
#   4) 그 버전이 자동 시험(GitHub Actions)을 통과했는지 확인. 실패·진행 중·확인 불가면 오늘은 건너뛴다.
#   5) 검사 중이면 건너뛴다(마지막 검사 후 AIVIS_AUTOUPDATE_IDLE_MIN 분이 지나야 한다).
#   6) 검사 DB·MES DB 백업.
#   7) 코드 받기 + 바뀐 부분만 다시 만들기(scripts/aivis-update.sh). 이때까지는 기존 프로그램이 계속 돈다.
#   8) 다시 한 번 검사 중이 아닌지 보고 재시작(수십 초).
#   9) 정상 확인: 서비스가 살아 있고 API(·MES)가 답하는지. 아니면 **이전 버전으로 되돌리고** 다시 시작.
#  10) 결과를 $AIVIS_HOME/update/auto.json 에 남긴다(대시보드 '프로그램 업데이트' 화면이 보여 준다).
#
# 환경변수(/etc/aivis/standalone.env 또는 worker.env 에 적는다):
#   AIVIS_AUTO_UPDATE=on|off            기본 on(타이머를 설치했을 때)
#   AIVIS_BRANCH=main                    따라갈 브랜치
#   AIVIS_AUTOUPDATE_IDLE_MIN=20         마지막 검사 후 이만큼 지나야 적용
#   AIVIS_AUTOUPDATE_REQUIRE_CI=true     자동 시험을 통과한 버전만(false 면 확인하지 않는다)
#   AIVIS_AUTOUPDATE_HEALTH_S=240        재시작 뒤 정상 확인을 기다리는 시간(초)
#   AIVIS_AUTOUPDATE_RESTART_WAIT_MIN=30 재시작 직전에 검사가 돌고 있으면 기다리는 최대 시간(분). 넘으면 적용을 미룬다(강제 재시작 없음)
#
# 검사 데이터(DB·사진·스풀)는 AIVIS_HOME 에 있고 코드와 분리돼 있어 업데이트·되돌리기로 사라지지 않는다.
# 종료 코드: 0 = 적용했거나 할 일이 없음(건너뜀 포함), 1 = 실패(되돌림 포함), 2 = 사용법 오류.
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
AIVIS_HOME="${AIVIS_HOME:-/var/lib/aivis}"
AIVIS_BRANCH="${AIVIS_BRANCH:-main}"
API_PORT="${API_PORT:-8000}"
MES_PORT="${MES_PORT:-8100}"
IDLE_MIN="${AIVIS_AUTOUPDATE_IDLE_MIN:-20}"
REQUIRE_CI="${AIVIS_AUTOUPDATE_REQUIRE_CI:-true}"
HEALTH_S="${AIVIS_AUTOUPDATE_HEALTH_S:-240}"
RESTART_WAIT_MIN="${AIVIS_AUTOUPDATE_RESTART_WAIT_MIN:-30}"
STATE_DIR="$AIVIS_HOME/update"
STATUS_FILE="$STATE_DIR/auto.json"
OFF_FILE="$STATE_DIR/auto.off"
BAD_FILE="$STATE_DIR/auto.bad_commit"
PENDING_FILE="$STATE_DIR/auto.restart_pending"   # 파일은 받았는데 재시작을 못 한 버전(다음 실행 때 재시작)
LOG_FILE="$STATE_DIR/auto.log"
LOCK_FILE="$STATE_DIR/auto.lock"

MODE="run"; FORCE=false
while [ $# -gt 0 ]; do
  case "$1" in
    --check)  MODE="check" ;;
    --status) MODE="status" ;;
    --force)  FORCE=true ;;
    -h|--help) sed -n '3,/^# =\{10,\}/p' "${BASH_SOURCE[0]}" | sed 's/^#\( \|$\)//;s/^# \{0,1\}//'; exit 0 ;;
    *) echo "알 수 없는 옵션: $1"; exit 2 ;;
  esac
  shift
done

if [ "$MODE" = "status" ]; then
  if [ -f "$STATUS_FILE" ]; then cat "$STATUS_FILE"; echo; else echo "자동 업데이트 기록이 없습니다($STATUS_FILE)."; fi
  [ -f "$OFF_FILE" ] && echo "상태: 꺼짐(대시보드 또는 aivis.sh autoupdate off)"
  exit 0
fi

mkdir -p "$STATE_DIR" 2>/dev/null || true
OWNER="$(stat -c %U "$REPO" 2>/dev/null || echo "")"
# 타이머는 root 로 돈다 — 상태 폴더를 root 것으로 두면 API(일반 사용자)가 업데이트 상태를 못 쓴다.
own_state() { [ "$(id -u)" = "0" ] && [ -n "$OWNER" ] && [ "$OWNER" != "root" ] && chown -R "$OWNER" "$STATE_DIR" 2>/dev/null; return 0; }
ts() { date '+%Y-%m-%d %H:%M:%S'; }
log() { echo "[$(ts)] $*"; [ "$MODE" = "run" ] && echo "[$(ts)] $*" >> "$LOG_FILE" 2>/dev/null; return 0; }

# --- 저장소 주인으로 git·빌드를 돌린다(타이머는 root 로 돈다 — root 가 만든 파일이 섞이면 다음 수동 업데이트가 막힌다)
as_owner() {
  if [ "$(id -u)" = "0" ] && [ -n "$OWNER" ] && [ "$OWNER" != "root" ] && command -v runuser >/dev/null 2>&1; then
    runuser -u "$OWNER" -- env "AIVIS_HOME=$AIVIS_HOME" "AIVIS_BRANCH=$AIVIS_BRANCH" "HOME=$(getent passwd "$OWNER" | cut -d: -f6)" \
      "PATH=$PATH" ${AIVIS_API_VENV:+"AIVIS_API_VENV=$AIVIS_API_VENV"} ${AIVIS_WORKER_VENV:+"AIVIS_WORKER_VENV=$AIVIS_WORKER_VENV"} "$@"
  else
    "$@"
  fi
}
g() { as_owner git -C "$REPO" "$@"; }

FROM=""; TO=""
write_status() { # result message
  [ "$MODE" = "run" ] || return 0
  python3 - "$STATUS_FILE" "$1" "$2" "$FROM" "$TO" "$AIVIS_BRANCH" <<'PY' 2>/dev/null || true
import json, sys, time
path, result, message, frm, to, branch = sys.argv[1:7]
try:
    old = json.load(open(path, encoding="utf-8"))
except Exception:
    old = {}
data = {"last_run_at": time.time(), "result": result, "message": message, "from": frm or None, "to": to or None,
        "branch": branch, "last_applied_at": old.get("last_applied_at"), "last_applied": old.get("last_applied")}
if result == "updated":
    data["last_applied_at"] = data["last_run_at"]
    data["last_applied"] = to
json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)
PY
  own_state
  return 0
}
finish() { # code result message
  log "$3"
  write_status "$2" "$3"
  exit "$1"
}

# --- 어떤 서비스가 설치돼 있나(독립형 / 워커 전용) ---------------------------------
SERVICE=""
if command -v systemctl >/dev/null 2>&1; then
  for u in ${AIVIS_SERVICE_NAME:-} aivis-standalone.service aivis-vision.service aivis-vision-pi.service; do
    [ -n "$u" ] && [ -f "/etc/systemd/system/$u" ] && { SERVICE="$u"; break; }
  done
fi
STANDALONE=true
case "$SERVICE" in aivis-vision*.service) STANDALONE=false ;; esac
DB_PATH="${AIVIS_DB_PATH:-$AIVIS_HOME/db/aivis.db}"

# --- 마지막 검사 후 몇 분 지났나(모르면 큰 값) --------------------------------------
idle_minutes() {
  python3 - "$DB_PATH" "${AIVIS_IMAGES_DIR:-$AIVIS_HOME/images}" <<'PY' 2>/dev/null || echo 99999
import os, sqlite3, sys, time
from datetime import datetime, timezone
db, images = sys.argv[1], sys.argv[2]
last = None
if os.path.isfile(db):
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        row = con.execute("SELECT max(inspected_at) FROM inspection").fetchone()
        if row and row[0]:
            s = str(row[0]).strip().replace(" ", "T", 1)
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)        # 소수점·시간대가 있든 없든
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            last = dt.timestamp()
    except Exception:
        last = None
if last is None:   # 워커 전용 파이: DB 가 없다 — 가장 최근에 저장된 사진 시각으로 본다
    for sub in ("raw", "result"):
        d = os.path.join(images, sub)
        try:
            for e in os.scandir(d):
                m = e.stat().st_mtime
                if last is None or m > last:
                    last = m
        except OSError:
            pass
print(99999 if last is None else int(max(0, time.time() - last) // 60))
PY
}

http_ok() { # url
  python3 - "$1" <<'PY' 2>/dev/null
import json, sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=4) as r:
        body = json.loads(r.read() or b"{}")
    sys.exit(0 if r.status == 200 and body.get("status") in ("ok", None) else 1)
except Exception:
    sys.exit(1)
PY
}

restart_service() {
  [ -n "${AIVIS_AUTOUPDATE_RESTART_CMD:-}" ] && { bash -c "$AIVIS_AUTOUPDATE_RESTART_CMD"; return $?; }   # 시험용
  [ -n "$SERVICE" ] || { log "부팅 자동시작 서비스가 없어 재시작하지 못했습니다 — bash scripts/aivis.sh restart"; return 1; }
  if systemctl restart "$SERVICE" 2>/dev/null || sudo -n systemctl restart "$SERVICE" 2>/dev/null; then return 0; fi
  local pid; pid="$(systemctl show -p MainPID --value "$SERVICE" 2>/dev/null || echo 0)"
  [ "${pid:-0}" -gt 1 ] 2>/dev/null && kill -TERM "$pid" 2>/dev/null     # Restart=always → systemd 가 다시 띄운다
}

healthy() { # 정상이면 0 — 연속 4번(약 15초) 확인, 그 사이 서비스가 다시 떠도(재시작 횟수 증가) 처음부터
  local end=$(( $(date +%s) + HEALTH_S )) okc=0 nr="" last_nr=""
  sleep "${AIVIS_AUTOUPDATE_SETTLE_S:-15}"
  while [ "$(date +%s)" -lt "$end" ]; do
    local good=true
    if [ -n "${AIVIS_AUTOUPDATE_HEALTH_CMD:-}" ]; then                                   # 시험용
      bash -c "$AIVIS_AUTOUPDATE_HEALTH_CMD" >/dev/null 2>&1 || good=false
    else
      if [ -n "$SERVICE" ]; then
        systemctl is-active --quiet "$SERVICE" || good=false
        nr="$(systemctl show -p NRestarts --value "$SERVICE" 2>/dev/null || echo "")"
        [ -n "$last_nr" ] && [ "$nr" != "$last_nr" ] && good=false
        last_nr="$nr"
      fi
      if $STANDALONE; then
        http_ok "http://127.0.0.1:$API_PORT/health" || good=false
        if [ "${AIVIS_RUN_MES:-true}" = "true" ]; then http_ok "http://127.0.0.1:$MES_PORT/health" || good=false; fi
      fi
    fi
    if $good; then okc=$((okc + 1)); [ "$okc" -ge 4 ] && return 0; else okc=0; fi
    sleep "${AIVIS_AUTOUPDATE_POLL_S:-5}"
  done
  return 1
}

# =============================================================================
[ "$MODE" = "check" ] && echo "자동 업데이트 점검(아무것도 바꾸지 않습니다) — 저장소 $REPO · 브랜치 $AIVIS_BRANCH · 서비스 ${SERVICE:-없음}"

# 1) 꺼짐
case "${AIVIS_AUTO_UPDATE:-on}" in off|OFF|false|0|no) [ "$MODE" = "check" ] && { echo "꺼짐: AIVIS_AUTO_UPDATE=off"; exit 0; }; exit 0 ;; esac
if [ -f "$OFF_FILE" ] && ! $FORCE; then
  [ "$MODE" = "check" ] && echo "꺼짐: 대시보드(또는 aivis.sh autoupdate off)에서 껐습니다."
  exit 0
fi

command -v git >/dev/null 2>&1 || finish 1 failed "git 이 없습니다."
g rev-parse --git-dir >/dev/null 2>&1 || finish 1 failed "git 저장소가 아닙니다: $REPO"

# 동시에 두 번 돌지 않게 + 대시보드 버튼 업데이트가 도는 중이면 비킨다
if [ "$MODE" = "run" ]; then
  # 주의: `exec 9>… 2>/dev/null` 로 쓰면 그 뒤 스크립트 전체의 오류 출력이 버려진다 — 묶어서 그 줄에만 건다.
  { exec 9>"$LOCK_FILE"; } 2>/dev/null && { flock -n 9 || { log "이미 자동 업데이트가 돌고 있습니다."; exit 0; }; }
  # 수동 업데이트(메뉴·대시보드 버튼)는 저장소의 잠금을 잡고 돈다 — 잡혀 있으면 비킨다.
  UPDATE_LOCK="$(g rev-parse --absolute-git-dir 2>/dev/null)/aivis-update.lock"
  if [ -e "$UPDATE_LOCK" ] && ! ( flock -n 8 ) 8<"$UPDATE_LOCK" 2>/dev/null; then
    finish 0 skipped "수동 업데이트가 진행 중이라 건너뜁니다."
  fi
fi

# --- 되돌리기·재시작·확인(아래 2)~9) 가 같이 쓴다) -----------------------------------
NOTES=""        # 상태 메시지 끝에 붙일 말(현장 수정본 보관, 화면 빌드 건너뜀)
STASH_NAME=""   # 업데이트가 치워 둔 현장 수정본(git stash)의 이름
restore_local() { # 되돌렸으면 업데이트 전에 있던 현장 수정본도 되살린다
  [ -n "$STASH_NAME" ] || return 0
  local ref; ref="$(g stash list 2>/dev/null | grep -F "$STASH_NAME" | head -1 | cut -d: -f1)"
  [ -n "$ref" ] || return 0
  if g stash pop "$ref" >> "$LOG_FILE" 2>&1; then
    log "현장에서 고친 파일을 되살렸습니다($STASH_NAME)."; STASH_NAME=""; NOTES=""
  else
    g checkout -q -- . >> "$LOG_FILE" 2>&1 || true     # 반쯤 적용된 것은 걷어 낸다(보관본은 그대로 남는다)
    log "주의: 보관한 현장 수정본을 되살리지 못했습니다 — git -C $REPO stash list 에서 $STASH_NAME 확인"
  fi
}
rollback() { # 이유 [되돌린 버전으로 표시할지=true]
  log "이전 버전으로 되돌립니다: $1"
  as_owner env NO_COLOR=1 bash "$SCRIPT_DIR/aivis-update.sh" --rollback --no-restart >> "$LOG_FILE" 2>&1 \
    || { g checkout -q "$FROM" >> "$LOG_FILE" 2>&1 || true; }
  [ "${2:-true}" = "true" ] && { echo "$TO" > "$BAD_FILE" 2>/dev/null || true; }
  restore_local
}
restart_and_verify() { # FROM → TO 로 파일이 바뀐 상태에서: 재시작 → 정상 확인 → 아니면 되돌린다
  log "서비스 재시작(${SERVICE:-없음})"
  if ! restart_service; then
    # 돌고 있는 프로그램은 아직 이전 버전이다. 기억해 두고 다음 실행 때 재시작한다(종전엔 '이미 최신' 이라 넘어갔다).
    echo "$TO" > "$PENDING_FILE" 2>/dev/null || true
    finish 1 failed "새 버전 파일은 받았지만 재시작하지 못했습니다 — 다음 자동 업데이트 때 다시 시도합니다. 지금 하려면: bash scripts/aivis.sh restart"
  fi
  rm -f "$PENDING_FILE" 2>/dev/null
  if healthy; then
    rm -f "$BAD_FILE" 2>/dev/null
    finish 0 updated "새 버전으로 바꿨습니다: $(g log -1 --format='%h %s')$NOTES"
  fi
  rollback "재시작 뒤 프로그램이 정상으로 뜨지 않음"
  restart_service || true
  if healthy; then
    finish 1 rolled_back "새 버전(${TO:0:7})이 정상으로 뜨지 않아 이전 버전(${FROM:0:7})으로 되돌렸습니다. 검사는 이전 버전으로 계속됩니다."
  fi
  finish 1 failed "새 버전도, 되돌린 이전 버전도 정상으로 뜨지 않습니다 — 점검이 필요합니다(journalctl -u ${SERVICE:-aivis-standalone.service} -n 80)."
}
last_good() { # 직전 업데이트 이전 커밋(aivis-update.sh 가 적어 둔다)
  cat "$AIVIS_HOME/.last_good_commit" 2>/dev/null \
    || cat "$(g rev-parse --absolute-git-dir 2>/dev/null)/aivis-last-good-commit" 2>/dev/null || true
}
up_to_date() { # 메시지 — 받을 것은 없지만, 지난번에 못 한 재시작이 남아 있으면 그것부터 한다
  if [ -f "$PENDING_FILE" ]; then
    if [ "$(cat "$PENDING_FILE" 2>/dev/null)" != "$FROM" ]; then
      rm -f "$PENDING_FILE" 2>/dev/null                    # 그 사이 다른 버전이 됐다 — 지난 표식
    elif [ "$MODE" = "check" ]; then
      echo "재시작 대기: 새 버전(${FROM:0:7}) 파일은 받았고 재시작만 남았습니다."; exit 0
    else
      if ! $FORCE && [ "$(idle_minutes)" -lt "$IDLE_MIN" ] 2>/dev/null; then
        finish 0 skipped "새 버전(${FROM:0:7}) 파일은 받았고 재시작만 남았습니다 — 검사 중이라 다음에 재시작합니다."
      fi
      log "지난번에 못 한 재시작을 다시 합니다(${FROM:0:7})."
      TO="$FROM"; PREV="$(last_good)"; [ -n "$PREV" ] && FROM="$PREV"
      restart_and_verify
    fi
  fi
  finish 0 up_to_date "$1"
}

# 2) 새 버전
FROM="$(g rev-parse HEAD)"
if ! g fetch origin --prune >/dev/null 2>&1; then
  finish 0 skipped "새 버전을 확인하지 못했습니다(인터넷·저장소 연결). 다음에 다시 봅니다."
fi
g rev-parse --verify -q "origin/$AIVIS_BRANCH" >/dev/null || finish 1 failed "원격 브랜치 origin/$AIVIS_BRANCH 가 없습니다."
TO="$(g rev-parse "origin/$AIVIS_BRANCH")"
if [ "$TO" = "$FROM" ]; then up_to_date "이미 최신 버전입니다."; fi
if g merge-base --is-ancestor "$TO" "$FROM" 2>/dev/null; then
  up_to_date "설치본이 원격보다 앞서 있습니다(받을 것 없음)."
fi
AHEAD="$(g rev-list --count "$FROM..$TO" 2>/dev/null || echo '?')"
log "새 버전 ${AHEAD}개: $(g log -1 --format='%h %s' "$TO")"

# 3) 되돌렸던 버전
if [ -f "$BAD_FILE" ] && [ "$(cat "$BAD_FILE" 2>/dev/null)" = "$TO" ] && ! $FORCE; then
  finish 0 skipped "이 버전(${TO:0:7})은 전에 적용했다가 되돌렸습니다 — 더 새로운 버전이 나올 때까지 건너뜁니다."
fi

# 4) 자동 시험 통과 여부
if [ "$REQUIRE_CI" = "true" ] && ! $FORCE; then
  URL="$(g config --get remote.origin.url 2>/dev/null || echo "")"
  SLUG="$(printf '%s' "$URL" | sed -E 's#/+$##' | sed -nE 's#.*github\.com[:/]+([^/]+/[^/]+)$#\1#p' | sed 's/\.git$//')"
  if [ -z "$SLUG" ]; then
    log "GitHub 저장소가 아니라 자동 시험 결과를 확인하지 않습니다($URL)."
  else
    CI="$(python3 - "$SLUG" "$TO" "${AIVIS_AUTOUPDATE_CI_URL:-https://api.github.com}" <<'PY' 2>/dev/null || echo unknown
import json, sys, urllib.request
slug, sha, base = sys.argv[1:4]
try:
    req = urllib.request.Request(f"{base}/repos/{slug}/commits/{sha}/check-runs?per_page=100",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "aivis-autoupdate"})
    with urllib.request.urlopen(req, timeout=15) as r:
        runs = [c for c in json.loads(r.read()).get("check_runs", []) if (c.get("app") or {}).get("slug") == "github-actions"]
except Exception:
    print("unknown"); sys.exit(0)
if not runs:
    print("none")
elif any(c.get("status") != "completed" for c in runs):
    print("pending")
elif all(c.get("conclusion") in ("success", "skipped", "neutral") for c in runs):
    print("pass")
else:
    print("fail")
PY
)"
    case "$CI" in
      pass) log "자동 시험 통과 확인." ;;
      fail) finish 0 skipped "새 버전(${TO:0:7})이 자동 시험에 실패한 상태라 적용하지 않습니다." ;;
      pending) finish 0 skipped "새 버전(${TO:0:7})의 자동 시험이 아직 끝나지 않았습니다. 다음에 다시 봅니다." ;;
      none) finish 0 skipped "새 버전(${TO:0:7})의 자동 시험 기록이 없어 적용하지 않습니다(AIVIS_AUTOUPDATE_REQUIRE_CI=false 로 끌 수 있음)." ;;
      *) finish 0 skipped "자동 시험 결과를 확인하지 못했습니다(인터넷). 다음에 다시 봅니다." ;;
    esac
  fi
fi

# 5) 검사 중인가
IDLE="$(idle_minutes)"
if ! $FORCE && [ "$IDLE" -lt "$IDLE_MIN" ] 2>/dev/null; then
  finish 0 skipped "검사 중입니다(마지막 검사 ${IDLE}분 전, 기준 ${IDLE_MIN}분). 다음에 다시 봅니다."
fi

if [ "$MODE" = "check" ]; then
  echo "적용 대상: ${FROM:0:7} → ${TO:0:7} (새 버전 ${AHEAD}개), 마지막 검사 ${IDLE}분 전 — 조건을 모두 만족합니다."
  echo "지금 적용하려면:  sudo bash scripts/aivis-autoupdate.sh"
  exit 0
fi

# 6) 백업(독립형)
if $STANDALONE && [ -f "$DB_PATH" ]; then
  as_owner env AIVIS_HOME="$AIVIS_HOME" bash "$SCRIPT_DIR/aivis.sh" backup >> "$LOG_FILE" 2>&1 \
    && log "검사 DB 백업 완료." || log "주의: DB 백업에 실패했습니다(업데이트는 계속합니다)."
fi

# 7) 코드 받기 + 다시 만들기(재시작은 아직 하지 않는다 — 기존 프로그램이 계속 돈다)
log "업데이트 적용 시작: ${FROM:0:7} → ${TO:0:7}"
UPD_OUT="$(mktemp 2>/dev/null || echo "$STATE_DIR/auto.update.out")"
as_owner env NO_COLOR=1 bash "$SCRIPT_DIR/aivis-update.sh" --no-restart > "$UPD_OUT" 2>&1; UPD_RC=$?
cat "$UPD_OUT" >> "$LOG_FILE" 2>/dev/null
# 업데이트가 조용히 한 일을 상태에 남긴다 — 화면에는 '새 버전으로 바꿨습니다' 만 보였다(2026-12-11).
STASH_NAME="$(sed -n 's/.*보관합니다(stash): \(aivis-update-[0-9-]*\).*/\1/p' "$UPD_OUT" 2>/dev/null | head -1)"
[ -n "$STASH_NAME" ] && NOTES="$NOTES · 이 파이에서 고친 파일은 지우지 않고 보관(stash)했습니다($STASH_NAME)"
grep -q "화면 빌드를 건너뜁니다" "$UPD_OUT" 2>/dev/null \
  && NOTES="$NOTES · 주의: npm 이 없어 화면 빌드를 건너뛰었습니다 — 화면은 이전 버전 그대로입니다(sudo apt install -y nodejs npm)"
rm -f "$UPD_OUT" 2>/dev/null
if [ "$UPD_RC" -ne 0 ]; then
  if [ "$(g rev-parse HEAD)" != "$FROM" ]; then rollback "설치(빌드) 단계 실패"; else restore_local; fi
  finish 1 failed "새 버전(${TO:0:7}) 설치에 실패해 이전 버전을 그대로 씁니다. 로그: $LOG_FILE"
fi

# 8) 재시작 직전 다시 확인 — 그 사이 검사가 시작됐으면 멈출 때까지 기다린다
if ! $FORCE; then
  WAIT_END=$(( $(date +%s) + RESTART_WAIT_MIN * 60 ))
  while [ "$(idle_minutes)" -lt 2 ] 2>/dev/null && [ "$(date +%s)" -lt "$WAIT_END" ]; do
    log "검사가 돌고 있어 재시작을 잠시 미룹니다…"; sleep "${AIVIS_AUTOUPDATE_WAIT_POLL_S:-60}"
  done
  # 끝까지 검사가 이어지면 억지로 재시작하지 않는다(종전엔 기다린 뒤 그냥 재시작했다 — 검사가 끊긴다).
  # 받아 둔 파일은 이전 버전으로 되돌려 '돌고 있는 프로그램 = 디스크의 파일' 을 지키고, 다음에 다시 시도한다.
  if [ "$(idle_minutes)" -lt 2 ] 2>/dev/null; then
    rollback "검사가 계속되어 재시작하지 않음" false
    finish 0 skipped "검사가 계속되고 있어 이번에는 적용하지 않았습니다(새 버전 ${TO:0:7}). 다음에 다시 시도합니다."
  fi
fi

# 9) 재시작 → 정상 확인 → 아니면 되돌린다
restart_and_verify
