"""검사 워커 런타임 루프 (CLAUDE.md §4 ①~⑥).

트리거 → camera.grab() → InspectionPipeline.run() → to_inspection_result() →
POST /inspection. proc_time_ms 포함. 예외에도 절대 죽지 않고 계속 돈다.

기동 시퀀스(견고):
  1) API readiness 폴링(GET /health).
  2) ItemMaster 확보(GET /master/items/{code}; 인증 폴백 포함).
  3) 첫 루프 준비되면 /tmp/vision_ready 생성(Dockerfile healthcheck 계약).
  4) SIGTERM/SIGINT graceful 종료.
"""
from __future__ import annotations

import logging
import signal
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from aivis_types import ItemMaster

from ._bootstrap import (
    AcquisitionService,
    InspectionPipeline,
    create_camera,
    create_trigger,
    to_inspection_result,
)

# _bootstrap 이 vision 패키지 경로를 보강한 뒤 import (flat/패키지 양립).
from vision.imaging import (  # noqa: E402
    save_batch_images,
    save_inspection_images,
)
from vision.imaging.storage import (  # noqa: E402
    API,
    SUPABASE,
    StorageSettings,
    build_backend,
)
from vision.multi import (  # noqa: E402
    BatchMeta,
    inspect_batch,
    tube_to_inspection,
)

from vision.imaging.save import save_count_images  # noqa: E402
from vision.imaging.archive import NasArchive  # noqa: E402
from vision.multi.bundle import count_bundle  # noqa: E402
from vision.multi.segment import segment_tubes  # noqa: E402
from vision.preprocess.area import InspectArea  # noqa: E402
from vision.acquisition import GrabResult, VisionTrigger  # noqa: E402
from aivis_types import DefectCode, InspectionResult, InspectionStage, Verdict  # noqa: E402

from .client import ApiClient
from .hostinfo import HostInfo
from .timing import CycleClock, per_ea_ms
from vision.fieldio import SignalTower  # noqa: E402
from .config import WorkerConfig, default_lot
from .errors import error_fields
from .dataset import ensure_dataset
from .live import LivePublisher, LockedCamera
from .spool import SpoolQueue

log = logging.getLogger("aivis.vision.worker")


# 핫리로드 변경 감지 키(하나라도 바뀌면 self.item 을 교체). capture_recipe 는
# dict 비교, 나머지는 스칼라 비교. version 은 백엔드가 변경 시 자동 증가하므로
# 값 자체가 동일해도 version 만 오르면 갱신으로 본다(감사/추적 일관).
_RELOAD_KEYS = (
    "version",
    "px_to_mm_scale",
    "tol_plus_mm",
    "tol_minus_mm",
    "oil_threshold",
    "discolor_threshold",
    "scratch_threshold",
    "expected_count",
    "capture_recipe",
)


def _item_changed(old: ItemMaster, new: ItemMaster) -> bool:
    """기준정보 변경 여부(리로드 키 중 하나라도 다르면 True)."""
    for key in _RELOAD_KEYS:
        if getattr(old, key, None) != getattr(new, key, None):
            return True
    return False


def _ng_flag(final_verdict) -> int:
    """final_verdict → 하트비트 ng(0/1). Verdict enum/문자열 양쪽 안전.

    final_verdict 는 Verdict enum 이라 str(Verdict.NG)=="Verdict.NG" 이다.
    반드시 .value("NG")로 비교해야 한다(하트비트 ng 카운트 누락 방지).
    """
    val = getattr(final_verdict, "value", final_verdict)
    return 1 if val == "NG" else 0


#: 서버가 오더 변경을 알려 왔을 때(order_rev) 다시 읽기까지의 최소 간격(초). 서버에 닿지 않는
#: 동안, 또는 API 프로세스가 여러 개라 표식이 번갈아 바뀌는 구성에서 매 사이클 두드리지 않게 한다.
_ORDER_RELOAD_MIN_GAP_S = 2.0


class Worker:
    """검사 워커. 의존성(client/pipeline/camera)을 주입 가능 → 테스트 용이."""

    def __init__(
        self,
        config: WorkerConfig,
        *,
        client: Optional[ApiClient] = None,
        pipeline: Optional[InspectionPipeline] = None,
        spool: Optional[SpoolQueue] = None,
        image_uploader=None,
        tower=None,
    ) -> None:
        self.cfg = config
        self._owns_client = client is None
        self.client = client or ApiClient(
            config.api_url,
            service_token=config.service_token,
            seed_user=config.seed_admin_user,
            seed_password=config.seed_admin_password,
            timeout_s=config.http_timeout_s,
        )
        self.pipeline = pipeline or InspectionPipeline()
        # 오프라인 스풀(디스크 버퍼) — POST/이미지 업로드 실패 시 유실 방지.
        self.spool = spool or SpoolQueue(
            config.spool_dir,
            max_mb=config.spool_max_mb,
            flush_batch=config.spool_flush_batch,
        )
        # 현장 NAS(Synology) 보관 — 원본·결과 사진 전부를 내부망으로 한 벌 더(AIVIS_ARCHIVE_DIR).
        self.archive: Optional[NasArchive] = NasArchive.from_env(spool_dir=config.spool_dir)
        # flush 시 pending 이미지 업로더((key, jpeg) -> None). 주입 없으면
        # supabase 설정이 있을 때 lazily 구성한다.
        self._image_uploader = image_uploader
        self._uploader_built = image_uploader is not None
        # 이 파이 자신의 상태(온도·디스크 등)를 하트비트에 싣는다 — 파이가 여러
        # 대면 사무실 화면이 각 대의 건강을 따로 봐야 한다(5s 캐시).
        self._host = HostInfo(config.images_dir)
        # 직전 사이클의 결과 전송(POST→DB 커밋) 시간. 행에는 못 담으므로 하트비트로.
        self._last_post_ms: Optional[int] = None
        # 경광등·부저(파이 GPIO). 핀 env 가 없으면 NullTower — 아무것도 안 한다.
        # 서버가 끊겨도 현장 경보는 파이가 직접 울린다(M6).
        self.tower = tower if tower is not None else SignalTower.from_env()
        self.item: Optional[ItemMaster] = None
        # 마지막 기준정보 리로드 시각(UTC). startup 성공 시 now 로 세팅되어 이후
        # item_reload_s 주기로 재조회한다(핫리로드 — 재시작 없이 캘리브레이션 반영).
        self._last_item_reload: Optional[datetime] = None
        # 발주 기반 현재 오더(웹 PUT /master/active). None 이면 env 기본값 사용.
        # 서버가 "오더 없음"(200 + null)이라고 **확인해 준** 경우에만 LOT·작업지시를 뗀다.
        # 요청 실패(모름)는 마지막 값을 유지한다(2026-12-11 — 종전엔 둘을 구분하지 못해
        # 오더를 해제해도 끝까지 마지막 LOT·작업지시로 찍었다).
        self._active_lot: Optional[str] = None
        self._active_work_order: Optional[str] = None
        # 하트비트 응답의 오더 개정 표식(order_rev). 값이 바뀌면 15초 폴링을 기다리지 않고
        # 다음 사이클에 오더를 다시 읽는다 — 작업지시를 고른 직후 찍힌 검사가 이전 LOT 으로
        # 저장되는 창을 15초에서 한 사이클로 줄인다.
        self._order_rev: Optional[str] = None
        self._order_reload_due: bool = False
        # 활성 오더의 검사 단계(=모드). None 이면 env(AIVIS_INSPECTION_STAGE).
        # 테스트 벤치처럼 한 대로 길이→표면→개수를 번갈아 볼 때 HMI 에서 바꾼다.
        self._active_stage: Optional[str] = None
        # 활성 오더가 수집용 LOT 인가(서버의 training 플래그). 원격 원본 업로드 정책에 쓴다.
        self._training: bool = False
        # 검사 영역(AIVIS_ROI) — 영상 트리거가 보는 곳 = 검사하는 곳 = 결과 사진의 노란
        # 점선 사각형. 셋이 어긋나면 화면에 보이는 영역과 실제 판정이 달라진다.
        self.area = InspectArea.from_env()
        self.camera = None
        self.trigger = None
        self.acq: Optional[AcquisitionService] = None
        self._stop = False
        # 라이브 뷰·1장 촬영(2026-10-20): 화면의 요청은 하트비트·프레임 응답으로 온다.
        # 1장 촬영은 다음 루프에서 지금 장면을 찍어 평소처럼 검사·저장한다.
        self._capture = threading.Event()
        self._manual = False
        self.live = LivePublisher(
            lambda: self.camera, self.client, config.cam_id,
            roi=None if self.area.full else self.area.fractions,
            on_capture=self._capture.set,
            trigger_getter=lambda: self.trigger,
        )
        self.success = 0
        self.failure = 0
        self.processed = 0
        self.spooled = 0

    # --- 종료 시그널 ---
    def request_stop(self, *_args) -> None:
        log.info("종료 신호 수신 — graceful shutdown")
        self._stop = True

    def _install_signal_handlers(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, self.request_stop)
            except (ValueError, OSError):
                # 메인 스레드가 아니면(테스트 등) 무시.
                log.debug("시그널 핸들러 설치 생략(non-main thread)")

    # --- 헬스 파일 ---
    def _write_ready(self) -> None:
        try:
            Path(self.cfg.ready_file).write_text(
                f"ready {datetime.now(timezone.utc).isoformat()}\n", encoding="utf-8"
            )
            log.info("readiness 파일 생성: %s", self.cfg.ready_file)
        except Exception as exc:  # noqa: BLE001
            log.warning("readiness 파일 생성 실패(%s): %s", self.cfg.ready_file, exc)

    def _clear_ready(self) -> None:
        try:
            Path(self.cfg.ready_file).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    # --- 카메라/트리거 ---
    def _setup_camera(self) -> bool:
        dataset_dir = self.cfg.dataset_dir
        if self.cfg.camera_mode == "sim":
            dataset_dir = ensure_dataset(self.cfg.dataset_dir)
        try:
            # 검사 촬영·영상 트리거·라이브 뷰가 한 카메라를 같이 쓴다 — 한 번에 하나만.
            self.camera = LockedCamera(create_camera(dataset_dir=dataset_dir, view_filter=None))
            if self.item is not None and self.item.capture_recipe:
                self.camera.configure(self.item.capture_recipe)
            else:
                self.camera.configure({})
            self.acq = AcquisitionService(
                camera=self.camera,
                max_retries=3,
                grab_timeout_s=self.cfg.grab_timeout_s,
            )
            self.trigger = create_trigger(
                interval_s=self.cfg.interval_s, camera=self.camera,
                mode_provider=self._vision_mode, roi=self.area.fractions,
            )
            if not self.area.full:
                log.info("검사 영역(AIVIS_ROI) %s — 영역 밖 제품은 검사하지 않고, 결과 사진에 "
                         "점선 사각형으로 표시한다", self.area.text())
            if isinstance(self.trigger, VisionTrigger):
                log.info("영상 트리거: 검사 영역 %s, 모드 %s(크레이트 개수 = 반출 직전 1장)",
                         self.trigger.roi, self.trigger.mode())
            return True
        except Exception as exc:  # noqa: BLE001
            log.error("카메라/트리거 초기화 실패: %s", exc)
            return False

    # --- 기동 시퀀스 ---
    def startup(self) -> bool:
        """API readiness + ItemMaster 확보 + 카메라 준비. 성공 시 True."""
        if not self.client.wait_for_api(timeout_s=self.cfg.api_wait_timeout_s):
            log.error("API 미가동 — 워커 기동 중단")
            return False
        self.item = self.client.fetch_item(
            self.cfg.item_code, timeout_s=self.cfg.item_wait_timeout_s
        )
        if self.item is None:
            log.error("ItemMaster 미확보(%s) — 워커 기동 중단", self.cfg.item_code)
            return False
        # 기동 fetch 를 '마지막 리로드'로 기록 → 이후 item_reload_s 경과 시 재조회.
        self._last_item_reload = datetime.now(timezone.utc)
        # 걸려 있는 오더를 **첫 검사 전에** 읽는다(2026-12-11). 종전엔 첫 폴링(15초 뒤)까지 env
        # 품목·env LOT 으로 찍었다 — 워커가 다시 뜰 때마다(업데이트·전원·오류 재시작) 그사이
        # 검사가 작업지시 없는 LOT 으로 가고, 오더 품목이 env 품목과 다르면 기준길이까지 틀렸다.
        # 실패해도 기동은 계속한다(다음 주기에 다시 읽는다).
        try:
            if not self._maybe_switch_order():
                self._order_reload_due = True
        except Exception as exc:  # noqa: BLE001
            self._order_reload_due = True
            log.warning("기동 시 오더 확인 실패(다음 주기에 재시도): %s", exc)
        if not self._setup_camera():
            return False
        # 온도계 첫 읽기(1-wire ~0.75초)를 첫 검사 안이 아니라 지금 끝낸다.
        getter = getattr(self.pipeline, "temperature_monitor", None)
        if callable(getter):
            getter()
        return True

    # --- 기준정보 핫리로드 ---
    def _maybe_reload_item(self, now: datetime) -> None:
        """주기적으로 item_master 를 재조회해 캘리브레이션/공차/임계값/expected_count/
        촬영 레시피 변경을 **워커 재시작 없이** 반영한다(사용자 피드백①).

        정책:
          - item_reload_s <= 0 이면 비활성(기동 시 1회 fetch 후 고정).
          - 마지막 리로드 이후 item_reload_s 미경과면 아무 것도 안 한다.
          - 재조회는 client.refetch_item(단발, 비블로킹). 실패/None 이면 기존
            self.item 을 그대로 유지한다(라이브 검사 방해 금지).
          - 변경 감지(_item_changed) 시에만 self.item 을 교체하고 변경 요약을
            로깅한다. capture_recipe 가 바뀌면 camera.configure 재적용,
            expected_count 가 바뀌면 단일↔배치 전환을 로그로 알린다(run_once 가
            매 호출 self.item.expected_count 를 읽으므로 다음 사이클부터 자동 반영).
        어떤 예외도 루프로 새어나가지 않게 통째로 감싼다.
        """
        try:
            if self.cfg.item_reload_s <= 0 or self.item is None:
                return
            if self._last_item_reload is not None:
                elapsed = (now - self._last_item_reload).total_seconds()
                # 서버가 "오더가 바뀌었다"고 알려 왔으면(order_rev) 주기를 기다리지 않는다.
                # 다만 최소 간격은 둔다 — 서버에 닿지 않는 동안 매 사이클 두드리지 않게.
                wait = (min(self.cfg.item_reload_s, _ORDER_RELOAD_MIN_GAP_S)
                        if self._order_reload_due else self.cfg.item_reload_s)
                if elapsed < wait:
                    return
            # 재조회 시도 시각을 먼저 기록(성공/실패와 무관하게 주기 유지).
            self._last_item_reload = now
            # 1) 발주 기반 오더 확인(베스트에포트) — 품목/LOT/작업지시 전환.
            #    서버 답을 받았을 때만 '바뀜' 표시를 내린다(못 받았으면 곧 다시 읽는다).
            if self._maybe_switch_order():
                self._order_reload_due = False
            # 2) 현재 품목의 기준정보 변경 반영(오더 전환 후의 품목 기준).
            fresh = self.client.refetch_item(self._cur_item_code())
            if fresh is None:
                log.debug("기준정보 재조회 실패/무응답 — 기존 기준정보 유지")
                return
            if not _item_changed(self.item, fresh):
                return
            old = self.item
            self.item = fresh
            self._log_item_change(old, fresh)
            self._reapply_recipe_if_changed(old, fresh)
        except Exception as exc:  # noqa: BLE001
            log.warning("기준정보 재조회 예외(무시 — 기존 기준정보 유지): %s", exc)

    def _maybe_switch_order(self) -> bool:
        """현재 검사 오더(GET /master/active)를 확인해 품목/LOT/작업지시 전환.

        반환: 서버의 답을 받아 **반영까지 끝냈으면** True. 요청 실패·품목 조회 실패(전환 보류)는
        False — 호출자가 곧 다시 시도한다.

        발주마다 품목(모양/외경/개수)·절단 길이가 달라진다(사용자 요구).
        웹에서 오더를 설정하면 여기서 감지해 **재시작 없이** 전환한다:
          - item_code 가 현재 품목과 다르면 해당 기준정보를 단발 재조회해 교체
            (+촬영 레시피 적용). 조회 실패 시 전환 보류(다음 주기 재시도).
          - lot/work_order 는 이후 검사 결과에 즉시 반영.
          - 요청 실패는 "모름" — 아무 것도 바꾸지 않는다.
          - 오더 없음(200 + null, 서버가 확인)은 **LOT·작업지시를 뗀다**(env LOT 으로 찍는다).
            품목·검사 모드는 그대로 둔다 — 검사 중인 제품의 기준이 갑자기 바뀌면 전부 NG 가 된다.
        """
        active, known = self.client.get_active_order_state(cam_id=self.cfg.cam_id)
        if not known:
            return False
        if not active:
            self._release_order()
            return True
        target = str(active.get("item_code") or "")
        if not target:
            return True
        if self.item is not None and target == self.item.item_code:
            # 같은 품목의 새 LOT/작업지시(연속 발주) — 라벨만 갱신.
            self._apply_active_meta(active)
            return True
        fresh = self.client.refetch_item(target)
        if fresh is None:
            # 전환은 원자적(품목+LOT 동시): 품목 조회에 실패하면 LOT 도 바꾸지
            # 않는다 — 옛 품목에 새 LOT 이 찍히는 라벨 오염 방지. 다음 주기 재시도.
            log.warning(
                "오더 전환 보류: 품목 %s 기준정보 조회 실패 — 다음 주기 재시도",
                target,
            )
            return False
        # 호출 경로상 self.item 은 항상 존재(startup 성공 후에만 루프 진입).
        old = self.item
        self.item = fresh
        self._apply_active_meta(active)
        log.info(
            "오더 전환: %s→%s (lot=%s, 작업지시=%s)",
            old.item_code, fresh.item_code,
            self._active_lot, self._active_work_order,
        )
        self._log_item_change(old, fresh)
        self._reapply_recipe_if_changed(old, fresh)
        return True

    def _release_order(self) -> None:
        """오더가 해제됐다(서버 확인) — LOT·작업지시를 뗀다. 품목·모드는 그대로."""
        if self._active_lot is None and self._active_work_order is None:
            return
        log.info(
            "오더 해제: lot %s, 작업지시 %s 를 뗀다 → 이후 검사는 LOT %s, 작업지시 없음",
            self._active_lot, self._active_work_order,
            default_lot() if getattr(self.cfg, "lot_auto", False) else self.cfg.lot,
        )
        self._active_lot = None
        self._active_work_order = None
        self._training = False

    def _apply_active_meta(self, active: dict) -> None:
        """활성 오더의 LOT/작업지시/검사 단계를 반영(변경 시에만 로그)."""
        self._apply_active_stage(active.get("inspection_stage"))
        # 수집용 LOT(서버가 판정, TRAIN-…) — 원격 저장에서도 원본을 올린다(라벨링용).
        self._training = bool(active.get("training"))
        new_lot = active.get("lot") or None
        new_wo = active.get("work_order") or None
        if new_lot != self._active_lot or new_wo != self._active_work_order:
            log.info(
                "오더 라벨 갱신: lot %s→%s, 작업지시 %s→%s",
                self._active_lot, new_lot, self._active_work_order, new_wo,
            )
            self._active_lot = new_lot
            self._active_work_order = new_wo

    def _apply_active_stage(self, raw) -> None:
        """활성 오더의 inspection_stage. 모르는 값은 무시하고 경고 — 오타 하나로
        스테이션 전체가 엉뚱한 모드로 돌면 안 된다."""
        new = (str(raw).upper() if raw else None) or None
        valid = {st.value for st in InspectionStage}
        if new is not None and new not in valid:
            log.warning("활성 오더의 inspection_stage 가 올바르지 않음(%r) — 무시", raw)
            return
        if new != self._active_stage:
            log.info("검사 모드 전환: %s → %s", self._cur_stage(), new or self.cfg.inspection_stage)
            self._active_stage = new

    # --- 현재 오더 기준 식별자(발주 전환 반영) ---
    def _cur_stage(self) -> str:
        """지금 돌아야 할 검사 단계(=모드). 활성 오더 > env."""
        return self._active_stage or self.cfg.inspection_stage

    def _area_mm_per_px(self) -> Optional[float]:
        """검사 영역 라벨의 mm 환산 계수 — **길이 검사 모드에서만**.

        기준정보 px→mm 계수는 길이 카메라·제품 높이에 맞춘 값이다. 표면·크레이트 스테이션은
        카메라·거리가 달라 같은 계수로 mm 를 내면 틀린 숫자가 되므로 픽셀만 적는다.
        """
        if self._cur_stage() != InspectionStage.CUT_LENGTH.value or self.item is None:
            return None
        scale = float(getattr(self.item, "px_to_mm_scale", 0) or 0)
        return scale if scale > 0 else None

    def _cur_item_code(self) -> str:
        """검사 결과에 쓸 품목코드 — 전환된 self.item 이 항상 우선."""
        return self.item.item_code if self.item is not None else self.cfg.item_code

    def _cur_lot(self) -> str:
        """검사 결과에 쓸 LOT — 활성 오더의 lot, 없으면 env(AIVIS_LOT), 그것도 없으면 그날 날짜."""
        if self._active_lot:
            return self._active_lot
        if getattr(self.cfg, "lot_auto", False):
            return default_lot()
        return self.cfg.lot

    def _cur_work_order(self) -> Optional[str]:
        return self._active_work_order

    def _orientation(self) -> str:
        """품목별 배치 방향(모양 대응): capture_recipe.orientation.

        "auto"(기본, 2026-10-21 — 영상에서 가로·세로를 정하고 비스듬하면 돌려 잰다) |
        "horizontal"(튜브가 가로로 누움) | "vertical". 그 외 값은 경고 후 auto.
        기준정보에서 관리(하드코딩 금지) — 품목 전환 시 함께 바뀐다. 치구로 방향이 고정된 현장은
        horizontal 로 고정해 두면 방향 판단을 건너뛴다.
        """
        recipe = getattr(self.item, "capture_recipe", None) or {}
        val = str(recipe.get("orientation", "auto")).lower()
        if val not in ("horizontal", "vertical", "auto"):
            log.warning("orientation 값 무효(%r) — auto 로 대체", val)
            return "auto"
        return val

    def _log_item_change(self, old: ItemMaster, new: ItemMaster) -> None:
        """기준정보 갱신 요약 로그(무엇이 어떻게 바뀌었는지 한눈에)."""
        old_exp = int(getattr(old, "expected_count", 1) or 1)
        new_exp = int(getattr(new, "expected_count", 1) or 1)
        log.info(
            "기준정보 갱신: version %s→%s, scale %s→%s, tol +%s/-%s→+%s/-%s, "
            "oil %s→%s, dis %s→%s, scr %s→%s, expected %s→%s",
            getattr(old, "version", None), getattr(new, "version", None),
            old.px_to_mm_scale, new.px_to_mm_scale,
            old.tol_plus_mm, old.tol_minus_mm, new.tol_plus_mm, new.tol_minus_mm,
            old.oil_threshold, new.oil_threshold,
            old.discolor_threshold, new.discolor_threshold,
            old.scratch_threshold, new.scratch_threshold,
            old_exp, new_exp,
        )
        if old_exp != new_exp:
            log.info(
                "expected_count 변경 %d→%d — 다음 사이클부터 %s 모드로 전환",
                old_exp, new_exp, "배치(다중 튜브)" if new_exp > 1 else "단일",
            )

    def _reapply_recipe_if_changed(self, old: ItemMaster, new: ItemMaster) -> None:
        """capture_recipe 가 바뀌었으면 카메라에 재적용(예외는 로깅 후 계속)."""
        if getattr(new, "capture_recipe", None) == getattr(old, "capture_recipe", None):
            return
        if self.camera is None:
            return
        try:
            self.camera.configure(new.capture_recipe or {})
            log.info("촬영 레시피 갱신 → 카메라 재설정 적용: %s", new.capture_recipe)
        except Exception as exc:  # noqa: BLE001
            log.warning("촬영 레시피 재적용 실패(계속 진행): %s", exc)

    # --- 스풀 재전송 지원 ---
    def _spool_uploader(self):
        """flush 용 pending 이미지 업로더((key, jpeg) -> None). 없으면 None.

        원격 스토리지(supabase|api)가 설정된 경우에만 업로더를 lazily 만든다
        (pending 이미지는 원격 업로드 실패에서만 생기므로 충분).
        """
        if not self._uploader_built:
            self._uploader_built = True
            if self.cfg.storage_backend == API and self.cfg.api_url:
                backend = build_backend(
                    StorageSettings(
                        backend=API,
                        images_dir=self.cfg.images_dir,
                        api_url=self.cfg.api_url,
                        service_token=self.cfg.service_token,
                    )
                )
                self._image_uploader = backend.put
            elif self.cfg.storage_backend == SUPABASE and self.cfg.supabase_configured:
                backend = build_backend(
                    StorageSettings(
                        backend=SUPABASE,
                        images_dir=self.cfg.images_dir,
                        supabase_url=self.cfg.supabase_url,
                        supabase_key=self.cfg.supabase_key,
                        supabase_bucket=self.cfg.supabase_bucket,
                    )
                )
                self._image_uploader = backend.put
        return self._image_uploader

    def flush_spool(self) -> None:
        """스풀 재전송(oldest-first, 배치 상한). 예외에도 루프를 죽이지 않는다."""
        try:
            if self.spool.pending_count() == 0:
                return
            self.spool.flush(
                self.client.post_inspection_json,
                upload_fn=self._spool_uploader(),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("스풀 flush 예외(계속): %s", exc)

    # --- 라이브니스 하트비트 ---
    def _send_status(
        self,
        *,
        expected: int,
        detected: int,
        ng: int,
        mismatch: bool,
        proc_time_ms: int,
        ts: str,
        error: Optional[str],
        timings: Optional[dict] = None,
    ) -> None:
        """검사 사이클 상태 하트비트 1건을 API 에 베스트에포트로 보낸다.

        성공/0검출/취득실패 모든 사이클에서 호출되어 HMI 가 워커 생존을 인지하게
        한다(순수 라이브니스 — 멱등/스풀과 무관). client.post_status 가 이미 예외를
        삼키지만, payload 구성 중 예외도 라이브 루프에 새지 않도록 이중으로 감싼다.
        self.success/failure/return 값에는 절대 영향을 주지 않는다.
        """
        try:
            resp = self.client.post_status(
                {
                    "cam_id": self.cfg.cam_id,
                    "item_code": self._cur_item_code(),
                    "stage": self._cur_stage(),
                    "lot": self._cur_lot(),
                    "expected": int(expected),
                    "detected": int(detected),
                    "ng": int(ng),
                    "mismatch": bool(mismatch),
                    "proc_time_ms": int(proc_time_ms),
                    "ts": ts,
                    # error = 한국어 요약(화면이 그대로 띄운다), error_detail = 예외 원문(2026-12-11).
                    **error_fields(error),
                    "host": self._host_payload(),
                    # 단계별 처리시간(취득·판정·저장·직전 전송) — 어디가 느린지.
                    "timings": timings,
                }
            )
            self._handle_commands(resp)
        except Exception as exc:  # noqa: BLE001
            log.debug("status 하트비트 구성/전송 예외(무시): %s", exc)

    def _host_payload(self) -> dict:
        """파이 상태 + 제품 온도(길이 20°C 환산용, 2026-10-20). 온도계가 빠지면 화면에 바로 보이게."""
        snap = dict(self._host.snapshot())
        getter = getattr(self.pipeline, "temperature_monitor", None)
        mon = getter() if callable(getter) else None
        if mon is not None:
            snap["product_temp_c"] = mon.current()
            snap["temp_source"] = mon.source.label
            snap["temp_error"] = mon.stale_reason()
        if self.archive is not None:
            snap.update(self.archive.status())
        return snap

    def _handle_commands(self, resp) -> None:
        """하트비트 응답에 실린 화면의 요청(2026-10-20): live → 라이브 뷰 송출, capture → 1장 촬영."""
        if not isinstance(resp, dict):
            return
        if resp.get("live"):
            self.live.activate()
        if resp.get("capture"):
            self._capture.set()
        # 오더 개정 표식(2026-12-11): 바뀌었으면 다음 사이클에 오더를 다시 읽는다. 처음 본 값은
        # 기억만 한다(기동 때 이미 읽었다). 서버가 다시 떠도 값이 달라져 한 번 다시 읽는다.
        rev = resp.get("order_rev")
        if isinstance(rev, str) and rev and rev != self._order_rev:
            if self._order_rev is not None:
                self._order_reload_due = True
            self._order_rev = rev

    # --- 영상 트리거(2026-10-16) ---
    def _vision_mode(self) -> str:
        """크레이트 개수는 '반출 직전 마지막 장면 1장'(판당 1건), 나머지는 '도착 후 정지'."""
        return "departure" if self._cur_stage() == InspectionStage.CRATE_COUNT.value else "arrival"

    def _vision(self) -> Optional[VisionTrigger]:
        return self.trigger if isinstance(self.trigger, VisionTrigger) else None

    def _grab_cycle(self):
        """이번 사이클 사진. 반출 모드가 보관해 둔 사진이 있으면 그것(그 순간이 검사 시각)."""
        take = getattr(self.trigger, "take_frame", None)
        # 1장 촬영은 '지금' 장면이다 — 반출 모드가 보관해 둔 사진을 쓰지 않는다.
        held = take() if callable(take) and not self._manual else None
        if held is not None:
            frame, at = held
            return GrabResult(frame=frame, attempts=1), at
        return self.acq.grab_with_retry(), None

    def _empty_gate(self) -> bool:
        """영상 트리거의 '빈 장면이면 저장 안 함' 을 적용하나. 1장 촬영은 사람이 누른 것이라
        제품이 안 보여도 결과를 남긴다(설치 확인 사진이 사라지면 안 된다)."""
        return self._vision() is not None and not self._manual

    @staticmethod
    def _looks_empty(detected: int, expected: int) -> bool:
        """영상 트리거가 낸 사진이 '빈 장면' 인가. 무늬 있는 배경에서 가짜 튜브 1~2개가
        잡히는 경우까지 빈 것으로 본다(20개 기준이면 2개 이하)."""
        if detected <= 0:
            return True
        return expected >= 5 and detected <= max(1, expected // 10)

    def _vision_empty(self, detected: int) -> None:
        """빈 장면이었다 — 저장·전송하지 않고, 트리거가 그 장면을 배우게 한 뒤 '제품 대기'."""
        trig = self._vision()
        if trig is not None:
            trig.learn_empty()
            log.info("영상 트리거: 제품 없음(검출 %d) — 빈 장면으로 학습(%d개 기억)",
                     detected, trig.empty_scenes)
        self._send_idle_status()

    def _send_idle_status(self) -> None:
        """센서 트리거 대기 중(제품 없음) 하트비트 — 촬영은 안 했다.

        이게 없으면 제품이 안 오는 동안 하트비트가 끊겨 화면에 '정지' 로 뜬다.
        detected=0 이지만 '미검출' 이 아니라 waiting=True(제품 대기)다.
        """
        try:
            resp = self.client.post_status(
                {
                    "cam_id": self.cfg.cam_id,
                    "item_code": self._cur_item_code(),
                    "stage": self._cur_stage(),
                    "lot": self._cur_lot(),
                    "expected": int(getattr(self.item, "expected_count", 1) or 1),
                    "detected": 0,
                    "ng": 0,
                    "mismatch": False,
                    "proc_time_ms": 0,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "error": None,
                    "host": self._host_payload(),
                    "waiting": True,
                }
            )
            self._handle_commands(resp)
        except Exception as exc:  # noqa: BLE001
            log.debug("대기 하트비트 예외(무시): %s", exc)

    def _timed_post(self, payload: dict) -> tuple[int, str]:
        """결과 전송 + 그 시간을 기록(다음 하트비트의 timings.post_ms)."""
        import time as _t

        t = _t.perf_counter()
        try:
            return self.client.post_inspection_json(payload)
        finally:
            self._last_post_ms = int(round((_t.perf_counter() - t) * 1000.0))

    # --- 검사 사이클 디스패치(단일 / 배치) ---
    def run_once(self) -> bool:
        """트리거 1회 처리. item.expected_count>1 이면 배치 모드, 아니면 단일.

        - 단일(기본, expected_count=1): 현행 동작 그대로(변경 없음).
        - 배치(expected_count>1): 1프레임 → inspect_batch → 튜브 N개를 각각
          InspectionResult 로 POST(이미지는 배치당 1회 저장, tube_index 로 구분).

        반환: 이 사이클의 (모든) 적재가 성공하면 True. raise 금지.
        """
        if self._cur_stage() == InspectionStage.CRATE_COUNT.value:
            return self._run_once_count()
        expected = int(getattr(self.item, "expected_count", 1) or 1)
        if expected > 1:
            return self._run_once_batch()
        return self._run_once_single()

    # --- 단일 검사 사이클 ---
    def _run_once_single(self) -> bool:
        """트리거 1회 → 검사 → POST(실패 시 스풀). 성공 적재면 True. raise 금지.

        실패 분류:
          - 2xx: 성공.
          - 연결 오류/타임아웃/5xx: 스풀 적재(오프라인 대비 — 서버 멱등이 중복 차단).
          - 4xx(401/403/422 등): 영구 오류 — 스풀하지 않고 오류 로그만.
          - 이미지 업로드 실패(supabase): JPEG 를 스풀에 보존하고 결과도 스풀
            (flush 가 이미지 선업로드 후 POST — 키는 결정적이라 경로 유지).
        """
        assert self.item is not None and self.acq is not None
        status = -1
        detail = ""
        pending_images: list[str] = []
        clock = CycleClock()  # 취득 시작 = 처리시간 기준점(§1.2 지표3)
        try:
            grab, held_at = self._grab_cycle()
            if not grab.ok:
                log.warning("프레임 취득 실패: %s", grab.error)
                self.failure += 1
                self.tower.fault()
                # 취득 실패(카메라 프리즈)도 하트비트로 알린다 — HMI 가 죽은
                # 듯 보이지 않도록. detected=0, error 로 원인 전달.
                self._send_status(
                    expected=1,
                    detected=0,
                    ng=0,
                    mismatch=True,
                    proc_time_ms=0,
                    ts=datetime.now(timezone.utc).isoformat(),
                    error=grab.error,
                )
                return False
            clock.mark("grab")
            inspected_at = held_at or datetime.now(timezone.utc)
            if self._empty_gate() and not segment_tubes(
                    grab.frame, axis=self._orientation(), expected_count=None,
                    area=self.area):
                # 영상 트리거가 빈 장면에 쏘았다 — '끝단 검출 실패' NG 를 만들지 않는다.
                self._vision_empty(0)
                return True
            # 판정 → 이미지 저장 순. 처리시간은 계획서 정의대로 **취득 시작 ~ 이미지
            # 저장 완료**를 잰다(2026-10-10 점검: 종전엔 판정 구간만 재 짧게 나왔다).
            # length_span(끝단 2점·측정선)을 함께 받아 결과 오버레이에 측정 근거를 그린다.
            verdict, length_span = self.pipeline.run_with_geometry(
                grab.frame, self.item, stage=self._cur_stage(), area=self.area
            )
            clock.mark("infer")
            saved = save_inspection_images(
                grab.frame,
                verdict,
                images_dir=self.cfg.images_dir,
                lot=self._cur_lot(),
                item_code=self._cur_item_code(),
                inspected_at=inspected_at,
                item=self.item,
                pending_sink=self.spool.save_image,
                archive=self.archive,
                cam_id=self.cfg.cam_id,
                force_raw=self._training,
                length_span=length_span,
                area=self.area,
                area_mm_per_px=self._area_mm_per_px(),
            )
            clock.mark("save")
            if saved.error:
                # 디스크 쓰기 실패는 검사결과 적재를 막지 않는다(경로 None 로 진행).
                log.warning("이미지 저장 실패(계속 진행): %s", saved.error)
            result = to_inspection_result(
                verdict,
                lot=self._cur_lot(),
                item_code=self._cur_item_code(),
                cam_id=self.cfg.cam_id,
                inspection_stage=self._cur_stage(),
                inspected_at=inspected_at,
                work_order=self._cur_work_order(),
                shift=self.cfg.shift,
                operator=self.cfg.operator,
                raw_image_path=saved.raw_image_path,
                result_image_path=saved.result_image_path,
            )
            # 행의 처리시간 = 취득~저장(파이프라인 내부 시간 → 사이클 전체로 교체).
            result = result.model_copy(update={"proc_time_ms": clock.total_ms()})
            self.tower.signal(ng=bool(_ng_flag(result.final_verdict)))
            # 라이브니스 하트비트: 검출 1건 성공 사이클(적재 성공/실패와 무관).
            # 판정(NG)은 최종 result.final_verdict 로 판단한다.
            self._send_status(
                expected=1,
                detected=1,
                ng=_ng_flag(result.final_verdict),
                mismatch=False,
                proc_time_ms=int(result.proc_time_ms or 0),
                ts=inspected_at.isoformat(),
                error=None,
                timings=clock.breakdown(post_ms=self._last_post_ms),
            )
            pending_images = list(getattr(saved, "pending_images", ()) or ())
            if pending_images:
                # 이미지가 아직 원격에 없다 — 결과도 스풀로 우회해 flush 가
                # 이미지 선업로드 후 POST 하도록 한다(경로 무결성 유지).
                self.spool.enqueue(result, pending_images=pending_images)
                self.spooled += 1
                log.warning(
                    "이미지 업로드 실패 → 결과 스풀 적재(pending_images=%d)",
                    len(pending_images),
                )
                return False
            status, detail = self._timed_post(
                result.model_dump(mode="json")
            )
        except Exception as exc:  # noqa: BLE001
            # 어떤 단계 예외도 루프를 죽이지 않는다(자동검사율/가동 유지).
            log.exception("검사 사이클 예외: %s", exc)
            self.failure += 1
            return False
        finally:
            self.processed += 1

        if 200 <= status < 300:
            self.success += 1
            log.debug(
                "적재 OK verdict=%s proc=%dms (%s)",
                result.final_verdict,
                result.proc_time_ms,
                detail,
            )
            return True
        if status == 0 or status >= 500:
            # 연결 오류/타임아웃/5xx → 스풀(재시도 대상). 유실 금지.
            self.spool.enqueue(result)
            self.spooled += 1
            log.warning("적재 실패(%s) → 스풀 적재(재전송 대기)", detail)
            return False
        # 4xx 영구 오류(401/403/422 등) — 재시도 무의미, 스풀 금지.
        self.failure += 1
        log.error("적재 영구 오류(스풀 제외): %s", detail)
        return False

    # --- 배치(다중 튜브) 검사 사이클 ---
    def _post_or_classify(self, result) -> bool:
        """InspectionResult 1건 POST → 성공/스풀/영구오류 분류(단일 경로와 동일).

        반환: 2xx 적재 성공이면 True. 재시도 대상(연결/타임아웃/5xx)은 스풀,
        4xx 영구 오류는 실패 계상. 이미지 pending 은 호출자가 사전에 처리한다.
        """
        try:
            status, detail = self._timed_post(
                result.model_dump(mode="json")
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("튜브 적재 예외: %s", exc)
            self.failure += 1
            return False
        if 200 <= status < 300:
            self.success += 1
            return True
        if status == 0 or status >= 500:
            self.spool.enqueue(result)
            self.spooled += 1
            log.warning("튜브 적재 실패(%s) → 스풀(재전송 대기)", detail)
            return False
        self.failure += 1
        log.error("튜브 적재 영구 오류(스풀 제외): %s", detail)
        return False

    def _run_once_batch(self) -> bool:
        """트리거 1회 → 배치 검사 → 튜브 N개 각각 POST. raise 금지.

        이미지 저장은 배치당 1회(raw 원본 1장 + 배치 오버레이 1장)이며 모든 튜브
        행이 동일 raw/result 경로·검사시각을 공유한다. 각 튜브는 tube_index(0..N-1)
        로 구분되어 서버 자연키 멱등이 보장한다(같은 tube_index 재전송=멱등).

        원격 이미지 업로드가 실패(pending)하면 튜브 전원을 스풀에 적재해(경로
        무결성 유지) flush 가 이미지 선업로드 후 POST 하도록 한다. 반환: 모든
        튜브가 적재 성공하면 True.
        """
        assert self.item is not None and self.acq is not None
        clock = CycleClock()
        try:
            grab, held_at = self._grab_cycle()
            if not grab.ok:
                log.warning("프레임 취득 실패(배치): %s", grab.error)
                self.failure += 1
                self.tower.fault()
                # 취득 실패도 하트비트로 알린다(detected=0, error). HMI 라이브니스.
                self._send_status(
                    expected=int(getattr(self.item, "expected_count", 1) or 1),
                    detected=0,
                    ng=0,
                    mismatch=True,
                    proc_time_ms=0,
                    ts=datetime.now(timezone.utc).isoformat(),
                    error=grab.error,
                )
                return False
            clock.mark("grab")
            inspected_at = held_at or datetime.now(timezone.utc)
            expected = int(getattr(self.item, "expected_count", 1) or 1)
            # 워커의 파이프라인을 넘긴다 — 새로 만들면 프레임마다 렌즈 보정 파일을 읽고
            # 왜곡 보정 맵(고해상도에서 무겁다)을 다시 만들며 표면 모델 캐시도 버린다.
            batch = inspect_batch(
                grab.frame, self.item, expected_count=expected,
                axis=self._orientation(), stage=self._cur_stage(), area=self.area,
                pipeline=self.pipeline,
            )
            clock.mark("infer")
            if self._empty_gate() and self._looks_empty(len(batch.tubes), expected):
                # 빈 컨베이어 — 사진을 올리지도, '미검출' 경고를 띄우지도 않는다.
                self._vision_empty(len(batch.tubes))
                return True
            saved = save_batch_images(
                grab.frame,
                batch,
                images_dir=self.cfg.images_dir,
                lot=self._cur_lot(),
                item_code=self._cur_item_code(),
                inspected_at=inspected_at,
                pending_sink=self.spool.save_image,
                archive=self.archive,
                cam_id=self.cfg.cam_id,
                force_raw=self._training,
                area=self.area,
                area_mm_per_px=self._area_mm_per_px(),
            )
            clock.mark("save")
            if saved.error:
                log.warning("배치 이미지 저장 실패(계속 진행): %s", saved.error)

            meta = BatchMeta(
                lot=self._cur_lot(),
                item_code=self._cur_item_code(),
                cam_id=self.cfg.cam_id,
                inspection_stage=self._cur_stage(),
                inspected_at=inspected_at,
                ref_length_mm=float(self.item.ref_length_mm),
                work_order=self._cur_work_order(),
                shift=self.cfg.shift,
                operator=self.cfg.operator,
                raw_image_path=saved.raw_image_path,
                result_image_path=saved.result_image_path,
            )
            pending_images = list(getattr(saved, "pending_images", ()) or ())
            results = [
                tube_to_inspection(t, batch_meta=meta) for t in batch.tubes
            ]
            # 처리시간 = 프레임 전체(취득~저장) ÷ 개수 → ms/ea(지표 단위). 프레임
            # 전체는 하트비트 timings.total_ms 로 함께 남긴다.
            frame_ms = clock.total_ms()
            ea = per_ea_ms(frame_ms, len(results))
            results = [r.model_copy(update={"proc_time_ms": ea}) for r in results]
            # 한 장에 1개라도 NG(또는 개수 불일치·개수 불확실)면 경광등 적색.
            uncertain = bool(getattr(batch, "count_uncertain", False))
            self.tower.signal(ng=bool(batch.ng_count) or bool(batch.count_mismatch) or uncertain)
            for note in getattr(batch, "notes", None) or []:
                log.warning("배치 검사 참고: %s", note)

            log.info(
                "배치 검사: detected=%d/%s NG=%d mismatch=%s tubes=%d",
                batch.count_detected,
                batch.count_expected,
                batch.ng_count,
                batch.count_mismatch,
                len(results),
            )

            if pending_images:
                # 이미지가 원격에 아직 없다 — 모든 튜브 행을 스풀로 우회해 flush 가
                # 이미지 선업로드 후 POST 하도록(경로 무결성). 서버 멱등이 중복 차단.
                for result in results:
                    self.spool.enqueue(result, pending_images=pending_images)
                    self.spooled += 1
                log.warning(
                    "배치 이미지 업로드 실패 → 튜브 %d건 스풀 적재(pending=%d)",
                    len(results),
                    len(pending_images),
                )
                return False

            all_ok = True
            for result in results:
                if not self._post_or_classify(result):
                    all_ok = False
            # 라이브니스 하트비트: 0검출(빈 배치) 사이클에서도 반드시 보낸다 —
            # detected=0 이면 POST 가 0건이라 HMI 가 죽은 듯 보이는 문제를 막는다.
            # proc_time_ms = 프레임 전체(취득~저장). 1개당은 timings.per_ea_ms.
            self._send_status(
                expected=expected,
                detected=batch.count_detected,
                ng=batch.ng_count,
                mismatch=bool(batch.count_mismatch),
                proc_time_ms=frame_ms,
                ts=inspected_at.isoformat(),
                error=None,
                timings=clock.breakdown(post_ms=self._last_post_ms, n=max(1, len(results))),
            )
            return all_ok and len(results) > 0
        except Exception as exc:  # noqa: BLE001
            log.exception("배치 검사 사이클 예외: %s", exc)
            self.failure += 1
            return False
        finally:
            self.processed += 1

    # --- 개수 확인(크레이트 단면) 사이클 ---
    def _run_once_count(self) -> bool:
        """트리거 1회 → 단면 개수 세기 → 1건 POST. raise 금지.

        크레이트에 세워 담긴 제품을 위에서 찍어 단면(구멍)을 센다(count_bundle).
        길이·표면은 보지 않는다 — 이 모드의 질문은 "몇 개인가" 하나다.
        결과는 배치가 아니라 **행 1건**(tube_index=0): 검출 N 과 기준
        expected_count 가 다르면 NG + COUNT. 개수 불일치는 늘 사람이 다시 세야
        하므로 review_flag=True 로 올린다.
        """
        assert self.item is not None and self.acq is not None
        expected = int(getattr(self.item, "expected_count", 1) or 1)
        clock = CycleClock()
        try:
            grab, held_at = self._grab_cycle()
            if not grab.ok:
                log.warning("프레임 취득 실패(개수): %s", grab.error)
                self.failure += 1
                self.tower.fault()
                self._send_status(expected=expected, detected=0, ng=0, mismatch=True,
                                  proc_time_ms=0,
                                  ts=datetime.now(timezone.utc).isoformat(),
                                  error=grab.error)
                return False
            clock.mark("grab")
            inspected_at = held_at or datetime.now(timezone.utc)
            bundle = count_bundle(grab.frame, area=self.area)
            clock.mark("infer")
            detected = int(bundle.count)
            if self._empty_gate() and self._looks_empty(detected, expected):
                # 빈 자리(크레이트 없음) — '개수 0 NG' 를 만들지 않는다.
                self._vision_empty(detected)
                return True
            mismatch = detected != expected
            verdict = Verdict.NG.value if mismatch else Verdict.OK.value
            codes = [DefectCode.COUNT.value] if mismatch else []
            # 신뢰도: 기준 대비 얼마나 벗어났나(0 개 검출이면 0).
            conf = 0.0 if expected <= 0 else max(0.0, 1.0 - abs(detected - expected) / expected)

            saved = save_count_images(
                grab.frame, bundle, expected=expected, verdict=verdict,
                images_dir=self.cfg.images_dir, lot=self._cur_lot(),
                item_code=self._cur_item_code(), inspected_at=inspected_at,
                pending_sink=self.spool.save_image,
                archive=self.archive,
                cam_id=self.cfg.cam_id,
                force_raw=self._training,
                area=self.area,
            )
            clock.mark("save")
            if saved.error:
                log.warning("개수 이미지 저장 실패(계속 진행): %s", saved.error)

            result = InspectionResult(
                lot=self._cur_lot(),
                work_order=self._cur_work_order(),
                item_code=self._cur_item_code(),
                cam_id=self.cfg.cam_id,
                inspection_stage=InspectionStage.CRATE_COUNT.value,
                inspected_at=inspected_at,
                tube_index=0,
                shift=self.cfg.shift,
                operator=self.cfg.operator,
                ref_length_mm=float(self.item.ref_length_mm),
                final_verdict=verdict,
                defect_codes=codes,
                # 실제 담긴 수 — MES 생산실적의 포장(양품) 수량이 된다(2026-10-14).
                count_detected=int(detected),
                count_expected=int(expected),
                confidence=round(conf, 4),
                raw_image_path=saved.raw_image_path,
                result_image_path=saved.result_image_path,
                proc_time_ms=clock.total_ms(),  # 취득~저장(§1.2 정의)
                review_flag=mismatch,
            )
            log.info("개수 확인: detected=%d expected=%d → %s", detected, expected, verdict)
            self.tower.signal(ng=mismatch)

            pending_images = list(getattr(saved, "pending_images", ()) or ())
            if pending_images:
                self.spool.enqueue(result, pending_images=pending_images)
                self.spooled += 1
                log.warning("개수 이미지 업로드 실패 → 결과 스풀 적재(pending=%d)",
                            len(pending_images))
                ok = False
            else:
                ok = self._post_or_classify(result)
            self._send_status(expected=expected, detected=detected,
                              ng=1 if mismatch else 0, mismatch=mismatch,
                              proc_time_ms=clock.total_ms(),
                              ts=inspected_at.isoformat(), error=None,
                              timings=clock.breakdown(post_ms=self._last_post_ms))
            return ok
        except Exception as exc:  # noqa: BLE001
            log.exception("개수 확인 사이클 예외: %s", exc)
            self.failure += 1
            return False
        finally:
            self.processed += 1

    # --- 메인 루프 ---
    def run(self) -> int:
        """기동 → 루프. 반환: 종료 코드(0 정상 종료)."""
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        self._install_signal_handlers()
        log.info(
            "검사 워커 시작: camera=%s api=%s item=%s cam=%s lot=%s interval=%dms",
            self.cfg.camera_mode,
            self.cfg.api_url,
            self.cfg.item_code,
            self.cfg.cam_id,
            self.cfg.lot,
            self.cfg.interval_ms,
        )
        self.cfg.warn_if_misconfigured(log)
        if not self.startup():
            return 1

        # 첫 루프 준비 완료 → healthcheck 계약(/tmp/vision_ready).
        self._write_ready()
        # 이전 세션(오프라인 구간)의 스풀 잔량을 기동 시 1회 재전송 시도.
        self.flush_spool()
        log.info("검사 루프 진입")

        n = 0
        while not self._stop:
            if self._capture.is_set():
                # 화면의 1장 촬영 요청 — 트리거를 기다리지 않고 지금 찍어 검사한다.
                self._capture.clear()
                self._run_manual_capture()
                continue
            # 트리거(주기 sleep). 종료 신호를 빠르게 반영하기 위해 짧은 timeout.
            fired = True
            event_driven = bool(getattr(self.trigger, "event_driven", False))
            timeout = self.cfg.trigger_idle_s if event_driven else (self.cfg.interval_s or None)
            if self.live.active:
                # 라이브 뷰를 보는 동안은 1장 촬영 요청을 1초 안에 받는다.
                timeout = 1.0 if timeout is None else min(timeout, 1.0)
            try:
                fired = self.trigger.wait_for_trigger(timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                log.warning("트리거 대기 예외(%s) — 계속", exc)
                fired = not event_driven
            if self._stop:
                break
            if event_driven and not fired:
                # 센서 트리거인데 제품이 안 왔다 — 찍지 않는다(빈 컨베이어 촬영 금지).
                # 대기 하트비트만 보내고 기준정보·스풀은 평소처럼 돌린다.
                self._maybe_reload_item(datetime.now(timezone.utc))
                self._send_idle_status()
                self.flush_spool()
                continue
            # 기준정보 핫리로드(주기 경과 시에만 실제 재조회) — 검사 직전에 반영해
            # 이번 사이클부터 최신 캘리브레이션/공차/임계값/expected_count 를 쓴다.
            self._maybe_reload_item(datetime.now(timezone.utc))
            self.run_once()
            # 매 루프 소량(flush_batch 상한) 재전송 — 라이브 검사를 굶기지 않는다.
            self.flush_spool()
            n += 1
            if self.cfg.log_every and n % self.cfg.log_every == 0:
                log.info(
                    "진행: processed=%d success=%d failure=%d spooled=%d spool=%s "
                    "grab_timeout=%d grab_reconnect=%d",
                    self.processed,
                    self.success,
                    self.failure,
                    self.spooled,
                    self.spool.stats(),
                    self._acq_timeout_count(),
                    self._acq_reconnect_count(),
                )
            if self.cfg.max_iterations and n >= self.cfg.max_iterations:
                log.info("max_iterations(%d) 도달 — 종료", self.cfg.max_iterations)
                break

        # graceful shutdown: flush 강제 금지(빠른 종료 유지) — 잔량은 다음
        # 기동 시(startup flush) 재전송된다.
        self.shutdown()
        log.info(
            "워커 종료: processed=%d success=%d failure=%d spooled=%d spool=%s "
            "grab_timeout=%d grab_reconnect=%d",
            self.processed,
            self.success,
            self.failure,
            self.spooled,
            self.spool.stats(),
            self._acq_timeout_count(),
            self._acq_reconnect_count(),
        )
        return 0

    # --- 취득 워치독 카운터(관측성) ---
    def _acq_timeout_count(self) -> int:
        return self.acq.timeout_count if self.acq is not None else 0

    def _acq_reconnect_count(self) -> int:
        return self.acq.reconnect_count if self.acq is not None else 0

    def _run_manual_capture(self) -> None:
        """1장 촬영: 지금 장면을 찍어 평소 검사와 똑같이 판정·저장·전송한다."""
        log.info("1장 촬영 요청 — 지금 장면을 찍어 검사한다")
        self._manual = True
        try:
            self._maybe_reload_item(datetime.now(timezone.utc))
            self.run_once()
        finally:
            self._manual = False
        self.flush_spool()

    def shutdown(self) -> None:
        self.live.stop()
        if self.archive is not None:
            self.archive.close(timeout=5.0)
        self._clear_ready()
        try:
            if self.camera is not None:
                self.camera.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.trigger is not None:
                self.trigger.close()
        except Exception as exc:  # noqa: BLE001
            log.debug("트리거 종료 예외(무시): %s", exc)
        try:
            self.tower.close()  # 경광등·부저 끄기
        except Exception:  # noqa: BLE001
            pass
        if self._owns_client:
            self.client.close()


def main() -> int:
    cfg = WorkerConfig.from_env()
    return Worker(cfg).run()
