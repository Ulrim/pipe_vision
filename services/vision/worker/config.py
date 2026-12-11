"""검사 워커 환경설정 (CLAUDE.md §4 런타임 토폴로지, §6.1 HAL).

모든 운영 파라미터는 환경변수에서 읽는다(하드코딩 금지 원칙). 임계값/보정계수는
워커가 직접 보유하지 않고 backend item_master(GET /master/items)에서 가져온다.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date

from aivis_types import InspectionStage


def _inspection_stage() -> str:
    """검사 단계 설정값 검증(AIVIS_INSPECTION_STAGE).

    오타를 조용히 통과시키면 그 스테이션의 데이터 전체가 잘못된 단계로 적재되고,
    나중에 단계별 정확도를 집계할 때야 드러난다. 그때는 이미 되돌릴 수 없으므로
    알 수 없는 값이면 경고하고 기본값으로 떨어뜨린다.
    """
    raw = (_env("AIVIS_INSPECTION_STAGE", "CUT_LENGTH") or "CUT_LENGTH").upper()
    valid = {s.value for s in InspectionStage}
    if raw not in valid:
        logging.getLogger("aivis.vision.worker").warning(
            "AIVIS_INSPECTION_STAGE 값이 올바르지 않습니다(%s). %s 중 하나여야 하며 "
            "CUT_LENGTH 로 진행합니다.",
            raw,
            "|".join(sorted(valid)),
        )
        return InspectionStage.CUT_LENGTH.value
    return raw


def _env(name: str, default: str | None = None) -> str | None:
    val = os.environ.get(name)
    if val is None:
        return default
    val = val.strip()
    return val if val else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def default_lot(today: date | None = None) -> str:
    """오더도 AIVIS_LOT 도 없을 때의 LOT — `LOT` + 그날 날짜(파이 현지 날짜)."""
    return f"LOT{(today or date.today()).strftime('%Y%m%d')}"


@dataclass
class WorkerConfig:
    """워커 런타임 설정 스냅샷(환경변수 1회 로드)."""

    camera_mode: str = "sim"
    dataset_dir: str | None = None
    api_url: str = "http://api:8000"
    service_token: str | None = None
    item_code: str = "HP12"
    cam_id: str = "CAM1"
    #: 검사 단계(CUT_LENGTH|POST_WASH_SURFACE). 스테이션마다 고정한다.
    #: 데이터 정의서가 이미지·라벨·판정 레코드 전부에 필수로 요구하는 값이다.
    inspection_stage: str = "CUT_LENGTH"
    lot: str = ""
    #: LOT 을 env(AIVIS_LOT)로 주지 않아 날짜로 만들었나. 그러면 검사할 때마다 **그날 날짜**로
    #: 만든다(2026-12-11) — 종전엔 워커가 뜬 날의 날짜로 굳어, 며칠 켜 둔 파이가 작업지시 없는
    #: 검사를 전부 첫날 LOT 하나에 쌓았다.
    lot_auto: bool = False
    shift: str | None = None
    operator: str | None = None
    interval_ms: int = 1500
    # 카메라 취득 워치독 타임아웃(초). AcquisitionService.grab_timeout_s 로 전달
    # 되어 camera.grab() 이 이 시간 내에 반환하지 않으면 CameraError 로 승격
    # +카메라 핸들 close(재연결 유도) 후 재시도한다(acquisition/__init__.py).
    # 0/음수면 비활성(=무기한 대기, 과거 동작). 기본 5.0s 근거: interval_ms
    # 기본값(1500ms)의 ~3.3배 — 정상 촬영 주기 내에서 재시도 여유를 확보하면서,
    # PiCameraAdapter 최초 open(디바이스 configure+start+워밍업 프레임 캡처
    # 포함, 콜드스타트 시 수백ms~수초 소요 가능)을 오탐(false positive) 없이
    # 통과시키기에 충분한 여유를 둔다. 실제 하드웨어 관측치로 현장에서 재조정
    # 가능(하드코딩 금지 원칙에 따라 환경변수로만 노출).
    grab_timeout_s: float = 5.0
    # API readiness 폴링 한계(견고성: 무한 대기 금지).
    api_wait_timeout_s: int = 120
    # item_master 조회 재시도 한계.
    item_wait_timeout_s: int = 120
    # 기준정보(item_master) 핫리로드 주기(초). 이 주기마다 워커가 GET
    # /master/items 를 재조회해 캘리브레이션(px_to_mm_scale)/공차/표면 임계값/
    # expected_count/촬영 레시피 변경을 **재시작 없이** 반영한다(사용자 피드백①).
    # 0 이하면 비활성(기동 시 1회 fetch 후 고정, 과거 동작). 재조회는 단발
    # 베스트에포트라 실패/None 이면 기존 기준정보를 유지하고 라이브 검사를
    # 방해하지 않는다. 기본 15.0s: 현장에서 웹으로 값을 고친 뒤 늦어도 15초 안에
    # 반영되도록(체감 즉시) 하되, 정상 상황에서 재조회는 GET 1회로 저렴하다.
    item_reload_s: float = 15.0
    # 센서(GPIO) 트리거 대기 상한(초). 이 시간 동안 제품이 안 오면 촬영 없이 대기
    # 하트비트만 보낸다(서버의 '정상' 기준 15초보다 짧게).
    trigger_idle_s: float = 5.0
    # POST 타임아웃.
    http_timeout_s: float = 5.0
    # GET /master 인증 폴백용 시드 계정.
    seed_admin_user: str = "admin"
    seed_admin_password: str = "admin1234"
    # 진행 로그 주기(루프 수).
    log_every: int = 10
    ready_file: str = "/tmp/vision_ready"
    # 최대 루프 수(0=무한). 테스트/데모 스모크에서 유한 종료에 사용.
    max_iterations: int = 0
    # 검사 이미지 저장 루트(§6.4). 하위 raw/ result/ review/ 자동 생성.
    images_dir: str = "/data/images"
    # 이미지 스토리지 백엔드(local|supabase|api, 기본 local). 클라우드(Render)
    # 분리 배포에서는 supabase 로 두어 api 가 동일 키로 이미지를 읽는다.
    # 파이 여러 대 + 1호기 허브 구성에서 2호기 이상은 api 로 두어 허브 API 에
    # 직접 올린다(PUT /inspection/images/{key}) — 그래야 대시보드가 연다.
    # 실제 분기/업로드는 vision.imaging.save 가 env(StorageSettings)로 처리하며,
    # 워커는 여기서 설정을 스냅샷·검증(미설정 경고)만 한다.
    storage_backend: str = "local"
    supabase_url: str | None = None
    supabase_key: str | None = None
    supabase_bucket: str = "inspection-images"
    # 오프라인 스풀(디스크 버퍼) — 모드 A(Pi→클라우드) 인터넷 단절 대비.
    # POST /inspection 실패(연결/타임아웃/5xx)·이미지 업로드 실패 payload 를
    # 디스크에 적재 후 자동 재전송한다. Pi 운영은 /var/lib/aivis/spool 권장
    # (재부팅에도 유지되는 영속 경로). 기본 "spool" 은 작업 디렉터리 기준.
    spool_dir: str = "spool"
    # 스풀 총 용량 상한(MB). 초과 시 가장 오래된 항목부터 삭제(SD 카드 보호).
    spool_max_mb: int = 512
    # 루프당 재전송 시도 상한(oldest-first) — 라이브 검사를 굶기지 않는다.
    spool_flush_batch: int = 20

    @classmethod
    def from_env(cls) -> "WorkerConfig":
        env_lot = _env("AIVIS_LOT")
        lot = env_lot or default_lot()
        storage_backend = (
            _env("AIVIS_STORAGE_BACKEND", "local") or "local"
        ).lower()
        return cls(
            camera_mode=(_env("AIVIS_CAMERA", "sim") or "sim").lower(),
            dataset_dir=_env("AIVIS_DATASET_DIR"),
            api_url=(_env("AIVIS_API_URL", "http://api:8000") or "").rstrip("/"),
            service_token=_env("AIVIS_SERVICE_TOKEN"),
            item_code=_env("AIVIS_ITEM_CODE", "HP12") or "HP12",
            cam_id=_env("AIVIS_CAM_ID", "CAM1") or "CAM1",
            inspection_stage=_inspection_stage(),
            lot=lot,
            lot_auto=not env_lot,
            shift=_env("AIVIS_SHIFT"),
            operator=_env("AIVIS_OPERATOR"),
            interval_ms=_env_int("AIVIS_WORKER_INTERVAL_MS", 1500),
            grab_timeout_s=_env_float("AIVIS_CAMERA_GRAB_TIMEOUT_S", 5.0),
            api_wait_timeout_s=_env_int("AIVIS_API_WAIT_TIMEOUT_S", 120),
            item_wait_timeout_s=_env_int("AIVIS_ITEM_WAIT_TIMEOUT_S", 120),
            item_reload_s=_env_float("AIVIS_ITEM_RELOAD_S", 15.0),
            trigger_idle_s=_env_float("AIVIS_TRIGGER_IDLE_S", 5.0),
            http_timeout_s=float(_env_int("AIVIS_HTTP_TIMEOUT_MS", 5000)) / 1000.0,
            seed_admin_user=_env("AIVIS_SEED_ADMIN_USER", "admin") or "admin",
            seed_admin_password=_env("AIVIS_SEED_ADMIN_PASSWORD", "admin1234")
            or "admin1234",
            log_every=_env_int("AIVIS_WORKER_LOG_EVERY", 10),
            ready_file=_env("AIVIS_READY_FILE", "/tmp/vision_ready") or "/tmp/vision_ready",
            max_iterations=_env_int("AIVIS_WORKER_MAX_ITER", 0),
            images_dir=_env("AIVIS_IMAGES_DIR", "/data/images") or "/data/images",
            storage_backend=storage_backend,
            supabase_url=_env("SUPABASE_URL"),
            supabase_key=_env("SUPABASE_SERVICE_ROLE_KEY"),
            supabase_bucket=_env("SUPABASE_STORAGE_BUCKET", "inspection-images")
            or "inspection-images",
            spool_dir=_env("AIVIS_SPOOL_DIR", "spool") or "spool",
            spool_max_mb=_env_int("AIVIS_SPOOL_MAX_MB", 512),
            spool_flush_batch=_env_int("AIVIS_SPOOL_FLUSH_BATCH", 20),
        )

    @property
    def interval_s(self) -> float:
        return max(0.0, self.interval_ms / 1000.0)

    @property
    def supabase_configured(self) -> bool:
        """supabase 백엔드에 필수 자격(URL+KEY)이 모두 있는지."""
        return bool(self.supabase_url and self.supabase_key)

    def warn_if_misconfigured(self, log) -> None:
        """storage_backend=supabase 인데 자격 미설정이면 명확히 경고한다.

        업로드 분기 자체는 save.py(StorageSettings/build_backend)가 안전하게
        local 폴백하지만, 운영자가 의도와 다른 동작을 즉시 인지하도록 워커
        기동 시점에 한 번 경고를 남긴다.
        """
        if self.storage_backend == "api" and not self.api_url:
            log.warning(
                "AIVIS_STORAGE_BACKEND=api 이지만 AIVIS_API_URL 미설정 → 이미지는 "
                "이 파이의 local 디스크에만 남는다(허브 대시보드에서 안 보임)"
            )
        if self.storage_backend == "supabase" and not self.supabase_configured:
            log.warning(
                "AIVIS_STORAGE_BACKEND=supabase 이지만 SUPABASE_URL/"
                "SUPABASE_SERVICE_ROLE_KEY 미설정 → 이미지 업로드는 local "
                "디스크로 폴백된다(클라우드 api 가 못 읽을 수 있음)"
            )