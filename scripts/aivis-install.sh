#!/usr/bin/env bash
# =============================================================================
# AIVIS 라즈베리파이 통합 설치 — 이 명령 하나로 설치부터 자동실행 등록까지
#
#   bash scripts/aivis-install.sh
#
# 하는 일(순서대로):
#   [1/6] 준비 확인 — 시스템/카메라/디스크
#   [2/6] 시스템 패키지 설치 (git, python3, picamera2, opencv, nodejs)
#   [3/6] 파이썬 환경 만들기 (검사 워커용 / API 용)
#   [4/6] 화면 만들기 (작업자 화면 + 관리자 대시보드)
#   [5/6] 부팅 자동실행 등록 — 전원만 켜면 검사가 시작됩니다
#         · 관리자 비밀번호·토큰을 이 장비만의 무작위 값으로 만든다(/etc/aivis/standalone.env, 주인만 읽기)
#         · 매일 DB 백업(02:20)·자동 업데이트(03:30) 타이머, 시스템 로그 상한도 함께
#   [6/6] 시작 + 설치 점검 + 접속 주소 안내
#
# 옵션:
#   --worker-only  검사 워커만 설치한다 — 2호기 이상, 또는 API·화면이 클라우드에 있는 구성.
#                  API 환경·화면 만들기를 건너뛰고 aivis-vision.service 로 등록한다. 끝나면
#                  /etc/aivis/worker.env 에 서버 주소·토큰·카메라 이름을 적는다(안내가 나온다).
#   --no-service   부팅 자동실행을 등록하지 않는다(수동 실행만)
#   --no-build     화면 빌드를 건너뛴다(이미 만들어 둔 경우)
#   --user NAME    서비스를 실행할 계정(기본: 지금 로그인한 계정)
#   -h, --help     이 도움말
#
# 이 스크립트는 **일반 계정으로** 실행하세요(sudo 붙이지 마세요).
# 관리자 권한이 필요한 부분에서만 알아서 sudo 를 씁니다(비밀번호를 한 번 물어봅니다).
# 여러 번 실행해도 안전합니다(이미 된 단계는 건너뜁니다).
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"

DO_SERVICE=true
DO_BUILD=true
WORKER_ONLY=false
RUN_USER=""

C_B=$'\033[1m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31m'; C_0=$'\033[0m'
say()  { echo "$*"; }
step() { echo; echo "${C_B}[$1] $2${C_0}"; }
ok()   { echo "    ${C_G}[완료]${C_0} $*"; }
info() { echo "    $*"; }
warn() { echo "    ${C_Y}[주의]${C_0} $*"; }
die()  {
  echo >&2
  echo >&2 "${C_R}[실패]${C_0} $*"
  echo >&2
  echo >&2 "  이 메시지를 그대로 알려주시면 원인을 확인할 수 있습니다."
  exit 1
}

usage() { sed -n '3,/^# =\{10,\}/p' "${BASH_SOURCE[0]}" | sed 's/^#\( \|$\)//;s/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --no-service) DO_SERVICE=false ;;
    --no-build)   DO_BUILD=false ;;
    --worker-only) WORKER_ONLY=true; DO_BUILD=false ;;
    --user)       RUN_USER="${2:-}"; shift ;;
    -h|--help)    usage; exit 0 ;;
    *) die "알 수 없는 옵션: $1  (도움말: bash scripts/aivis-install.sh --help)" ;;
  esac
  shift
done

[ -z "$RUN_USER" ] && RUN_USER="$(id -un)"

# sudo 사용 방식 결정(루트로 실행 중이면 sudo 불필요).
if [ "$(id -u)" -eq 0 ]; then
  SUDO=""
  warn "root 로 실행 중입니다. 일반 계정으로 실행하는 편이 안전합니다."
else
  command -v sudo >/dev/null 2>&1 || die "sudo 가 없습니다. 관리자에게 문의하세요."
  SUDO="sudo"
fi

echo "==============================================================="
echo "  ${C_B}AIVIS 설치${C_0}"
echo "  저장소 : $REPO"
echo "  계정   : $RUN_USER"
echo "  자동실행 등록 : $($DO_SERVICE && echo 예 || echo 아니오)"
$WORKER_ONLY && echo "  구성   : 워커 전용(검사만 — API·DB·화면은 1호기/클라우드)"
echo "==============================================================="

# =============================================================================
# [1/6] 준비 확인
# =============================================================================
step "1/6" "준비 확인"

if [ -r /etc/os-release ]; then
  . /etc/os-release
  info "운영체제 : ${PRETTY_NAME:-알 수 없음}"
fi
ARCH="$(uname -m)"
info "아키텍처 : $ARCH"
case "$ARCH" in
  aarch64|arm64) : ;;
  *) warn "라즈베리파이(64비트)가 아닌 환경으로 보입니다. 설치는 진행하지만 카메라가 동작하지 않을 수 있습니다." ;;
esac

# 디스크 여유(빌드에 넉넉히 필요).
AVAIL_MB="$(df -Pm "$REPO" 2>/dev/null | awk 'NR==2{print $4}')"
if [ -n "${AVAIL_MB:-}" ]; then
  info "남은 디스크 : ${AVAIL_MB}MB"
  [ "$AVAIL_MB" -lt 2000 ] && warn "여유 공간이 2GB 미만입니다. 빌드 중 실패할 수 있습니다."
fi

# 카메라(설치 자체는 막지 않는다 — 나중에 연결해도 된다).
if command -v rpicam-hello >/dev/null 2>&1 || command -v libcamera-hello >/dev/null 2>&1; then
  CAM_CMD="$(command -v rpicam-hello || command -v libcamera-hello)"
  if "$CAM_CMD" --list-cameras 2>/dev/null | grep -qi "imx\|Available"; then
    ok "카메라 인식됨"
  else
    warn "카메라가 인식되지 않습니다. 리본 케이블 방향/체결을 확인하세요(나중에 확인해도 됩니다)."
  fi
fi
# 시간대 — 매일 백업·자동 업데이트 타이머가 '현장 시각 새벽' 에 돌려면 한국 시각이어야 한다.
# (화면의 '오늘' 은 프로그램이 한국 시각으로 따로 계산하므로 이것과 무관하다.)
if command -v timedatectl >/dev/null 2>&1; then
  TZ_NAME="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
  if [ -n "$TZ_NAME" ] && [ "$TZ_NAME" != "Asia/Seoul" ]; then
    warn "시간대가 $TZ_NAME 입니다. 매일 백업·자동 업데이트가 한국 새벽이 아닌 때에 돕니다."
    warn "  한국 시각으로:  sudo timedatectl set-timezone Asia/Seoul"
  fi
fi
ok "준비 확인 완료"

# =============================================================================
# [2/6] 시스템 패키지
# =============================================================================
step "2/6" "시스템 패키지 설치 (관리자 비밀번호를 물어볼 수 있습니다)"

# 패키지를 **한 덩어리로 설치하지 않는다**: 하나라도 그 배포판에 없으면
# apt 가 통째로 실패해 설치 전체가 멈춘다(실측: 파이 전용 python3-picamera2 가
# 없는 리눅스에서 전 과정 중단). 역할별로 나눠 개별 설치하고, 없어도 되는
# 것은 경고만 남긴다.
#   필수  : 이게 없으면 프로그램이 아예 못 돈다 → 실패 처리
#   카메라: 실제 촬영에만 필요(없으면 나중에 설치해도 됨) → 경고
#   빌드  : 화면 만들기에만 필요 → 경고(검사 자체는 동작)
PKGS_REQUIRED="git python3-venv python3-pip"
PKGS_CAMERA="python3-picamera2 python3-opencv"
PKGS_BUILD="nodejs npm"

apt_install_one() {   # $1=패키지  → 0 성공/이미설치, 1 실패
  dpkg -s "$1" >/dev/null 2>&1 && return 0
  $SUDO apt-get install -y -qq "$1" >/dev/null 2>&1
}

if command -v apt-get >/dev/null 2>&1; then
  info "(네트워크 속도에 따라 수 분 걸립니다)"
  $SUDO apt-get update -qq >/dev/null 2>&1 || warn "패키지 목록 갱신 실패 — 계속 진행합니다."

  FAILED_REQ=""
  for p in $PKGS_REQUIRED; do
    apt_install_one "$p" || FAILED_REQ="$FAILED_REQ $p"
  done
  [ -n "$FAILED_REQ" ] && die "[2/6] 필수 패키지 설치 실패:$FAILED_REQ
    인터넷 연결을 확인한 뒤 다시 실행하세요."
  ok "필수 패키지 준비 완료"

  MISSING_CAM=""
  for p in $PKGS_CAMERA; do
    apt_install_one "$p" || MISSING_CAM="$MISSING_CAM $p"
  done
  if [ -n "$MISSING_CAM" ]; then
    warn "카메라 관련 패키지를 설치하지 못했습니다:$MISSING_CAM"
    warn "설치는 계속합니다. 실제 촬영을 하려면 나중에 다음을 실행하세요:"
    warn "  sudo apt install$MISSING_CAM   (그 뒤 이 스크립트를 다시 실행)"
  else
    ok "카메라 패키지 준비 완료"
  fi

  # 한글 글꼴 — 월간 리포트 PDF 에 글꼴을 넣는 데 쓴다(없으면 일부 뷰어에서 글자가 비어 보인다).
  # 화면(크로미움)의 한글 표시에도 쓰인다. 못 깔아도 설치는 계속한다.
  if ! $WORKER_ONLY; then
    apt_install_one fonts-nanum || warn "한글 글꼴(fonts-nanum)을 설치하지 못했습니다 — 리포트 PDF 글자가 일부 뷰어에서 비어 보일 수 있습니다:  sudo apt install fonts-nanum"
  fi

  MISSING_BUILD=""
  $WORKER_ONLY && PKGS_BUILD=""     # 워커 전용은 화면을 만들지 않는다 — node 가 필요 없다
  for p in $PKGS_BUILD; do
    apt_install_one "$p" || MISSING_BUILD="$MISSING_BUILD $p"
  done
  if [ -n "$MISSING_BUILD" ]; then
    warn "화면 빌드용 패키지를 설치하지 못했습니다:$MISSING_BUILD (화면 만들기를 건너뜁니다)"
    DO_BUILD=false
  elif ! $WORKER_ONLY; then
    ok "빌드 도구 준비 완료"
  fi
else
  warn "apt 가 없는 시스템입니다. 필요한 프로그램(git/python3/nodejs)을 직접 설치해야 합니다."
fi

# 노드 버전 확인(화면 빌드에 18 이상 필요).
if command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -v 2>/dev/null | sed 's/^v\([0-9]*\).*/\1/')"
  info "Node.js : $(node -v 2>/dev/null)"
  if [ -n "$NODE_MAJOR" ] && [ "$NODE_MAJOR" -lt 18 ] 2>/dev/null; then
    warn "Node.js 18 이상이 필요합니다. 화면 빌드가 실패하면 Node 를 올려주세요."
  fi
elif $DO_BUILD; then
  warn "Node.js 가 없어 화면을 만들 수 없습니다. --no-build 로 건너뛰거나 Node.js 를 설치하세요."
fi

# =============================================================================
# [3/6] 파이썬 환경
# =============================================================================
step "3/6" "파이썬 환경 만들기"

# 만들어 둔 환경을 그대로 써도 되는가. 아니면 지우고 다시 만든다(여러 번 실행해도 안전하게).
#  - 저장소 폴더를 옮기면(mv) 환경 안 프로그램들이 **옛 경로**를 가리켜
#    "pip: cannot execute: required file not found" 로 멈춘다(현장 확인 2026-10-21).
#  - OS 를 올려 파이썬 판이 바뀌면(3.11 → 3.13) 설치해 둔 패키지가 안 보인다.
venv_usable() {  # $1 = 환경 경로
  local v="$1" sb vv sv
  [ -x "$v/bin/python" ] || return 1
  "$v/bin/python" -m pip --version >/dev/null 2>&1 || return 1
  sb="$(head -1 "$v/bin/pip" 2>/dev/null | sed 's/^#!//')"
  [ -z "$sb" ] || [ "$(dirname "$sb")" = "$v/bin" ] || return 1
  vv="$("$v/bin/python" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)"
  sv="$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)"
  [ -n "$vv" ] && [ "$vv" = "$sv" ]
}
ensure_venv() {  # $1 = 환경 경로, 나머지 = python3 -m venv 옵션
  local v="$1"; shift
  if [ -e "$v" ] && ! venv_usable "$v"; then
    warn "기존 환경을 쓸 수 없어 다시 만듭니다(폴더를 옮겼거나 파이썬이 바뀜): $v"
    rm -rf "$v"
  fi
  if [ ! -x "$v/bin/python" ]; then
    python3 -m venv "$@" "$v" || return 1
  fi
}

# (a) 검사 워커 — 카메라 라이브러리(picamera2/cv2)를 시스템에서 상속해야 하므로
#     반드시 --system-site-packages 로 만든다. 이게 핵심이다.
WORKER_VENV="$REPO/services/vision/.venv"
info "검사 워커용 환경 확인… (카메라 라이브러리 상속)"
ensure_venv "$WORKER_VENV" --system-site-packages \
  || die "[3/6] 워커 환경 생성 실패 — sudo apt install python3-venv 후 다시 실행하세요."
WPIP=("$WORKER_VENV/bin/python" -m pip)   # pip 스크립트 대신 python -m pip(경로에 안 묶인다)
info "검사 워커 패키지 설치 중… (수 분 걸릴 수 있습니다)"
"${WPIP[@]}" install -q --upgrade pip >/dev/null 2>&1
"${WPIP[@]}" install -q httpx numpy \
  || die "[3/6] 워커 패키지 설치 실패 — 인터넷 연결을 확인하세요."
"${WPIP[@]}" install -q -e "$REPO/packages/shared-types/python" \
  || die "[3/6] 공용 스키마 설치 실패"

# --- 상속받은 numpy 가 **실제로 동작하는지** 확인하고, 아니면 고친다 ---
# --system-site-packages 환경은 시스템 numpy 를 물려받는데, 그게 깨져 있으면
# pip 는 "이미 설치됨"으로 판단해 건너뛰고, 검사는 **실행 시점에** 죽는다
# (실측: 시스템 numpy 의 C 확장 로드 실패). 설치 때 걸러 자동 복구한다.
# 주의: 정상일 때는 시스템 numpy 를 그대로 둔다 — 시스템 opencv/picamera2 가
# 그 numpy 에 맞춰 빌드돼 있어, 다른 버전으로 덮으면 오히려 깨진다.
if ! "$WORKER_VENV/bin/python" -c "import numpy" >/dev/null 2>&1; then
  warn "시스템 numpy 가 정상 동작하지 않아 이 환경 전용으로 다시 설치합니다."
  "${WPIP[@]}" install -q --ignore-installed "numpy>=1.26,<2.2" \
    || die "[3/6] numpy 재설치 실패"
  "$WORKER_VENV/bin/python" -c "import numpy" >/dev/null 2>&1 \
    || die "[3/6] numpy 를 사용할 수 없습니다. 다음을 실행한 뒤 다시 시도하세요:
    rm -rf '$WORKER_VENV'"
  ok "numpy 복구 완료"
fi

# --- 영상 라이브러리(cv2)는 **필수** --------------------------------------
# 검사 파이프라인이 무조건 import 하므로, 없으면 카메라 없이 하는 테스트조차
# 워커가 뜨지 않는다(실측: ModuleNotFoundError: cv2 로 기동 실패). apt 로 못
# 받았으면 이 환경에 pip 로 채워 넣는다(requirements 에 있는 headless 판).
if ! "$WORKER_VENV/bin/python" -c "import cv2" >/dev/null 2>&1; then
  warn "영상 라이브러리(opencv)가 없어 설치합니다… (수 분 걸릴 수 있습니다)"
  "${WPIP[@]}" install -q "opencv-python-headless>=4.9,<5" \
    || die "[3/6] 영상 라이브러리 설치 실패. 다음을 먼저 실행해 보세요:
    sudo apt install python3-opencv"
  "$WORKER_VENV/bin/python" -c "import cv2" >/dev/null 2>&1 \
    || die "[3/6] 영상 라이브러리를 사용할 수 없습니다(설치는 되었으나 로드 실패)."
  ok "영상 라이브러리 설치 완료"
fi

# --- 카메라 라이브러리(picamera2)는 실제 촬영에만 필요 ---------------------
# 없어도 시뮬레이터(AIVIS_CAMERA=sim)로 전 과정을 시험할 수 있다.
if "$WORKER_VENV/bin/python" -c "import picamera2" >/dev/null 2>&1; then
  ok "검사 워커 환경 준비 완료 (카메라 연결됨)"
else
  ok "검사 워커 환경 준비 완료 (카메라 없이 시험 가능)"
  warn "카메라 라이브러리(picamera2)가 없어 **실제 촬영은 되지 않습니다**."
  warn "촬영하려면:  sudo apt install python3-picamera2   → 이 스크립트를 다시 실행"
fi

if $WORKER_ONLY; then
  info "워커 전용 설치 — API 환경은 만들지 않습니다."
else
# (b) API — 독립된 환경(시스템 패키지 상속 불필요).
API_VENV="$REPO/services/api/.venv-api"
info "API 환경 확인…"
ensure_venv "$API_VENV" || die "[3/6] API 환경 생성 실패 — sudo apt install python3-venv 후 다시 실행하세요."
APIP=("$API_VENV/bin/python" -m pip)
info "API 패키지 설치 중… (파이에서 수 분 걸립니다)"
"${APIP[@]}" install -q --upgrade pip >/dev/null 2>&1
"${APIP[@]}" install -q -r "$REPO/services/api/requirements.txt" \
  || die "[3/6] API 패키지 설치 실패 — 인터넷 연결을 확인하세요."
"${APIP[@]}" install -q -e "$REPO/packages/shared-types/python" \
  || die "[3/6] 공용 스키마 설치 실패(API)"
ok "API 환경 준비 완료"
fi

# =============================================================================
# [4/6] 화면 만들기
# =============================================================================
step "4/6" "화면 만들기 (작업자 화면 + 관리자 대시보드)"

if $WORKER_ONLY; then
  info "워커 전용 설치 — 화면은 서버(1호기/클라우드)에 있습니다. 건너뜁니다."
elif ! $DO_BUILD; then
  info "--no-build 지정 → 건너뜁니다."
elif ! command -v npm >/dev/null 2>&1; then
  warn "npm 이 없어 건너뜁니다. 화면 없이 검사만 동작합니다."
else
  cd "$REPO" || die "저장소로 이동 실패"

  # 화면 빌드는 파이에서 가장 잘 깨지는 단계다(디스크·메모리를 크게 쓴다).
  # 실패한 뒤 "인터넷/디스크를 확인하세요" 같은 **추측**만 내놓으면 사용자는
  # 아무것도 할 수 없다. 그래서 (1) 시작 전에 자원을 재보고, (2) 실패하면
  # npm 이 남긴 실제 로그를 화면에 꺼내 보여준다.
  BUILD_MIN_MB=1500   # node_modules 만 1GB 이상. 여유까지 감안한 하한.
  FREE_MB="$(df -Pm "$REPO" 2>/dev/null | awk 'NR==2{print $4}')"
  if [ -n "${FREE_MB:-}" ] && [ "$FREE_MB" -lt "$BUILD_MIN_MB" ]; then
    die "[4/6] 디스크 여유가 부족합니다 (남은 공간 ${FREE_MB}MB, 최소 ${BUILD_MIN_MB}MB 필요).
    화면 만들기에는 1GB 이상이 필요합니다. 공간을 확보한 뒤 다시 실행하세요:
      sudo apt clean            # 패키지 캐시 삭제
      rm -rf ~/.npm/_cacache    # npm 캐시 삭제
      df -h $REPO               # 남은 공간 확인
    공간 확보가 어려우면 화면 없이 먼저 설치할 수 있습니다(검사는 동작):
      bash scripts/aivis-install.sh --no-build"
  fi

  # 메모리 부족(OOM)은 파이 4에서 흔하다 — 미리 알려 스왑을 늘리게 한다.
  MEM_TOTAL_MB="$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null)"
  SWAP_MB="$(awk '/SwapTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null)"
  if [ -n "${MEM_TOTAL_MB:-}" ] && [ "$MEM_TOTAL_MB" -lt 4500 ] \
     && [ -n "${SWAP_MB:-}" ] && [ "$SWAP_MB" -lt 1000 ]; then
    warn "메모리 ${MEM_TOTAL_MB}MB / 스왑 ${SWAP_MB}MB — 빌드 중 메모리 부족이 날 수 있습니다."
    warn "실패하면 스왑을 2GB 로 늘린 뒤 다시 시도하세요(아래 실패 안내에 명령 있음)."
  fi

  # 스왑 늘리는 방법은 이미지마다 다르다. dphys-swapfile 이 없는 파이 OS 도
  # 있어서(현장 확인: "sudo: dphys-swapfile: command not found"), 있는 쪽을
  # 골라 안내한다. 없는 명령을 알려주면 사용자가 거기서 또 막힌다.
  if command -v dphys-swapfile >/dev/null 2>&1; then
    SWAP_HOWTO="
      sudo dphys-swapfile swapoff
      sudo sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=2048/' /etc/dphys-swapfile
      sudo dphys-swapfile setup && sudo dphys-swapfile swapon"
  else
    SWAP_HOWTO="
      (이 시스템에는 dphys-swapfile 이 없습니다 — 스왑 파일을 직접 만듭니다)
      sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
      sudo mkswap /swapfile && sudo swapon /swapfile
      echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab   # 재부팅 유지
      free -h                                                      # 확인"
  fi

  # npm 실패 시 npm 이 남긴 디버그 로그의 **핵심 줄**을 꺼내 보여준다.
  show_npm_log() {
    local logdir="${HOME}/.npm/_logs"
    local latest
    latest="$(ls -t "$logdir"/*debug*.log 2>/dev/null | head -1)"
    [ -n "$latest" ] || return 0
    echo >&2
    echo >&2 "  ── npm 오류 로그 (마지막 부분) ──────────────────────────"
    grep -iE "error|ENOSPC|ENOMEM|ETIMEDOUT|ENOTFOUND|EACCES|killed" "$latest" \
      | tail -12 | sed 's/^/  /' >&2 || tail -12 "$latest" | sed 's/^/  /' >&2
    echo >&2 "  ────────────────────────────────────────────────────────"
    echo >&2 "  전체 로그: $latest"
  }

  # node_modules **폴더가 있다**는 것은 설치가 끝났다는 뜻이 아니다. 앞선
  # 시도가 OOM 이나 Ctrl-C 로 중간에 죽으면 폴더만 남고 알맹이가 빈다. 그걸
  # 완료로 보고 건너뛰면 빌드 단계에서 `tsc: not found`(코드 127)로 터진다 —
  # 현장에서 실제로 난 일이다. 그래서 **빌드에 필요한 실행파일이 있는지**로
  # 판정한다. 호이스팅 위치는 npm 버전에 따라 달라지므로 양쪽을 본다.
  have_bin() {
    [ -x "node_modules/.bin/$1" ] && return 0
    for w in apps/hmi apps/dashboard; do
      [ -x "$w/node_modules/.bin/$1" ] && return 0
    done
    return 1
  }
  deps_ready() { have_bin tsc && have_bin vite; }

  # **npm install 을 쓴다. npm ci 를 쓰면 안 된다.**
  #
  # 한 번 npm ci 로 바꿨다가 현장을 더 망가뜨렸다. 이유는 이렇다.
  # rollup/esbuild 는 플랫폼별 네이티브 바이너리를 optionalDependencies 로
  # 가진다(@rollup/rollup-linux-arm64-gnu 등 26종). 그런데 npm 은 lockfile 에
  # **설치가 일어난 플랫폼의 것만** 기록한다. 이 저장소의 lock 은 x64 에서
  # 만들어져 x64 항목만 들어 있다:
  #     apps/hmi/node_modules/@rollup/rollup-linux-x64-gnu
  # npm ci 는 lock 에 적힌 것만 설치하므로, 파이(arm64)에서는 네이티브
  # 바이너리가 통째로 빠지고 빌드가 이렇게 죽는다:
  #     Error: Cannot find module @rollup/rollup-linux-arm64-gnu
  # (npm/cli#4828). npm 10 의 --cpu/--os 로 lock 을 다중 플랫폼으로 만들어
  # 보려 했으나 --package-lock-only 로는 항목이 추가되지 않았다.
  #
  # npm install 은 설치 시점에 현재 플랫폼에 맞는 optional 의존을 고르므로
  # 이 문제가 없다. 버전 고정을 잃지만, 그 때문에 났던 타입 오류는 tsconfig
  # 의 types 진입점을 명시해 버전과 무관하게 고쳤다.
  npm_fetch() {
    # **lock 을 치우고 설치한다.** 이게 핵심이다.
    #
    # 이 저장소의 package-lock.json 은 x64 에서 만들어져, rollup 의 플랫폼
    # 네이티브 바이너리가 x64 것만 들어 있다. lock 이 그 자리에 있으면
    # npm install 조차 arm64 바이너리를 받지 않는다 — node_modules 만 지우고
    # npm install 해도 똑같이 실패한다(현장에서 확인). npm 이 직접 안내하는
    # 해법도 "package-lock.json 과 node_modules 를 **둘 다** 지우라" 다
    # (npm/cli#4828). 그래서 설치 동안만 lock 을 옆으로 치운다.
    #
    # 설치가 끝나면 lock 파일을 **원래대로 되돌린다.** node_modules 는 이미
    # 올바르게 깔려 있고, 추적 파일을 건드리지 않아야 다음 git checkout 이
    # 막히지 않는다.
    local lock="$REPO/package-lock.json" stash="" rc=0
    if [ -f "$lock" ]; then
      stash="$(mktemp)"
      cp "$lock" "$stash" && rm -f "$lock" \
        || { rm -f "$stash"; stash=""; }
    fi

    info "화면 재료 내려받는 중… (파이에서 10분 이상 걸릴 수 있습니다)"
    npm install --no-audit --no-fund || rc=$?

    if [ -n "$stash" ]; then
      cp "$stash" "$lock" 2>/dev/null || true
      rm -f "$stash"
    elif command -v git >/dev/null 2>&1 && [ -d "$REPO/.git" ]; then
      git -C "$REPO" diff --quiet -- package-lock.json 2>/dev/null \
        || git -C "$REPO" checkout -- package-lock.json 2>/dev/null || true
    fi

    # 빌드가 깨지기를 기다리지 않고 **설치 직후에** 보강한다.
    [ $rc -eq 0 ] && ensure_rollup_native
    return $rc
  }

  if ! deps_ready; then
    if [ -d node_modules ]; then
      warn "node_modules 가 있지만 빌드 도구(tsc/vite)가 없습니다 — 이전 설치가"
      warn "중간에 끊긴 것으로 보입니다. 내려받기를 다시 합니다."
    fi
    if ! npm_fetch; then
      show_npm_log
      die "[4/6] 화면 재료 내려받기(npm install) 실패.
    위 로그에서 원인을 확인하세요. 흔한 원인과 조치:
      · ENOSPC(공간 부족)  → sudo apt clean; rm -rf ~/.npm/_cacache
      · Killed / ENOMEM(메모리 부족) → 스왑 2GB 로 늘린 뒤 재시도:${SWAP_HOWTO}
      · ETIMEDOUT / ENOTFOUND(네트워크) → 인터넷 연결 확인 후 재시도
    급하면 화면 없이 먼저 설치할 수 있습니다(검사는 동작):
      bash scripts/aivis-install.sh --no-build"
    fi
  fi
  # 빌드 실패의 원인을 **종료코드로 구분**한다. 전에는 무조건 "메모리 부족이면
  # 스왑을 늘리세요" 라고 했는데, 실제로 난 실패는 `tsc: not found`(127) 였다.
  # 127 은 '명령을 못 찾음'이지 메모리와 무관하다 — 틀린 진단은 사용자를
  # 엉뚱한 곳으로 보낸다. OOM 은 137(SIGKILL) 이나 로그의 "Killed" 로 온다.
  # 빌드 실패의 **출력은 절대 버리지 않는다.** 앞 판에서 복구 분기가
  # $out 을 지우고 재시도도 >/dev/null 로 돌려, 현장에서 진짜 원인이 두 번
  # 사라졌다. 진단보다 원문이 먼저다.
  save_log() {   # $1=출력파일 $2=라벨 → 저장 경로를 echo
    local dest="/tmp/aivis-build-${2// /_}.log"
    cp "$1" "$dest" 2>/dev/null || dest="(저장 실패)"
    echo "$dest"
  }

  # 정말로 **실행파일이 없을 때**만 참. 종전에는 "cannot find module" 까지
  # 묶어서, TypeScript 의 TS2307(소스에서 모듈 못 찾음)이나 번들러 오류를
  # 도구 문제로 오진했다. 그 둘은 전혀 다른 문제다.
  # rollup/esbuild 의 플랫폼 네이티브 바이너리가 빠진 경우. 문구가 특징적이라
  # 정확히 짚을 수 있다. 조치가 '의존성 재설치'로 같지만 **원인이 달라**
  # 따로 둔다 — 사용자에게 설명할 말이 다르고, 재설치 방법도 다르다
  # (이 경우는 node_modules 를 비우고 새로 받아야 한다).
  missing_native_binary() {   # $1=출력파일
    grep -qE "Cannot find module '?@(rollup/rollup-|esbuild/)" "$1"
  }

  # rollup 네이티브 바이너리를 **직접** 설치한다.
  #
  # npm 의 optional 의존 버그(npm/cli#4828)는 lock 과 node_modules 를 둘 다
  # 지워도 이 조합에서는 안 풀렸다(현장에서 확인). 더 우회하지 말고, 이
  # CPU 에 필요한 패키지를 이름을 짚어 설치한다. 버전은 설치된 rollup 에서
  # 읽어 맞추므로 rollup 이 올라가도 따라간다.
  #
  # 루트 node_modules 는 apps/*/node_modules/rollup 에서 위로 올라가며 찾는
  # 경로에 있으므로, 루트에 깔면 두 앱 모두 쓴다.
  rollup_native_pkg() {
    case "$(uname -m)" in
      aarch64|arm64) echo "@rollup/rollup-linux-arm64-gnu" ;;
      x86_64|amd64)  echo "@rollup/rollup-linux-x64-gnu" ;;
      armv7l|armv6l) echo "@rollup/rollup-linux-arm-gnueabihf" ;;
      *)             echo "" ;;
    esac
  }

  rollup_native_ok() {   # $1=패키지명
    local from
    for from in "$REPO/apps/hmi/node_modules/rollup" \
                "$REPO/apps/dashboard/node_modules/rollup" \
                "$REPO/node_modules/rollup"; do
      [ -d "$from" ] || continue
      node -e "require.resolve('$1',{paths:['$from']})" >/dev/null 2>&1 || return 1
    done
    return 0
  }

  ensure_rollup_native() {
    local pkg ver
    pkg="$(rollup_native_pkg)"
    [ -n "$pkg" ] || return 0            # 모르는 아키텍처는 건드리지 않는다
    rollup_native_ok "$pkg" && return 0  # 이미 되면 아무것도 하지 않는다

    for cand in "$REPO/apps/hmi/node_modules/rollup" \
                "$REPO/apps/dashboard/node_modules/rollup" \
                "$REPO/node_modules/rollup"; do
      [ -f "$cand/package.json" ] || continue
      ver="$(node -p "require('$cand/package.json').version" 2>/dev/null)" && break
    done
    [ -n "${ver:-}" ] || return 0        # rollup 이 아직 없으면 나중 단계에서 처리

    info "이 CPU($(uname -m))용 rollup 바이너리를 직접 설치합니다: ${pkg}@${ver}"
    ( cd "$REPO" && npm install --no-save --no-audit --no-fund "${pkg}@${ver}" ) \
      >/dev/null 2>&1 || true

    if rollup_native_ok "$pkg"; then
      ok "네이티브 바이너리 준비 완료(${pkg})"
      return 0
    fi
    warn "${pkg} 설치를 시도했지만 여전히 찾지 못합니다."
    return 1
  }

  wipe_node_modules() {
    info "node_modules 를 비웁니다(플랫폼 바이너리를 새로 받기 위해)…"
    rm -rf "$REPO/node_modules" "$REPO"/apps/*/node_modules \
           "$REPO"/packages/shared-types/ts/node_modules 2>/dev/null || true
  }

  missing_build_tool() {   # $1=출력파일 $2=종료코드
    grep -qE "error TS[0-9]+" "$1" && return 1   # 타입 오류면 도구 문제 아님
    [ "$2" -eq 127 ] && return 0
    grep -qE ":[0-9]*: (tsc|vite): not found|(tsc|vite): command not found" "$1"
  }

  show_build_output() {   # $1=출력파일
    if grep -qE "error TS[0-9]+" "$1"; then
      echo >&2
      echo >&2 "  ── 타입 오류 (이게 원인입니다) ─────────────────────────"
      grep -E "error TS[0-9]+" "$1" | head -20 | sed 's/^/  /' >&2
      echo >&2 "  ────────────────────────────────────────────────────────"
    else
      echo >&2
      echo >&2 "  ── 빌드 출력 (마지막 부분) ─────────────────────────────"
      tail -30 "$1" | sed 's/^/  /' >&2
      echo >&2 "  ────────────────────────────────────────────────────────"
    fi
  }

  build_ws() {
    local ws="$1" label="$2" out rc logpath
    out="$(mktemp)"
    info "${label} 만드는 중…"
    npm run build --workspace "$ws" >"$out" 2>&1
    rc=$?
    [ $rc -eq 0 ] && { rm -f "$out"; return 0; }

    # 실행파일이 없을 때만 한 번 복구한다. 재시도 출력도 같은 파일에 받아
    # 실패하면 그대로 보여준다.
    if missing_native_binary "$out"; then
      warn "이 CPU(아키텍처)용 네이티브 바이너리가 빠졌습니다(npm/cli#4828)."
      # 먼저 그 패키지만 콕 집어 설치해 본다 — 통째로 다시 받는 것보다
      # 훨씬 빠르고, 현장에서 재설치로는 안 풀렸다.
      if ensure_rollup_native; then
        info "${label} 다시 만드는 중…"
        npm run build --workspace "$ws" >"$out" 2>&1
        rc=$?
        [ $rc -eq 0 ] && { rm -f "$out"; return 0; }
      fi
      warn "그래도 안 되어 node_modules 를 비우고 전부 다시 받습니다."
      wipe_node_modules
      if npm_fetch; then
        info "${label} 다시 만드는 중…"
        npm run build --workspace "$ws" >"$out" 2>&1
        rc=$?
        [ $rc -eq 0 ] && { rm -f "$out"; return 0; }
      fi
    elif missing_build_tool "$out" "$rc"; then
      warn "빌드 도구(tsc/vite)가 없습니다(코드 $rc) — 의존성을 다시 설치합니다."
      if npm_fetch; then
        info "${label} 다시 만드는 중…"
        npm run build --workspace "$ws" >"$out" 2>&1
        rc=$?
        [ $rc -eq 0 ] && { rm -f "$out"; return 0; }
      fi
    fi

    show_build_output "$out"
    logpath="$(save_log "$out" "$label")"
    rm -f "$out"

    if [ $rc -eq 137 ] || [ $rc -eq 139 ]; then
      die "[4/6] ${label} 빌드가 메모리 부족으로 강제 종료됐습니다(코드 $rc).
    스왑을 늘린 뒤 다시 실행하세요. ${SWAP_HOWTO}
    전체 출력: ${logpath}"
    fi
    if grep -qE "Cannot find module '?@(rollup/rollup-|esbuild/)" "/tmp/aivis-build-${label// /_}.log" 2>/dev/null; then
      die "[4/6] ${label} 빌드 실패 — 이 CPU 용 네이티브 바이너리를 못 받았습니다.
    자동 복구를 시도했지만 실패했습니다. 수동으로:
      cd $REPO
      rm -rf node_modules apps/*/node_modules packages/*/ts/node_modules
      npm install --no-audit --no-fund
      bash scripts/aivis-install.sh
    인터넷이 막혀 있으면 내려받지 못합니다 — 연결을 먼저 확인하세요.
    전체 출력: ${logpath}"
    fi
    die "[4/6] ${label} 빌드 실패 (코드 $rc).
    **위 출력이 원인입니다.** 메모리·디스크 문제가 아닙니다
    (메모리 부족이면 코드 137 로 끝납니다).
    전체 출력: ${logpath}
    저장소가 최신인지 먼저 확인하세요:
      cd ~/pipe_vision && git fetch origin main && git checkout -B main origin/main
    그래도 같으면 **위 출력 몇 줄을 그대로** 알려주세요.
    급하면 화면 없이 먼저 설치할 수 있습니다(검사는 동작):
      bash scripts/aivis-install.sh --no-build"
  }

  build_ws @aivis/hmi "작업자 화면"
  build_ws @aivis/dashboard "관리자 대시보드"
  ok "화면 준비 완료"
fi

# =============================================================================
# [5/6] 부팅 자동실행 등록
# =============================================================================
step "5/6" "부팅 자동실행 등록"

# 자동실행을 등록하지 않아도 비밀값은 만든다 — 안 만들면 공개된 기본 비밀번호(aivis1234)로 뜬다.
# (자동실행을 등록하는 경우는 aivis-install-service.sh 가 같은 일을 한다.)
# 환경파일에서 값 하나 읽기(없으면 빈 값). 파일 주인이 이 계정이 아니면 sudo 로 읽는다.
env_key() {  # KEY
  local f="/etc/aivis/standalone.env"
  [ -e "$f" ] || return 0
  { cat "$f" 2>/dev/null || $SUDO cat "$f" 2>/dev/null; } | sed -n "s/^$1=//p" | tail -1
}
make_secrets() {
  $SUDO bash "$SCRIPT_DIR/aivis-secrets.sh" --user "$RUN_USER" \
    || warn "비밀값을 만들지 못했습니다 — 나중에:  sudo bash scripts/aivis-secrets.sh"
}

SERVICE_OK=false
if $WORKER_ONLY; then
  # 워커 전용: aivis-vision.service 로 등록한다. 환경파일(/etc/aivis/worker.env)에 서버 주소·토큰을
  # 적기 전에는 시작하지 않는다 — 남은 일은 등록 스크립트가 화면에 적어 준다.
  if ! $DO_SERVICE; then
    info "--no-service 지정 → 등록하지 않습니다."
  elif ! command -v systemctl >/dev/null 2>&1; then
    warn "이 시스템에는 systemd 가 없어 자동실행을 등록할 수 없습니다."
  elif $SUDO bash "$SCRIPT_DIR/aivis-install-service.sh" --worker --user "$RUN_USER"; then
    ok "워커 전용 등록 완료"
  else
    warn "등록에 실패했습니다. 위 메시지를 확인하세요."
  fi
  echo
  echo "==============================================================="
  echo "  ${C_G}${C_B}워커 전용 설치가 끝났습니다${C_0}"
  echo "   화면(작업자·대시보드)은 서버 주소에서 엽니다 — 이 파이에는 화면이 없습니다."
  echo "   위 '★ 남은 일' 이 나왔다면 그대로 한 뒤:  bash scripts/aivis.sh doctor"
  echo "==============================================================="
  exit 0
elif ! $DO_SERVICE; then
  info "--no-service 지정 → 등록하지 않습니다. 수동 실행:  bash scripts/aivis.sh start"
  make_secrets
elif ! command -v systemctl >/dev/null 2>&1; then
  warn "이 시스템에는 systemd 가 없어 자동실행을 등록할 수 없습니다."
  info "수동 실행:  bash scripts/aivis.sh start"
  make_secrets
else
  info "전원을 켜면 검사가 저절로 시작되도록 등록합니다."
  if $SUDO bash "$SCRIPT_DIR/aivis-install-service.sh" --user "$RUN_USER" --no-start; then
    SERVICE_OK=true
    ok "부팅 자동실행 등록 완료"
  else
    warn "자동실행 등록에 실패했습니다. 수동 실행은 가능합니다:  bash scripts/aivis.sh start"
  fi
fi

# =============================================================================
# [6/6] 시작
# =============================================================================
step "6/6" "시작"

if $SERVICE_OK; then
  info "서비스 시작 중…"
  $SUDO systemctl restart aivis-standalone.service \
    || die "[6/6] 서비스 시작 실패 — 로그:  journalctl -u aivis-standalone -n 50"
  # 기동 대기(파이에서는 수십 초 걸릴 수 있다). curl 이 없는 이미지도 있어 파이썬으로 본다.
  # 포트를 환경파일에서 바꿨으면 그 포트를 본다.
  API_PORT_EFF="$(env_key API_PORT)"
  API_PORT_EFF="${API_PORT_EFF:-8000}"
  info "기동 확인 중… (최대 3분)"
  READY=false
  for _ in $(seq 1 90); do
    if python3 -c 'import sys, urllib.request; urllib.request.urlopen("http://127.0.0.1:%s/health" % sys.argv[1], timeout=3)' \
         "$API_PORT_EFF" >/dev/null 2>&1; then READY=true; break; fi
    sleep 2
  done
  if $READY; then
    ok "검사 시스템이 시작되었습니다"
    # 백업이 이 파이에서 실제로 되는지 지금 한 번 해 본다(폴더 권한 문제를 첫날 밤이 아니라 지금 잡는다).
    bash "$SCRIPT_DIR/aivis.sh" backup >/dev/null 2>&1 \
      || warn "DB 백업을 해 보지 못했습니다 — 확인:  bash scripts/aivis.sh backup"
    # 설치가 제대로 됐는지 한 번에 본다(아무것도 바꾸지 않는다). 워커가 뜰 시간을 조금 준다.
    sleep 8
    echo
    bash "$SCRIPT_DIR/aivis-doctor.sh" || warn "위 [FAIL] 줄을 확인하세요. 고친 뒤 다시 보기:  bash scripts/aivis.sh doctor"
  else
    warn "아직 응답이 없습니다. 잠시 후 다시 확인하세요:  bash scripts/aivis.sh status"
    warn "문제가 계속되면 로그:  journalctl -u aivis-standalone -n 50"
  fi
else
  info "지금 시작하려면:  bash scripts/aivis.sh start"
fi

# --- 마무리 안내 ---
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -z "${IP:-}" ] && IP="<파이IP>"
echo
echo "==============================================================="
echo "  ${C_G}${C_B}설치가 끝났습니다${C_0}"
echo "---------------------------------------------------------------"
echo "   작업자 화면 (HMI)   http://$IP:5173"
echo "   관리자 대시보드      http://$IP:5174"
echo "   파이 화면에서는      http://localhost:5173"
echo
# 관리자 비밀번호는 이 장비만의 무작위 값이다(공개된 기본값 aivis1234 를 더는 쓰지 않는다).
ADMIN_PW="$(env_key AIVIS_ADMIN_PASSWORD)"
if [ -n "$ADMIN_PW" ]; then
  echo "   로그인   아이디: admin   비밀번호: ${C_B}$ADMIN_PW${C_0}"
  echo "   ${C_Y}이 장비만의 비밀번호입니다. 적어 두세요.${C_0}  다시 보기: bash scripts/aivis.sh password"
else
  echo "   로그인   아이디: admin   비밀번호: 쓰시던 값 그대로"
  echo "   ${C_Y}처음 값(aivis1234)을 그대로 쓰고 있다면 공개된 값입니다 — 바꾸세요:${C_0}"
  echo "            bash scripts/aivis.sh password reset"
fi
echo "---------------------------------------------------------------"
if $SERVICE_OK; then
  echo "   ${C_G}전원을 켜면 자동으로 시작됩니다.${C_0}"
  echo "   새 버전은 매일 새벽 자동으로 받습니다(검사 중이면 건너뜀). 검사 DB 도 매일 백업합니다."
  echo "   문제가 생기면:  bash scripts/aivis.sh doctor   (무엇이 잘못됐는지 한 번에)"
else
  echo "   시작/중지/상태 확인:  bash scripts/aivis.sh"
fi
echo "==============================================================="
