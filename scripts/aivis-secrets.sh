#!/usr/bin/env bash
# =============================================================================
# AIVIS 비밀값 준비 — 관리자 초기 비밀번호 · 토큰 서명키 · 워커 토큰 (2026-12-11)
# ---------------------------------------------------------------------------
# 종전에는 관리자 비밀번호(aivis1234)와 토큰 서명키가 **공개 저장소에 적힌 기본값** 그대로
# 현장에 나갔다. 같은 네트워크의 누구나 관리자로 들어올 수 있다는 뜻이다. 이 스크립트가
# 장비마다 무작위 값을 만들어 환경파일(/etc/aivis/standalone.env, 주인만 읽기)에 넣는다.
# 설치기(aivis-install.sh → aivis-install-service.sh)가 알아서 부르므로 보통은 직접 칠 일이 없다.
#
#     sudo bash scripts/aivis-secrets.sh                          # 빠진 값만 만든다(있는 값은 그대로)
#     sudo bash scripts/aivis-secrets.sh --show                   # 지금 값 보기
#     sudo bash scripts/aivis-secrets.sh --reset-admin-password   # 관리자 비밀번호를 새로 만든다
#
# 만드는 값(환경파일에 **없을 때만** — 이미 있는 값은 절대 바꾸지 않는다):
#   JWT_SECRET            로그인 토큰 서명키. 새로 생기면 화면은 한 번 다시 로그인한다.
#   AIVIS_SERVICE_TOKEN   워커→API 내부 토큰. 있으면 API 는 이 값을 가진 워커의 결과만 받는다.
#                         이미 카메라 2대 이상이 붙어 운영 중이면 만들지 않는다(2호기가 끊기므로) —
#                         --service-token 으로 강제하고 2호기 worker.env 에 같은 값을 적는다.
#   AIVIS_ADMIN_PASSWORD  관리자(admin) 초기 비밀번호. **새 설치에서만**(DB 에 관리자 계정이 아직
#                         없을 때) 만든다. 이미 운영 중이면 그 비밀번호를 그대로 둔다.
#
# 옵션:
#   --user NAME            환경파일 주인(서비스를 돌리는 계정). 기본: sudo 를 친 계정
#   --service-token        카메라가 여러 대 붙어 있어도 워커 토큰을 만든다
#   --no-service-token     워커 토큰을 만들지 않는다
#   --show                 지금 값을 화면에 보여 준다(아무것도 바꾸지 않는다)
#   --reset-admin-password 관리자 비밀번호를 새 무작위 값으로 바꾼다(DB + 환경파일). 비밀번호를 잊었을 때.
#   -h, --help
#
# 환경변수: AIVIS_ENV_FILE(기본 /etc/aivis/standalone.env) · AIVIS_HOME(기본 /var/lib/aivis)
# 종료 코드: 0 성공, 1 실패, 2 사용법 오류.
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="${AIVIS_ENV_FILE:-/etc/aivis/standalone.env}"

MODE="ensure"; RUN_USER=""; TOKEN_MODE="auto"
while [ $# -gt 0 ]; do
  case "$1" in
    --show) MODE="show" ;;
    --reset-admin-password) MODE="reset" ;;
    --service-token) TOKEN_MODE="force" ;;
    --no-service-token) TOKEN_MODE="never" ;;
    --user) shift; [ $# -gt 0 ] || { echo "--user 뒤에 사용자 이름이 필요합니다."; exit 2; }; RUN_USER="$1" ;;
    -h|--help) sed -n '3,/^# =\{10,\}/p' "${BASH_SOURCE[0]}" | sed 's/^#\( \|$\)//;s/^# \{0,1\}//'; exit 0 ;;
    *) echo "알 수 없는 옵션: $1"; exit 2 ;;
  esac
  shift
done

say()  { echo "$*"; }
ok()   { echo "[성공] $*"; }
warn() { echo "[주의] $*"; }
die()  { echo "[실패] $*" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || die "python3 가 없습니다."

# 환경파일에서 KEY 의 값을 읽는다(없으면 빈 값). systemd 형식(KEY=값, 따옴표 선택).
env_get() { # KEY
  [ -r "$ENV_FILE" ] || return 0
  python3 - "$ENV_FILE" "$1" <<'PY'
import sys
path, key = sys.argv[1:3]
val = ""
for line in open(path, encoding="utf-8", errors="replace"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    if k.strip() == key:
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        val = v            # 같은 키가 여러 번이면 마지막 줄(systemd 와 같다)
print(val)
PY
}

if [ "$MODE" = "show" ]; then
  [ -e "$ENV_FILE" ] || die "환경파일이 없습니다: $ENV_FILE  (만들기: sudo bash scripts/aivis-secrets.sh)"
  [ -r "$ENV_FILE" ] || die "읽을 권한이 없습니다: $ENV_FILE  (앞에 sudo 를 붙이세요)"
  say "환경파일: $ENV_FILE"
  for k in AIVIS_ADMIN_PASSWORD AIVIS_SERVICE_TOKEN JWT_SECRET; do
    v="$(env_get "$k")"
    if [ -z "$v" ] && [ "$k" = "AIVIS_ADMIN_PASSWORD" ]; then
      v="(기록 없음 — 2026-12-11 이전 설치의 처음 값은 aivis1234. 모르면 --reset-admin-password)"
    fi
    printf '  %-22s %s\n' "$k" "${v:-(없음)}"
  done
  say "  ※ 관리자 비밀번호는 '처음 만들 때' 값입니다. 나중에 바꿨다면 바꾼 값이 맞습니다."
  exit 0
fi

# --- 쓸 수 있는가 -----------------------------------------------------------------
ENV_DIR="$(dirname "$ENV_FILE")"
if ! mkdir -p "$ENV_DIR" 2>/dev/null || [ ! -w "$ENV_DIR" ] || { [ -e "$ENV_FILE" ] && [ ! -w "$ENV_FILE" ]; }; then
  die "관리자 권한이 필요합니다. 앞에 sudo 를 붙여 다시 실행하세요:  sudo bash scripts/aivis-secrets.sh"
fi

# 환경파일 주인 = 서비스를 돌리는 계정(그 계정으로 aivis.sh 가 포트·비밀번호를 읽는다).
if [ -z "$RUN_USER" ]; then
  RUN_USER="${SUDO_USER:-}"
  if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
    if [ -e "$ENV_FILE" ]; then RUN_USER="$(stat -c %U "$ENV_FILE" 2>/dev/null || echo "")"; fi
  fi
  if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ] || [ "$RUN_USER" = "UNKNOWN" ]; then
    RUN_USER="$(stat -c %U "$REPO" 2>/dev/null || echo root)"
  fi
fi
id "$RUN_USER" >/dev/null 2>&1 || die "사용자를 찾을 수 없습니다: $RUN_USER (--user 로 지정하세요)"

AIVIS_HOME_EFF="$(env_get AIVIS_HOME)"; AIVIS_HOME_EFF="${AIVIS_HOME_EFF:-${AIVIS_HOME:-/var/lib/aivis}}"
DB_PATH="$(env_get AIVIS_DB_PATH)"; DB_PATH="${DB_PATH:-$AIVIS_HOME_EFF/db/aivis.db}"
API_PY="${AIVIS_API_VENV:-$(env_get AIVIS_API_VENV)}"; API_PY="${API_PY:-$REPO/services/api/.venv-api/bin/python}"

# DB 를 읽기 전용으로 들여다본다: "관리자있음 카메라수". DB 가 없거나 못 읽으면 "0 0".
db_facts() {
  python3 - "$DB_PATH" <<'PY' 2>/dev/null || echo "0 0"
import os, sqlite3, sys
db = sys.argv[1]
admin = cams = 0
if os.path.isfile(db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        admin = 1 if con.execute("SELECT 1 FROM app_user WHERE username='admin'").fetchone() else 0
    except sqlite3.Error:
        admin = 0
    try:
        cams = con.execute("SELECT count(DISTINCT cam_id) FROM inspection").fetchone()[0] or 0
    except sqlite3.Error:
        cams = 0
print(admin, cams)
PY
}

# KEY=값 을 환경파일에 넣는다(있으면 그 줄을 바꾸고, 없으면 끝에 붙인다). 값은 환경변수로 넘긴다
# (명령줄에 적으면 ps 에 보인다). 같은 폴더에 임시 파일을 쓰고 바꿔치기 — 반쯤 쓴 파일이 남지 않는다.
env_set() { # KEY 값
  [ -n "${2:-}" ] || return 1
  AIVIS_SECRET_VALUE="$2" python3 - "$ENV_FILE" "$1" <<'PY'
import os, sys, tempfile
path, key = sys.argv[1:3]
val = os.environ["AIVIS_SECRET_VALUE"]
if not val or "\n" in val:
    sys.exit(1)
lines = []
if os.path.exists(path):
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
out, done = [], False
for line in lines:
    s = line.strip()
    if s and not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == key:
        if not done:
            out.append(f"{key}={val}")
            done = True
        continue                      # 같은 키의 나머지 줄은 지운다
    out.append(line)
if not done:
    if not any("aivis-secrets.sh" in l for l in out):
        if out and out[-1].strip():
            out.append("")
        out.append("# --- 아래 값은 scripts/aivis-secrets.sh 가 만들었다. 다른 사람에게 보여 주지 말 것 ---")
    out.append(f"{key}={val}")
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".standalone.env.")
with os.fdopen(fd, "w", encoding="utf-8") as f:
    os.fchmod(f.fileno(), 0o600)
    f.write("\n".join(out) + "\n")
os.replace(tmp, path)
PY
}
fix_perms() {
  chmod 600 "$ENV_FILE" 2>/dev/null || warn "권한을 600 으로 바꾸지 못했습니다: $ENV_FILE"
  if [ "$(id -u)" = "0" ]; then
    chown "$RUN_USER:$(id -gn "$RUN_USER")" "$ENV_FILE" 2>/dev/null || warn "주인을 $RUN_USER 로 바꾸지 못했습니다: $ENV_FILE"
  fi
}
rand_hex()   { python3 -c 'import secrets; print(secrets.token_hex(32))'; }
rand_token() { python3 -c 'import secrets; print(secrets.token_urlsafe(32))'; }
# 사람이 보고 치는 값 — 헷갈리는 글자(0/o, 1/l)를 뺀 소문자·숫자 12자를 4자씩 끊는다(약 59비트).
rand_password() {
  python3 -c 'import secrets; a="abcdefghijkmnpqrstuvwxyz23456789"; print("-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(3)))'
}

# =============================================================================
# 관리자 비밀번호 다시 만들기
# =============================================================================
if [ "$MODE" = "reset" ]; then
  [ -f "$DB_PATH" ] || die "검사 DB 가 없습니다: $DB_PATH — 아직 한 번도 시작하지 않았다면 그냥 'sudo bash scripts/aivis-secrets.sh' 를 실행하세요."
  [ -x "$API_PY" ] || die "API 파이썬 환경이 없습니다: $API_PY — 먼저 설치를 끝내세요(bash scripts/aivis-install.sh)."
  NEW_PW="$(rand_password)"; [ -n "$NEW_PW" ] || die "비밀번호를 만들지 못했습니다."
  # 해시는 API 와 같은 함수로 만든다(형식이 다르면 로그인이 안 된다). 비밀번호는 표준입력으로 넘긴다.
  # (비밀번호 라이브러리가 내는 버전 경고는 숨기고, 실패했을 때만 내용을 보여 준다.)
  if ! RESET_ERR="$(printf '%s\n' "$NEW_PW" | ( cd "$REPO/services/api" && "$API_PY" -c '
import sqlite3, sys
from core.security import hash_password, verify_password
pw = sys.stdin.readline().rstrip("\n")
h = hash_password(pw)
assert verify_password(pw, h)
con = sqlite3.connect(sys.argv[1], timeout=30)
cur = con.execute("UPDATE app_user SET pw_hash=?, active=1 WHERE username=?", (h, "admin"))
if cur.rowcount != 1:
    con.rollback(); sys.exit("관리자(admin) 계정이 DB 에 없습니다")
con.commit()
' "$DB_PATH" ) 2>&1)"; then
    echo "$RESET_ERR" | tail -1 >&2
    die "DB 의 관리자 비밀번호를 바꾸지 못했습니다(위 메시지 참조). 아무것도 바뀌지 않았습니다."
  fi
  env_set AIVIS_ADMIN_PASSWORD "$NEW_PW" || die "DB 는 바꿨지만 환경파일에 적지 못했습니다: $ENV_FILE — 새 비밀번호: $NEW_PW"
  fix_perms
  # DB 주인이 바뀌지 않게(루트로 돌렸을 때 sqlite 가 만든 보조 파일 포함).
  if [ "$(id -u)" = "0" ]; then chown "$(stat -c %U:%G "$DB_PATH")" "$DB_PATH"-* 2>/dev/null || true; fi
  ok "관리자 비밀번호를 바꿨습니다."
  say
  say "    아이디: admin      새 비밀번호: $NEW_PW"
  say
  say "  지금부터 이 값으로 로그인합니다(다시 보기: sudo bash scripts/aivis-secrets.sh --show)."
  if [ -z "$(env_get AIVIS_SERVICE_TOKEN)" ]; then
    warn "워커 토큰이 없는 설치입니다 — 검사 워커가 관리자 계정으로 기준정보를 읽으므로 **재시작해야** 새 비밀번호를 씁니다:"
    say "         bash $REPO/scripts/aivis.sh restart"
    say "       2호기 이상이 있으면 그 파이의 /etc/aivis/worker.env 의 AIVIS_SEED_ADMIN_PASSWORD 도 새 값으로 바꾸세요."
  fi
  exit 0
fi

# =============================================================================
# 빠진 값 채우기
# =============================================================================
read -r HAS_ADMIN CAM_COUNT <<<"$(db_facts)"
HAS_ADMIN="${HAS_ADMIN:-0}"; CAM_COUNT="${CAM_COUNT:-0}"
MADE=()

# 1) 토큰 서명키
CUR="$(env_get JWT_SECRET)"
if [ -z "$CUR" ] || [ "$CUR" = "aivis-standalone-secret-change-me" ] || [ "$CUR" = "change-me" ]; then
  # 런처가 이미 만들어 쓰고 있는 값이 있으면 그것을 옮긴다(다시 로그인하지 않아도 되게).
  NEW=""
  [ -s "$AIVIS_HOME_EFF/secrets/jwt_secret" ] && NEW="$(cat "$AIVIS_HOME_EFF/secrets/jwt_secret" 2>/dev/null || echo "")"
  [ -n "$NEW" ] || NEW="$(rand_hex)"
  [ -n "$NEW" ] || die "무작위 값을 만들지 못했습니다."
  env_set JWT_SECRET "$NEW" || die "환경파일에 쓰지 못했습니다: $ENV_FILE"
  MADE+=("JWT_SECRET")
fi

# 2) 워커 토큰
CUR="$(env_get AIVIS_SERVICE_TOKEN)"
TOKEN_NOTE=""
if [ -z "$CUR" ] || [ "$CUR" = "change-me-service-token" ]; then
  if [ "$TOKEN_MODE" = "never" ]; then
    TOKEN_NOTE="워커 토큰은 만들지 않았습니다(--no-service-token)."
  elif [ "$TOKEN_MODE" = "auto" ] && [ "$CAM_COUNT" -gt 1 ] 2>/dev/null; then
    TOKEN_NOTE="카메라 ${CAM_COUNT}대가 이미 붙어 운영 중이라 워커 토큰은 만들지 않았습니다(만들면 2호기가 끊깁니다).
         만들려면:  sudo bash scripts/aivis-secrets.sh --service-token  → 나온 값을 2호기 /etc/aivis/worker.env 의
         AIVIS_SERVICE_TOKEN 에 적고 두 파이를 모두 재시작합니다."
  else
    NEW="$(rand_token)"; [ -n "$NEW" ] || die "무작위 값을 만들지 못했습니다."
    env_set AIVIS_SERVICE_TOKEN "$NEW" || die "환경파일에 쓰지 못했습니다: $ENV_FILE"
    MADE+=("AIVIS_SERVICE_TOKEN")
  fi
fi

# 3) 관리자 초기 비밀번호 — 새 설치에서만
CUR="$(env_get AIVIS_ADMIN_PASSWORD)"
NEW_ADMIN_PW=""
if [ -z "$CUR" ] && [ "$HAS_ADMIN" != "1" ]; then
  NEW_ADMIN_PW="$(rand_password)"; [ -n "$NEW_ADMIN_PW" ] || die "비밀번호를 만들지 못했습니다."
  env_set AIVIS_ADMIN_PASSWORD "$NEW_ADMIN_PW" || die "환경파일에 쓰지 못했습니다: $ENV_FILE"
  MADE+=("AIVIS_ADMIN_PASSWORD")
fi

[ -e "$ENV_FILE" ] || : > "$ENV_FILE"
fix_perms

if [ "${#MADE[@]}" -eq 0 ]; then
  ok "비밀값이 이미 준비돼 있습니다 — 바꾼 것 없음 ($ENV_FILE, 주인 $RUN_USER, 권한 600)"
else
  ok "비밀값을 만들었습니다: ${MADE[*]}  → $ENV_FILE (주인 $RUN_USER, 권한 600)"
fi
[ -n "$TOKEN_NOTE" ] && warn "$TOKEN_NOTE"

if [ -n "$NEW_ADMIN_PW" ]; then
  say
  say "  ---------------------------------------------------------------"
  say "     관리자 로그인     아이디: admin     비밀번호: $NEW_ADMIN_PW"
  say "  ---------------------------------------------------------------"
  say "  이 값을 적어 두세요. 다시 보기:  sudo bash $REPO/scripts/aivis-secrets.sh --show"
elif [ "$HAS_ADMIN" = "1" ] && [ -z "$CUR" ]; then
  say "  관리자 계정이 이미 있어 비밀번호는 그대로 두었습니다."
fi

# 이미 운영 중인 장비가 공개된 기본 비밀번호를 그대로 쓰고 있으면 알려 준다(바꾸지는 않는다).
if [ "$HAS_ADMIN" = "1" ] && [ -x "$API_PY" ]; then
  if ( cd "$REPO/services/api" && "$API_PY" -c '
import sqlite3, sys
from core.security import verify_password
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=10)
row = con.execute("SELECT pw_hash FROM app_user WHERE username=?", ("admin",)).fetchone()
sys.exit(0 if row and any(verify_password(p, row[0]) for p in ("aivis1234", "admin1234")) else 1)
' "$DB_PATH" ) >/dev/null 2>&1; then
    warn "관리자 비밀번호가 **공개된 기본값** 그대로입니다. 같은 네트워크의 누구나 관리자로 들어올 수 있습니다."
    say "       바꾸기:  sudo bash $REPO/scripts/aivis-secrets.sh --reset-admin-password"
  fi
fi

case " ${MADE[*]:-} " in
  *" JWT_SECRET "*|*" AIVIS_SERVICE_TOKEN "*)
    say "  새 값은 프로그램을 **다시 시작할 때** 적용됩니다(로그인해 있던 화면은 한 번 다시 로그인)." ;;
esac
exit 0
