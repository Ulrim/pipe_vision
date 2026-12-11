"""연계율 증빙 출력 (2026-12-01, 완료보고서용 — docs/MES_INTERFACE.md §10).

기간 안의 검사 건수·스테이징·MES 수신·미연계·보류 건수와 두 기준의 연계율, 연계 방식,
상대 장애 구간을 **DB 에 있는 값 그대로** Markdown 과 CSV 로 낸다.

원칙:
- 수집용 LOT(TRAIN-…)·데모 건·가짜 전송 건은 따로 적고 합계에 섞지 않는다.
- 데이터가 없으면 0건으로 내고 연계율은 '산출 불가' 로 적는다(빈 값을 100% 로 내지 않는다).
- 접속 정보(주소·비밀번호)는 출력하지 않는다 — DB 종류만 적는다.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from aivis_types import LogCategory

from core.training import is_training_lot
from db.models import Inspection, MesQualityIf, SysLog
from mes.config import MesConfig, get_mes_config
from mes.watchdog import LOG_OUTAGE, LOG_RECOVERED, _as_utc

KST = timezone(timedelta(hours=9))

MODE_KO = {
    "table": "DB 인터페이스 테이블(mes_quality_if) — MES 가 폴링해 가져가며 consumed 로 표시",
    "rest": "REST — MES 응답으로 확인",
    "rest_fake": "가짜 전송(MES_REST_FAKE) — 인수 증빙 아님",
    "rest_unconfigured": "REST 주소 미설정 — 연계 보류",
}


@dataclass
class Outage:
    start: datetime
    end: Optional[datetime]      # None = 기간 끝까지 복구 기록 없음
    cycles: int                  # 연속 실패 주기 수
    backlog: Optional[int]       # 복구 시점에 밀려 있던 건수(복구 후 처리 대상)
    error: str = ""


@dataclass
class Evidence:
    date_from: date
    date_to: date
    generated_at: datetime
    mode: str
    rate_basis: str
    db_kind: str
    label: str
    total: int = 0            # 연계 대상 검사 건수(수집용·데모 제외)
    staged: int = 0           # 스테이징 행이 있는 건수
    synced: int = 0           # 연계 처리(mes_synced=true, 가짜 전송 제외)
    consumed: int = 0         # MES 수신 확인(consumed=true, 또는 정리된 행의 수신 사본)
    pruned: int = 0           # 그중 연계 행이 보관기한으로 정리된 건(검사 행의 수신 사본으로 셈)
    pending: int = 0          # 미연계(mes_synced=false)
    held: int = 0             # 그중 보류
    fake_sent: int = 0        # 가짜 전송으로 연계 표시된 건(합계 제외)
    training: int = 0         # 수집용 LOT(합계 제외)
    demo: int = 0             # 데모 건(합계 제외)
    demo_rule: str = ""
    outages: list[Outage] = field(default_factory=list)

    @property
    def synced_rate(self) -> Optional[float]:
        return round(self.synced / self.total * 100, 3) if self.total else None

    @property
    def consumed_rate(self) -> Optional[float]:
        return round(self.consumed / self.total * 100, 3) if self.total else None


def _bounds(d0: date, d1: date) -> tuple[datetime, datetime]:
    """KST 날짜(양끝 포함) → UTC 구간 [start, end)."""
    start = datetime.combine(d0, time.min, tzinfo=KST).astimezone(timezone.utc)
    end = datetime.combine(d1 + timedelta(days=1), time.min, tzinfo=KST).astimezone(timezone.utc)
    return start, end


def _is_demo(row, cam_prefixes: tuple[str, ...], lot_prefixes: tuple[str, ...]) -> bool:
    cam, lot = (row.cam_id or "").upper(), (row.lot or "").upper()
    return any(cam.startswith(p.upper()) for p in cam_prefixes if p) or any(
        lot.startswith(p.upper()) for p in lot_prefixes if p)


def _outages(db: Session, start: datetime, end: datetime) -> list[Outage]:
    """기간 안의 상대 장애 구간. 워치독이 남긴 sys_log(장애 1건/주기, 복구 1건)에서 읽는다."""
    logs = db.execute(
        select(SysLog.ts, SysLog.message, SysLog.payload)
        .where(
            SysLog.category == LogCategory.MES.value,
            SysLog.ts >= start, SysLog.ts < end,
            or_(SysLog.message.like(f"{LOG_OUTAGE}%"), SysLog.message.like(f"{LOG_RECOVERED}%")),
        )
        .order_by(SysLog.id.asc())
    ).all()
    out: list[Outage] = []
    cur: Optional[Outage] = None
    for ts, message, payload in logs:
        p = payload if isinstance(payload, dict) else {}
        ts = _as_utc(ts)
        if (message or "").startswith(LOG_OUTAGE):
            if cur is None:
                since = p.get("since")
                try:
                    began = datetime.fromisoformat(since) if since else ts
                except ValueError:
                    began = ts
                cur = Outage(start=_as_utc(began), end=None, cycles=0, backlog=None)
            cur.cycles = max(cur.cycles + 1, int(p.get("consecutive") or 0))
            cur.error = str(p.get("error") or message)[:200]
        else:
            if cur is None:  # 장애 시작이 기간 앞에 있었다
                since = p.get("since")
                try:
                    began = datetime.fromisoformat(since) if since else ts
                except ValueError:
                    began = ts
                cur = Outage(start=_as_utc(began), end=None, cycles=int(p.get("consecutive") or 0),
                             backlog=None)
            cur.end = ts
            cur.backlog = int(p["backlog"]) if p.get("backlog") is not None else None
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out


def collect(
    db: Session,
    d0: date,
    d1: date,
    *,
    cfg: MesConfig | None = None,
    label: str = "",
    demo_cam_prefixes: tuple[str, ...] = ("SIM",),
    demo_lot_prefixes: tuple[str, ...] = ("DEMO",),
    now: datetime | None = None,
) -> Evidence:
    cfg = cfg or get_mes_config()
    start, end = _bounds(d0, d1)
    ev = Evidence(
        date_from=d0, date_to=d1, generated_at=now or datetime.now(timezone.utc),
        mode=cfg.effective_mode, rate_basis=cfg.rate_basis,
        db_kind=db.get_bind().dialect.name, label=label,
        demo_rule=("cam_id 가 " + "/".join(p for p in demo_cam_prefixes if p) + " 로 시작하거나 "
                   "LOT 이 " + "/".join(p for p in demo_lot_prefixes if p) + " 로 시작"),
    )
    rows = db.execute(
        select(Inspection.id, Inspection.lot, Inspection.cam_id, Inspection.mes_synced,
               MesQualityIf.id, MesQualityIf.consumed, MesQualityIf.held,
               Inspection.mes_consumed_at)
        .outerjoin(MesQualityIf, MesQualityIf.inspection_id == Inspection.id)
        .where(Inspection.inspected_at >= start, Inspection.inspected_at < end)
    ).all()
    seen: set[int] = set()
    for r in rows:
        insp_id, lot, _cam, synced, staged_id, consumed, held, consumed_copy = r
        # 연계 행이 보관기한으로 정리된 검사(2026-12-11): 수신 시각 사본이 남아 있다 — 스테이징도
        # 수신도 '했던' 것으로 센다(정리 전후로 숫자가 달라지지 않는다).
        pruned = staged_id is None and consumed_copy is not None
        if pruned:
            consumed = True
        if insp_id in seen:   # 스테이징 행이 둘 이상이어도 검사 1건은 한 번만
            continue
        seen.add(insp_id)
        if is_training_lot(lot):
            ev.training += 1
            continue
        if _is_demo(r, demo_cam_prefixes, demo_lot_prefixes):
            ev.demo += 1
            continue
        ev.total += 1
        if pruned:
            ev.pruned += 1
        if staged_id is not None or pruned:
            ev.staged += 1
        if consumed:
            ev.consumed += 1
        if synced:
            # rest 계열: 실제 응답을 받은 건만 consumed 가 찍힌다. 연계 표시는 됐는데 수신
            # 확인이 없으면 가짜 전송으로 넘긴 건이다 — 연계 건수에 넣지 않는다.
            if cfg.is_rest and not consumed:
                ev.fake_sent += 1
            else:
                ev.synced += 1
        else:
            ev.pending += 1
            if held:
                ev.held += 1
    ev.outages = _outages(db, start, end)
    return ev


def _kst(ts: Optional[datetime]) -> str:
    return "-" if ts is None else ts.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")


def _pct(v: Optional[float]) -> str:
    return "산출 불가(검사 0건)" if v is None else f"{v:.3f}"


def metric_rows(ev: Evidence) -> list[tuple[str, str, str, str]]:
    """(구분, 항목, 값, 비고) — Markdown 표와 CSV 가 같은 줄을 쓴다."""
    judged = "수신 기준" if (ev.mode == "table" and ev.rate_basis == "consumed") else (
        "판정 제외(가짜 전송)" if ev.mode == "rest_fake" else "스테이징·전송 기준")
    return [
        ("기간", "시작일(KST)", ev.date_from.isoformat(), ""),
        ("기간", "종료일(KST)", ev.date_to.isoformat(), "양끝 포함"),
        ("기간", "생성 시각(KST)", _kst(ev.generated_at), ""),
        ("환경", "데이터 출처", ev.label or "-", f"DB 종류: {ev.db_kind}"),
        ("환경", "연계 방식", ev.mode, MODE_KO.get(ev.mode, "")),
        ("환경", "합격 판정 기준", judged, f"MES_RATE_BASIS={ev.rate_basis}"),
        ("건수", "전체 검사 건수", str(ev.total), "수집용 LOT·데모 건 제외"),
        ("건수", "스테이징 건수", str(ev.staged), "연계 테이블에 행이 있는 건"),
        ("건수", "연계 처리 건수", str(ev.synced), "mes_synced=true (가짜 전송 제외)"),
        ("건수", "MES 수신 확인 건수", str(ev.consumed), "consumed=true — MES 가 실제로 받음"),
        ("건수", "미연계 건수", str(ev.pending), "mes_synced=false (보류 포함)"),
        ("건수", "보류 건수", str(ev.held), "행 거부가 재시도 상한을 넘음"),
        ("연계율", "스테이징·전송 기준 (%)", _pct(ev.synced_rate), "연계 처리 ÷ 전체"),
        ("연계율", "MES 수신 기준 (%)", _pct(ev.consumed_rate), "MES 수신 확인 ÷ 전체"),
        ("합계 제외", "수집용 LOT 건수", str(ev.training), "TRAIN-… — 연계 대상이 아님"),
        ("합계 제외", "데모 건수", str(ev.demo), ev.demo_rule),
        ("합계 제외", "가짜 전송 건수", str(ev.fake_sent),
         "연계 표시는 됐지만 MES 수신 확인이 없음(rest 계열)"),
    ]


def to_markdown(ev: Evidence) -> str:
    lines = [
        "# MES 연계율 증빙",
        "",
        f"- 기간(KST): {ev.date_from} ~ {ev.date_to}",
        f"- 생성 시각(KST): {_kst(ev.generated_at)}",
        f"- 데이터 출처: {ev.label or '-'} (DB 종류: {ev.db_kind})",
        "",
    ]
    if ev.total == 0:
        lines += ["> **이 기간에 연계 대상 검사 건이 없다(0건).** 연계율은 산출할 수 없다 — "
                  "100% 로 읽지 말 것.", ""]
    if ev.mode == "rest_fake":
        lines += ["> **가짜 전송 구성이다.** 이 출력은 인수 증빙이 아니다.", ""]
    lines += ["| 구분 | 항목 | 값 | 비고 |", "|---|---|---|---|"]
    lines += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in metric_rows(ev)[3:]]
    lines += ["", "## 상대 장애 구간(연속 실패)", ""]
    if not ev.outages:
        lines += ["기간 중 상대 장애 기록 없음."]
    else:
        lines += ["| # | 시작(KST) | 종료(KST) | 연속 실패 주기 | 복구 후 처리 건수 | 오류 |",
                  "|---|---|---|---|---|---|"]
        for i, o in enumerate(ev.outages, 1):
            end = _kst(o.end) if o.end else "복구 기록 없음"
            backlog = "-" if o.backlog is None else str(o.backlog)
            err = o.error.replace("|", "/")
            lines.append(f"| {i} | {_kst(o.start)} | {end} | {o.cycles} | {backlog} | {err} |")
        lines += ["", "복구 후 처리 건수 = 복구 시점에 밀려 있던 미전송 건수(수집용 LOT 제외, 데모 건 포함)."]
    lines += [
        "",
        "## 산출 기준",
        "",
        "- 값은 모두 DB 에 저장된 행을 센 것이다(추정·보정 없음).",
        "- 스테이징·전송 기준: table 모드는 연계 테이블 적재, rest 모드는 MES 응답.",
        "- MES 수신 기준: MES 가 행을 가져가며 남긴 `consumed=true`.",
        "- 수집용 LOT·데모 건·가짜 전송 건은 위 건수와 연계율에 들어가지 않는다.",
        "",
    ]
    return "\n".join(lines)


def write(ev: Evidence, out: str | Path) -> tuple[Path, Path]:
    """`<out>.md` 와 `<out>.csv` 를 쓴다(out 에 확장자가 있으면 뗀다). 반환: (md, csv)."""
    base = Path(out)
    if base.suffix.lower() in (".md", ".csv"):
        base = base.with_suffix("")
    base.parent.mkdir(parents=True, exist_ok=True)
    md, cs = base.with_suffix(".md"), base.with_suffix(".csv")
    md.write_text(to_markdown(ev), encoding="utf-8")
    with cs.open("w", encoding="utf-8-sig", newline="") as f:   # 엑셀에서 한글이 깨지지 않게 BOM
        w = csv.writer(f)
        w.writerow(["구분", "항목", "값", "비고"])
        w.writerows(metric_rows(ev))
        for i, o in enumerate(ev.outages, 1):
            w.writerow(["장애 구간", f"{i} 시작(KST)", _kst(o.start), o.error])
            w.writerow(["장애 구간", f"{i} 종료(KST)", _kst(o.end) if o.end else "복구 기록 없음", ""])
            w.writerow(["장애 구간", f"{i} 연속 실패 주기", o.cycles, ""])
            w.writerow(["장애 구간", f"{i} 복구 후 처리 건수",
                        "-" if o.backlog is None else o.backlog, ""])
    return md, cs
