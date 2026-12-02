"""MES 연계 워치독 + 연계 상태 조회 (CLAUDE.md §7.3, §5 M9).

연계율 100% 보장: inspection.mes_synced=false 인 행을 주기적으로 모아
어댑터로 재연계한다. table/rest 공통. 백그라운드 태스크(run_watchdog_forever)와
1회 실행(run_watchdog_once, CLI 용) 양쪽으로 기동 가능.

2026-12-01 보완(docs/MES_INTERFACE.md §1.2):
- **상대 장애**(연결 실패·5xx 등)를 만나면 그 주기의 배치를 바로 멈추고, 다음 주기까지의 대기를
  지수로 늘린다(`backoff_delay`). 한 번 성공하면 기본 주기로 돌아온다. 로그는 주기마다 1건.
  상대 장애로는 어떤 행도 보류되지 않는다 — 복구되면 밀린 것이 전부 나간다.
- **행 거부**(400·422 등)는 그 행만 물러선다(다음 시도 시각). 워치독은 "다음 시도 시각이 지난,
  보류가 아닌 행"만 고르므로 거부당하는 행이 다른 행을 막지 않는다(선두 막힘 해소).
- 보류 행은 긴 주기(`MES_HELD_RETRY_INTERVAL_S`)로 한 번씩만 다시 시도한다.
- table 모드: 스테이징했는데 MES 가 오래 안 가져가면 경고한다(MES 폴러 정지 감지).

연계 상태(LinkageStatus)는 `GET /mes/status`·CLI 가 낸다: 총건수/연계완료/수신확인/미전송/보류.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from aivis_types import LogCategory

from core.logging import write_log
from core.training import not_training
from db.base import SessionLocal
from db.models import Inspection, MesQualityIf, SysLog
from mes.adapter import OUT_HELD, MesAdapter, build_adapter
from mes.config import MesConfig, backoff_delay, get_mes_config

#: sys_log 문구 머리말 — 상태 조회와 증빙 출력이 이 머리말과 payload.event 로 장애 구간을 찾는다.
LOG_OUTAGE = "MES 상대 장애"
LOG_RECOVERED = "MES 연계 복구"
LOG_UNCONSUMED = "MES 미수신 경고"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(ts: datetime | None) -> datetime | None:
    """sqlite 는 시간대를 저장하지 않는다 — tz 없는 값은 UTC 로 본다."""
    if ts is None:
        return None
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)


@dataclass
class WatchdogState:
    """주기 사이에 이어지는 상태(상대 장애의 연속 횟수). run_watchdog_forever 가 하나를 들고 돈다."""

    consecutive_failures: int = 0
    outage_since: Optional[datetime] = None
    last_error: Optional[str] = None


@dataclass(frozen=True)
class WatchdogResult:
    """워치독 1회 실행 결과."""

    scanned: int   # 이번에 시도한 행 수
    synced: int    # 연계 성공 수
    failed: int    # 연계 실패 수(상대 장애로 멈춘 1건 + 행 거부)
    rejected: int = 0      # 그중 행 거부
    held: int = 0          # 그중 이번에 보류로 넘어간 행
    outage: bool = False   # 상대 장애로 배치를 멈췄다
    error: Optional[str] = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class LinkageStatus:
    """MES 연계 상태 스냅샷(`GET /mes/status`, §7.3)."""

    total: int          # 전체 검사 건수(수집용 LOT 제외)
    synced: int         # 연계 완료(mes_synced=true) — table: 스테이징 적재, rest: 실제 응답
    pending: int        # 미전송(mes_synced=false). 보류 포함
    rate: float         # 연계율(%) = synced/total*100 (스테이징·전송 기준)
    mode: str           # 현재 MES 모드(table|rest)
    # ---- 2026-12-01 ----
    consumed: int = 0                 # MES 수신 확인(consumed=true) 건수
    consumed_rate: float = 100.0      # 수신 기준 연계율(%) = consumed/total*100
    held: int = 0                     # 보류(행 거부가 상한을 넘음) 건수
    oldest_pending_age_s: Optional[float] = None     # 가장 오래된 미전송 건의 나이(초)
    oldest_unconsumed_age_s: Optional[float] = None  # 스테이징됐는데 MES 가 안 가져간 가장 오래된 건(초)
    last_error: Optional[str] = None                 # 마지막 오류(상대 장애 중이면 그것, 아니면 최근 행 거부)
    consecutive_failures: int = 0                    # 상대 장애 연속 주기 수(0 = 정상)
    effective_mode: str = ""          # table | rest | rest_fake | rest_unconfigured
    rate_basis: str = "consumed"      # 합격 판정 기준(MES_RATE_BASIS)

    def as_dict(self) -> dict:
        return asdict(self)


def _latest_outage(db: Session) -> tuple[int, Optional[str]]:
    """sys_log 에서 지금 상대 장애 중인지 읽는다(워치독이 다른 프로세스여도 같은 답).

    가장 최근의 장애/복구 기록이 '장애'면 (연속 주기 수, 오류 문구), 아니면 (0, None).
    """
    row = db.execute(
        select(SysLog.message, SysLog.payload)
        .where(
            SysLog.category == LogCategory.MES.value,
            or_(SysLog.message.like(f"{LOG_OUTAGE}%"), SysLog.message.like(f"{LOG_RECOVERED}%")),
        )
        .order_by(SysLog.id.desc())
        .limit(1)
    ).first()
    if row is None or not (row[0] or "").startswith(LOG_OUTAGE):
        return 0, None
    payload = row[1] if isinstance(row[1], dict) else {}
    return int(payload.get("consecutive") or 1), (payload.get("error") or row[0])


def get_linkage_status(
    db: Session, cfg: MesConfig | None = None, *, now: datetime | None = None
) -> LinkageStatus:
    """연계 상태 집계."""
    cfg = cfg or get_mes_config()
    now = now or _utcnow()
    # 수집용 LOT(TRAIN-…)은 연계 대상이 아니다 — 분모에서도 뺀다(2026-10-11).
    prod = not_training(Inspection.lot)
    total = db.execute(select(func.count()).select_from(Inspection).where(prod)).scalar_one()
    synced = db.execute(
        select(func.count())
        .select_from(Inspection)
        .where(Inspection.mes_synced.is_(True), prod)
    ).scalar_one()
    pending = total - synced
    rate = (synced / total * 100.0) if total else 100.0

    joined = (
        select(func.count())
        .select_from(Inspection)
        .join(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(prod)
    )
    consumed = db.execute(joined.where(MesQualityIf.consumed.is_(True))).scalar_one()
    held = db.execute(
        joined.where(MesQualityIf.held.is_(True), Inspection.mes_synced.is_(False))
    ).scalar_one()
    consumed_rate = (consumed / total * 100.0) if total else 100.0

    oldest = _as_utc(db.execute(
        select(func.min(Inspection.inspected_at)).where(Inspection.mes_synced.is_(False), prod)
    ).scalar())
    # MES 폴러 정지 감지는 table 모드의 개념이다(rest 는 응답 = 수신 — 거부된 행은 pending·held 로 본다).
    unconsumed_age = _oldest_unconsumed_age_s(db, now) if cfg.is_table else None

    consecutive, last_error = _latest_outage(db)
    if last_error is None:
        last_error = db.execute(
            select(MesQualityIf.last_error)
            .join(Inspection, MesQualityIf.inspection_id == Inspection.id)
            .where(Inspection.mes_synced.is_(False), MesQualityIf.last_error.is_not(None))
            .order_by(MesQualityIf.last_attempt_at.desc())
            .limit(1)
        ).scalar()
    return LinkageStatus(
        total=total,
        synced=synced,
        pending=pending,
        rate=round(rate, 4),
        mode=cfg.mode,
        consumed=int(consumed),
        consumed_rate=round(consumed_rate, 4),
        held=int(held),
        oldest_pending_age_s=(round((now - oldest).total_seconds(), 1) if oldest else None),
        oldest_unconsumed_age_s=unconsumed_age,
        last_error=last_error,
        consecutive_failures=consecutive,
        effective_mode=cfg.effective_mode,
        rate_basis=cfg.rate_basis,
    )


def _oldest_unconsumed_age_s(db: Session, now: datetime) -> Optional[float]:
    """스테이징됐는데(consumed=false) MES 가 아직 안 가져간 가장 오래된 행의 나이(초).

    기준 시각은 행이 마지막으로 바뀐 때(재확인으로 되돌린 행은 updated_at)다. 수집용 LOT 은 뺀다.
    """
    ts = _as_utc(db.execute(
        select(func.min(func.coalesce(MesQualityIf.updated_at, MesQualityIf.created_at)))
        .where(MesQualityIf.consumed.is_not(True), not_training(MesQualityIf.lot))
    ).scalar())
    if ts is None:
        return None
    return round(max(0.0, (now - ts).total_seconds()), 1)


def _pending_rows(db: Session, batch_size: int, now: datetime | None = None) -> list[Inspection]:
    """보낼 차례인 미전송 행: **다음 시도 시각이 지났고 보류가 아닌 것**을 오래된 순으로.

    종전엔 가장 오래된 N건만 집어, 계속 거부당하는 행이 배치를 채우면 뒤의 정상 행이 영영
    나가지 못했다(선두 막힘, 2026-12-01).
    """
    now = now or _utcnow()
    stmt = (
        select(Inspection)
        .outerjoin(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(
            Inspection.mes_synced.is_(False),
            not_training(Inspection.lot),
            or_(
                MesQualityIf.id.is_(None),
                and_(
                    MesQualityIf.held.is_not(True),
                    or_(MesQualityIf.next_attempt_at.is_(None),
                        MesQualityIf.next_attempt_at <= now),
                ),
            ),
        )
        .order_by(Inspection.inspected_at.asc())
        .limit(batch_size)
    )
    return list(db.execute(stmt).scalars().all())


def _held_due_rows(db: Session, batch_size: int, now: datetime) -> list[Inspection]:
    """다시 시도할 때가 된 보류 행(긴 주기). 자동 재시도를 껐으면(next_attempt_at NULL) 없다."""
    stmt = (
        select(Inspection)
        .join(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(
            Inspection.mes_synced.is_(False),
            not_training(Inspection.lot),
            MesQualityIf.held.is_(True),
            MesQualityIf.next_attempt_at.is_not(None),
            MesQualityIf.next_attempt_at <= now,
        )
        .order_by(MesQualityIf.next_attempt_at.asc())
        .limit(batch_size)
    )
    return list(db.execute(stmt).scalars().all())


def _pending_count(db: Session) -> int:
    return int(db.execute(
        select(func.count()).select_from(Inspection)
        .where(Inspection.mes_synced.is_(False), not_training(Inspection.lot))
    ).scalar_one())


def run_watchdog_once(
    db: Session,
    *,
    cfg: MesConfig | None = None,
    adapter: MesAdapter | None = None,
    state: WatchdogState | None = None,
    now_fn: Callable[[], datetime] = _utcnow,
) -> WatchdogResult:
    """미전송 행 1배치를 재연계 시도. 연계율 100% 를 향한 1스텝.

    state 를 넘기면 상대 장애의 연속 횟수가 주기 사이에 이어진다(run_watchdog_forever).
    안 넘기면 이번 한 번만 본다(CLI --once, 시험).
    """
    cfg = cfg or get_mes_config()
    adapter = adapter or build_adapter(cfg)
    state = state if state is not None else WatchdogState()
    now = now_fn()

    backlog = _pending_count(db) if state.consecutive_failures else 0
    rows = _pending_rows(db, cfg.watchdog_batch_size, now)
    # 보류 행은 일반 배치 뒤에, 긴 주기로 한 번씩만(일반 행의 자리를 뺏지 않는다).
    rows += _held_due_rows(db, cfg.watchdog_batch_size, now)

    scanned = synced = rejected = held = 0
    outage_error: Optional[str] = None
    outage_status: Optional[int] = None
    for row in rows:
        scanned += 1
        out = adapter.sync_row_detail(db, row, now=now, log_transport=False)
        if out.ok:
            synced += 1
        elif out.is_transport:
            # 상대가 죽었다 — 나머지 행에 같은 실패를 반복하지 않는다.
            outage_error, outage_status = out.error or "상대 장애", out.status_code
            break
        else:
            rejected += 1
            if out.status == OUT_HELD:
                held += 1
    failed = scanned - synced

    if outage_error is not None:
        state.consecutive_failures += 1
        state.outage_since = state.outage_since or now
        state.last_error = outage_error
        write_log(
            db,
            category=LogCategory.MES,
            level="ERROR",
            message=(f"{LOG_OUTAGE}({state.consecutive_failures}주기 연속) — 배치 중단: "
                     f"{outage_error}"),
            payload={"event": "outage", "consecutive": state.consecutive_failures,
                     "since": state.outage_since.isoformat(), "error": outage_error,
                     "status_code": outage_status, "mode": cfg.mode},
        )
    elif scanned and state.consecutive_failures:
        # 응답이 왔다(성공이든 행 거부든) — 상대가 살아났다.
        write_log(
            db,
            category=LogCategory.MES,
            message=(f"{LOG_RECOVERED}: 복구됨, 밀린 {backlog}건 "
                     f"(장애 {state.consecutive_failures}주기)"),
            payload={"event": "recovered", "backlog": backlog,
                     "consecutive": state.consecutive_failures,
                     "since": state.outage_since.isoformat() if state.outage_since else None,
                     "mode": cfg.mode},
        )
        state.consecutive_failures = 0
        state.outage_since = None
        state.last_error = None

    if cfg.is_table and cfg.consume_warn_s > 0:
        age = _oldest_unconsumed_age_s(db, now)
        if age is not None and age > cfg.consume_warn_s:
            write_log(
                db,
                category=LogCategory.MES,
                level="WARN",
                message=(f"{LOG_UNCONSUMED}: 스테이징한 지 {age:.0f}초가 지나도 MES 가 가져가지 않은 "
                         "건이 있다 — MES 폴러가 도는지 확인"),
                payload={"event": "unconsumed", "oldest_unconsumed_age_s": age},
            )

    if rows and outage_error is None:
        write_log(
            db,
            category=LogCategory.MES,
            message=(
                f"watchdog: scanned={scanned} synced={synced} failed={failed} "
                f"mode={cfg.mode}"
            ),
            payload={"scanned": scanned, "synced": synced, "failed": failed,
                     "rejected": rejected, "held": held, "mode": cfg.mode},
        )
    return WatchdogResult(scanned=scanned, synced=synced, failed=failed, rejected=rejected,
                          held=held, outage=outage_error is not None, error=outage_error)


def next_delay_s(cfg: MesConfig, state: WatchdogState) -> float:
    """다음 주기까지의 대기(초).

    정상이면 기본 주기(MES_WATCHDOG_INTERVAL_S). 상대 장애가 이어지면 지수로 늘린다
    (`backoff_delay`, 상한 MES_BACKOFF_MAX_S). 기본 주기보다 짧아지지는 않는다 — 죽은 상대를
    평소보다 자주 두드리지 않는다.
    """
    if state.consecutive_failures <= 0:
        return cfg.watchdog_interval_s
    return max(cfg.watchdog_interval_s, backoff_delay(cfg, state.consecutive_failures - 1))


def run_watchdog_forever(
    *,
    cfg: MesConfig | None = None,
    stop_event=None,
    max_cycles: int | None = None,
    sleep_fn=time.sleep,
    adapter: MesAdapter | None = None,
    state: WatchdogState | None = None,
    now_fn: Callable[[], datetime] = _utcnow,
) -> None:
    """주기적 워치독 루프. 백그라운드 스레드/프로세스에서 기동.

    - 정상일 때 cfg.watchdog_interval_s 마다 run_watchdog_once. 상대 장애가 이어지면 대기를
      지수로 늘리고(next_delay_s), 한 번 성공하면 기본 주기로 돌아온다.
    - stop_event(threading.Event 류)가 set 되면 종료.
    - max_cycles 지정 시 그 횟수만 돌고 종료(테스트/배치 용).
    각 주기마다 새 세션을 열고 닫아 장기 실행 누수를 막는다.
    adapter·state·now_fn 은 시험에서 주입한다(실제 sleep·시계 없이 검증).
    """
    cfg = cfg or get_mes_config()
    state = state if state is not None else WatchdogState()
    cycles = 0
    while True:
        if stop_event is not None and stop_event.is_set():
            break
        db = SessionLocal()
        try:
            run_watchdog_once(db, cfg=cfg, adapter=adapter, state=state, now_fn=now_fn)
        except Exception as exc:  # 루프는 죽지 않는다(연계 지속).
            try:
                db.rollback()
                write_log(
                    db,
                    category=LogCategory.MES,
                    level="ERROR",
                    message=f"watchdog 주기 오류: {exc}",
                )
            except Exception:
                pass
        finally:
            db.close()

        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        if stop_event is not None and stop_event.is_set():
            break
        sleep_fn(next_delay_s(cfg, state))
