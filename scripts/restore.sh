#!/usr/bin/env bash
# ===== AIVIS restore =====
# 두 가지 배포를 되살린다.
#
# (1) 라즈베리파이 독립형(sqlite) — `aivis.sh backup`(매일 타이머)이 만든 .db.gz 를 되돌린다:
#   bash scripts/restore.sh --sqlite /var/lib/aivis/backups/aivis_YYYYmmdd_HHMMSS.db.gz
#   bash scripts/restore.sh --sqlite <mes_….db.gz> --target /var/lib/aivis/db/mes.db
#   보통은 이것을 직접 부르지 않고  bash scripts/aivis.sh restore  를 쓴다(목록에서 고르기·중지·시작까지 해 준다).
#   하는 일: ① 백업을 풀어 무결성 검사(ok 가 아니면 중단, 아무것도 안 바꿈) ② DB 를 쓰는 프로그램이
#   있으면 중단 ③ 지금 DB 와 그 보조 파일(-journal/-wal/-shm)을 `<이름>.before-restore-<시각>` 으로 비켜 둠
#   (지우지 않는다) ④ 백업을 제자리에 놓고 다시 검사.
#   ※ 보조 파일을 그대로 두고 DB 만 덮어쓰면 안 된다 — 정전으로 남은 저널을 sqlite 가 새 DB 에 적용해
#     방금 되살린 DB 를 망가뜨린다.
#
# (2) 단일 호스트 Docker(PostgreSQL + MinIO) — scripts/backup.sh 의 짝:
#   ./scripts/restore.sh --db   backups/db_YYYYMMDD-HHMMSS.sql.gz
#   ./scripts/restore.sh --minio backups/minio_YYYYMMDD-HHMMSS.tar.gz
#   ./scripts/restore.sh --db <db.sql.gz> --minio <minio.tar.gz>
#   Run from the repo root.
#
# WARNING: restore overwrites current data. Stop dependent services first if needed.
set -euo pipefail

DB_FILE=""; MINIO_FILE=""; SQLITE_FILE=""; SQLITE_TARGET=""; ASSUME_YES=false
while [ $# -gt 0 ]; do
  case "$1" in
    --db)     DB_FILE="$2"; shift 2;;
    --minio)  MINIO_FILE="$2"; shift 2;;
    --sqlite) SQLITE_FILE="$2"; shift 2;;
    --target) SQLITE_TARGET="$2"; shift 2;;
    --yes|-y) ASSUME_YES=true; shift;;
    -h|--help) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d;s/^# \{0,1\}//'; exit 0;;
    *) echo "unknown arg: $1"; exit 2;;
  esac
done

# ---- sqlite(라즈베리파이 독립형) ----
if [ -n "$SQLITE_FILE" ]; then
  say()  { echo "$*"; }
  ok()   { echo "[성공] $*"; }
  warn() { echo "[주의] $*"; }
  die()  { echo "[실패] $*" >&2; exit 1; }

  [ -f "$SQLITE_FILE" ] || die "백업 파일이 없습니다: $SQLITE_FILE"
  command -v python3 >/dev/null 2>&1 || die "python3 가 없습니다."
  SRC="$(cd "$(dirname "$SQLITE_FILE")" && pwd)/$(basename "$SQLITE_FILE")"
  if [ -z "$SQLITE_TARGET" ]; then
    case "$(basename "$SRC")" in
      mes_*) SQLITE_TARGET="${AIVIS_MES_DB_PATH:-${AIVIS_HOME:-/var/lib/aivis}/db/mes.db}" ;;
      *)     SQLITE_TARGET="${AIVIS_DB_PATH:-${AIVIS_HOME:-/var/lib/aivis}/db/aivis.db}" ;;
    esac
  fi
  TARGET_DIR="$(dirname "$SQLITE_TARGET")"
  mkdir -p "$TARGET_DIR" 2>/dev/null || die "폴더를 만들 수 없습니다: $TARGET_DIR (권한 — 앞에 sudo)"
  [ -w "$TARGET_DIR" ] || die "쓸 권한이 없습니다: $TARGET_DIR (검사 서비스 계정으로 실행하거나 앞에 sudo)"
  TARGET="$(cd "$TARGET_DIR" && pwd)/$(basename "$SQLITE_TARGET")"

  say "되살리기:  $SRC"
  say "      →  $TARGET"

  # ① 백업을 대상과 같은 폴더에 풀어(같은 디스크 — 마지막에 이름만 바꾼다) 무결성 검사.
  TMP="$TARGET.restore-tmp.$$"
  trap 'rm -f "$TMP" "$TMP-journal" "$TMP-wal" "$TMP-shm"' EXIT
  case "$SRC" in
    *.gz) gunzip -c "$SRC" > "$TMP" || die "백업 파일을 풀지 못했습니다(파일이 깨졌거나 디스크가 가득 참): $SRC" ;;
    *)    cp "$SRC" "$TMP" || die "백업 파일을 복사하지 못했습니다: $SRC" ;;
  esac
  INFO="$(python3 - "$TMP" <<'PY' 2>&1
import sqlite3, sys
try:
    con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    res = con.execute("PRAGMA integrity_check").fetchone()[0]
    if res != "ok":
        sys.exit(f"무결성 검사 실패: {res}")
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    if not tables:
        sys.exit("테이블이 하나도 없습니다(빈 파일)")
    parts = [f"테이블 {len(tables)}개"]
    if "inspection" in tables:
        n, last = con.execute("SELECT count(*), max(inspected_at) FROM inspection").fetchone()
        parts.append(f"검사 {n}건(마지막 {last or '-'})")
    print(", ".join(parts))
except sqlite3.Error as exc:
    sys.exit(f"sqlite 파일이 아니거나 깨졌습니다: {exc}")
PY
  )" || die "이 백업은 쓸 수 없습니다 — $INFO
    아무것도 바꾸지 않았습니다. 다른 날짜의 백업으로 다시 시도하세요."
  ok "백업 확인: $INFO"

  # ② DB 를 열고 있는 프로그램이 있으면 멈춘다(쓰는 중에 바꿔치기하면 둘 다 망가진다).
  BUSY=""
  for fd in /proc/[0-9]*/fd/*; do
    link="$(readlink "$fd" 2>/dev/null || true)"
    if [ "$link" = "$TARGET" ]; then
      pid="${fd#/proc/}"; pid="${pid%%/*}"
      [ "$pid" = "$$" ] || BUSY="$BUSY $pid"
    fi
  done
  if [ -n "$BUSY" ]; then
    BUSY="$(echo "$BUSY" | tr ' ' '\n' | sort -un | tr '\n' ' ')"
    die "이 DB 를 쓰고 있는 프로그램이 있습니다(PID: $BUSY). 먼저 중지하세요:
      bash scripts/aivis.sh stop
    (bash scripts/aivis.sh restore 를 쓰면 중지·시작까지 알아서 합니다.)"
  fi

  if [ -e "$TARGET" ] && ! $ASSUME_YES; then
    if [ -t 0 ]; then
      printf "지금 DB 를 이 백업으로 바꿉니다(지금 것은 지우지 않고 옆에 비켜 둡니다). 계속할까요? [y/N] "
      read -r ans || ans=""
      case "$ans" in y|Y|yes|YES|ㅇ) : ;; *) say "그만둡니다. 아무것도 바꾸지 않았습니다."; exit 0 ;; esac
    else
      die "확인이 필요합니다 — 사람이 직접 실행하거나 --yes 를 붙이세요. 아무것도 바꾸지 않았습니다."
    fi
  fi

  # ③ 지금 DB 와 보조 파일을 비켜 둔다(이름 규칙 '<DB>-journal' 을 지켜 짝이 유지되게).
  STAMP="$(date +%Y%m%d_%H%M%S)"
  ASIDE="$TARGET.before-restore-$STAMP"
  if [ -e "$TARGET" ]; then
    # 백업이 새 파일로 들어가므로 주인·권한을 지금 DB 와 맞춘다(sudo 로 돌려도 서비스가 계속 쓸 수 있게).
    chown --reference="$TARGET" "$TMP" 2>/dev/null || true
    chmod --reference="$TARGET" "$TMP" 2>/dev/null || true
    mv "$TARGET" "$ASIDE" || die "지금 DB 를 비켜 두지 못했습니다: $TARGET"
  else
    chown --reference="$TARGET_DIR" "$TMP" 2>/dev/null || true
  fi
  for ext in -journal -wal -shm; do
    [ -e "$TARGET$ext" ] && mv "$TARGET$ext" "$ASIDE$ext"
  done

  # ④ 제자리에 놓고 다시 확인.
  mv "$TMP" "$TARGET" || { [ -e "$ASIDE" ] && mv "$ASIDE" "$TARGET"; die "백업을 제자리에 놓지 못했습니다 — 원래 DB 로 되돌렸습니다."; }
  trap - EXIT
  sync 2>/dev/null || true
  CHECK="$(python3 -c '
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print(con.execute("PRAGMA quick_check").fetchone()[0])' "$TARGET" 2>&1 || true)"
  [ "$CHECK" = "ok" ] || die "되살린 DB 확인 실패: $CHECK — 원래 DB 는 여기 있습니다: $ASIDE"
  ok "되살리기 완료: $TARGET"
  if [ -e "$ASIDE" ]; then
    say "  바꾸기 전 DB 는 지우지 않았습니다: $ASIDE"
    say "  며칠 써 보고 문제가 없으면 지워도 됩니다:  rm '$ASIDE'*"
  fi
  [ -n "$DB_FILE$MINIO_FILE" ] || exit 0
fi

cd "$(dirname "$0")/.."

if [ -z "$DB_FILE" ] && [ -z "$MINIO_FILE" ]; then
  echo "usage: $0 [--sqlite <backup.db.gz> [--target <db>] [--yes]] | [--db <file.sql.gz>] [--minio <file.tar.gz>]"; exit 2
fi

if [ -f .env ]; then set -a; . ./.env; set +a; fi
PG_USER="${POSTGRES_USER:-aivis}"
PG_DB="${POSTGRES_DB:-aivis}"

# ---- PostgreSQL ----
if [ -n "$DB_FILE" ]; then
  [ -f "$DB_FILE" ] || { echo "db backup not found: $DB_FILE"; exit 1; }
  echo "[restore] postgres <- $DB_FILE"
  echo "[restore] ensuring postgres is up..."
  docker compose up -d postgres
  # Wait for readiness.
  until docker compose exec -T postgres pg_isready -U "$PG_USER" -d "$PG_DB" >/dev/null 2>&1; do
    sleep 2; echo "[restore] waiting for postgres..."
  done
  gunzip -c "$DB_FILE" | docker compose exec -T postgres psql -U "$PG_USER" -d "$PG_DB"
  echo "[restore] postgres restore complete."
fi

# ---- MinIO image volume ----
if [ -n "$MINIO_FILE" ]; then
  [ -f "$MINIO_FILE" ] || { echo "minio backup not found: $MINIO_FILE"; exit 1; }
  MINIO_VOL="$(docker volume ls --format '{{.Name}}' | grep -E '_minio-data$' | head -n1 || true)"
  if [ -z "$MINIO_VOL" ]; then
    echo "[restore] minio-data volume not found; creating it via 'docker compose up -d minio'"
    docker compose up -d minio
    MINIO_VOL="$(docker volume ls --format '{{.Name}}' | grep -E '_minio-data$' | head -n1)"
  fi
  echo "[restore] stopping minio to restore volume ($MINIO_VOL)..."
  docker compose stop minio || true
  echo "[restore] minio volume <- $MINIO_FILE"
  docker run --rm -v "${MINIO_VOL}:/data" -v "$(cd "$(dirname "$MINIO_FILE")" && pwd):/backup:ro" alpine \
    sh -c "rm -rf /data/* && tar xzf /backup/$(basename "$MINIO_FILE") -C /data"
  docker compose up -d minio
  echo "[restore] minio restore complete."
fi

echo "[restore] done."
