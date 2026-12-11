"""AIVIS 검사결과 수신 (docs/MES_INTERFACE.md §2·§3).

두 길이 있고 둘 다 같은 upsert 로 모인다.

1. **테이블 폴링(기본)** — AIVIS DB 의 `mes_quality_if` 에서 `consumed=false` 를
   읽어 MES 품질이력에 적재하고, **적재가 커밋된 뒤에** `consumed=true` 로 표시한다.
   이 표시가 AIVIS KPI 의 'MES 수신 확인' 이다 — 자기 테이블 적재율이 아니라
   상대가 실제로 가져갔다는 증거(2026-10-10 점검 지적).
2. **REST 수신** — AIVIS 가 `MES_MODE=rest` 일 때 `POST /intake/quality` 로 보낸다.

같은 멱등키가 다시 오면 **갱신**한다(무시하지 않는다). AIVIS 는 재확인 결과가
바뀌면 그 행을 `consumed=false` 로 되돌리거나(테이블) 다시 보낸다(REST) — 그 값으로
생산실적의 양품 수량이 바뀌기 때문이다.

인터페이스 테이블은 **반영(reflection)** 으로 읽는다. AIVIS 를 먼저 올린 현장(예전
컬럼만 있는 테이블)에서도 있는 컬럼만 읽고 동작한다.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import MetaData, Table, and_, false, func, or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from mes_app.models import IntakeRun, Process, QualityRecord, WoOperation, WorkOrder

log = logging.getLogger("mes.intake")

#: 다시 받으면 바뀔 수 있는 값(재확인·작업지시 보정). 멱등키 구성값은 바뀌지 않는다.
MUTABLE = (
    "final_verdict", "defect_codes", "manual_verdict", "work_order",
    "count_detected", "count_expected", "meas_length_mm", "deviation_mm",
    "inspection_stage", "tube_index", "item_code", "inspection_id",
)
_FIELDS = (
    "idem_key", "inspection_id", "lot", "work_order", "item_code", "cam_id",
    "inspection_stage", "tube_index", "inspected_at", "final_verdict", "defect_codes",
    "meas_length_mm", "deviation_mm", "manual_verdict", "count_detected", "count_expected",
)
#: 수신 기록 보관 개수(오래된 것부터 지운다).
_KEEP_RUNS = 500
#: 내용이 잘못돼 받지 못한 인터페이스 행을 다시 읽어 보기까지의 간격(초). 그동안은 건너뛴다.
REJECT_RETRY_S = 600.0
#: 밀린 것이 많을 때 주기를 기다리지 않고 이어서 가져오는 최대 횟수(한 번의 기동에서).
DRAIN_MAX_BATCHES = 200

#: 그 행의 **내용** 때문에 난 오류(다시 읽어도 같다). 잠김·연결 끊김 같은 일시 오류와 가른다.
CONTENT_ERRORS = (ValueError, DataError, IntegrityError)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Any) -> Any:
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts)
    if isinstance(ts, datetime) and ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts


def _num(v: Any) -> Optional[float]:
    return None if v is None else float(v)


def _codes(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):  # 드라이버가 JSON 을 문자열로 줄 때
        import json

        try:
            v = json.loads(v)
        except ValueError:
            v = [c for c in v.strip("{}").split(",") if c]
    return [str(c) for c in v]


def normalize(data: dict[str, Any]) -> dict[str, Any]:
    """인터페이스 행/REST 본문 → 품질이력 필드. 없는 키는 None."""
    out = {k: data.get(k) for k in _FIELDS}
    out["inspected_at"] = _aware(out["inspected_at"])
    out["defect_codes"] = _codes(out["defect_codes"])
    out["meas_length_mm"] = _num(out["meas_length_mm"])
    out["deviation_mm"] = _num(out["deviation_mm"])
    for k in ("final_verdict", "manual_verdict"):
        if out[k] is not None:
            out[k] = str(getattr(out[k], "value", out[k])).upper()
    return out


def upsert_record(db: Session, data: dict[str, Any], *, source: str) -> str:
    """품질이력 1건 upsert → 'stored' | 'updated' | 'duplicate'.

    REST 와 폴링이 같은 키를 동시에 넣는 경우(UNIQUE 충돌)는 세이브포인트로 되돌리고
    갱신으로 다시 처리한다.
    """
    rec = normalize(data)
    if not rec["idem_key"] or not rec["lot"] or rec["inspected_at"] is None:
        raise ValueError("idem_key·lot·inspected_at 은 필수다")
    for attempt in (1, 2):
        existing = db.execute(
            select(QualityRecord).where(QualityRecord.idem_key == rec["idem_key"])
        ).scalar_one_or_none()
        if existing is None:
            try:
                with db.begin_nested():
                    db.add(QualityRecord(**rec, source=source))
                return "stored"
            except IntegrityError:
                if attempt == 2:
                    raise
                continue
        changed = False
        for k in MUTABLE:
            new = rec.get(k)
            if new is None and k not in ("manual_verdict", "work_order"):
                continue  # 예전 AIVIS 가 안 보내는 값으로 덮어쓰지 않는다
            if getattr(existing, k) != new:
                setattr(existing, k, new)
                changed = True
        if changed:
            existing.updated_at = _utcnow()
            return "updated"
        return "duplicate"
    return "duplicate"  # pragma: no cover


def autostart_work_orders(db: Session, records: Iterable[dict[str, Any]]) -> int:
    """검사결과가 처음 들어온 작업지시를 PLANNED → RUNNING 으로(시작 시각 = 첫 검사).

    그 작업지시의 **검사 공정**(auto_from_inspection)이 대기 중이면 함께 진행 중으로 바꾼다
    (2026-12-02) — 검사기가 찍기 시작했으면 검사 공정은 이미 돌고 있는 것이다. 작업자가 화면에서
    [시작] 을 따로 누르지 않아도 된다. 완료는 사람이 한다(수량이 다 찼는지는 사람이 본다).
    """
    first: dict[tuple[str, Optional[str]], datetime] = {}
    for r in records:
        key = (r["lot"], r.get("work_order"))
        ts = _aware(r["inspected_at"])
        if key not in first or ts < first[key]:
            first[key] = ts
    if not first:
        return 0
    auto_codes = {p.code for p in db.execute(
        select(Process).where(Process.auto_from_inspection.is_(True))
    ).scalars()}
    started = 0
    for (lot, wo_no), ts in first.items():
        conds = [WorkOrder.lot == lot]
        if wo_no:
            conds.append(WorkOrder.wo_no == wo_no)
        for wo in db.execute(
            select(WorkOrder).where(or_(*conds), WorkOrder.status.in_(("PLANNED", "RUNNING")))
        ).scalars():
            if wo.status == "PLANNED":
                wo.status = "RUNNING"
                wo.started_at = ts
                started += 1
            if not auto_codes:
                continue
            for op in db.execute(
                select(WoOperation).where(
                    WoOperation.wo_id == wo.id, WoOperation.status == "PENDING",
                    WoOperation.process_code.in_(auto_codes),
                )
            ).scalars():
                op.status, op.started_at = "RUNNING", ts
                op.worker = op.worker or "검사기"
    return started


def _record_run(db: Session, source: str, received: int, updated: int,
                error: Optional[str]) -> None:
    db.add(IntakeRun(ts=_utcnow(), source=source, received=received, updated=updated,
                     error=error))
    old = db.execute(
        select(IntakeRun.id).order_by(IntakeRun.id.desc()).offset(_KEEP_RUNS)
    ).scalars().all()
    if old:
        db.query(IntakeRun).filter(IntakeRun.id.in_(old)).delete(synchronize_session=False)


# ---- 테이블 폴링 ------------------------------------------------------------------

@dataclass
class PollResult:
    scanned: int = 0
    stored: int = 0
    updated: int = 0
    duplicate: int = 0
    marked: int = 0
    error: Optional[str] = None
    errors: list[str] = field(default_factory=list)
    #: 내용이 잘못돼 이번에 받지 못한 행 수(그 행만 건너뛴다, 2026-12-11).
    rejected: int = 0

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("scanned", "stored", "updated", "duplicate", "marked", "error", "rejected")}


class InterfaceReader:
    """AIVIS `mes_quality_if` 반영(reflection) 캐시 + 폴링."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._table: Optional[Table] = None
        #: 내용이 잘못돼 건너뛰는 행: id → (그때의 updated_at, 다시 읽어 볼 시각, 사유).
        #: AIVIS 가 그 행을 고치면(updated_at 변경) 바로 다시 읽는다.
        self._rejected: dict[int, tuple[Any, datetime, str]] = {}

    def table(self) -> Table:
        if self._table is None:
            self._table = Table("mes_quality_if", MetaData(), autoload_with=self.engine)
        return self._table

    def reset(self) -> None:
        self._table = None

    def rejected_count(self) -> int:
        return len(self._rejected)

    def rejected_reason(self) -> Optional[str]:
        """가장 최근에 건너뛴 행의 사유(화면용)."""
        if not self._rejected:
            return None
        rid = max(self._rejected)
        return f"id={rid}: {self._rejected[rid][2]}"

    def pending_count(self) -> int:
        t = self.table()
        with self.engine.connect() as conn:
            return int(conn.execute(
                select(func.count()).select_from(t).where(t.c.consumed == false())
            ).scalar() or 0)

    def poll_once(self, db: Session, *, batch: int = 500) -> PollResult:
        res = PollResult()
        try:
            t = self.table()
        except SQLAlchemyError as exc:
            res.error = f"인터페이스 테이블을 열 수 없다: {exc.__class__.__name__}: {exc}"
            return res
        cols = t.c
        now = _utcnow()
        # 건너뛰는 행 중 다시 읽어 볼 때가 된 것은 풀어 준다.
        for rid in [k for k, v in self._rejected.items() if v[1] <= now]:
            del self._rejected[rid]
        try:
            q = select(t).where(cols.consumed == false())
            if self._rejected:
                q = q.where(cols.id.not_in(list(self._rejected)))
            with self.engine.connect() as conn:
                rows = [dict(r) for r in conn.execute(q.order_by(cols.id).limit(batch)).mappings()]
                if self._rejected and "updated_at" in cols:
                    # AIVIS 가 고친 행은 바로 다시 읽는다(다음 회차).
                    for rid, upd in conn.execute(
                        select(cols.id, cols.updated_at).where(cols.id.in_(list(self._rejected)))
                    ).all():
                        if upd != self._rejected[rid][0]:
                            del self._rejected[rid]
        except SQLAlchemyError as exc:
            self.reset()  # 스키마가 바뀌었을 수 있다 — 다음 회차에 다시 반영
            res.error = f"인터페이스 조회 실패: {exc.__class__.__name__}: {exc}"
            return res
        res.scanned = len(rows)
        if not rows:
            return res

        # 1) MES 적재 — 한 트랜잭션(Postgres). sqlite 는 upsert_record 의 세이브포인트가 행마다
        #    확정된다 — 중간에 실패해도 같은 멱등키로 다시 읽혀 'duplicate' 로 끝나므로 결과는 같다.
        first_pass: dict[Any, str] = {}
        try:
            for r in rows:
                status = upsert_record(db, r, source="table")
                first_pass[r.get("id")] = status
                setattr(res, status, getattr(res, status) + 1)
            autostart_work_orders(db, rows)
            db.commit()
        except CONTENT_ERRORS as exc:
            # 어느 한 행의 내용이 잘못됐다. 종전엔 배치 전체를 되돌리고 같은 500건을 영원히 다시
            # 읽었다 — 잘못된 행 하나가 그 뒤의 모든 검사결과를 막았다(선두 막힘, 2026-12-11).
            # 한 행씩 다시 넣어 잘못된 행만 건너뛴다(그 행은 consumed=false 로 남는다 — 지우지 않는다).
            db.rollback()
            rows = self._store_one_by_one(db, rows, res, first_error=exc, first_pass=first_pass)
            if not rows:
                return res
        except SQLAlchemyError as exc:
            db.rollback()
            res.error = f"MES 적재 실패(인터페이스는 그대로 둔다): {exc}"
            return res

        # 2) 적재가 커밋된 뒤에만 '가져갔음' 표시. 읽은 뒤 AIVIS 가 그 행을 고쳤으면
        #    (재확인 → updated_at 변경) 표시하지 않는다 — 다음 회차에 새 값으로 다시 읽는다.
        now = _utcnow()
        values: dict[str, Any] = {"consumed": True}
        if "consumed_at" in cols:
            values["consumed_at"] = now
        try:
            with self.engine.begin() as conn:
                if "updated_at" in cols:
                    for r in rows:
                        cond = [cols.id == r["id"], cols.consumed == false()]
                        u = r.get("updated_at")
                        cond.append(cols.updated_at.is_(None) if u is None else cols.updated_at == u)
                        res.marked += conn.execute(
                            update(t).where(and_(*cond)).values(**values)
                        ).rowcount or 0
                else:
                    res.marked = conn.execute(
                        update(t).where(cols.id.in_([r["id"] for r in rows]),
                                        cols.consumed == false()).values(**values)
                    ).rowcount or 0
        except SQLAlchemyError as exc:
            # MES 에는 이미 들어갔다. 다음 회차에 같은 키로 다시 읽혀 'duplicate' 로 끝난다.
            res.error = f"consumed 표시 실패(다음 회차에 재시도): {exc}"
        return res

    def _store_one_by_one(self, db: Session, rows: list[dict], res: PollResult,
                          *, first_error: Exception,
                          first_pass: Optional[dict[Any, str]] = None) -> list[dict]:
        """배치를 한 행씩 다시 넣는다. 받은 행 목록을 돌려준다(받지 못한 행은 건너뛰기 목록에).

        first_pass: 되돌리기 전에 각 행이 낸 결과. sqlite(pysqlite)는 세이브포인트를 풀 때 바깥
        트랜잭션 없이 확정해 버려, 되돌린 뒤에도 앞의 행이 남아 있을 수 있다 — 그러면 여기서는
        'duplicate' 로 보인다. 건수는 처음 결과(stored·updated)로 센다.
        """
        res.stored = res.updated = res.duplicate = 0
        stored_rows: list[dict] = []
        retry_at = _utcnow().timestamp() + REJECT_RETRY_S
        for r in rows:
            try:
                status = upsert_record(db, r, source="table")
                autostart_work_orders(db, [r])
                db.commit()
            except CONTENT_ERRORS as exc:
                db.rollback()
                res.rejected += 1
                why = _reason(exc)
                res.errors.append(f"id={r.get('id')}: {why}")
                self._rejected[r["id"]] = (
                    r.get("updated_at"), datetime.fromtimestamp(retry_at, timezone.utc), why)
                continue
            except SQLAlchemyError as exc:
                # 일시 오류(잠김·연결) — 여기서 멈춘다. 지금까지 받은 것만 표시하고 나머지는 다음 회차.
                db.rollback()
                res.error = f"MES 적재 실패(인터페이스는 그대로 둔다): {exc}"
                break
            if status == "duplicate" and first_pass:
                status = first_pass.get(r.get("id"), status)
            setattr(res, status, getattr(res, status) + 1)
            stored_rows.append(r)
        if res.rejected and res.error is None:
            res.error = (f"받지 못한 행 {res.rejected}건(내용 오류 — 그 행만 건너뛰고 "
                         f"{int(REJECT_RETRY_S // 60)}분 뒤 다시 읽는다): {res.errors[0]}")
        if res.rejected:
            log.error("MES 수신: 내용이 잘못된 인터페이스 행 %d건을 건너뛴다(첫 오류: %s) — %s",
                      res.rejected, _reason(first_error), "; ".join(res.errors[:5]))
        return stored_rows


def _reason(exc: Exception) -> str:
    return f"{exc.__class__.__name__}: {exc}"[:300]


class Poller:
    """백그라운드 폴링 스레드. 상태는 연계 현황 화면이 읽는다."""

    def __init__(self, reader: InterfaceReader, session_factory, *, interval_s: float,
                 batch: int) -> None:
        self.reader = reader
        self.session_factory = session_factory
        self.interval_s = max(1.0, interval_s)
        self.batch = batch
        self.last_poll_at: Optional[datetime] = None
        self.last_result: Optional[PollResult] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def run_once(self) -> PollResult:
        with self._lock:  # 수동 '지금 가져오기' 와 주기 실행이 겹치지 않게
            db = self.session_factory()
            try:
                res = self.reader.poll_once(db, batch=self.batch)
                if res.scanned or res.error:
                    _record_run(db, "table", res.stored, res.updated, res.error)
                    db.commit()
            finally:
                db.close()
            self.last_poll_at = _utcnow()
            self.last_result = res
            if res.error:
                log.warning("MES 수신: %s", res.error)
            return res

    def drain(self, max_batches: int = DRAIN_MAX_BATCHES) -> int:
        """밀린 것이 없어질 때까지 이어서 가져온다. 돈 횟수를 돌려준다.

        MES 가 몇 시간 꺼졌다 켜지면 수만 건이 밀려 있다. 종전엔 한 번에 `batch`(500)건을 가져오고
        주기(10초)를 기다렸다 — 10만 건이면 30분 넘게 걸렸다. 배치가 꽉 차서 왔으면(더 있다는 뜻)
        기다리지 않고 바로 다음 배치를 읽는다(2026-12-11). 오류가 나면 멈추고 주기를 기다린다.
        """
        n = 0
        while n < max_batches and not self._stop.is_set():
            res = self.run_once()
            n += 1
            if res.error or res.scanned < self.batch:
                break
        return n

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.drain()
            except Exception as exc:  # noqa: BLE001 - 스레드는 죽으면 안 된다
                log.exception("MES 폴링 예외: %s", exc)
            self._stop.wait(self.interval_s)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="mes-intake", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def record_rest_run(db: Session, status: str, error: Optional[str] = None) -> None:
    _record_run(db, "rest", 1 if status == "stored" else 0,
                1 if status == "updated" else 0, error)
