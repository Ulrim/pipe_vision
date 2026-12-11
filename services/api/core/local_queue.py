"""검사결과 저장 실패 시 로컬 큐 백업·재시도 (CLAUDE.md §5 M7 DoD).

DB 트랜잭션 저장이 실패하면 검사결과 JSON 을 파일로 백업해 유실을 막고,
복구 시 큐를 재처리해 저장 성공률 100% 를 보장한다(데이터 저장 KPI).

2026-12-11 (결함 S-01): 재처리가 수동(`POST /inspection/retry-queue`)뿐이라, DB 디스크가 찼다 풀려도
백업한 검사결과가 사람이 누를 때까지 돌아오지 않았다 — 그동안 워커는 '저장됨'(201 queued)으로 알고,
KPI 는 빠진 검사를 세지 않아 저장률이 100% 로 나왔다. 이제

- API 프로세스 안에서 주기적으로(`AIVIS_LOCAL_QUEUE_RETRY_S`, 기본 30초) 다시 넣는다(`start_retry_loop`).
- 밀린 건수·가장 오래된 건의 나이·마지막 오류를 `status()` 로 낸다 → `/health`, `/system/status`, KPI.
- 마지막 저장 시도의 성패를 기억한다(`note_store`) → `/health` 의 `db_write`.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional

from aivis_types import InspectionResult

from core.config import get_settings

log = logging.getLogger("aivis.api.local_queue")

#: 읽을 수 없는 백업 파일에 붙이는 꼬리표. 지우지 않는다 — 사람이 열어 볼 수 있게 남긴다.
BAD_SUFFIX = ".bad"
#: 같은 실패를 sys_log 에 다시 남기는 최소 간격(초). 30초마다 같은 줄이 쌓이지 않게.
ERROR_LOG_REPEAT_S = 600.0
#: KPI 가 기간을 가리려고 여는 파일 수 상한. 넘는 것은 열지 않고 '그 기간 것'으로 센다(보수적).
PERIOD_SCAN_MAX = 2000

_DRAIN_LOCK = threading.Lock()   # 주기 재처리와 수동 재처리가 같은 파일을 동시에 넣지 않게
_STATE_LOCK = threading.Lock()
_STATE: dict = {
    "last_drain_at": None,       # 마지막 재처리 시각(UTC)
    "last_drained": 0,           # 그때 다시 넣은 건수
    "last_error": None,          # 마지막 재처리 실패 사유(성공하면 None)
    "last_error_logged_at": 0.0,
    "store_ok_at": None,         # 마지막 저장 성공 시각(UTC) — POST /inspection·재처리 공통
    "store_fail_at": None,       # 마지막 저장 실패 시각(UTC)
    "store_error": None,         # 그 사유
    "thread": None,
}


def _queue_dir() -> str:
    d = get_settings().local_queue_dir
    os.makedirs(d, exist_ok=True)
    return d


def backup(result: InspectionResult) -> str:
    """검사결과를 로컬 큐에 백업하고 파일 경로를 반환한다."""
    d = _queue_dir()
    ts = time.strftime("%Y%m%d-%H%M%S")
    fname = f"insp_{ts}_{uuid.uuid4().hex[:8]}.json"
    path = os.path.join(d, fname)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(result.model_dump_json())
    os.replace(tmp, path)  # 원자적 쓰기
    return path


def pending_files() -> list[str]:
    d = _queue_dir()
    return sorted(
        os.path.join(d, f)
        for f in os.listdir(d)
        if f.startswith("insp_") and f.endswith(".json")
    )


def bad_files() -> list[str]:
    """읽을 수 없어 따로 둔 백업 파일(`…json.bad`)."""
    d = _queue_dir()
    return sorted(
        os.path.join(d, f) for f in os.listdir(d)
        if f.startswith("insp_") and f.endswith(".json" + BAD_SUFFIX)
    )


def load(path: str) -> InspectionResult:
    with open(path, encoding="utf-8") as f:
        return InspectionResult.model_validate_json(f.read())


def _is_transient(exc: BaseException) -> bool:
    """DB 에 닿지 못했거나 쓸 수 없는 상태인가(그러면 나머지 파일도 실패한다 — 이번 회차를 멈춘다)."""
    try:
        from sqlalchemy.exc import InterfaceError, OperationalError
        from sqlalchemy.exc import TimeoutError as SaTimeout
    except Exception:  # pragma: no cover - sqlalchemy 는 항상 있다
        return isinstance(exc, OSError)
    return isinstance(exc, (OperationalError, InterfaceError, SaTimeout, OSError))


def note_store(ok: bool, error: Optional[BaseException | str] = None) -> None:
    """저장 시도 1회의 결과를 기억한다(`/health` 의 `db_write`). 실제 저장이 곧 쓰기 확인이다."""
    now = datetime.now(timezone.utc)
    with _STATE_LOCK:
        if ok:
            _STATE["store_ok_at"] = now
        else:
            _STATE["store_fail_at"] = now
            _STATE["store_error"] = _short(error)


def _short(error: Optional[BaseException | str]) -> Optional[str]:
    if error is None:
        return None
    text = error if isinstance(error, str) else f"{error.__class__.__name__}: {error}"
    return " ".join(text.split())[:300]


def drain(saver: Callable[[InspectionResult], None]) -> int:
    """백업된 검사결과를 saver 로 재저장 시도. 성공한 항목 수 반환.

    saver 는 DB 저장 함수(예외 발생 시 해당 파일은 큐에 유지).

    - DB 에 닿지 못하는 실패(잠김·디스크 가득·연결 끊김)면 이번 회차를 **멈춘다** — 나머지도 같은
      이유로 실패하고, 밀린 수천 건을 하나씩 두드리면 복구를 늦출 뿐이다.
    - 그 건만의 문제(기준정보에 없는 품목 등)면 그 파일은 두고 **다음 파일로 간다**(선두 막힘 없음).
      그 파일은 계속 밀린 건수에 잡히고 사유가 `status()["last_error"]` 에 남는다.
    - 읽을 수 없는 파일(깨진 JSON)은 `….json.bad` 로 이름만 바꿔 남긴다(지우지 않는다).
    """
    saved = 0
    last_error: Optional[str] = None
    with _DRAIN_LOCK:
        for path in pending_files():
            try:
                result = load(path)
            except FileNotFoundError:
                continue
            except Exception as exc:  # noqa: BLE001 - 깨진 파일
                last_error = f"읽을 수 없는 백업 파일 {os.path.basename(path)}: {_short(exc)}"
                log.error("로컬 큐: %s → %s 로 남겨 둔다", last_error, BAD_SUFFIX)
                try:
                    os.replace(path, path + BAD_SUFFIX)
                except OSError:
                    pass
                continue
            try:
                saver(result)
            except Exception as exc:  # noqa: BLE001
                # 재저장 실패: 파일 유지(다음 회차에 재처리).
                note_store(False, exc)
                last_error = _short(exc)
                if _is_transient(exc):
                    break
                continue
            note_store(True)
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            saved += 1
        with _STATE_LOCK:
            _STATE["last_drain_at"] = datetime.now(timezone.utc)
            _STATE["last_drained"] = saved
            _STATE["last_error"] = last_error
    return saved


def pending_count() -> int:
    return len(pending_files())


def _default_saver(result: InspectionResult) -> None:
    from core.inspection_service import save_inspection
    from db.base import SessionLocal
    from mes.config import get_mes_config

    db = SessionLocal()
    try:
        save_inspection(db, result, mes_mode=get_mes_config().mode)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def drain_to_db() -> dict:
    """밀린 백업을 DB 에 다시 넣는다(주기 재처리·수동 재처리 공통). 결과를 sys_log 에 남긴다."""
    before = pending_count()
    if before == 0:
        with _STATE_LOCK:
            _STATE["last_drain_at"] = datetime.now(timezone.utc)
            _STATE["last_drained"] = 0
            _STATE["last_error"] = None
        return {"drained": 0, "pending": 0, "error": None}
    drained = drain(_default_saver)
    pending = pending_count()
    with _STATE_LOCK:
        error = _STATE["last_error"]
        due = (time.monotonic() - float(_STATE["last_error_logged_at"] or 0.0)) >= ERROR_LOG_REPEAT_S
        if error and (due or drained):
            _STATE["last_error_logged_at"] = time.monotonic()
        log_error = bool(error) and (due or drained > 0)
    _log_result(drained, pending, error if log_error else None)
    return {"drained": drained, "pending": pending, "error": error}


def _log_result(drained: int, pending: int, error: Optional[str]) -> None:
    if not drained and not error:
        return
    try:
        from aivis_types import LogCategory
        from core.logging import write_log
        from db.base import SessionLocal

        db = SessionLocal()
        try:
            if drained:
                write_log(db, category=LogCategory.DB,
                          message=f"inspection.queue 재처리 {drained}건 저장(남은 {pending}건)",
                          payload={"drained": drained, "pending": pending})
            if error:
                write_log(db, category=LogCategory.ERROR, level="ERROR",
                          message=f"inspection.queue 재처리 실패 — 밀린 {pending}건: {error}",
                          payload={"pending": pending, "error": error})
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - DB 가 아직 안 써지면 로그도 안 써진다
        log.warning("로컬 큐 재처리 결과를 sys_log 에 남기지 못했다(drained=%s pending=%s error=%s): %s",
                    drained, pending, error, exc)


def status(now: Optional[datetime] = None) -> dict:
    """밀린 백업 현황 — `/health`·`/system/status` 가 그대로 쓴다. 파일 목록만 본다(DB 불필요)."""
    now = now or datetime.now(timezone.utc)
    oldest_age: Optional[float] = None
    try:
        files = pending_files()
        bad = len(bad_files())
        if files:
            oldest = min(os.path.getmtime(p) for p in files[:1] + files[-1:])
            oldest_age = max(0.0, round(now.timestamp() - oldest, 1))
        pending: Optional[int] = len(files)
    except OSError:
        pending, bad = None, 0
    with _STATE_LOCK:
        st = dict(_STATE)
    ok_at, fail_at = st["store_ok_at"], st["store_fail_at"]
    if fail_at is not None and (ok_at is None or fail_at > ok_at):
        db_write = "failing"
    elif ok_at is not None:
        db_write = "ok"
    else:
        db_write = "unknown"     # 기동 뒤 아직 저장 시도가 없었다
    th = st["thread"]
    return {
        "pending": pending,
        "bad": bad,
        "oldest_age_s": oldest_age,
        "last_drain_at": st["last_drain_at"],
        "last_drained": st["last_drained"],
        "last_error": st["last_error"] or (st["store_error"] if db_write == "failing" else None),
        "db_write": db_write,
        "retry_running": bool(th is not None and th.is_alive()),
    }


def count_in_period(start: datetime, end: datetime,
                    skip_lot: Optional[Callable[[str], bool]] = None) -> int:
    """밀린 백업 중 검사 시각이 [start, end) 인 건수(KPI 저장률의 분모에 더한다).

    파일을 열어 검사 시각을 본다. 열 수 없는 파일·상한(`PERIOD_SCAN_MAX`)을 넘는 파일은 그 기간
    것으로 센다 — 모르면 '저장 안 됨' 쪽으로(저장률을 부풀리지 않는다).
    """
    n = 0
    files = pending_files()
    for i, path in enumerate(files):
        if i >= PERIOD_SCAN_MAX:
            n += len(files) - i
            break
        try:
            r = load(path)
        except FileNotFoundError:
            continue
        except Exception:  # noqa: BLE001
            n += 1
            continue
        ts = r.inspected_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        s = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        e = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
        if not (s <= ts < e):
            continue
        if skip_lot is not None and skip_lot(r.lot):
            continue
        n += 1
    return n


# ---- 주기 재처리 스레드 ----------------------------------------------------------

def retry_interval_s() -> float:
    try:
        return float(os.getenv("AIVIS_LOCAL_QUEUE_RETRY_S", "30"))
    except ValueError:
        return 30.0


def start_retry_loop(interval_s: Optional[float] = None):
    """API 안에서 밀린 백업을 주기적으로 다시 넣는다. (스레드, 정지 이벤트) 또는 (None, None).

    `AIVIS_LOCAL_QUEUE_RETRY_S` ≤ 0 이면 돌지 않는다(시험·수동 운영).
    """
    interval = retry_interval_s() if interval_s is None else float(interval_s)
    if interval <= 0:
        return None, None
    stop = threading.Event()

    def _loop() -> None:
        while not stop.is_set():
            try:
                if pending_count():
                    drain_to_db()
            except Exception as exc:  # noqa: BLE001 - 스레드는 죽으면 안 된다
                log.exception("로컬 큐 재처리 예외: %s", exc)
            stop.wait(interval)

    th = threading.Thread(target=_loop, name="local-queue-retry", daemon=True)
    with _STATE_LOCK:
        _STATE["thread"] = th
    th.start()
    return th, stop


def stop_retry_loop(th, stop) -> None:
    if stop is not None:
        stop.set()
    if th is not None:
        th.join(timeout=5)
    with _STATE_LOCK:
        if _STATE["thread"] is th:
            _STATE["thread"] = None


def reset_state_for_tests() -> None:
    with _STATE_LOCK:
        th = _STATE["thread"]
        _STATE.update(last_drain_at=None, last_drained=0, last_error=None, last_error_logged_at=0.0,
                      store_ok_at=None, store_fail_at=None, store_error=None, thread=th)
