"""시스템 모니터링 라우터 (CLAUDE.md §5 M15, §4 런타임 토폴로지).

현장(라즈베리파이 단일 호스트)에서 **"지금 시스템이 정상인가"** 를 한 화면에
보여주기 위한 단일 엔드포인트다. 파이 터미널 모니터와 웹 대시보드 모니터링
페이지가 같은 응답을 소비한다.

설계 원칙 3가지:
1. **절대 500 을 내지 않는다.** 모니터가 죽으면 현장이 눈을 잃는다. 지표 수집·
   DB 조회는 모두 예외를 삼키고 해당 필드를 None/기본값으로 낮춘다.
2. **추가 의존성 없음.** psutil 같은 패키지를 파이에 넣지 않고 표준 라이브러리
   (/proc, /sys, os, shutil)만 읽는다. 파일이 없는 환경(맥/윈도우/컨테이너)에서는
   해당 지표가 None 이 된다.
3. **단일 산출원.** 처리속도 백분위는 리포트(core.report.proc_time_percentiles)와
   동일 함수를 재사용해 화면과 리포트 숫자가 어긋나지 않게 한다.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, time as dtime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from aivis_types import LogCategory, Role

from core import local_queue, updater
from core.config import get_settings
from core.heartbeat import all_beats as heartbeat_all_beats
from core.logging import write_log
from core.heartbeat import get as heartbeat_get
from core.training import is_training_lot, not_training
from core.heartbeat import last_seen as heartbeat_last_seen
from core.report import proc_time_percentiles
from core.security import CurrentUser, require_min_role
from db.base import get_db
from db.models import ActiveOrder, Inspection, ItemMaster, MesQualityIf, StationConfig, SysLog

router = APIRouter(prefix="/system", tags=["system"])

# ---- 지표 소스 경로(파이 기준). 없으면 해당 지표는 None. --------------------
CPU_TEMP_PATH = "/sys/class/thermal/thermal_zone0/temp"  # 밀리도(m°C)
MEMINFO_PATH = "/proc/meminfo"
# 라즈베리파이 저전압/스로틀 비트마스크. vcgencmd 대신 sysfs 를 읽는다
# (subprocess 호출은 모니터 응답을 붙잡을 수 있어 쓰지 않는다).
THROTTLED_PATH = "/sys/devices/platform/soc/soc:firmware/get_throttled"

# ---- 워커 생존 판정 임계 ---------------------------------------------------
# 워커는 매 검사 사이클마다 POST /inspection/status 하트비트를 보낸다
# (기본 사이클 AIVIS_WORKER_INTERVAL_MS=1500ms → 초당 0.67회).
# - UP  15s: 기본 사이클의 10회분이자 워커의 기준정보 핫리로드 주기
#   (AIVIS_ITEM_RELOAD_S=15s)와 같다. 한두 사이클이 늦어도(네트워크 순간 지연,
#   무거운 프레임) 정상으로 본다.
# - STALE 60s: 40 사이클. 아직 죽었다고 단정하긴 이르지만 명백히 비정상 →
#   현장에 "확인 필요" 신호를 준다.
# - 60s 초과: down(카메라 취득 블로킹/프로세스 사망/네트워크 단절).
WORKER_UP_MAX_S = 15.0
WORKER_STALE_MAX_S = 60.0

# ---- "오늘" 은 공장 시각(KST) 기준 ------------------------------------------
# 종전에는 UTC 0시였다 → 한국 오전 9시. 그러면 아침 8시에 보는 "오늘" 에 어제
# 오후·야간 실적이 섞인다. 한국은 서머타임이 없으므로 고정 +9 로 충분하다
# (tzdata 패키지를 파이에 따로 깔 필요가 없다).
KST = timezone(timedelta(hours=9))


def today_start(now: datetime) -> datetime:
    """now 가 속한 KST 날짜의 0시(UTC aware 로 반환 — DB 비교용)."""
    local = now.astimezone(KST)
    return datetime.combine(local.date(), dtime.min, tzinfo=KST).astimezone(timezone.utc)


# ---- 응답 스키마(라우터 내부 계약 — shared-types 미변경, BatchStatus 전례) --


class SystemMetrics(BaseModel):
    """호스트 자원 지표. 읽기 실패/미지원 환경이면 각 필드 None."""

    cpu_temp_c: Optional[float] = None  # CPU 온도(°C). 파이 외 환경 None
    cpu_percent: Optional[float] = None  # 1분 부하율 근사(%, 아래 주석 참조)
    load_1m: Optional[float] = None  # 1분 평균 부하
    mem_total_mb: Optional[float] = None
    mem_used_mb: Optional[float] = None
    mem_percent: Optional[float] = None
    disk_total_gb: Optional[float] = None
    disk_used_gb: Optional[float] = None
    disk_percent: Optional[float] = None
    throttled: Optional[bool] = None  # 파이 저전압/스로틀. 모르면 None


class WorkerStatus(BaseModel):
    """스테이션(카메라) 하나의 워커 상태."""

    cam_id: str
    state: str  # up|stale|down
    last_seen_s: Optional[float] = None
    stage: Optional[str] = None  # 그 스테이션이 지금 돌고 있는 검사 모드


class ServicesStatus(BaseModel):
    """의존 서비스 상태. db=up|down, worker=up|stale|down.

    `worker`/`worker_last_seen_s` 는 **가장 최근에 말한 스테이션** 기준(종전 호환).
    스테이션이 2대 이상이면 `workers` 를 봐야 한다 — 한 대가 죽어도 다른 대의
    하트비트 때문에 `worker` 는 up 으로 보일 수 있다(2026-10-08).
    """

    db: str
    worker: str
    worker_last_seen_s: Optional[float] = None  # null = 기동 후 하트비트 없음
    workers: list[WorkerStatus] = []


class WindowStats(BaseModel):
    """기간 집계. total=0 이면 ng_rate_pct=0.0(0 나눗셈 보호)."""

    total: int
    ng: int
    ng_rate_pct: float


class InspectionStats(BaseModel):
    """검사 라인 상태 요약."""

    last_hour: WindowStats
    today: WindowStats
    avg_proc_time_ms: Optional[float] = None  # 최근 1시간 표본. 없으면 None
    p95_proc_time_ms: Optional[float] = None  # 최근 1시간 표본. 없으면 None
    last_inspected_at: Optional[datetime] = None  # 검사 이력 없으면 None
    mes_pending: int  # mes_synced=false 누적 건수(연계 백로그)
    mes_held: int = 0  # 그중 보류(행 거부가 재시도 상한을 넘음, 2026-12-01) — 사람이 봐야 한다
    # ---- 2026-12-11 (결함 S-01): DB 에 넣지 못해 파일로 보관 중인 검사결과 ----
    #: 건수. 0 이 아니면 위 집계(검사 수·NG 수)에 **아직 안 들어간 검사가 있다**. 자동으로 다시 넣는다.
    store_pending: int = 0
    store_oldest_age_s: Optional[float] = None   # 가장 오래 밀린 건의 나이(초)
    store_last_error: Optional[str] = None       # 마지막으로 못 넣은 사유
    #: 마지막 저장 시도의 성패: ok | failing | unknown(기동 뒤 시도 없음)
    db_write: str = "unknown"


class MesLinkInfo(BaseModel):
    """MES 연계 요약(2026-12-11) — 화면이 '연동이 끊겼다' 를 로그 없이 보이게. 자세한 값은 GET /mes/status."""

    #: ok | pending | held | stalled | outage | watchdog_down | unconfigured | fake | unknown
    state: str = "unknown"
    message: str = ""               # 그 상태를 현장 말로 한 줄(그대로 띄운다)
    mode: str = ""                  # table | rest | rest_fake | rest_unconfigured
    pending: int = 0                # 미전송(mes_synced=false)
    held: int = 0                   # 보류
    unconsumed: int = 0             # 적재됐는데 MES 가 아직 안 가져간 건수(table)
    oldest_unconsumed_age_s: Optional[float] = None
    consecutive_failures: int = 0   # 상대 장애 연속 주기
    last_error: Optional[str] = None
    watchdog_running: Optional[bool] = None


class ActiveOrderInfo(BaseModel):
    """현재 검사 오더. 미설정 시 상위 필드가 통째로 null."""

    item_code: str
    lot: Optional[str] = None
    work_order: Optional[str] = None


class RecentError(BaseModel):
    """최근 오류 로그 1건."""

    ts: Optional[datetime] = None
    message: str


class SystemStatus(BaseModel):
    """GET /system/status 응답 전체."""

    ts: datetime
    system: SystemMetrics
    services: ServicesStatus
    inspection: InspectionStats
    active_order: Optional[ActiveOrderInfo] = None
    recent_errors: list[RecentError]
    #: 연속 NG 알람 임계값(AIVIS_CONSEC_NG_THRESHOLD, 2026-12-11). 오더가 없어도 나온다.
    consecutive_ng_threshold: Optional[int] = None
    #: MES 연계 요약(2026-12-11). DB 가 죽었으면 state="unknown".
    mes: MesLinkInfo = MesLinkInfo()


# ---- 시스템 지표 수집(표준 라이브러리만, 모든 읽기 try/except) --------------


def _read_text(path: str) -> str:
    """파일 텍스트 읽기. 실패 시 예외를 그대로 올린다(호출자가 None 처리)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _cpu_temp_c() -> Optional[float]:
    """CPU 온도(°C). sysfs 는 밀리도(m°C) 이므로 1000 으로 나눈다."""
    try:
        return round(int(_read_text(CPU_TEMP_PATH).strip()) / 1000.0, 1)
    except Exception:
        return None


def _load_1m() -> Optional[float]:
    """1분 평균 부하. os.getloadavg 미지원(윈도우) 시 None."""
    try:
        return round(float(os.getloadavg()[0]), 2)
    except Exception:
        return None


def _cpu_percent(load: Optional[float]) -> Optional[float]:
    """CPU 사용률 **근사값**(정확한 순간값 아님).

    psutil 없이 순간 CPU 사용률을 얻으려면 /proc/stat 을 두 번 읽는 사이에
    sleep 이 필요한데, 모니터 응답을 붙잡을 수 없으므로 쓰지 않는다. 대신
    `load_1m / CPU코어수 × 100` 으로 **최근 1분 부하율**을 백분율로 환산한다.
    (코어를 전부 쓰는 상태가 100%. 대기 프로세스가 쌓이면 100 을 넘을 수 있다.)
    """
    if load is None:
        return None
    try:
        cores = os.cpu_count()
        if not cores:
            return None
        return round(load / cores * 100.0, 1)
    except Exception:
        return None


def _memory() -> tuple[Optional[float], Optional[float], Optional[float]]:
    """(총 MB, 사용 MB, 사용률 %). /proc/meminfo 미지원 환경이면 (None,None,None).

    사용량 = MemTotal − MemAvailable (버퍼/캐시를 뺀 실사용 기준. free 명령의
    'available' 과 같은 정의로, 파이에서 실제 여유 메모리를 가장 잘 나타낸다).
    """
    try:
        values: dict[str, float] = {}
        for line in _read_text(MEMINFO_PATH).splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = float(rest.strip().split()[0])  # kB
            if len(values) == 2:
                break
        total_kb = values["MemTotal"]
        avail_kb = values["MemAvailable"]
        if total_kb <= 0:
            return None, None, None
        used_kb = max(0.0, total_kb - avail_kb)
        return (
            round(total_kb / 1024.0, 1),
            round(used_kb / 1024.0, 1),
            round(used_kb / total_kb * 100.0, 1),
        )
    except Exception:
        return None, None, None


def _disk() -> tuple[Optional[float], Optional[float], Optional[float]]:
    """(총 GB, 사용 GB, 사용률 %). 검사 이미지가 쌓이는 볼륨 기준.

    이미지 디렉터리(AIVIS_IMAGES_DIR)가 존재하면 그 마운트를, 없으면 루트(/)를
    본다. 현장에서 디스크가 차면 이미지 저장이 먼저 실패하므로(§M7) 이 볼륨이
    감시 대상이다.
    """
    try:
        images_dir = get_settings().images_dir
        path = images_dir if images_dir and os.path.isdir(images_dir) else "/"
        usage = shutil.disk_usage(path)
        gb = 1024.0 ** 3
        percent = (usage.used / usage.total * 100.0) if usage.total else 0.0
        return (
            round(usage.total / gb, 1),
            round(usage.used / gb, 1),
            round(percent, 1),
        )
    except Exception:
        return None, None, None


def _throttled() -> Optional[bool]:
    """라즈베리파이 저전압/스로틀 여부. 판단 불가 환경이면 None.

    sysfs 값은 비트마스크(0x0=정상). 0 이 아니면 저전압·주파수 제한이 발생했거나
    발생한 적이 있다는 뜻으로 True 로 본다(현장 전원 어댑터 불량의 대표 증상).
    파일이 없으면(파이가 아니거나 커널 노출 안 됨) 억지로 vcgencmd 를 부르지 않고
    None 을 돌려준다.
    """
    try:
        raw = _read_text(THROTTLED_PATH).strip()
        return int(raw, 16 if raw.lower().startswith("0x") else 10) != 0
    except Exception:
        return None


def _collect_system() -> SystemMetrics:
    """호스트 지표 수집. 어떤 실패도 밖으로 던지지 않는다."""
    load = _load_1m()
    mem_total, mem_used, mem_percent = _memory()
    disk_total, disk_used, disk_percent = _disk()
    return SystemMetrics(
        cpu_temp_c=_cpu_temp_c(),
        cpu_percent=_cpu_percent(load),
        load_1m=load,
        mem_total_mb=mem_total,
        mem_used_mb=mem_used,
        mem_percent=mem_percent,
        disk_total_gb=disk_total,
        disk_used_gb=disk_used,
        disk_percent=disk_percent,
        throttled=_throttled(),
    )


# ---- 워커 생존 --------------------------------------------------------------


def _worker_state(
    now: datetime, seen: Optional[datetime] = None, *, use_latest: bool = True
) -> tuple[str, Optional[float]]:
    """(worker 상태, 마지막 하트비트 경과 초). 하트비트 없으면 ("down", None).

    seen 을 주면 그 시각으로(스테이션별), 안 주면 가장 최근 하트비트로 판정한다.
    """
    if seen is None and use_latest:
        seen = heartbeat_last_seen()
    if seen is None:
        return "down", None
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    elapsed = max(0.0, (now - seen).total_seconds())
    if elapsed <= WORKER_UP_MAX_S:
        state = "up"
    elif elapsed <= WORKER_STALE_MAX_S:
        state = "stale"
    else:
        state = "down"
    return state, round(elapsed, 1)


def _workers(now: datetime) -> list[WorkerStatus]:
    """스테이션별 워커 상태(cam_id 순). 하트비트가 한 번도 없으면 빈 목록."""
    out: list[WorkerStatus] = []
    for b in heartbeat_all_beats():
        state, elapsed = _worker_state(now, b.seen, use_latest=False)
        out.append(WorkerStatus(cam_id=b.cam_id, state=state,
                                last_seen_s=elapsed, stage=b.stage))
    return out


# ---- 검사 통계 --------------------------------------------------------------


def _rate_pct(ng: int, total: int) -> float:
    """NG 비율(%). total 0 이면 0.0(0 나눗셈 보호)."""
    if total <= 0:
        return 0.0
    return round(ng / total * 100.0, 1)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """naive 값(sqlite 는 tz 를 저장하지 않는다)에 UTC 를 붙여 반환."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _window_stats(db: Session, since: datetime) -> WindowStats:
    """since 이후 (총 검사수, NG 수, NG율). 집계는 DB 에서 수행한다.

    전 테이블을 파이썬으로 끌어오면 100만 건 규모에서 모니터가 멈춘다. 기간
    필터(ix_insp_time)를 건 COUNT 두 개만 사용한다.
    """
    # COUNT(*) + SUM(CASE ...) 한 번의 스캔으로 총건수/NG건수를 함께 얻는다.
    # (FILTER 절 대신 CASE 를 쓰는 이유: 구버전 sqlite 를 포함해 모든 방언에서
    #  동일하게 동작한다 — 현장 파이의 개발용 sqlite 폴백까지 고려.)
    total, ng = db.execute(
        select(
            func.count(Inspection.id),
            func.sum(case((Inspection.final_verdict == "NG", 1), else_=0)),
        ).where(Inspection.inspected_at >= since)
    ).one()
    total = int(total or 0)
    ng = int(ng or 0)
    return WindowStats(total=total, ng=ng, ng_rate_pct=_rate_pct(ng, total))


def _inspection_stats(db: Session, now: datetime) -> InspectionStats:
    """검사 라인 요약(최근 1시간 / 오늘 0시(UTC) 이후 + 처리속도 + MES 백로그)."""
    hour_ago = now - timedelta(hours=1)

    # 처리속도: 최근 1시간 표본만, proc_time_ms 컬럼만 select(행 전체 로드 금지).
    # 백분위는 리포트와 동일한 core.report.proc_time_percentiles 를 재사용한다
    # (같은 숫자가 화면/리포트에서 달라지지 않도록 단일 산출원 유지).
    proc_values = [
        int(v)
        for (v,) in db.execute(
            select(Inspection.proc_time_ms).where(
                Inspection.inspected_at >= hour_ago,
                Inspection.proc_time_ms.is_not(None),
            )
        ).all()
        if v is not None
    ]
    pct = proc_time_percentiles(
        [SimpleNamespace(proc_time_ms=v) for v in proc_values]
    )
    avg = round(sum(proc_values) / len(proc_values), 1) if proc_values else None

    # 마지막 검사 시각: ix_insp_time 인덱스로 1행만 읽는다.
    last_at = db.execute(
        select(Inspection.inspected_at)
        .order_by(Inspection.inspected_at.desc())
        .limit(1)
    ).scalar()

    # MES 미연계 백로그(누적) — 0 이 아니면 워치독/연계 상태를 봐야 한다(§7.3).
    mes_pending = db.execute(
        select(func.count(Inspection.id)).where(
            Inspection.mes_synced.is_(False), not_training(Inspection.lot)
        )
    ).scalar()

    # 보류: MES 가 계속 거부해 자동 재시도를 멈춘 행. 0 이 아니면 GET /mes/status 로 사유를 본다.
    mes_held = db.execute(
        select(func.count(Inspection.id))
        .join(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(Inspection.mes_synced.is_(False), MesQualityIf.held.is_(True),
               not_training(Inspection.lot))
    ).scalar()

    return InspectionStats(
        last_hour=_window_stats(db, hour_ago),
        today=_window_stats(db, today_start(now)),
        avg_proc_time_ms=avg,
        p95_proc_time_ms=pct["p95"],
        last_inspected_at=_as_utc(last_at),
        mes_pending=int(mes_pending or 0),
        mes_held=int(mes_held or 0),
    )


def _empty_inspection_stats() -> InspectionStats:
    """DB 조회 실패 시 폴백(엔드포인트는 그래도 200 을 반환한다)."""
    zero = WindowStats(total=0, ng=0, ng_rate_pct=0.0)
    return InspectionStats(
        last_hour=zero,
        today=zero,
        avg_proc_time_ms=None,
        p95_proc_time_ms=None,
        last_inspected_at=None,
        mes_pending=0,
    )


def _active_order(db: Session) -> Optional[ActiveOrderInfo]:
    """현재 검사 오더(단일 행 id=1). 미설정이면 None."""
    row = db.get(ActiveOrder, 1)
    if not row:
        return None
    return ActiveOrderInfo(
        item_code=row.item_code, lot=row.lot, work_order=row.work_order
    )


def _mes_link(db: Session, now: datetime) -> MesLinkInfo:
    from mes.watchdog import get_linkage_status

    st = get_linkage_status(db, now=now)
    return MesLinkInfo(
        state=st.state, message=st.message, mode=st.effective_mode, pending=st.pending,
        held=st.held, unconsumed=st.unconsumed,
        oldest_unconsumed_age_s=st.oldest_unconsumed_age_s,
        consecutive_failures=st.consecutive_failures, last_error=st.last_error,
        watchdog_running=st.watchdog_running,
    )


def _recent_errors(db: Session, limit: int = 5) -> list[RecentError]:
    """sys_log 최근 오류 5건(최신순). category=error 또는 level=ERROR.

    같은 초에 여러 건이 적재되면 ts 만으로는 순서가 갈리지 않으므로 id 를
    보조 정렬키로 쓴다(적재 순서 = id 순서).
    """
    rows = db.execute(
        select(SysLog.ts, SysLog.message)
        .where(
            or_(
                SysLog.category == LogCategory.ERROR.value,
                SysLog.level == "ERROR",
            )
        )
        .order_by(SysLog.ts.desc(), SysLog.id.desc())
        .limit(limit)
    ).all()
    return [RecentError(ts=_as_utc(ts), message=msg or "") for ts, msg in rows]


# ---- 엔드포인트 ------------------------------------------------------------


@router.get("/status", response_model=SystemStatus)
def system_status(
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """현장 시스템 상태 한 눈에 보기 (파이 터미널 모니터 + 대시보드 공용).

    반환 블록:
    - `system`: 호스트 자원(CPU 온도/부하/메모리/디스크/스로틀). 표준 라이브러리로만
      읽으며, 파이가 아니거나 파일이 없으면 해당 필드는 **null**.
      `cpu_percent` 는 순간값이 아니라 `load_1m ÷ 코어수 × 100` 근사값이다.
    - `services`: `db`(up|down), `worker`(up|stale|down),
      `worker_last_seen_s`(마지막 하트비트 경과 초, 기동 후 미수신이면 null).
      임계는 WORKER_UP_MAX_S=15s / WORKER_STALE_MAX_S=60s (워커 기본 사이클 1.5s,
      기준정보 핫리로드 15s 기준).
    - `inspection`: 최근 1시간/오늘(KST 0시 이후) 검사·NG 수와 NG율(검사 0건이면 0.0),
      최근 1시간 처리속도 평균/p95(표본 없으면 null), 마지막 검사시각(null 가능),
      MES 미연계 누적 건수.
    - `active_order`: 현재 검사 오더. 미설정이면 **null**.
    - `recent_errors`: sys_log 오류 최근 5건(최신순). 없으면 빈 배열.

    이 엔드포인트는 어떤 이유로도 5xx 를 내지 않는다. DB 가 죽으면
    `services.db="down"` + 검사 통계 0/null 로 낮춰 응답한다(모니터가 함께
    죽으면 현장이 상태를 볼 수단을 잃는다).
    """
    now = datetime.now(timezone.utc)
    metrics = _collect_system()
    worker_state, worker_elapsed = _worker_state(now)

    db_state = "up"
    try:
        inspection = _inspection_stats(db, now)
    except Exception:
        db_state = "down"
        inspection = _empty_inspection_stats()

    try:
        active = _active_order(db) if db_state == "up" else None
    except Exception:
        db_state = "down"
        active = None

    try:
        errors = _recent_errors(db) if db_state == "up" else []
    except Exception:
        db_state = "down"
        errors = []

    # DB 에 넣지 못한 검사결과(파일 백업). DB 가 죽어 있어도 파일 목록은 읽힌다.
    # 밀린 게 있으면 recent_errors 맨 앞에 한 줄을 세운다 — DB 를 못 쓰는 동안은 sys_log 에도
    # 오류가 안 남아, 종전엔 '오류 없음' 으로 보였다(결함 S-01).
    try:
        lq = local_queue.status(now)
        inspection.store_pending = int(lq.get("pending") or 0)
        inspection.store_oldest_age_s = lq.get("oldest_age_s")
        inspection.store_last_error = lq.get("last_error")
        inspection.db_write = lq.get("db_write") or "unknown"
        if inspection.store_pending:
            why = f" 마지막 사유: {inspection.store_last_error}" if inspection.store_last_error else ""
            errors = [RecentError(ts=now, message=(
                f"DB 에 넣지 못한 검사결과 {inspection.store_pending}건을 파일로 보관 중입니다 — "
                f"자동으로 다시 넣습니다.{why}"))] + list(errors)[:4]
    except Exception:  # 상태 화면은 어떤 이유로도 죽지 않는다
        pass

    mes_info = MesLinkInfo(message="DB 에 닿지 않아 연계 상태를 알 수 없습니다.")
    if db_state == "up":
        try:
            mes_info = _mes_link(db, now)
        except Exception:  # 상태 화면은 어떤 이유로도 죽지 않는다
            try:
                db.rollback()
            except Exception:
                pass
            mes_info = MesLinkInfo(message="연계 상태를 읽지 못했습니다.")

    return SystemStatus(
        ts=now,
        system=metrics,
        services=ServicesStatus(
            db=db_state,
            worker=worker_state,
            worker_last_seen_s=worker_elapsed,
            workers=_workers(now),
        ),
        inspection=inspection,
        active_order=active,
        recent_errors=errors,
        mes=mes_info,
        consecutive_ng_threshold=get_settings().consec_ng_threshold,
    )


# ---- 실시간 현황: 파이 여러 대를 한 화면에 (2026-10-09) ----------------------
#
# 도입기업: "동시에 여러 개의 라즈베리파이 + 카메라가 작동한다. 이것을 웹페이지에서
# 확인하고 싶다." /system/status 는 한 호스트(API 가 도는 파이)의 상태와 라인 전체
# 합계라, 스테이션마다 "지금 무엇을 보고 있고 마지막 판정이 무엇인가" 는 없다.
# 이 엔드포인트가 스테이션 카드 한 장에 필요한 것을 한 번에 준다(대시보드 2초 폴링).


class StationWindow(BaseModel):
    total: int
    ng: int
    ng_rate_pct: float


class StationLimits(BaseModel):
    """NG 사유를 수치로 적기 위한 기준(그 행의 품목 기준정보)."""

    ref_length_mm: Optional[float] = None
    tol_plus_mm: Optional[float] = None
    tol_minus_mm: Optional[float] = None
    oil_threshold: Optional[float] = None
    discolor_threshold: Optional[float] = None
    scratch_threshold: Optional[float] = None
    expected_count: Optional[int] = None


class StationLatest(BaseModel):
    """그 스테이션의 마지막 검사 1건(다발이면 같은 사진의 튜브 중 대표 1행)."""

    id: int
    inspected_at: datetime
    lot: str
    item_code: Optional[str] = None
    inspection_stage: Optional[str] = None
    final_verdict: str
    defect_codes: list[str] = []
    meas_length_mm: Optional[float] = None
    deviation_mm: Optional[float] = None
    length_verdict: Optional[str] = None
    oil_score: Optional[float] = None
    discolor_score: Optional[float] = None
    scratch_score: Optional[float] = None
    review_flag: bool = False
    has_result_image: bool = False
    has_raw_image: bool = False
    #: 같은 프레임(같은 cam·시각)의 행 수와 그중 NG — 다발 N개를 한 번에 볼 때.
    frame_total: int = 1
    frame_ng: int = 0
    limits: Optional[StationLimits] = None


class StationHost(BaseModel):
    """그 파이 자신의 상태(하트비트). 구 워커이거나 하트비트가 없으면 null."""

    cpu_temp_c: Optional[float] = None
    cpu_percent: Optional[float] = None
    load_1m: Optional[float] = None
    mem_percent: Optional[float] = None
    disk_percent: Optional[float] = None
    disk_free_gb: Optional[float] = None
    throttled: Optional[bool] = None
    #: 제품 온도(길이 20°C 환산용 온도계, 2026-10-20). 온도계를 안 쓰면 None.
    product_temp_c: Optional[float] = None
    temp_source: Optional[str] = None
    #: 온도계를 쓰는데 값이 없을 때 사유(센서 빠짐 등) — 이때 길이는 환산되지 않는다.
    temp_error: Optional[str] = None
    #: 현장 NAS 사진 보관(AIVIS_ARCHIVE_DIR, 2026-10-21). 안 쓰면 None.
    nas_ok: Optional[bool] = None
    nas_pending: Optional[int] = None
    nas_dropped: Optional[int] = None
    nas_error: Optional[str] = None


class StationLive(BaseModel):
    cam_id: str
    state: str  # up|stale|down
    last_seen_s: Optional[float] = None
    #: 지금 모드. 하트비트 > 스테이션 설정 > 마지막 결과 순으로 채운다.
    stage: Optional[str] = None
    item_code: Optional[str] = None
    # 마지막 사이클(하트비트) — DB 를 거치지 않은 "지금".
    expected: Optional[int] = None
    detected: Optional[int] = None
    mismatch: Optional[bool] = None
    error: Optional[str] = None
    #: 오류 원문(예외 문자열, 2026-12-11). error 는 한국어 요약 — 화면은 error 를 띄우고 이것은 '자세히' 에.
    error_detail: Optional[str] = None
    proc_time_ms: Optional[int] = None
    #: 마지막 사이클 단계별 ms — grab(취득)·infer(판정)·save(이미지 저장)·
    #: total·per_ea(다발이면 1개당)·n·post(직전 결과 전송).
    timings: Optional[dict[str, int]] = None
    #: 센서 트리거 대기 중(제품 없음 — 촬영 안 함). 미검출과 다르다.
    waiting: bool = False
    #: 지금 LOT(하트비트, 없으면 마지막 결과)과 수집용 여부(TRAIN-… → KPI 제외).
    lot: Optional[str] = None
    training: bool = False
    #: 이 스테이션에 걸린 작업지시와 그 출처(2026-12-11): "station" = 이 스테이션만의 오더,
    #: "global" = 전역 오더. 오더가 없으면 둘 다 null. `order_lot` 은 오더의 LOT —
    #: `lot`(워커가 지금 찍는 LOT)과 다르면 워커가 아직 새 오더를 읽지 못한 것이다.
    work_order: Optional[str] = None
    order_lot: Optional[str] = None
    order_source: Optional[str] = None
    host: Optional[StationHost] = None
    last_hour: StationWindow
    today: StationWindow
    latest: Optional[StationLatest] = None


class StationsOut(BaseModel):
    ts: datetime
    stations: list[StationLive]


#: 하트비트가 없어도(API 재기동 직후) 최근에 결과를 낸 카메라는 목록에 남긴다 —
#: 죽은 파이가 화면에서 **사라지면** 아무도 모른다. "정지" 로 남아 있어야 한다.
STATION_RECENT_H = 24


def _f(v) -> Optional[float]:
    return None if v is None else float(v)


def _known_cams(db: Session, now: datetime) -> list[str]:
    cams = {b.cam_id for b in heartbeat_all_beats()}
    cams |= {c for (c,) in db.execute(select(StationConfig.cam_id)).all() if c}
    since = now - timedelta(hours=STATION_RECENT_H)
    until = now + timedelta(minutes=10)  # 시계가 약간 앞선 파이 허용, 미래 행은 제외
    cams |= {
        c
        for (c,) in db.execute(
            select(Inspection.cam_id)
            .where(Inspection.inspected_at >= since, Inspection.inspected_at <= until)
            .distinct()
        ).all()
        if c
    }
    return sorted(cams)


def _windows_by_cam(db: Session, since: datetime) -> dict[str, StationWindow]:
    rows = db.execute(
        select(
            Inspection.cam_id,
            func.count(Inspection.id),
            func.sum(case((Inspection.final_verdict == "NG", 1), else_=0)),
        )
        .where(Inspection.inspected_at >= since)
        .group_by(Inspection.cam_id)
    ).all()
    out: dict[str, StationWindow] = {}
    for cam, total, ng in rows:
        total, ng = int(total or 0), int(ng or 0)
        out[cam] = StationWindow(total=total, ng=ng, ng_rate_pct=_rate_pct(ng, total))
    return out


def _station_order(station: Optional[StationConfig], global_order: Optional[ActiveOrder]) -> dict:
    """그 스테이션에 걸린 오더(스테이션 오더 > 전역). routers/master._active_out 과 같은 규칙."""
    if station is not None and station.item_code:
        return {"work_order": station.work_order, "order_lot": station.lot,
                "order_source": "station"}
    if global_order is not None:
        return {"work_order": global_order.work_order, "order_lot": global_order.lot,
                "order_source": "global"}
    return {}


def _latest_for(db: Session, cam_id: str, now: datetime) -> Optional[StationLatest]:
    until = now + timedelta(minutes=10)
    row = db.execute(
        select(Inspection)
        .where(Inspection.cam_id == cam_id, Inspection.inspected_at <= until)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(1)
    ).scalar()
    if row is None:
        return None
    # 같은 프레임(다발 N개) — 대표 행은 NG 가 있으면 NG 를 보여준다(그게 봐야 할 것).
    frame_rows = db.execute(
        select(Inspection)
        .where(Inspection.cam_id == cam_id, Inspection.inspected_at == row.inspected_at)
        .order_by(Inspection.tube_index)
    ).scalars().all() or [row]
    ng_rows = [r for r in frame_rows if r.final_verdict == "NG"]
    rep_row = ng_rows[0] if ng_rows else row
    item = db.get(ItemMaster, rep_row.item_code) if rep_row.item_code else None
    limits = (
        StationLimits(
            ref_length_mm=_f(item.ref_length_mm),
            tol_plus_mm=_f(item.tol_plus_mm),
            tol_minus_mm=_f(item.tol_minus_mm),
            oil_threshold=_f(item.oil_threshold),
            discolor_threshold=_f(item.discolor_threshold),
            scratch_threshold=_f(item.scratch_threshold),
            expected_count=item.expected_count,
        )
        if item
        else None
    )
    return StationLatest(
        id=rep_row.id,
        inspected_at=_as_utc(rep_row.inspected_at),
        lot=rep_row.lot,
        item_code=rep_row.item_code,
        inspection_stage=rep_row.inspection_stage,
        final_verdict=rep_row.final_verdict,
        defect_codes=list(rep_row.defect_codes or []),
        meas_length_mm=_f(rep_row.meas_length_mm),
        deviation_mm=_f(rep_row.deviation_mm),
        length_verdict=rep_row.length_verdict,
        oil_score=_f(rep_row.oil_score),
        discolor_score=_f(rep_row.discolor_score),
        scratch_score=_f(rep_row.scratch_score),
        review_flag=bool(rep_row.review_flag),
        has_result_image=bool(rep_row.result_image_path),
        has_raw_image=bool(rep_row.raw_image_path),
        frame_total=len(frame_rows),
        frame_ng=len(ng_rows),
        limits=limits,
    )


@router.get("/stations", response_model=StationsOut)
def system_stations(
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """스테이션(카메라)별 실시간 현황 — 대시보드 '실시간 현황' 화면용.

    스테이션 = 하트비트를 보낸 카메라 ∪ 스테이션 설정이 있는 카메라 ∪ 최근 24시간
    결과를 낸 카메라. 하트비트가 끊긴 파이도 "정지" 로 남는다(사라지지 않는다).

    각 스테이션: 생존 상태·경과초, 지금 모드, 마지막 사이클(검출/기준/오류/처리ms),
    그 파이의 온도·CPU·메모리·디스크·전원, 최근 1시간/오늘(KST) 판정 수·NG,
    마지막 검사 1건(NG 사유를 수치로 적을 기준 포함).

    DB 가 죽어도 200 — 하트비트로 아는 것만 채운다(모니터가 함께 죽지 않게).
    """
    now = datetime.now(timezone.utc)
    zero = StationWindow(total=0, ng=0, ng_rate_pct=0.0)
    try:
        cams = _known_cams(db, now)
        hour = _windows_by_cam(db, now - timedelta(hours=1))
        today = _windows_by_cam(db, today_start(now))
        station_rows = {c.cam_id: c for c in db.execute(select(StationConfig)).scalars().all()}
        configs = {cam: c.inspection_stage for cam, c in station_rows.items()}
        global_order = db.get(ActiveOrder, 1)
        db_ok = True
    except Exception:
        cams = sorted({b.cam_id for b in heartbeat_all_beats()})
        hour, today, configs, db_ok = {}, {}, {}, False
        station_rows, global_order = {}, None

    out: list[StationLive] = []
    for cam in cams:
        beat = heartbeat_get(cam)
        state, elapsed = _worker_state(now, beat.seen if beat else None, use_latest=False)
        latest = None
        if db_ok:
            try:
                latest = _latest_for(db, cam, now)
            except Exception:
                latest = None
        cycle = beat.cycle if beat else {}
        stage = (
            (beat.stage if beat else None)
            or configs.get(cam)
            or (latest.inspection_stage if latest else None)
        )
        out.append(
            StationLive(
                cam_id=cam,
                state=state,
                last_seen_s=elapsed,
                stage=stage,
                item_code=cycle.get("item_code") or (latest.item_code if latest else None),
                expected=cycle.get("expected"),
                detected=cycle.get("detected"),
                mismatch=cycle.get("mismatch"),
                error=cycle.get("error"),
                error_detail=cycle.get("error_detail"),
                proc_time_ms=cycle.get("proc_time_ms"),
                timings=cycle.get("timings"),
                waiting=bool(cycle.get("waiting", False)),
                lot=(cycle.get("lot") or (latest.lot if latest else None)),
                training=is_training_lot(cycle.get("lot") or (latest.lot if latest else None)),
                **_station_order(station_rows.get(cam), global_order),
                host=StationHost(**beat.host) if beat and beat.host else None,
                last_hour=hour.get(cam, zero),
                today=today.get(cam, zero),
                latest=latest,
            )
        )
    return StationsOut(ts=now, stations=out)


# ---- 프로그램 자체 업데이트 (현장 사용자용) --------------------------------
#
# 현장 담당자는 개발자가 아니다. 터미널에서 `git pull` 을 치게 할 수 없으므로
# 관리자 대시보드의 버튼 하나로 업데이트가 끝나야 한다. 아래 두 엔드포인트가
# 그 화면을 뒷받침한다(실행 로직·안전 규칙은 core/updater.py 참조).
#
# 권한: **관리자 전용**. 업데이트는 검사를 잠시 멈추고 서비스를 재시작하므로
# 작업자·품질관리자가 교대 중에 누를 수 있으면 안 된다.


class UpdateVersion(BaseModel):
    """현재 설치본 정보. 사용자에게 커밋 해시는 의미가 없어 날짜·설명을 함께 준다."""

    available: bool          # 자동 업데이트 가능한 설치 형태인가(git 체크아웃)
    # 업데이트 후 프로그램이 **스스로 재시작**할 수 있는가(부팅 자동시작 등록됨).
    # false 면 파일만 갱신되고 실행 중인 프로그램은 이전 버전 그대로다 —
    # 비개발자는 알아챌 수 없으므로 화면이 반드시 이 사실을 알려야 한다.
    restart_supported: bool = False
    commit: Optional[str] = None
    date: Optional[str] = None
    subject: Optional[str] = None
    branch: Optional[str] = None


class UpdateRemote(BaseModel):
    """원격 최신본 확인 결과."""

    reachable: bool          # 인터넷/저장소에 닿았는가
    behind: Optional[int] = None      # 몇 개 버전 뒤처졌나(0이면 최신)
    latest_date: Optional[str] = None
    latest_subject: Optional[str] = None
    error: Optional[str] = None


class UpdateProgress(BaseModel):
    """업데이트 진행 상태(화면이 폴링해서 그대로 표시)."""

    state: str               # idle | running | success | failed
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    exit_code: Optional[int] = None
    log_tail: list[str] = []


class UpdateAuto(BaseModel):
    """자동 업데이트(매일 새벽 타이머) 상태 — scripts/aivis-autoupdate.sh 가 남긴 기록."""

    installed: bool          # 타이머가 설치돼 있는가(없으면 화면이 설치 방법을 안내)
    enabled: bool
    locked_off: bool = False  # 환경변수(AIVIS_AUTO_UPDATE=off)로 꺼 둠 — 화면에서 못 켠다
    schedule: Optional[str] = None
    last_run_at: Optional[float] = None
    result: Optional[str] = None     # updated | up_to_date | skipped | rolled_back | failed
    message: Optional[str] = None
    last_applied_at: Optional[float] = None


class UpdateAutoIn(BaseModel):
    enabled: bool


class UpdateInfo(BaseModel):
    current: UpdateVersion
    progress: UpdateProgress
    auto: Optional[UpdateAuto] = None


class UpdateStartResult(BaseModel):
    started: bool
    message: str


@router.get("/update", response_model=UpdateInfo)
def get_update_info(
    _user: CurrentUser = Depends(require_min_role(Role.ADMIN)),
):
    """현재 버전 + 업데이트 진행 상태. (네트워크를 쓰지 않아 빠르다.)

    화면은 업데이트 중 이 엔드포인트를 폴링해 진행 로그를 보여준다. 업데이트가
    서비스를 재시작하면 API 가 잠깐 끊기는데, 상태를 파일에 두므로 재시작 뒤에도
    결과(성공/실패)를 그대로 읽을 수 있다.
    """
    return UpdateInfo(
        current=UpdateVersion(
            **updater.current_version(),
            restart_supported=updater.restart_supported(),
        ),
        progress=UpdateProgress(**updater.get_state().as_dict()),
        auto=UpdateAuto(**updater.auto_status()),
    )


@router.put("/update/auto", response_model=UpdateAuto)
def set_update_auto(
    body: UpdateAutoIn,
    user: CurrentUser = Depends(require_min_role(Role.ADMIN)),
    db: Session = Depends(get_db),
):
    """자동 업데이트 켜기·끄기(관리자). 끄면 매일 새벽 확인을 건너뛴다 — 수동 업데이트는 그대로.

    검사 중에는 스스로 건너뛰고 실패하면 되돌리므로 기본은 켜 두는 것이다. 중요한 납품 직전처럼
    당분간 버전을 고정하고 싶을 때 끈다. 누가 언제 바꿨는지 로그에 남긴다.
    """
    out = updater.set_auto_enabled(body.enabled)
    write_log(db, level="INFO", category=LogCategory.USER,
              message=f"자동 업데이트 {'켬' if body.enabled else '끔'}",
              payload={"by": user.username, "enabled": body.enabled})
    return UpdateAuto(**out)


@router.post("/update/check", response_model=UpdateRemote)
def check_update(
    _user: CurrentUser = Depends(require_min_role(Role.ADMIN)),
):
    """새 버전이 있는지 확인만 한다(원격 조회, 설치본은 건드리지 않음).

    POST 인 이유: 네트워크를 쓰는 부수효과가 있어 캐시/프리페치 대상이 되면
    곤란하다. 인터넷이 없는 현장에서는 reachable=false 로 조용히 알려준다.
    """
    return UpdateRemote(**updater.check_remote())


@router.post("/update/start", response_model=UpdateStartResult)
def start_update(
    _user: CurrentUser = Depends(require_min_role(Role.ADMIN)),
):
    """업데이트 실행(분리 프로세스). 즉시 반환하고 진행은 GET /system/update 로 본다.

    실행 대상은 저장소의 고정 스크립트 하나이며 사용자 입력이 명령줄에 섞이지
    않는다(임의 명령 실행 불가). 완료 후 서비스가 자동 재시작된다.
    """
    ok, message = updater.start_update(restart=True)
    return UpdateStartResult(started=ok, message=message)
