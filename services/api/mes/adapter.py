"""MES 연계 어댑터 (CLAUDE.md §7.3, §5 M9).

검사 1건(inspection 행)을 MES 로 연계하는 단일 진입점. MES_MODE 로 동작 분기:

- table 모드: mes_quality_if 스테이징 테이블에 멱등 INSERT(이미 backend 가
  POST /inspection 트랜잭션에서 적재). 어댑터는 누락분을 보충 INSERT 하고,
  스테이징 적재가 끝나면 "MES 가 폴링한다"는 계약상 inspection.mes_synced 를
  표시한다(스테이징 보장 = 연계 보장).
- rest 모드: MesTransport 로 외부 MES 에 POST. 성공 시 mes_synced=true.

멱등키 = lot|item_code|inspected_at|cam_id|tube_index (backend core.inspection_service 와 같은 규칙).
중복 적재 금지: idem_key UNIQUE + 사전 존재 확인.

실패 처리(2026-12-01, docs/MES_INTERFACE.md §1.2):
- 상대 장애(연결 실패·타임아웃·408·429·5xx·401·403·주소 미설정): 행의 재시도 횟수를 올리지 않는다.
  워치독이 그 주기의 배치를 멈추고 주기 단위로 물러선다.
- 행 거부(그 밖의 4xx): 그 행의 retry_count 를 올리고 다음 시도 시각을 지수 백오프로 잡는다.
  MES_MAX_RETRY 를 넘으면 보류(held) — 지우지 않고 mes_synced=false 로 남긴다.
- 409: 이미 받은 건이다 → 성공으로 마감.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from aivis_types import LogCategory

from core.logging import write_log
from db.models import Inspection, MesQualityIf
from mes.config import MesConfig, backoff_delay, get_mes_config
from mes.transport import (
    FakeMesTransport,
    HttpxMesTransport,
    MesTransport,
    MesTransportError,
    UnconfiguredMesTransport,
)


def make_idem_key_from_row(row: Inspection) -> str:
    """inspection 행으로 멱등키 생성 (core.inspection_service.make_idem_key 와 동일 규칙).

    backend 의 make_idem_key 는 pydantic InspectionResult 를 받으므로,
    ORM 행에서 동일 포맷을 재현한다:
    lot|item_code|inspected_at(iso)|cam_id|tube_index.
    """
    ts = row.inspected_at
    ts_str = ts.isoformat() if isinstance(ts, datetime) else str(ts)
    tube_index = row.tube_index if row.tube_index is not None else 0
    return f"{row.lot}|{row.item_code}|{ts_str}|{row.cam_id}|{tube_index}"


#: 연계로 넘기는 값의 필드 목록 — **여기 한 곳에서만** 관리한다(2026-12-01).
#: 스테이징 적재(POST /inspection)·워치독 보충·REST 본문·REST 수신(POST /mes/quality)이 모두 이 목록을 쓴다.
#: 종전엔 POST /mes/quality 가 12개 필드만 따로 적어, 같은 테이블에 경로마다 다른 모양의 행이 들어갔다.
STAGING_FIELDS: tuple[str, ...] = (
    "lot", "item_code", "inspected_at", "cam_id", "work_order", "final_verdict",
    "defect_codes", "meas_length_mm", "deviation_mm", "inspection_stage", "tube_index",
    "manual_verdict", "count_detected", "count_expected",
)


def _plain(v: Any) -> Any:
    """enum → 값(문자열). 검사 행(ORM)은 이미 문자열이고, 수신 본문(pydantic)은 enum 이다."""
    return getattr(v, "value", v)


def staging_values(row: Any) -> dict[str, Any]:
    """연계로 넘기는 값. 검사 행(ORM)과 수신 본문(InspectionResult) 어느 쪽에서도 같은 모양으로 만든다.

    2026-10-14: 단계·튜브 번호·재확인 결과·크레이트 개수를 더했다 — MES 가 연계값만으로
    생산실적(단계별 불량, 재확인 반영 양품, 포장 수량)을 셀 수 있어야 한다.
    """
    out: dict[str, Any] = {"inspection_id": getattr(row, "id", None)}
    for f in STAGING_FIELDS:
        out[f] = _plain(getattr(row, f, None))
    out["defect_codes"] = [_plain(c) for c in (out["defect_codes"] or [])]
    return out


def _row_to_payload(row: Inspection, idem_key: str) -> dict[str, Any]:
    """MES REST 본문(§7.3 식별자+판정 핵심값, JSON 직렬화)."""
    out = staging_values(row)
    ts = out["inspected_at"]
    out["inspected_at"] = ts.isoformat() if isinstance(ts, datetime) else str(ts)
    for k in ("meas_length_mm", "deviation_mm"):
        out[k] = float(out[k]) if out[k] is not None else None
    out["idem_key"] = idem_key
    return out


def restage_after_review(db: Session, row: Inspection, cfg: MesConfig | None = None) -> None:
    """재확인 결과가 바뀌면 MES 가 다시 가져가게 한다(2026-10-14).

    MES 생산실적의 양품 수량이 재확인으로 바뀌기 때문이다(AI NG → 사람 OK 면 양품).
    - table: 연계 행의 manual_verdict 를 고치고 consumed=false·updated_at 갱신 → MES 가
      다음 폴링에 같은 멱등키로 다시 읽어 갱신한다.
    - rest: mes_synced=false 로 되돌려 워치독이 재확인 값을 실어 다시 보낸다.
    수집용 LOT 은 처음부터 MES 로 가지 않으므로 건드리지 않는다. commit 은 호출자.
    """
    from core.training import is_training_lot

    if is_training_lot(row.lot):
        return
    cfg = cfg or get_mes_config()
    staged = db.execute(
        select(MesQualityIf).where(MesQualityIf.inspection_id == row.id)
    ).scalars().first()
    if staged is not None and staged.manual_verdict != row.manual_verdict:
        staged.manual_verdict = row.manual_verdict
        staged.consumed = False
        staged.consumed_at = None
        staged.updated_at = datetime.now(timezone.utc)
        # 값이 바뀌었으니 재시도 횟수·보류도 처음부터(2026-12-01) — 거부당하던 행이 고쳐졌을 수 있다.
        reset_retry_state(staged)
    elif staged is None and cfg.is_table and row.mes_synced:
        # 연계 행이 보관기한으로 정리된 뒤의 재확인(2026-12-11, mes/retention.py) — 행을 다시 만들어
        # MES 가 재확인 값을 가져가게 한다(같은 멱등키 → MES 는 갱신). 수신 사본은 지운다:
        # 이제 연계 행이 '아직 안 받음' 을 말한다.
        staged = MesQualityIf(**staging_values(row), idem_key=make_idem_key_from_row(row),
                              consumed=False, updated_at=datetime.now(timezone.utc))
        db.add(staged)
        row.mes_consumed_at = None
    if cfg.is_rest and row.mes_synced:
        row.mes_synced = False


def reset_retry_state(staged: MesQualityIf) -> None:
    """행의 재시도 상태를 처음으로(성공했거나 값이 바뀌었을 때)."""
    staged.retry_count = 0
    staged.next_attempt_at = None
    staged.last_status_code = None
    staged.last_error = None
    staged.held = False
    staged.held_at = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


#: 연계 1건의 결과.
OUT_SYNCED = "synced"          # 연계됨
OUT_DUPLICATE = "duplicate"    # 상대가 이미 받았다(409) — 연계됨으로 마감
OUT_TRANSPORT = "transport"    # 상대 장애 — 행은 그대로, 배치를 멈춘다
OUT_ROW = "row"                # 행 거부 — 재시도 횟수 +1
OUT_HELD = "held"              # 행 거부가 상한을 넘어 보류로 넘어갔다(이번에)


@dataclass(frozen=True)
class SyncOutcome:
    """sync_row_detail 의 결과. ok = 연계 완료(synced·duplicate)."""

    status: str
    error: Optional[str] = None
    status_code: Optional[int] = None

    @property
    def ok(self) -> bool:
        return self.status in (OUT_SYNCED, OUT_DUPLICATE)

    @property
    def is_transport(self) -> bool:
        return self.status == OUT_TRANSPORT


def _build_transport(cfg: MesConfig) -> MesTransport:
    """rest 모드 전송 객체 생성.

    URL 있음 → 실제 전송. URL 없음 → 연계 보류(UnconfiguredMesTransport).
    가짜 전송(FakeMesTransport)은 MES_REST_FAKE=true 로 명시했을 때만 — 시험·시연용.
    """
    if cfg.rest_url:
        return HttpxMesTransport(
            cfg.rest_url,
            timeout_s=cfg.rest_timeout_s,
            idem_header=cfg.idem_header,
            token=cfg.rest_token,
        )
    if cfg.rest_fake:
        return FakeMesTransport()
    return UnconfiguredMesTransport()


class MesAdapter:
    """단일 inspection 행을 MES 로 연계. table/rest 공통 인터페이스."""

    def __init__(
        self,
        cfg: MesConfig | None = None,
        *,
        transport: MesTransport | None = None,
    ) -> None:
        self.cfg = cfg or get_mes_config()
        # rest 모드에서만 transport 필요. table 모드면 lazy.
        self._transport = transport
        #: 설정으로 만든 가짜 전송인가(MES_REST_FAKE). 주입된 전송은 실제로 본다.
        self._fake = False
        if self.cfg.is_rest and self._transport is None:
            self._transport = _build_transport(self.cfg)
            self._fake = isinstance(self._transport, FakeMesTransport)

    @property
    def transport(self) -> MesTransport | None:
        return self._transport

    # ---- 스테이징(table 모드 + rest 보조 기록) -------------------------------

    def ensure_staged(self, db: Session, row: Inspection, idem_key: str) -> MesQualityIf:
        """mes_quality_if 에 멱등 보장 INSERT. 이미 있으면 기존 행 반환.

        backend 의 POST /inspection(table 모드)이 이미 스테이징했더라도,
        rest 모드로 적재됐거나 로컬 큐 복구분이면 누락될 수 있어 보충한다.

        중복 적재 금지를 위해 idem_key UNIQUE 와 inspection_id 양쪽으로 기존 행을
        탐색한다(타임존 직렬화 차이 등으로 키가 미세하게 달라도 중복을 막는다).
        """
        existing = db.execute(
            select(MesQualityIf).where(
                (MesQualityIf.idem_key == idem_key)
                | (MesQualityIf.inspection_id == row.id)
            )
        ).scalars().first()
        if existing is not None:
            return existing

        staged = MesQualityIf(**staging_values(row), idem_key=idem_key)
        db.add(staged)
        db.flush()
        return staged

    # ---- 단건 연계 -----------------------------------------------------------

    def sync_row(self, db: Session, row: Inspection) -> bool:
        """inspection 한 행을 MES 로 연계. 성공 시 mes_synced=true 로 표시.

        반환 True=연계 성공, False=실패(재시도 대상으로 남는다). 예외는 던지지 않고
        sys_log(category=mes)에 기록한다. 실패 종류까지 필요하면 sync_row_detail.
        """
        return self.sync_row_detail(db, row).ok

    def sync_row_detail(
        self,
        db: Session,
        row: Inspection,
        *,
        now: datetime | None = None,
        log_transport: bool = True,
    ) -> SyncOutcome:
        """한 행을 연계하고 실패 종류를 돌려준다(2026-12-01).

        log_transport=False: 상대 장애를 여기서 기록하지 않는다 — 워치독이 주기마다 1건만 남긴다
        (행마다 같은 오류가 쌓이지 않게).
        """
        now = now or _utcnow()
        idem_key = make_idem_key_from_row(row)
        try:
            if self.cfg.is_table:
                resp = self._sync_table(db, row, idem_key)
            else:
                resp = self._sync_rest(db, row, idem_key)
        except MesTransportError as exc:
            db.rollback()
            if exc.is_transport:
                if log_transport:
                    write_log(
                        db,
                        category=LogCategory.MES,
                        level="ERROR",
                        message=f"MES 연계 실패 idem={idem_key}: {exc}",
                        payload={"idem_key": idem_key, "mode": self.cfg.mode,
                                 "status_code": exc.status_code, "kind": exc.kind},
                    )
                return SyncOutcome(OUT_TRANSPORT, str(exc), exc.status_code)
            return self._record_row_failure(
                db, row, idem_key, now, error=_error_text(exc), status_code=exc.status_code)
        except Exception as exc:  # 예기치 못한 오류 — 이 행만의 문제로 본다(다른 행을 막지 않게)
            db.rollback()
            return self._record_row_failure(
                db, row, idem_key, now, error=f"예외: {exc}"[:600], status_code=None)

        row.mes_synced = True
        db.add(row)
        staged = db.execute(
            select(MesQualityIf).where(MesQualityIf.inspection_id == row.id)
        ).scalars().first()
        if staged is not None:
            staged.last_attempt_at = now
            reset_retry_state(staged)
        duplicate = isinstance(resp, dict) and resp.get("http_status") == 409
        if duplicate:
            write_log(
                db, category=LogCategory.MES, commit=False,
                message=f"MES 가 이미 받은 건(409) — 연계 완료로 마감 idem={idem_key}",
                payload={"idem_key": idem_key, "status_code": 409},
            )
        db.commit()
        return SyncOutcome(OUT_DUPLICATE if duplicate else OUT_SYNCED)

    def _record_row_failure(
        self, db: Session, row: Inspection, idem_key: str, now: datetime,
        *, error: str, status_code: int | None,
    ) -> SyncOutcome:
        """행 거부를 남긴다: 재시도 횟수 +1, 마지막 오류, 다음 시도 시각. 상한을 넘으면 보류.

        보류 행은 지우지 않는다(mes_synced=false 로 남아 유실되지 않는다). 긴 주기
        (MES_HELD_RETRY_INTERVAL_S)로 한 번씩 다시 시도하고, 수동 재전송도 된다.
        """
        staged = self.ensure_staged(db, row, idem_key)
        staged.retry_count = int(staged.retry_count or 0) + 1
        staged.last_attempt_at = now
        staged.last_status_code = status_code
        staged.last_error = error
        was_held = bool(staged.held)
        held_gap = self.cfg.held_retry_interval_s
        if was_held or staged.retry_count > self.cfg.max_retry:
            staged.held = True
            staged.held_at = staged.held_at or now
            staged.next_attempt_at = (now + timedelta(seconds=held_gap)) if held_gap > 0 else None
        else:
            staged.next_attempt_at = now + timedelta(
                seconds=backoff_delay(self.cfg, staged.retry_count - 1))
        newly_held = bool(staged.held) and not was_held
        if newly_held:
            write_log(
                db, category=LogCategory.MES, level="ERROR", commit=False,
                message=(f"MES 연계 보류: 행 거부가 {self.cfg.max_retry}회를 넘었다 "
                         f"idem={idem_key} — {error}"),
                payload={"event": "held", "idem_key": idem_key, "inspection_id": row.id,
                         "status_code": status_code, "retry_count": staged.retry_count},
            )
        elif not was_held:
            write_log(
                db, category=LogCategory.MES, level="ERROR", commit=False,
                message=(f"MES 행 거부({staged.retry_count}/{self.cfg.max_retry}) "
                         f"idem={idem_key}: {error}"),
                payload={"event": "row_rejected", "idem_key": idem_key,
                         "status_code": status_code, "retry_count": staged.retry_count},
            )
        db.commit()
        return SyncOutcome(OUT_HELD if newly_held else OUT_ROW, error, status_code)

    def _sync_table(self, db: Session, row: Inspection, idem_key: str) -> dict[str, Any]:
        """table 모드: 스테이징 보장만 하면 MES 폴링 계약상 연계 완료로 간주."""
        self.ensure_staged(db, row, idem_key)
        return {"status": "staged"}

    def _sync_rest(self, db: Session, row: Inspection, idem_key: str) -> dict[str, Any]:
        """rest 모드: 외부 MES 로 POST. 보조로 스테이징 기록도 남긴다."""
        assert self._transport is not None
        payload = _row_to_payload(row, idem_key)
        resp = self._transport.send(payload, idem_key=idem_key)
        # 전송 성공 시 추적용으로 스테이징도 멱등 기록. consumed 는 **실제 MES 가
        # 받았을 때만** — 가짜 전송은 MES 가 받은 것이 아니다.
        staged = self.ensure_staged(db, row, idem_key)
        if not self._fake:
            staged.consumed = True
            staged.consumed_at = staged.consumed_at or _utcnow()
        return resp if isinstance(resp, dict) else {"status": "ok"}


def _error_text(exc: MesTransportError) -> str:
    """기록용 오류 문구: 상태코드 + 응답 본문 앞 500자."""
    body = f" {exc.body}" if exc.body else ""
    return f"status={exc.status_code}{body}"[:600]


def retry_held(
    db: Session,
    *,
    cfg: MesConfig | None = None,
    adapter: "MesAdapter | None" = None,
    now_fn: Callable[[], datetime] = _utcnow,
    limit: int = 1000,
) -> dict[str, int]:
    """보류 행을 지금 한 번씩 다시 보낸다(수동 재전송 — CLI `retry-held`, `POST /mes/retry-held`).

    성공하면 보류가 풀리고 연계 완료가 된다. 또 거부되면 보류로 남는다. 상대 장애를 만나면
    거기서 멈춘다(나머지는 그대로 보류). 반환: {"held", "attempted", "synced", "still_held", "outage"}.
    """
    cfg = cfg or get_mes_config()
    adapter = adapter or MesAdapter(cfg)
    rows = list(db.execute(
        select(Inspection)
        .join(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(Inspection.mes_synced.is_(False), MesQualityIf.held.is_(True))
        .order_by(Inspection.inspected_at.asc())
        .limit(limit)
    ).scalars().all())
    attempted = synced = 0
    outage = 0
    for row in rows:
        attempted += 1
        out = adapter.sync_row_detail(db, row, now=now_fn())
        if out.ok:
            synced += 1
        elif out.is_transport:
            outage = 1
            break
    return {"held": len(rows), "attempted": attempted, "synced": synced,
            "still_held": len(rows) - synced, "outage": outage}


def build_adapter(
    cfg: MesConfig | None = None,
    *,
    transport: MesTransport | None = None,
) -> MesAdapter:
    """현재 설정으로 어댑터 생성(편의 팩토리)."""
    return MesAdapter(cfg, transport=transport)
