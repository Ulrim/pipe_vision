"""KPI 산출 라우터 (CLAUDE.md §1.1, §5 M12, §7.4).

산출식은 §1.1 을 그대로 구현한다(임의 변형 금지):
- 공정불량률(ppm)        = (공정 중 불량수량 ÷ 총 검사수량) × 1,000,000
- 검사불량률(%)          = (오검수량 + 미검수량) ÷ 총 검사수량 × 100
- 자동검사율(%)          = AI 자동판정 완료수량 ÷ 총 검사대상수량 × 100
- 데이터 저장&MES 연계율(%) = 정상 저장·연계 건수 ÷ 전체 검사 건수 × 100
- 출하유출불량률(ppm)    = 출하 후 발견된 부적합 ÷ 총 출하수량 × 1,000,000
  (계약 성과지표. 공정불량률과 분자·분모가 모두 달라 환산 불가. 출하 후 정보라
   시스템이 알 수 없으므로 kpi_manual 수기 입력이 있어야 산출된다.)

목표치(인수 기준)는 core/report.kpi_targets() 한 곳에만 둔다. 리포트(PDF/XLSX)와
대시보드 게이지가 서로 다른 목표로 합격을 찍으면 인수 심사에서 숫자가 어긋난다.
GET /kpi/targets 가 그 단일 출처를 화면에 내려준다.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from aivis_types import KpiManual, KpiSummary, Role

from core import local_queue
from core import report as report_gen
from core.security import CurrentUser, require_min_role
from db.base import get_db
from db.models import Inspection, KpiManual as KpiManualRow, MesQualityIf
from mes.config import get_mes_config
from core.training import is_training_lot

router = APIRouter(prefix="/kpi", tags=["kpi"])


def _month_bounds(period: str) -> tuple[datetime, datetime]:
    """'YYYY-MM' -> [월초, 다음달초) 경계(UTC, tz-aware)."""
    try:
        year, month = (int(x) for x in period.split("-")[:2])
        start = datetime(year, month, 1, tzinfo=timezone.utc)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="period 형식은 YYYY-MM")
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    return start, end


def _rate(numer: int, denom: int, factor: float) -> float:
    """분모 0 보호. denom==0 이면 0.0."""
    if denom <= 0:
        return 0.0
    return (numer / denom) * factor


def _current_period() -> str:
    """당월 'YYYY-MM' (UTC)."""
    now = datetime.now(timezone.utc)
    return f"{now.year:04d}-{now.month:02d}"


#: 수신 건수를 셀 때 한 번에 읽는 검사 id 구간 폭.
_CONSUMED_ID_WINDOW = 50_000


def count_consumed(db: Session, rows: list[Inspection]) -> int:
    """rows 중 **MES 가 받은 것**(수신 확인)의 수.

    받은 것 = 연계 행이 있고 consumed=true, 또는 연계 행이 보관기한으로 정리됐고 검사 행에 수신 시각
    사본(mes_consumed_at)이 남아 있다. 연계 행이 있으면 그것이 우선이다 — 재확인으로 되돌린 행
    (consumed=false)은 사본이 있어도 '아직 안 받음' 이다.

    2026-12-11: 종전엔 id 500개씩 `inspection_id IN (…)` 을 던졌는데 색인이 없어 묶음마다 연계 표
    전체를 훑었다(한 달 30만 건 = 600번 → 27초). id 구간으로 한 번씩 읽는다(색인 ix_mesif_inspection).
    """
    if not rows:
        return 0
    wanted = {r.id for r in rows}
    lo, hi = min(wanted), max(wanted)
    staged: dict[int, bool] = {}
    start = lo
    while start <= hi:
        end = start + _CONSUMED_ID_WINDOW
        for iid, consumed in db.execute(
            select(MesQualityIf.inspection_id, MesQualityIf.consumed).where(
                MesQualityIf.inspection_id >= start, MesQualityIf.inspection_id < end)
        ).all():
            if iid in wanted:
                # 검사 1건은 한 번만 센다(연계 행은 검사당 하나다 — ensure_staged).
                staged[iid] = bool(consumed) or staged.get(iid, False)
        start = end
    n = sum(1 for v in staged.values() if v)
    n += sum(1 for r in rows if r.id not in staged and r.mes_consumed_at is not None)
    return n


def _compute_summary(period: str, db: Session) -> tuple[KpiSummary, list[Inspection]]:
    """§1.1 산출식으로 월별 KPI 요약 + 대상 inspection 행을 함께 반환.

    KpiSummary 응답 엔드포인트와 리포트 생성기가 공유하는 단일 산출 경로
    (산출식 일관성 보장)."""
    start, end = _month_bounds(period)
    base = select(Inspection).where(
        Inspection.inspected_at >= start, Inspection.inspected_at < end
    )
    fetched = list(db.execute(base).scalars().all())
    # 수집용 LOT(TRAIN-…): 결함 시료를 일부러 섞어 찍은 학습 데이터다. KPI 에
    # 넣으면 공정불량률이 망가진다 — 전부 뺀다(저장·연계율 분모 포함, 2026-10-11).
    all_rows = [r for r in fetched if not is_training_lot(r.lot)]
    excluded_training_count = len(fetched) - len(all_rows)

    # 개수 확인(CRATE_COUNT) 행은 **제품 1개가 아니라 크레이트 1판** 이다
    # (2026-10-08, 2대 구성). 제품 단위 지표(공정불량률·자동검사율·검사불량률)에
    # 섞으면 분모는 1판=1개로 깎이고 분자는 '개수 불일치' 가 제품 불량으로
    # 잡힌다. 그래서 제품 지표는 개수 행을 빼고 센다. 저장·MES 연계율은
    # "적재된 모든 건" 이 대상이므로 전체 행으로 센다.
    rows = [r for r in all_rows if r.inspection_stage != "CRATE_COUNT"]

    total_inspected = len(rows)  # 총 검사수량(제품)

    # 공정 중 불량수량 = final_verdict == 'NG'
    defect_count = sum(1 for r in rows if r.final_verdict == "NG")
    process_defect_ppm = _rate(defect_count, total_inspected, 1_000_000.0)

    # 자동검사율: AI 자동판정 완료수량(final_verdict 존재) ÷ 총 검사대상수량
    auto_inspected = sum(1 for r in rows if r.final_verdict)
    auto_inspection_rate_pct = _rate(auto_inspected, total_inspected, 100.0)

    # 검사불량률: (오검 + 미검) ÷ 총 검사수량 × 100   (§1.1 산출식 그대로)
    #
    # 정의(2026-10-10 점검 보완 — 종전 정의가 틀렸다):
    #  - 오검(과검출) = AI 가 NG 라 했는데 사람이 다시 보니 OK
    #  - 미검(놓친 불량) = AI 가 OK 라 했는데 사람이 다시 보니 NG
    # 종전에는 "재확인 대상인데 아직 안 본 건" 을 미검으로 셌고, 진짜 미검(AI 가
    # 통과시킨 불량)은 오검에 섞여 있었다. 안 본 건은 이제 '재확인 대기' 로 따로
    # 센다 — 그것은 판정 오류가 아니라 처리 지연이다.
    #
    # 미검을 알려면 AI 가 OK 라 한 것도 사람이 일부 다시 봐야 한다(표본 감사).
    # 작업자 화면에서 아무 결과나 눌러 재확인을 입력하면 된다. 표본이 0 이면
    # 미검은 0 으로 나오지만 '없다' 가 아니라 '모른다' 다 — audited_count 를 같이 낸다.
    def _mv(r) -> str | None:
        v = r.manual_verdict
        return None if v is None else str(getattr(v, "value", v)).upper()

    misjudge_count = sum(1 for r in rows if r.final_verdict == "NG" and _mv(r) == "OK")
    miss_count = sum(1 for r in rows if r.final_verdict == "OK" and _mv(r) == "NG")
    pending_review_count = sum(1 for r in rows if r.review_flag and _mv(r) is None)
    audited_count = sum(1 for r in rows if _mv(r) is not None)
    inspection_defect_rate_pct = _rate(
        misjudge_count + miss_count, total_inspected, 100.0
    )

    # 데이터 저장&MES 연계율: 정상 저장·연계 건수 ÷ 전체 검사 건수(개수 행 포함)
    #  - 저장 건수 = DB 에 적재된 행
    #  - 연계 건수 = mes_synced True
    stored_count = len(all_rows)
    mes_synced_count = sum(1 for r in all_rows if r.mes_synced)
    # 전체 검사 건수 = DB 에 적재된 행 + **DB 에 넣지 못해 파일로 보관 중인 건**(결함 S-01, 2026-12-11).
    # 종전엔 분모가 '저장된 행' 뿐이라, 저장에 실패한 검사는 분모에서도 빠져 저장·연계율이 100% 로
    # 나왔다. 검사는 했는데 아직 저장되지 않은 건은 '전체 검사 건수' 에 들어가야 한다(§1.2 지표 4).
    # 자동 재처리로 DB 에 들어가면 0 으로 돌아간다. 수집용 LOT 은 다른 지표와 같이 뺀다.
    try:
        store_pending_count = local_queue.count_in_period(start, end, skip_lot=is_training_lot)
    except Exception:  # noqa: BLE001 - 큐 폴더를 못 읽어도 KPI 는 낸다(0 으로 두지 않고 알 수 없음)
        store_pending_count = None
    all_count = stored_count + int(store_pending_count or 0)
    storage_mes_rate_pct = _rate(mes_synced_count, all_count, 100.0)
    # 무엇으로 '연계' 를 셌는지 같이 낸다(점검: "연계율 100% 는 자기 테이블 적재율").
    #  table: mes_synced = 스테이징 적재. MES 가 실제로 가져갔는지는 consumed 로만 안다.
    #  rest : mes_synced = 실제 MES 응답. rest_fake 면 가짜 — 판정에서 뺀다.
    _mes_cfg = get_mes_config()
    mes_mode = _mes_cfg.effective_mode
    mes_consumed_count = count_consumed(db, all_rows)

    # 수신 기준 연계율(2026-12-01): 스테이징 적재만으로는 MES 가 받았는지 모른다 — MES 폴러가
    # 죽어도 위 값은 100% 다. 합격 판정 기준은 MES_RATE_BASIS(기본 consumed):
    #  table → 수신(consumed) 기준, rest → 실제 응답(mes_synced) 기준, rest_fake → 판정 제외.
    mes_consumed_rate_pct = _rate(mes_consumed_count, all_count, 100.0)
    mes_rate_basis = "consumed" if (_mes_cfg.is_table and _mes_cfg.rate_basis == "consumed") else "synced"

    proc_times = [r.proc_time_ms for r in rows if r.proc_time_ms is not None]
    avg_proc_time_ms = (sum(proc_times) / len(proc_times)) if proc_times else None

    # 수기 KPI(있으면 함께 노출): 해당 월 1일 키.
    manual = db.get(KpiManualRow, datetime(start.year, start.month, 1))
    # Claim 연 누계: 목표가 "건/년" 이라 월값으로는 판정할 수 없다. 해당 연도
    # 1월~이번 달 입력값의 합. 한 달도 입력이 없으면 None(0 이 아니다).
    ytd_rows = db.execute(
        select(KpiManualRow.claim_count).where(
            KpiManualRow.period >= datetime(start.year, 1, 1),
            KpiManualRow.period <= datetime(start.year, start.month, 1),
            KpiManualRow.claim_count.is_not(None),
        )
    ).all()
    claim_count_ytd = sum(int(c) for (c,) in ytd_rows) if ytd_rows else None

    # 출하유출불량률(ppm) — **계약 성과지표**. 공정불량률과 다른 지표다.
    #   공정불량률 = 공정 중 걸러낸 불량 ÷ 총 검사수량   (시스템이 자동 산출)
    #   출하유출불량률 = 출하 후 발견된 부적합 ÷ 총 출하수량 (수기 입력 필요)
    # 검사에서 걸러낸 불량은 고객에게 가지 않으므로 두 값은 같아질 수 없다.
    # 수기 입력이 없으면 None — 0 으로 채우면 "유출 없음"으로 오독된다.
    shipped_qty = manual.shipped_qty if manual else None
    leak_defect_qty = manual.leak_defect_qty if manual else None
    shipment_leak_ppm: float | None = None
    if shipped_qty and leak_defect_qty is not None:
        shipment_leak_ppm = round(
            _rate(leak_defect_qty, shipped_qty, 1_000_000.0), 3
        )

    summary = KpiSummary(
        period=f"{start.year:04d}-{start.month:02d}",
        total_inspected=total_inspected,
        defect_count=defect_count,
        process_defect_ppm=round(process_defect_ppm, 3),
        auto_inspected=auto_inspected,
        auto_inspection_rate_pct=round(auto_inspection_rate_pct, 3),
        misjudge_count=misjudge_count,
        miss_count=miss_count,
        inspection_defect_rate_pct=round(inspection_defect_rate_pct, 3),
        stored_count=stored_count,
        mes_synced_count=mes_synced_count,
        storage_mes_rate_pct=round(storage_mes_rate_pct, 3),
        avg_proc_time_ms=(round(avg_proc_time_ms, 2) if avg_proc_time_ms is not None else None),
        claim_count=manual.claim_count if manual else None,
        workload_index=(float(manual.workload_index) if manual and manual.workload_index is not None else None),
        lead_time_days=(float(manual.lead_time_days) if manual and manual.lead_time_days is not None else None),
        shipped_qty=shipped_qty,
        leak_defect_qty=leak_defect_qty,
        shipment_leak_ppm=shipment_leak_ppm,
        pending_review_count=pending_review_count,
        audited_count=audited_count,
        misjudge_rate_pct=round(_rate(misjudge_count, total_inspected, 100.0), 3),
        miss_rate_pct=round(_rate(miss_count, total_inspected, 100.0), 3),
        mes_mode=mes_mode,
        mes_consumed_count=int(mes_consumed_count),
        mes_consumed_rate_pct=round(mes_consumed_rate_pct, 3),
        mes_rate_basis=mes_rate_basis,
        claim_count_ytd=claim_count_ytd,
        excluded_training_count=excluded_training_count,
        store_pending_count=store_pending_count,
    )
    return summary, rows


@router.get("/targets")
def kpi_targets(
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """인수 기준 목표치 목록 — 리포트와 대시보드의 **단일 출처**.

    대시보드가 목표값을 자체 상수로 들고 있으면 env 로 목표를 바꿨을 때
    화면과 리포트가 어긋난다. 그래서 화면도 이 API 를 통해 같은 값을 쓴다.
    """
    out = []
    for key, ko, latin, target_text, rule in report_gen.kpi_targets():
        op, bound = rule.split(":")
        out.append({
            "key": key,
            "label": ko,
            "label_en": latin,
            "target_text": target_text,
            "target_value": float(bound),
            # lte = 낮을수록 좋음(불량률), gte = 높을수록 좋음(달성률)
            "direction": "lower" if op == "lte" else "higher",
            # 구축 전 기준값(전후 비교). 구축 전 수치가 없는 지표는 null.
            "baseline_value": report_gen.kpi_baseline(key),
            # 목표 출처: plan(사업계획서·개발지침) | contract(협약 성과지표)
            "profile": report_gen.kpi_profile(),
        })
    return out


@router.get("/summary", response_model=KpiSummary)
def kpi_summary(
    period: str = Query(..., description="대상 월 YYYY-MM"),
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """월별 KPI 자동 산출 (§1.1). 로그인 필요(operator+)."""
    summary, _rows = _compute_summary(period, db)
    return summary


@router.post("/manual", response_model=KpiManual, status_code=status.HTTP_200_OK)
def upsert_kpi_manual(
    body: KpiManual,
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """작업공수/리드타임/Claim 등 비자동 KPI 입력(월 단위 upsert).

    **보낸 항목만 바꾼다**(2026-10-14). MES 가 리드타임·Claim·출하수량·유출 부적합을
    반영할 때 작업공수·비고를 지우면 안 되기 때문이다. 값을 지우려면 그 항목을
    null 로 보낸다(키를 빼면 그대로 둔다). KPI 입력 화면은 모든 항목을 보낸다.
    """
    # period 를 월 1일로 정규화.
    key = datetime(body.period.year, body.period.month, 1)
    row = db.get(KpiManualRow, key)
    if not row:
        row = KpiManualRow(period=key)
        db.add(row)
    for field in ("claim_count", "workload_index", "lead_time_days", "shipped_qty",
                  "leak_defect_qty", "note"):
        if field in body.model_fields_set:
            setattr(row, field, getattr(body, field))
    db.commit()
    return KpiManual(
        period=date(key.year, key.month, 1),
        claim_count=row.claim_count,
        workload_index=(float(row.workload_index) if row.workload_index is not None else None),
        lead_time_days=(float(row.lead_time_days) if row.lead_time_days is not None else None),
        shipped_qty=row.shipped_qty,
        leak_defect_qty=row.leak_defect_qty,
        note=row.note,
    )


@router.get("/report/preview")
def kpi_report_preview(
    period: str | None = Query(None, description="대상 월 YYYY-MM (미지정 시 당월)"),
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.OPERATOR)),
):
    """월간 리포트 **미리보기 데이터**(JSON) — 내려받기 전 화면 확인용 (M12).

    PDF/XLSX 와 **완전히 동일한 집계 함수**(report.evaluate_targets /
    proc_time_percentiles / aggregate_defects / aggregate_daily)를 사용한다.
    화면과 파일이 서로 다른 계산을 하면 인수 심사에서 숫자가 어긋나므로,
    단일 산출원을 강제하기 위해 별도 계산을 두지 않는다.

    daily 의 ppm 은 일자별 공정불량률(불량÷검사×1e6)로 추세 차트용이다.
    """
    period = period or _current_period()
    summary, rows = _compute_summary(period, db)

    targets = [
        {
            "key": key,
            "label": ko,
            "label_en": latin,
            "target": target_text,
            "baseline": report_gen.baseline_text(key),
            "actual": report_gen.target_actual_text(key, summary, rows),
            "achieved": passed,  # True/False/None(판정보류)
        }
        for key, ko, latin, target_text, passed in report_gen.evaluate_targets(
            summary, rows
        )
    ]
    defects = [
        {"code": code, "label": report_gen.defect_label(code), "count": n}
        for code, n in report_gen.aggregate_defects(rows)
    ]
    daily = [
        {
            "date": day,
            "inspected": inspected,
            "defects": defects_n,
            "ppm": (defects_n / inspected * 1_000_000.0) if inspected else 0.0,
        }
        for day, inspected, defects_n in report_gen.aggregate_daily(rows)
    ]
    return {
        "period": summary.period,
        "summary": summary,
        "proc_time": report_gen.proc_time_percentiles(rows),
        "targets": targets,
        "defects": defects,
        "daily": daily,
    }


_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@router.get("/report")
def kpi_report(
    period: str | None = Query(None, description="대상 월 YYYY-MM (미지정 시 당월)"),
    fmt: str = Query("pdf", pattern="^(pdf|xlsx)$"),
    db: Session = Depends(get_db),
    _user: CurrentUser = Depends(require_min_role(Role.QUALITY)),
):
    """월간 품질 리포트 생성 (M12 DoD).

    §1.1 KPI(공정불량률 ppm / 검사불량률 % / 자동검사율 / 저장·연계율) +
    불량유형별 집계 + 일자별 검사/불량 표를 PDF(reportlab) / XLSX(openpyxl)
    파일로 생성해 첨부 다운로드로 반환한다. period 미지정 시 당월.
    """
    period = period or _current_period()
    summary, rows = _compute_summary(period, db)

    if fmt == "pdf":
        content = report_gen.render_pdf(summary, rows)
    else:
        content = report_gen.render_xlsx(summary, rows)

    filename = f"aivis_kpi_{summary.period}.{fmt}"
    return StreamingResponse(
        iter([content]),
        media_type=_MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(content)),
        },
    )
