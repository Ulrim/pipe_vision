#!/usr/bin/env bash
# =============================================================================
# AIVIS 부팅 자동시작 등록 — 파이를 켜면 검사 시스템이 저절로 뜨게 한다
# ---------------------------------------------------------------------------
# 사용(관리자 권한 필요):
#     sudo bash scripts/aivis-install-service.sh              # 등록 + 즉시 시작
#     sudo bash scripts/aivis-install-service.sh --uninstall  # 등록 해제
#     sudo bash scripts/aivis-install-service.sh --no-start   # 등록만(지금 시작 안 함)
#     sudo bash scripts/aivis-install-service.sh --backup-only      # 이미 설치한 파이에 백업 타이머만 추가
#     sudo bash scripts/aivis-install-service.sh --autoupdate-only  # 자동 업데이트 타이머만 추가
#     sudo bash scripts/aivis-install-service.sh --worker           # 워커 전용 파이(2호기 이상·클라우드 연결)
#
# 하는 일:
#   1) 비밀값 준비 — 관리자 초기 비밀번호·토큰 서명키·워커 토큰을 장비마다 무작위로 만들어
#      /etc/aivis/standalone.env(주인만 읽기)에 넣는다. 이미 있는 값은 그대로(scripts/aivis-secrets.sh).
#   2) deploy/aivis-standalone.service 를 현재 저장소 경로/실행 사용자에 맞게 고쳐
#      /etc/systemd/system/aivis-standalone.service 로 설치하고 enable --now 한다.
#   3) 매일 도는 타이머 두 개를 함께 등록한다: 검사 DB 백업(02:20) · 자동 업데이트(03:30).
#   4) 시스템 로그(journald)가 SD 카드를 채우지 않게 상한을 둔다(300MB).
#
# --worker 는 검사 워커만 돌리는 파이용이다(API·DB·화면은 1호기나 클라우드에 있다):
#   deploy/aivis-vision-pi.service 를 이 저장소 경로·계정에 맞게 고쳐 aivis-vision.service 로 등록하고,
#   /etc/aivis/worker.env 가 없으면 틀을 놓는다(서버 주소·토큰·카메라 이름을 적은 뒤 시작).
#   독립형 서비스가 켜져 있으면 끈다(같은 카메라를 두 프로그램이 열 수 없다). 자동 업데이트 타이머 포함.
#
# 옵션: --user NAME · --no-start · --no-autoupdate · --no-backup · --no-secrets · --uninstall
#
# ★ 주의: 엣지→클라우드 모드용 aivis-vision.service 와 동시에 켜지 마라.
#   (같은 카메라를 두 프로세스가 열어 충돌한다. 이 스크립트가 감지해 안내한다.)
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC_UNIT="$REPO/deploy/aivis-standalone.service"
UNIT_NAME="aivis-standalone.service"
# 시험할 때만 바꾼다(임시 폴더에 설치해 보기). 실제 설치는 항상 /etc/systemd.
SYSTEMD_ROOT="${AIVIS_SYSTEMD_ROOT:-/etc/systemd}"
SYSTEMD_DIR="$SYSTEMD_ROOT/system"
DEST_UNIT="$SYSTEMD_DIR/$UNIT_NAME"

DO_UNINSTALL=false
DO_START=true
DO_AUTOUPDATE=true
ONLY_AUTOUPDATE=false
DO_BACKUP=true
ONLY_BACKUP=false
DO_SECRETS=true
WORKER_MODE=false
RUN_USER=""

while [ $# -gt 0 ]; do
  case "$1" in
    --uninstall) DO_UNINSTALL=true ;;
    --no-start)  DO_START=false ;;
    --no-autoupdate) DO_AUTOUPDATE=false ;;
    --autoupdate-only) ONLY_AUTOUPDATE=true ;;
    --no-backup) DO_BACKUP=false ;;
    --backup-only) ONLY_BACKUP=true ;;
    --no-secrets) DO_SECRETS=false ;;
    --worker) WORKER_MODE=true ;;
    --user)      shift; [ $# -gt 0 ] || { echo "--user 뒤에 사용자 이름이 필요합니다."; exit 2; }; RUN_USER="$1" ;;
    -h|--help)   sed -n '3,/^# =\{10,\}/p' "${BASH_SOURCE[0]}" | sed 's/^#\( \|$\)//;s/^# \{0,1\}//'; exit 0 ;;
    *) echo "알 수 없는 옵션: $1"; exit 2 ;;
  esac
  shift
done

say()  { echo "$*"; }
ok()   { echo "[성공] $*"; }
warn() { echo "[주의] $*"; }
die()  { echo "[실패] $*" >&2; exit 1; }
# systemd 유닛의 ExecStart 는 공백에서 잘린다 — 공백 든 경로에 설치하면 서비스가 뜨지 않으니 등록 전에 막는다.
case "$REPO" in *[[:space:]]*) die "설치 폴더 경로에 공백이 있어 서비스로 등록할 수 없습니다: '$REPO' — 공백 없는 경로(예: /opt/aivis)로 옮긴 뒤 다시 실행하세요." ;; esac

command -v systemctl >/dev/null 2>&1 \
  || die "이 시스템에는 systemd(systemctl)가 없습니다. 부팅 자동시작 대신 'bash scripts/aivis.sh start' 를 사용하세요."
[ "$(id -u)" = "0" ] \
  || die "관리자 권한이 필요합니다. 앞에 sudo 를 붙여 다시 실행하세요:  sudo bash scripts/aivis-install-service.sh"

# --- 제거 --------------------------------------------------------------------
if $DO_UNINSTALL; then
  say "부팅 자동시작 등록을 해제합니다…"
  systemctl disable --now "$UNIT_NAME" 2>/dev/null || warn "서비스가 이미 꺼져 있거나 등록되어 있지 않습니다."
  if $WORKER_MODE; then   # --worker --uninstall: 워커 전용 서비스 해제
    systemctl disable --now aivis-vision.service 2>/dev/null || true
    rm -f "$SYSTEMD_DIR/aivis-vision.service"
  fi
  systemctl disable --now aivis-autoupdate.timer 2>/dev/null || true
  systemctl disable --now aivis-backup.timer 2>/dev/null || true
  rm -f "$DEST_UNIT" "$SYSTEMD_DIR/aivis-autoupdate.service" "$SYSTEMD_DIR/aivis-autoupdate.timer" \
        "$SYSTEMD_DIR/aivis-backup.service" "$SYSTEMD_DIR/aivis-backup.timer"
  systemctl daemon-reload
  ok "해제 완료. 이제 파이를 켜도 자동으로 시작하지 않습니다(매일 백업·자동 업데이트 타이머도 함께 해제)."
  say "검사 데이터(/var/lib/aivis)와 설정(/etc/aivis)은 그대로 둡니다."
  say "직접 실행하려면:  bash scripts/aivis.sh start"
  exit 0
fi

# 자동 업데이트 타이머(2026-12-11) — 매일 새벽 새 버전을 확인해 적용하고, 정상으로 안 뜨면 되돌린다.
install_autoupdate() {
  local src_s="$REPO/deploy/aivis-autoupdate.service" src_t="$REPO/deploy/aivis-autoupdate.timer"
  [ -f "$src_s" ] && [ -f "$src_t" ] || { warn "자동 업데이트 유닛 원본이 없어 건너뜁니다."; return 0; }
  sed -e "s|^ExecStart=.*|ExecStart=/bin/bash $REPO/scripts/aivis-autoupdate.sh|" "$src_s" \
    > "$SYSTEMD_DIR/aivis-autoupdate.service" || { warn "자동 업데이트 서비스 설치 실패"; return 0; }
  install -m 0644 "$src_t" "$SYSTEMD_DIR/aivis-autoupdate.timer" || { warn "자동 업데이트 타이머 설치 실패"; return 0; }
  chmod 0644 "$SYSTEMD_DIR/aivis-autoupdate.service"
  systemctl daemon-reload
  if systemctl enable --now aivis-autoupdate.timer; then
    ok "자동 업데이트 등록 — 매일 03:30 경 새 버전을 확인합니다(검사 중이면 건너뜀, 실패하면 되돌림)."
    say "  끄기:  bash $REPO/scripts/aivis.sh autoupdate off      지금 확인:  bash $REPO/scripts/aivis.sh autoupdate check"
  else
    warn "자동 업데이트 타이머를 켜지 못했습니다:  systemctl status aivis-autoupdate.timer"
  fi
}

if $ONLY_AUTOUPDATE; then
  install_autoupdate
  exit 0
fi

# --- 실행 사용자 결정 ---------------------------------------------------------
# sudo 로 실행했다면 원래 로그인 사용자를, 아니면 이미 설치된 유닛의 사용자 → pi(없으면 root) 순으로 쓴다.
if [ -z "$RUN_USER" ]; then
  RUN_USER="${SUDO_USER:-}"
  if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
    RUN_USER="$(sed -n 's/^User=//p' "$DEST_UNIT" 2>/dev/null | head -1)"
  fi
  [ -n "$RUN_USER" ] && [ "$RUN_USER" != "root" ] || RUN_USER="pi"
  id "$RUN_USER" >/dev/null 2>&1 || RUN_USER="root"
fi
id "$RUN_USER" >/dev/null 2>&1 || die "사용자를 찾을 수 없습니다: $RUN_USER (--user 로 지정하세요)"
RUN_GROUP="$(id -gn "$RUN_USER")"

# 매일 백업 타이머(2026-12-11 — 종전에는 유닛 파일만 있고 설치기가 등록하지 않아, 손으로 등록하지 않은
# 현장은 백업이 한 번도 돌지 않았다). 검사 DB·MES DB 를 매일 02:20 에 뜬다. 실행 계정 = 검사 서비스 계정.
install_backup() {
  local src_s="$REPO/deploy/aivis-backup.service" src_t="$REPO/deploy/aivis-backup.timer"
  [ -f "$src_s" ] && [ -f "$src_t" ] || { warn "백업 유닛 원본이 없어 건너뜁니다."; return 0; }
  # 주석이 아닌 줄의 저장소 경로(/opt/aivis)와 실행 계정을 이 설치에 맞게 바꾼다.
  sed -e "/^#/!s|/opt/aivis/|$REPO/|g" -e "s|^User=.*|User=$RUN_USER|" "$src_s" \
    > "$SYSTEMD_DIR/aivis-backup.service" || { warn "백업 서비스 설치 실패"; return 0; }
  install -m 0644 "$src_t" "$SYSTEMD_DIR/aivis-backup.timer" || { warn "백업 타이머 설치 실패"; return 0; }
  chmod 0644 "$SYSTEMD_DIR/aivis-backup.service"
  systemctl daemon-reload
  if systemctl enable --now aivis-backup.timer; then
    ok "매일 백업 등록 — 02:20 경 검사 DB 를 백업합니다(보관 위치 기본 /var/lib/aivis/backups, 최근 14개)."
    say "  SD 카드 고장에 대비해 USB 메모리·NAS 로 옮기려면 /etc/aivis/standalone.env 에 AIVIS_BACKUP_DIR=<경로> 를 적습니다."
    say "  지금 한 번:  bash $REPO/scripts/aivis.sh backup      되살리기:  bash $REPO/scripts/aivis.sh restore"
  else
    warn "백업 타이머를 켜지 못했습니다:  systemctl status aivis-backup.timer"
  fi
}

if $ONLY_BACKUP; then
  install_backup
  exit 0
fi

# 시스템 로그 상한. 검사 1건마다 로그가 몇 줄씩 남아 하루 수십 MB 다. journald 기본 상한은
# 디스크의 10%(최대 4GB)라 몇 달 뒤에는 그만큼을 로그가 차지한다. 이미 둔 설정이 있으면 건드리지 않는다.
install_journal_limit() {
  local d="$SYSTEMD_ROOT/journald.conf.d" f="$SYSTEMD_ROOT/journald.conf.d/aivis.conf"
  [ -e "$f" ] && return 0
  mkdir -p "$d" 2>/dev/null || { warn "로그 상한 설정을 두지 못했습니다($d)."; return 0; }
  cat > "$f" <<'CONF' || { warn "로그 상한 설정을 두지 못했습니다($f)."; return 0; }
# AIVIS 설치기가 둔 설정(scripts/aivis-install-service.sh). 시스템 로그가 SD 카드를 채우지 않게 한다.
# 바꾸려면 이 파일을 고친 뒤:  sudo systemctl restart systemd-journald
[Journal]
SystemMaxUse=300M
SystemKeepFree=1G
MaxRetentionSec=3month
CONF
  chmod 0644 "$f"
  systemctl try-restart systemd-journald 2>/dev/null || true
  ok "시스템 로그 상한 설정(300MB, 최대 3개월): $f"
}

# =============================================================================
# 워커 전용 파이(2호기 이상 · 클라우드 연결)
# =============================================================================
if $WORKER_MODE; then
  W_SRC="$REPO/deploy/aivis-vision-pi.service"
  W_UNIT="aivis-vision.service"
  W_ENV="${AIVIS_WORKER_ENV_FILE:-/etc/aivis/worker.env}"
  [ -f "$W_SRC" ] || die "유닛 원본이 없습니다: $W_SRC"
  [ -x "$REPO/services/vision/.venv/bin/python" ] \
    || die "검사 워커 파이썬 환경이 없습니다. 먼저:  bash $REPO/scripts/aivis-install.sh --worker-only"

  say "==============================================================="
  say "  AIVIS 워커 전용 등록 (검사만 — API·DB·화면은 1호기/클라우드)"
  say "  저장소   : $REPO"
  say "  실행 사용자: $RUN_USER"
  say "  유닛     : $SYSTEMD_DIR/$W_UNIT      환경파일: $W_ENV"
  say "==============================================================="
  # 같은 카메라를 두 프로그램이 열 수 없다 — 독립형이 켜져 있으면 끈다(데이터는 그대로 둔다).
  if systemctl is-enabled "$UNIT_NAME" >/dev/null 2>&1 || [ -f "$DEST_UNIT" ]; then
    warn "독립형 서비스($UNIT_NAME)를 끕니다 — 이 파이는 이제 워커만 돕니다(검사 DB·사진은 지우지 않습니다)."
    systemctl disable --now "$UNIT_NAME" 2>/dev/null || true
    systemctl disable --now aivis-backup.timer 2>/dev/null || true
    rm -f "$DEST_UNIT" "$SYSTEMD_DIR/aivis-backup.service" "$SYSTEMD_DIR/aivis-backup.timer"
  fi
  # 옛 이름으로 등록된 같은 유닛(문서의 종전 절차)이 있으면 하나로 맞춘다.
  if [ -f "$SYSTEMD_DIR/aivis-vision-pi.service" ]; then
    systemctl disable --now aivis-vision-pi.service 2>/dev/null || true
    rm -f "$SYSTEMD_DIR/aivis-vision-pi.service"
  fi

  sed -e "/^#/!s|/opt/aivis/|$REPO/|g" -e "s|^User=.*|User=$RUN_USER|" "$W_SRC" > "$SYSTEMD_DIR/$W_UNIT" \
    || die "유닛 설치 실패: $SYSTEMD_DIR/$W_UNIT"
  chmod 0644 "$SYSTEMD_DIR/$W_UNIT"
  ok "유닛 설치 완료: $SYSTEMD_DIR/$W_UNIT"

  ENV_NEW=false
  if [ ! -e "$W_ENV" ]; then
    install -D -m 0600 "$REPO/deploy/aivis-worker.env.example" "$W_ENV" || die "환경파일을 만들지 못했습니다: $W_ENV"
    ENV_NEW=true
  else
    chmod 600 "$W_ENV" 2>/dev/null || true
  fi
  systemctl daemon-reload || die "systemctl daemon-reload 실패"
  systemctl enable "$W_UNIT" || die "부팅 자동시작 등록 실패"
  # 서버 주소·토큰이 예시 값 그대로면 시작하지 않는다(401 로 거부된 결과는 다시 보내지 않고 따로 쌓인다).
  ENV_READY=true
  if $ENV_NEW || grep -qE '^AIVIS_SERVICE_TOKEN=change-me|^AIVIS_API_URL=https?://(<|aivis-api\.example|example)' "$W_ENV" 2>/dev/null; then
    ENV_READY=false
  fi
  if $ENV_READY && $DO_START; then
    if systemctl restart "$W_UNIT"; then ok "등록·기동 완료"; else warn "기동 실패 — 원인 로그:  journalctl -u $W_UNIT -n 50"; fi
  else
    ok "등록 완료(아직 시작하지 않았습니다)."
  fi
  if $DO_AUTOUPDATE; then install_autoupdate; else say "자동 업데이트는 등록하지 않았습니다(--no-autoupdate)."; fi
  install_journal_limit
  say
  say "==============================================================="
  if ! $ENV_READY; then
    say "  ★ 남은 일 — 환경파일에 이 파이의 값을 적고 시작합니다:"
    say "      sudo nano $W_ENV"
    say "        AIVIS_API_URL        서버 주소 (1호기면 http://<1호기IP>:8000, 클라우드면 https://…)"
    say "        AIVIS_SERVICE_TOKEN  서버의 워커 토큰 (1호기에서: sudo bash scripts/aivis-secrets.sh --show)"
    say "        AIVIS_CAM_ID         이 카메라 이름 (PI-CAM2 처럼 — 대마다 다르게)"
    say "      sudo systemctl restart $W_UNIT"
  fi
  say "  로그 보기 :  journalctl -u $W_UNIT -f"
  say "  설치 점검 :  bash $REPO/scripts/aivis.sh doctor"
  say "  등록 해제 :  sudo bash $REPO/scripts/aivis-install-service.sh --worker --uninstall"
  say "==============================================================="
  exit 0
fi

[ -f "$SRC_UNIT" ] || die "유닛 원본이 없습니다: $SRC_UNIT"

say "==============================================================="
say "  AIVIS 부팅 자동시작 등록"
say "  저장소   : $REPO"
say "  실행 사용자: $RUN_USER (그룹 $RUN_GROUP)"
say "  유닛     : $DEST_UNIT"
say "==============================================================="

# --- 카메라 권한 확인(경고만) -------------------------------------------------
if getent group video >/dev/null 2>&1; then
  if ! id -nG "$RUN_USER" 2>/dev/null | tr ' ' '\n' | grep -qx video; then
    warn "$RUN_USER 사용자가 video 그룹에 없습니다(카메라 접근 불가할 수 있음)."
    warn "  해결:  sudo usermod -aG video $RUN_USER   (그 뒤 재부팅)"
  fi
fi

# --- 충돌 유닛 확인 ------------------------------------------------------------
for other in aivis-vision.service aivis-vision-pi.service; do
  if systemctl is-enabled "$other" >/dev/null 2>&1; then
    warn "엣지→클라우드 모드 유닛 '$other' 가 켜져 있습니다."
    warn "  독립형과 동시에 쓰면 카메라 충돌·중복 검사가 발생합니다."
    warn "  끄려면:  sudo systemctl disable --now $other"
  fi
done

# --- 비밀값 준비(서비스를 처음 띄우기 전에) -------------------------------------
# 관리자 초기 비밀번호는 **첫 기동 때** DB 에 들어간다. 그래서 반드시 시작 전에 만들어 둔다.
if $DO_SECRETS; then
  if [ -f "$SCRIPT_DIR/aivis-secrets.sh" ]; then
    bash "$SCRIPT_DIR/aivis-secrets.sh" --user "$RUN_USER" \
      || warn "비밀값 준비에 실패했습니다 — 나중에 다시:  sudo bash $REPO/scripts/aivis-secrets.sh"
  fi
else
  say "비밀값은 만들지 않았습니다(--no-secrets)."
fi

# --- 경로/사용자 치환 후 설치 ---------------------------------------------------
TMP_UNIT="$(mktemp)"
trap 'rm -f "$TMP_UNIT"' EXIT
sed \
  -e "s|^WorkingDirectory=.*|WorkingDirectory=$REPO|" \
  -e "s|^ExecStart=.*|ExecStart=/bin/bash $REPO/scripts/aivis-standalone.sh|" \
  -e "s|^User=.*|User=$RUN_USER|" \
  -e "s|^Group=.*|Group=$RUN_GROUP|" \
  -e "s|^Documentation=.*|Documentation=file://$REPO/docs/OPERATIONS_PI.md|" \
  "$SRC_UNIT" > "$TMP_UNIT" || die "유닛 파일 생성 실패"

install -m 0644 "$TMP_UNIT" "$DEST_UNIT" || die "유닛 설치 실패: $DEST_UNIT"
ok "유닛 설치 완료: $DEST_UNIT"

systemctl daemon-reload || die "systemctl daemon-reload 실패"

if $DO_START; then
  say "부팅 자동시작 등록 + 지금 시작…"
  if systemctl enable --now "$UNIT_NAME"; then
    ok "등록·기동 완료"
  else
    die "기동 실패 — 원인 로그:  journalctl -u $UNIT_NAME -n 50"
  fi
  sleep 3
  systemctl status "$UNIT_NAME" --no-pager -n 10 || true
else
  systemctl enable "$UNIT_NAME" || die "부팅 자동시작 등록 실패"
  ok "등록 완료(지금은 시작하지 않음). 시작:  sudo systemctl start $UNIT_NAME"
fi

if $DO_BACKUP; then install_backup; else say "매일 백업은 등록하지 않았습니다(--no-backup)."; fi
if $DO_AUTOUPDATE; then install_autoupdate; else say "자동 업데이트는 등록하지 않았습니다(--no-autoupdate)."; fi
install_journal_limit

say
say "==============================================================="
say "  이제 파이를 껐다 켜도 검사 시스템이 자동으로 실행됩니다."
say "  조작 메뉴 :  bash $REPO/scripts/aivis.sh"
say "  상태 확인 :  bash $REPO/scripts/aivis.sh status"
say "  설치 점검 :  bash $REPO/scripts/aivis.sh doctor     (빠진 것·잘못된 것을 한 번에 본다)"
say "  로그 보기 :  journalctl -u $UNIT_NAME -f"
say "  등록 해제 :  sudo bash $REPO/scripts/aivis-install-service.sh --uninstall"
say "==============================================================="
