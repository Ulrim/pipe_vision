"""월간 품질 리포트 생성 (CLAUDE.md §5 M12, §1.1).

KpiSummary(§1.1 산출식) + 불량유형별 집계 + 일자별 검사/불량 표를
PDF(reportlab) / XLSX(openpyxl) 바이트로 렌더링한다.

한글 라벨을 기본 사용하되, PDF 에서 한글 폰트 등록에 실패하면
라틴 라벨 + 코드 폴백으로 깨짐 없이 출력한다(M12 요구).
"""
from __future__ import annotations

import io
import math
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Optional

from aivis_types import KpiSummary
from db.models import Inspection

# ---- 라벨(한글/라틴 폴백) -------------------------------------------------

# (한글, 라틴 폴백) 쌍. 한글 폰트 미등록 시 라틴 사용.
LABELS: dict[str, tuple[str, str]] = {
    "title": ("AIVIS 월간 품질 리포트", "AIVIS Monthly Quality Report"),
    "period": ("대상 기간", "Period"),
    "generated": ("생성 시각", "Generated"),
    "kpi": ("KPI 요약 (사업계획서 §1.1)", "KPI Summary (sec 1.1)"),
    "total_inspected": ("총 검사수량", "Total inspected"),
    "process_defect_ppm": ("공정불량률 (ppm)", "Process defect (ppm)"),
    "shipment_leak_ppm": ("출하유출불량률 (ppm)", "Shipment leakage (ppm)"),
    "inspection_defect_rate_pct": ("검사불량률 (%)", "Inspection defect (%)"),
    "auto_inspection_rate_pct": ("자동검사율 (%)", "Auto inspection (%)"),
    "storage_mes_rate_pct": ("저장·MES 연계율 (%)", "Storage/MES link (%)"),
    "avg_proc_time_ms": ("평균 처리속도 (ms)", "Avg proc time (ms)"),
    "defect_count": ("공정 불량수량", "Defect count"),
    "defect_breakdown": ("불량유형별 집계", "Defect breakdown"),
    "code": ("코드", "Code"),
    "count": ("건수", "Count"),
    "daily": ("일자별 검사/불량", "Daily inspected / defects"),
    "date": ("일자", "Date"),
    "inspected": ("검사수", "Inspected"),
    "defects": ("불량수", "Defects"),
    "none": ("해당 없음", "None"),
    "targets": ("KPI 목표 대비 달성 (인수 기준)", "KPI vs Target (acceptance)"),
    "kpi_item": ("항목", "Item"),
    "target": ("목표", "Target"),
    "actual": ("실적", "Actual"),
    "achieved": ("달성 여부", "Achieved"),
    "pass_ko": ("달성", "PASS"),
    "fail_ko": ("미달", "FAIL"),
    "na": ("판정보류", "N/A"),
    "trend": ("일자별 공정불량률 추세 (ppm)", "Daily process defect trend (ppm)"),
    "defect_chart": ("불량유형별 건수", "Defect count by type"),
    "proc_pct": ("처리속도 분포 (ms)", "Proc time distribution (ms)"),
    "p50": ("p50 (중앙값)", "p50 (median)"),
    "p95": ("p95", "p95"),
    "p99": ("p99", "p99"),
    # 2026-10-10 점검 보완
    "misjudge": ("오검 (AI NG → 재확인 OK)", "False reject (AI NG, human OK)"),
    "miss": ("미검 (AI OK → 재확인 NG)", "Escape (AI OK, human NG)"),
    "pending_review": ("재확인 대기 (판정 오류 아님)", "Awaiting review"),
    "audited": ("재확인 표본 수 (미검을 알 수 있는 범위)", "Human-reviewed sample"),
    "mes_mode": ("MES 연계 방식", "MES link mode"),
    "mes_consumed": ("MES 수신 확인 건수", "MES consumed (confirmed)"),
    "mes_staged_rate": ("연계율 — 스테이징·전송 기준 (%)", "Link rate - staged/sent (%)"),
    "mes_consumed_rate": ("연계율 — MES 수신 기준 (%)", "Link rate - MES consumed (%)"),
    "mes_rate_basis": ("연계율 합격 판정 기준", "Link rate pass basis"),
    "claim_ytd": ("Claim 연 누계 (건)", "Claims YTD"),
    "lead_time": ("수주출하 리드타임 (일)", "Lead time (days)"),
    "workload": ("검사 작업공수 지수 (구축 전=100)", "Workload index (before=100)"),
    "baseline": ("구축 전", "Before"),
    "profile_note": ("목표 기준", "Target basis"),
}

#: MES 연계 방식 표기 — 무엇으로 '연계' 를 셌는지 리포트에 그대로 적는다.
MES_MODE_KO = {
    "table": "DB 인터페이스 테이블 적재(MES 수신은 '수신 확인' 건수로 확인)",
    "rest": "REST — 실제 MES 응답",
    "rest_fake": "가짜 전송(시험용) — 인수 증빙 아님",
    "rest_unconfigured": "REST 주소 미설정 — 연계 보류",
}
#: 연계율 합격 판정 기준 표기(2026-12-01).
RATE_BASIS_KO = {
    "consumed": "MES 수신 확인(consumed) 기준",
    "synced": "스테이징·전송(mes_synced) 기준",
}


def judged_mes_rate(summary) -> Optional[float]:
    """합격 판정에 쓰는 연계율(%). 가짜 전송이면 None(판정 제외).

    기준이 consumed 면 수신 기준 연계율, 아니면 종전 값(스테이징·전송 기준).
    예전 요약(필드 없음)은 종전 값으로 판정한다.
    """
    if getattr(summary, "mes_mode", None) == "rest_fake":
        return None
    if getattr(summary, "mes_rate_basis", None) == "consumed":
        v = getattr(summary, "mes_consumed_rate_pct", None)
        if v is not None:
            return float(v)
    return summary.storage_mes_rate_pct


PROFILE_KO = {
    "plan": "사업계획서·개발지침(CLAUDE.md §1.1)",
    "contract": "협약 성과지표(협약서 원문 대조 필요)",
}

# 불량유형 코드 한글 설명(§7.2).
DEFECT_KO = {
    "LEN": "길이",
    "OIL": "유분기",
    "DIS": "변색",
    "SCR": "스크래치",
    "COUNT": "개수",
    "MULTI": "복합",
}

# ---- 차트 색(데이터 시각화 규칙) ------------------------------------------
# 단일 시리즈 = 카테고리 슬롯 1 하나만 사용(명목 카테고리에 값-램프 금지).
# 상태색은 예약색이며 **반드시 기호+문자와 함께** 쓴다(적/녹은 색각 이상에서
# 구분되지 않으므로 색 단독 표기 금지).
SERIES_1 = "#2a78d6"
STATUS_GOOD = "#0ca30c"
STATUS_CRITICAL = "#d03b3b"
AXIS_INK = "#52514e"
GRID_INK = "#d8d7d3"

# ---- §1.1/§1.2 목표치(인수 합격 기준) --------------------------------------
# (키, 한글라벨, 라틴라벨, 목표값, 비교방향) — 목표를 코드 한 곳에 두어
# 리포트/대시보드/미리보기가 같은 기준을 쓰게 한다.
#
# **불량률 지표가 두 개인 이유**: 계약 성과지표와 개발지침(CLAUDE.md §1.1)이
# 서로 다른 지표를 쓴다.
#   - 공정불량률(ppm)      = 공정 중 걸러낸 불량 ÷ 총 검사수량 — 자동 산출
#   - 출하유출불량률(ppm)  = 출하 후 발견된 부적합 ÷ 총 출하수량 — 수기 입력 필요
# 이름도 산출식도 분모도 다르므로 한쪽으로 환산할 수 없다. 어느 쪽을 인수
# 기준으로 삼을지는 계약 확인 사항이라 **둘 다 표에 낸다**. 한쪽만 싣고
# 합격을 찍으면 인수 심사에서 잣대가 어긋난다.
#
# 목표값은 env 로 덮어쓸 수 있다(현장 재협의 시 코드 수정 없이 반영):
#   AIVIS_KPI_TARGET_PROCESS_PPM / _LEAK_PPM / _INSPECTION_PCT / _PROC_MS
#   AIVIS_KPI_TARGET_CLAIM / _LEAD_DAYS / _WORKLOAD
#
# **목표 프로파일(2026-10-10 점검 보완)**: 점검 보고서가 "계약값(1,000ppm·40%·
# Claim 3·리드타임 6일)과 개발지침값(600ppm·30%·Claim 2·5일)이 다르다" 고 지적했다.
# 협약서 원문을 저장소가 갖고 있지 않으므로 **기본은 개발지침(plan)** 으로 두고,
# `AIVIS_KPI_PROFILE=contract` 한 줄로 계약 기준 전체를 바꾼다. 개별 env 는 그
# 위에 덮인다. contract 값은 10/10 점검 보고서 기재값이다 — 협약서와 대조할 것.
_PROFILES: dict[str, dict[str, float]] = {
    "plan": {  # CLAUDE.md §1.1 (사업계획서·개발지침)
        "process_defect_ppm": 600.0,
        "shipment_leak_ppm": 1000.0,
        "inspection_defect_rate_pct": 30.0,
        "p95_proc_time_ms": 300.0,
        "claim_count_ytd": 2.0,
        "lead_time_days": 5.0,
        "workload_index": 50.0,
    },
    "contract": {  # 협약 성과지표(10/10 점검 보고서 기재값 — 협약서 대조 필요)
        "process_defect_ppm": 600.0,
        "shipment_leak_ppm": 1000.0,
        "inspection_defect_rate_pct": 40.0,
        "p95_proc_time_ms": 300.0,
        "claim_count_ytd": 3.0,
        "lead_time_days": 6.0,
        "workload_index": 50.0,
    },
}
_TARGET_DEFAULTS = _PROFILES["plan"]

#: 구축 전 기준값(사업계획서 §1.1 "구축 전" 열). 리포트의 전후 비교 열에 쓴다.
#: 점검 보고서: "구축 전 2,000ppm 기준값 저장 없음". env 로 실측값을 덮어쓴다:
#:   AIVIS_KPI_BASELINE_PROCESS_PPM / _LEAK_PPM / _CLAIM / _LEAD_DAYS / _WORKLOAD
_BASELINE_DEFAULTS: dict[str, Optional[float]] = {
    "process_defect_ppm": 2000.0,
    "shipment_leak_ppm": 2000.0,
    "inspection_defect_rate_pct": None,   # 구축 전은 수동 의존 — 수치 없음
    "auto_inspection_rate_pct": 0.0,      # 전량 육안 검사
    "storage_mes_rate_pct": 0.0,          # 검사결과 DB화 안 됨
    "p95_proc_time_ms": None,
    "claim_count_ytd": 5.0,
    "lead_time_days": 7.0,
    "workload_index": 100.0,
}
_BASELINE_ENV = {
    "process_defect_ppm": "AIVIS_KPI_BASELINE_PROCESS_PPM",
    "shipment_leak_ppm": "AIVIS_KPI_BASELINE_LEAK_PPM",
    "claim_count_ytd": "AIVIS_KPI_BASELINE_CLAIM",
    "lead_time_days": "AIVIS_KPI_BASELINE_LEAD_DAYS",
    "workload_index": "AIVIS_KPI_BASELINE_WORKLOAD",
}


def kpi_profile() -> str:
    """현재 목표 프로파일(plan|contract). 모르는 값은 plan."""
    p = (os.getenv("AIVIS_KPI_PROFILE") or "plan").strip().lower()
    return p if p in _PROFILES else "plan"


def _target(key: str, env: str) -> float:
    default = _PROFILES[kpi_profile()][key]
    try:
        return float(os.getenv(env, str(default)))
    except (TypeError, ValueError):
        return default


def kpi_baseline(key: str) -> Optional[float]:
    """구축 전 기준값. 없으면 None(그 지표는 구축 전 수치가 없다)."""
    default = _BASELINE_DEFAULTS.get(key)
    env = _BASELINE_ENV.get(key)
    if env and os.getenv(env):
        try:
            return float(os.environ[env])
        except ValueError:
            return default
    return default


def kpi_targets() -> list[tuple[str, str, str, str, str]]:
    """(키, 한글라벨, 라틴라벨, 목표문구, 판정규칙) — env 반영된 목표표.

    호출 시점에 env 를 읽는다(모듈 임포트 시점에 굳히면 테스트/현장에서
    환경변수를 바꿔도 반영되지 않는다).
    """
    proc = _target("process_defect_ppm", "AIVIS_KPI_TARGET_PROCESS_PPM")
    leak = _target("shipment_leak_ppm", "AIVIS_KPI_TARGET_LEAK_PPM")
    insp = _target("inspection_defect_rate_pct", "AIVIS_KPI_TARGET_INSPECTION_PCT")
    ms = _target("p95_proc_time_ms", "AIVIS_KPI_TARGET_PROC_MS")
    claim = _target("claim_count_ytd", "AIVIS_KPI_TARGET_CLAIM")
    lead = _target("lead_time_days", "AIVIS_KPI_TARGET_LEAD_DAYS")
    work = _target("workload_index", "AIVIS_KPI_TARGET_WORKLOAD")
    return [
        (
            "process_defect_ppm",
            "공정불량률 (ppm)",
            "Process defect (ppm)",
            f"{proc:g} 이하",
            f"lte:{proc}",
        ),
        (
            "shipment_leak_ppm",
            "출하유출불량률 (ppm)",
            "Shipment leakage (ppm)",
            f"{leak:g} 이하",
            f"lte:{leak}",
        ),
        (
            "inspection_defect_rate_pct",
            "검사불량률 (%)",
            "Inspection defect (%)",
            f"{insp:g} 이하",
            f"lte:{insp}",
        ),
        ("auto_inspection_rate_pct", "자동검사율 (%)", "Auto inspection (%)", "100", "gte:100"),
        ("storage_mes_rate_pct", "저장·MES 연계율 (%)", "Storage/MES link (%)", "100", "gte:100"),
        (
            "p95_proc_time_ms",
            "처리속도 p95 (ms)",
            "Proc time p95 (ms)",
            f"{ms:g} 이하",
            f"lte:{ms}",
        ),
        # 수기 KPI(2026-10-10 점검 보완: "리포트·목표값·연 누계·전후 비교 없음").
        (
            "claim_count_ytd",
            "Claim 건수 (건/년, 연 누계)",
            "Claims (per year, YTD)",
            f"{claim:g} 이하",
            f"lte:{claim}",
        ),
        (
            "lead_time_days",
            "수주출하 리드타임 (일)",
            "Order-to-ship lead time (days)",
            f"{lead:g} 이하",
            f"lte:{lead}",
        ),
        (
            "workload_index",
            "검사 작업공수 지수 (구축 전=100)",
            "Inspection workload index (before=100)",
            f"{work:g} 이하",
            f"lte:{work}",
        ),
    ]


def proc_time_percentiles(rows: list[Inspection]) -> dict[str, Optional[float]]:
    """처리속도 백분위(p50/p95/p99). 표본 없으면 None.

    FAT/SAT 기준은 300ms/ea 이므로 평균만으로는 불충분하다(꼬리가 기준을
    넘는지 봐야 한다). 선형보간 없이 최근접 순위법(결정적).
    """
    vals = sorted(int(r.proc_time_ms) for r in rows if r.proc_time_ms is not None)
    if not vals:
        return {"p50": None, "p95": None, "p99": None}

    def _pct(p: float) -> float:
        # 최근접 순위법: rank = ceil(p/100 × N), 값 = 정렬표본[rank-1].
        rank = math.ceil(p / 100.0 * len(vals))
        idx = min(len(vals) - 1, max(0, rank - 1))
        return float(vals[idx])

    return {"p50": _pct(50), "p95": _pct(95), "p99": _pct(99)}


def evaluate_targets(
    summary: KpiSummary, rows: list[Inspection]
) -> list[tuple[str, str, str, str, Optional[bool]]]:
    """§1.1/§1.2 목표 대비 실적 판정.

    반환: (키, 한글라벨, 라틴라벨, 목표문구, 달성여부) 리스트.
    달성여부 None = 실적 데이터 없음(판정 보류). 인수 심사에 그대로 쓰도록
    목표·실적·달성여부를 한 표로 낼 수 있게 한다(§12 인수 산출물).
    """
    pct = proc_time_percentiles(rows)
    actuals: dict[str, Optional[float]] = {
        "process_defect_ppm": summary.process_defect_ppm,
        # 수기 입력(출하수량/유출 부적합수량)이 없으면 None → 표에 "판정보류".
        # 0 으로 채우면 "유출 없음(합격)"으로 잘못 읽힌다.
        "shipment_leak_ppm": summary.shipment_leak_ppm,
        "inspection_defect_rate_pct": summary.inspection_defect_rate_pct,
        "auto_inspection_rate_pct": summary.auto_inspection_rate_pct,
        # 연계율은 판정 기준(MES_RATE_BASIS)에 따른 값으로 본다 — table 모드 기본은 MES 수신 기준.
        # 가짜 MES 전송으로 센 연계율은 판정하지 않는다(None) — 증빙이 아니다.
        "storage_mes_rate_pct": judged_mes_rate(summary),
        "p95_proc_time_ms": pct["p95"],
        # 수기 입력이 없으면 None → 판정보류(0 으로 채우면 "클레임 0 = 합격").
        "claim_count_ytd": summary.claim_count_ytd,
        "lead_time_days": summary.lead_time_days,
        "workload_index": summary.workload_index,
    }
    out: list[tuple[str, str, str, str, Optional[bool]]] = []
    for key, ko, latin, target_text, rule in kpi_targets():
        val = actuals.get(key)
        if val is None:
            out.append((key, ko, latin, target_text, None))
            continue
        op, bound = rule.split(":")
        limit = float(bound)
        passed = (val <= limit) if op == "lte" else (val >= limit)
        out.append((key, ko, latin, target_text, bool(passed)))
    return out


def target_actual_text(
    key: str, summary: KpiSummary, rows: list[Inspection]
) -> str:
    """목표 판정표에 쓸 실적값 문자열."""
    pct = proc_time_percentiles(rows)
    if key == "p95_proc_time_ms":
        return "-" if pct["p95"] is None else f"{pct['p95']:.0f}"
    val = getattr(summary, key, None)
    if val is None:
        return "-"
    if key == "claim_count_ytd":
        return f"{int(val)}"
    if key == "storage_mes_rate_pct" and getattr(summary, "mes_mode", None) == "rest_fake":
        return f"{float(val):.3f} (가짜 전송 — 증빙 아님)"
    if key == "storage_mes_rate_pct" and getattr(summary, "mes_rate_basis", None) == "consumed":
        # 판정은 수신 기준으로 했다 — 그 값을 앞에, 스테이징 기준을 함께 적는다.
        judged = judged_mes_rate(summary)
        return f"{float(judged):.3f} (MES 수신 기준 / 스테이징 {float(val):.3f})"
    return f"{float(val):.3f}"


def baseline_text(key: str) -> str:
    """구축 전 기준값 문자열(리포트 전후 비교 열). 없으면 '-'."""
    v = kpi_baseline(key)
    if v is None:
        return "-"
    return f"{v:g}"


def _lab(key: str, korean_ok: bool) -> str:
    ko, latin = LABELS[key]
    return ko if korean_ok else latin


def _defect_label(code: str, korean_ok: bool) -> str:
    if korean_ok and code in DEFECT_KO:
        return f"{code} ({DEFECT_KO[code]})"
    return code


def defect_label(code: str) -> str:
    """불량유형 코드의 한글 표기(외부 공개용 — 미리보기 API 등)."""
    return _defect_label(code, True)


# ---- 데이터 집계 ----------------------------------------------------------


def aggregate_defects(rows: list[Inspection]) -> list[tuple[str, int]]:
    """defect_codes 배열을 코드별로 집계. 코드 정렬된 (code, count) 리스트."""
    counter: Counter[str] = Counter()
    for r in rows:
        for code in r.defect_codes or []:
            counter[str(code)] += 1
    return sorted(counter.items(), key=lambda x: x[0])


def aggregate_daily(rows: list[Inspection]) -> list[tuple[str, int, int]]:
    """일자(YYYY-MM-DD)별 (검사수, 불량수) 집계. 일자 오름차순."""
    inspected: dict[str, int] = defaultdict(int)
    defects: dict[str, int] = defaultdict(int)
    for r in rows:
        day = r.inspected_at.date().isoformat()
        inspected[day] += 1
        if r.final_verdict == "NG":
            defects[day] += 1
    return [(d, inspected[d], defects.get(d, 0)) for d in sorted(inspected)]


# ---- 차트(reportlab.graphics — 추가 의존성 없음, 파이4 고려) ---------------


def _defect_bar_chart(breakdown: list[tuple[str, int]], font: str, korean_ok: bool):
    """불량유형별 건수 막대차트. 명목 카테고리이므로 **모든 막대 단일 색**.

    (값이 큰 막대를 진하게 칠하는 값-램프는 막대 길이가 이미 보여주는 정보를
    색으로 중복 인코딩하므로 쓰지 않는다.) 각 막대에 직접 값 라벨을 단다.
    """
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors

    d = Drawing(430, 165)
    if not breakdown:
        d.add(String(0, 80, _lab("none", korean_ok), fontName=font, fontSize=10))
        return d
    bc = VerticalBarChart()
    bc.x, bc.y, bc.width, bc.height = 35, 32, 375, 112
    bc.data = [[n for _c, n in breakdown]]
    bc.categoryAxis.categoryNames = [
        _defect_label(c, korean_ok) for c, _n in breakdown
    ]
    bc.bars[0].fillColor = colors.HexColor(SERIES_1)
    bc.bars[0].strokeWidth = 0
    bc.barSpacing = 3
    bc.groupSpacing = 12
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueMax = max(n for _c, n in breakdown) * 1.18 or 1
    # 축/그리드는 뒤로 물린다(데이터가 주인공).
    bc.valueAxis.strokeColor = colors.HexColor(GRID_INK)
    bc.valueAxis.gridStrokeColor = colors.HexColor(GRID_INK)
    bc.valueAxis.visibleGrid = True
    bc.valueAxis.labels.fontName = font
    bc.valueAxis.labels.fontSize = 8
    bc.valueAxis.labels.fillColor = colors.HexColor(AXIS_INK)
    bc.categoryAxis.strokeColor = colors.HexColor(GRID_INK)
    bc.categoryAxis.labels.fontName = font
    bc.categoryAxis.labels.fontSize = 8
    bc.categoryAxis.labels.fillColor = colors.HexColor(AXIS_INK)
    # 직접 값 라벨(문자는 텍스트 잉크로 — 시리즈 색을 글자에 쓰지 않는다).
    bc.barLabels.fontName = font
    bc.barLabels.fontSize = 8
    bc.barLabels.fillColor = colors.HexColor(AXIS_INK)
    bc.barLabelFormat = "%d"
    bc.barLabels.dy = 6
    d.add(bc)
    return d


def _daily_trend_chart(
    daily: list[tuple[str, int, int]], font: str, korean_ok: bool
):
    """일자별 공정불량률(ppm) 추세 라인차트 + 목표선.

    단일 시리즈이므로 범례 없이 제목이 계열을 지칭한다(§규칙). 목표선은
    점선 + 문자 라벨을 함께 달아 색 없이도 의미가 전달되게 한다.
    """
    from reportlab.graphics.charts.linecharts import HorizontalLineChart
    from reportlab.graphics.shapes import Drawing, Line, String
    from reportlab.lib import colors

    d = Drawing(430, 175)
    if not daily:
        d.add(String(0, 85, _lab("none", korean_ok), fontName=font, fontSize=10))
        return d
    ppm = [
        (defects / inspected * 1_000_000.0) if inspected else 0.0
        for _day, inspected, defects in daily
    ]
    lc = HorizontalLineChart()
    lc.x, lc.y, lc.width, lc.height = 42, 30, 368, 120
    lc.data = [ppm]
    lc.lines[0].strokeColor = colors.HexColor(SERIES_1)
    lc.lines[0].strokeWidth = 2
    lc.joinedLines = 1
    # 목표선은 공정불량률 기준(이 차트가 그리는 지표). 출하유출불량률은
    # 일자별로 산출할 수 없어(출하수량이 월 단위 수기 입력) 여기 오지 않는다.
    goal = _target("process_defect_ppm", "AIVIS_KPI_TARGET_PROCESS_PPM")
    top = max(max(ppm), goal) * 1.2
    lc.valueAxis.valueMin = 0
    lc.valueAxis.valueMax = top
    lc.valueAxis.strokeColor = colors.HexColor(GRID_INK)
    lc.valueAxis.gridStrokeColor = colors.HexColor(GRID_INK)
    lc.valueAxis.visibleGrid = True
    lc.valueAxis.labels.fontName = font
    lc.valueAxis.labels.fontSize = 8
    lc.valueAxis.labels.fillColor = colors.HexColor(AXIS_INK)
    # 일자 라벨은 과밀하므로 5일 간격만 표기(라벨 충돌 방지).
    names = []
    for i, (day, _ins, _dfx) in enumerate(daily):
        names.append(day[8:] if (i % 5 == 0 or i == len(daily) - 1) else "")
    lc.categoryAxis.categoryNames = names
    lc.categoryAxis.strokeColor = colors.HexColor(GRID_INK)
    lc.categoryAxis.labels.fontName = font
    lc.categoryAxis.labels.fontSize = 7
    lc.categoryAxis.labels.fillColor = colors.HexColor(AXIS_INK)
    d.add(lc)
    # 목표선 — 점선 + 문자 라벨(색 단독 의존 금지).
    y = lc.y + (goal / top) * lc.height if top > 0 else lc.y
    if lc.y <= y <= lc.y + lc.height:
        ln = Line(lc.x, y, lc.x + lc.width, y)
        ln.strokeColor = colors.HexColor(STATUS_CRITICAL)
        ln.strokeDashArray = [3, 2]
        ln.strokeWidth = 1
        d.add(ln)
        tgt = f"목표 {goal:g}ppm" if korean_ok else f"target {goal:g}ppm"
        s = String(lc.x + 2, y + 3, tgt, fontName=font, fontSize=7)
        s.fillColor = colors.HexColor(AXIS_INK)
        d.add(s)
    return d


# ---- PDF ------------------------------------------------------------------


#: PDF 에 **넣을(임베드)** 한글 글꼴 후보(TrueType 윤곽선만 — reportlab 은 CFF 기반 OTF/TTC 를 못 넣는다.
#: 그래서 Noto Sans CJK(.ttc, CFF)는 여기 없다). 라즈베리파이 OS·우분투의 패키지 경로다:
#: fonts-nanum, fonts-unfonts-core, fonts-baekmuk, fonts-droid-fallback. 글꼴 파일은 저장소에 넣지 않는다.
KOREAN_TTF_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
    "/usr/share/fonts/truetype/unfonts-core/UnDotum.ttf",
    "/usr/share/fonts/truetype/unfonts-core/UnBatang.ttf",
    "/usr/share/fonts/truetype/baekmuk/dotum.ttf",
    "/usr/share/fonts/truetype/baekmuk/batang.ttf",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/Library/Fonts/NanumGothic.ttf",
    "C:/Windows/Fonts/malgun.ttf",
)
#: 이 글자들이 다 있어야 한글 글꼴로 친다(리포트 제목·항목 이름에 나오는 글자).
_HANGUL_PROBE = "가검률품질연계월"
_EMBED_FONT_NAME = "AIVIS-KR"
_CID_FONT_NAME = "HYSMyeongJo-Medium"
#: 한 번 정한 글꼴(프로세스 동안). ("embedded"|"cid"|"none", 글꼴 이름, 파일 경로)
_FONT_CHOICE: Optional[tuple[str, Optional[str], Optional[str]]] = None


def _fontconfig_korean_files() -> list[str]:
    """fontconfig 가 아는 한글 글꼴 파일(.ttf/.ttc). 없거나 fc-list 가 없으면 빈 목록."""
    import shutil
    import subprocess

    if not shutil.which("fc-list"):
        return []
    try:
        out = subprocess.run(["fc-list", ":lang=ko", "file"], capture_output=True, text=True,
                             timeout=10).stdout
    except Exception:  # noqa: BLE001
        return []
    files = sorted({line.split(":")[0].strip() for line in out.splitlines() if line.strip()})
    return [f for f in files if f.lower().endswith((".ttf", ".ttc"))]


def _try_embed_font(path: str) -> bool:
    """그 파일을 PDF 에 넣을 수 있는 한글 글꼴로 등록해 본다."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if not path or not os.path.exists(path):
        return False
    try:
        font = TTFont(_EMBED_FONT_NAME, path, subfontIndex=0) if path.lower().endswith(".ttc") \
            else TTFont(_EMBED_FONT_NAME, path)
        glyphs = font.face.charToGlyph
        if not all(ord(ch) in glyphs for ch in _HANGUL_PROBE):
            return False
        pdfmetrics.registerFont(font)
        return True
    except Exception:  # noqa: BLE001 - CFF 윤곽선·깨진 파일 등 → 다음 후보
        return False


def korean_font_info() -> dict:
    """리포트 PDF 가 쓰는 한글 글꼴(진단용). kind: embedded(파일을 PDF 에 넣음) | cid(안 넣음) | none."""
    kind, name, path = _choose_korean_font()
    return {"kind": kind, "name": name, "path": path}


def _choose_korean_font() -> tuple[str, Optional[str], Optional[str]]:
    global _FONT_CHOICE
    if _FONT_CHOICE is not None:
        return _FONT_CHOICE
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    # 1) 시스템 한글 글꼴을 PDF 에 **넣는다**(2026-12-11). 종전엔 reportlab 내장 CID 글꼴
    #    (HYSMyeongJo-Medium)을 먼저 썼다 — 글꼴이 PDF 에 들어가지 않아, 한글 글꼴 팩이 없는 뷰어
    #    (브라우저 내장 뷰어·poppler·일부 휴대폰)에서는 한글이 **비어 보였다**.
    #    AIVIS_PDF_FONT=<ttf 경로> 로 직접 지정할 수 있다.
    explicit = (os.getenv("AIVIS_PDF_FONT") or "").strip()
    seen: set[str] = set()
    for path in [explicit, *KOREAN_TTF_CANDIDATES, *_fontconfig_korean_files()]:
        if not path or path in seen:
            continue
        seen.add(path)
        if _try_embed_font(path):
            _FONT_CHOICE = ("embedded", _EMBED_FONT_NAME, path)
            return _FONT_CHOICE
    # 2) 넣을 글꼴이 없으면 종전 방식(CID, 추가 파일 불필요) — 뷰어에 한글 글꼴이 있어야 보인다.
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(_CID_FONT_NAME))
        _FONT_CHOICE = ("cid", _CID_FONT_NAME, None)
    except Exception:  # noqa: BLE001
        _FONT_CHOICE = ("none", None, None)
    if _FONT_CHOICE[0] != "embedded":
        import logging

        logging.getLogger("aivis.api.report").warning(
            "리포트 PDF 에 넣을 한글 글꼴(TTF)을 찾지 못했다 — %s. 일부 뷰어에서 한글이 비어 보일 수 있다. "
            "글꼴을 설치하거나(예: fonts-nanum) AIVIS_PDF_FONT 로 경로를 지정하라.",
            "CID 글꼴(임베드 안 됨)로 만든다" if _FONT_CHOICE[0] == "cid" else "영문 표기로 만든다")
    return _FONT_CHOICE


def _register_korean_font() -> Optional[str]:
    """가용한 한글 폰트를 reportlab 에 등록. 성공 시 폰트명, 실패 시 None.

    시스템 한글 TTF(PDF 에 임베드) 우선, 없으면 CID 폰트(HYSMyeongJo-Medium, 임베드 안 됨).
    """
    return _choose_korean_font()[1]


def _fmt_opt(v, digits: int = 3) -> str:
    if v is None:
        return "-"
    if isinstance(v, int):
        return f"{v}"
    return f"{float(v):.{digits}f}"


def _detail_rows(summary: KpiSummary, korean_ok: bool) -> list[list[str]]:
    """KPI 표 추가 행(2026-10-10 점검 보완): 오검·미검 분리, 재확인 대기·표본,
    MES 연계 방식·수신 확인, 수기 KPI(Claim 연 누계·리드타임·공수)."""
    mode = getattr(summary, "mes_mode", None)
    mode_txt = (MES_MODE_KO.get(mode, mode or "-") if korean_ok else (mode or "-"))
    rows = [
        [_lab("misjudge", korean_ok),
         f"{summary.misjudge_count} ({_fmt_opt(getattr(summary, 'misjudge_rate_pct', None))}%)"],
        [_lab("miss", korean_ok),
         f"{summary.miss_count} ({_fmt_opt(getattr(summary, 'miss_rate_pct', None))}%)"],
        [_lab("pending_review", korean_ok), _fmt_opt(getattr(summary, "pending_review_count", None))],
        [_lab("audited", korean_ok), _fmt_opt(getattr(summary, "audited_count", None))],
        [_lab("mes_mode", korean_ok), mode_txt],
        [_lab("mes_consumed", korean_ok), _fmt_opt(getattr(summary, "mes_consumed_count", None))],
        # 두 기준을 둘 다 적는다(2026-12-01) — 무엇을 '연계' 로 셌는지가 평가 질문이다.
        [_lab("mes_staged_rate", korean_ok), f"{summary.storage_mes_rate_pct:.3f}"],
        [_lab("mes_consumed_rate", korean_ok),
         _fmt_opt(getattr(summary, "mes_consumed_rate_pct", None), 3)],
        [_lab("mes_rate_basis", korean_ok),
         (RATE_BASIS_KO.get(getattr(summary, "mes_rate_basis", None) or "",
                            getattr(summary, "mes_rate_basis", None) or "-")
          if korean_ok else (getattr(summary, "mes_rate_basis", None) or "-"))],
        [_lab("claim_ytd", korean_ok), _fmt_opt(getattr(summary, "claim_count_ytd", None))],
        [_lab("lead_time", korean_ok), _fmt_opt(summary.lead_time_days, 1)],
        [_lab("workload", korean_ok), _fmt_opt(summary.workload_index, 1)],
    ]
    return rows


def render_pdf(summary: KpiSummary, rows: list[Inspection]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    kr_font = _register_korean_font()
    korean_ok = kr_font is not None
    font = kr_font or "Helvetica"
    font_bold = kr_font or "Helvetica-Bold"

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"AIVIS KPI {summary.period}",
    )
    styles = getSampleStyleSheet()
    h1 = styles["Title"]
    h1.fontName = font_bold
    h2 = styles["Heading2"]
    h2.fontName = font_bold
    body = styles["Normal"]
    body.fontName = font

    story = []
    story.append(Paragraph(_lab("title", korean_ok), h1))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    story.append(Paragraph(
        f"{_lab('period', korean_ok)}: {summary.period} &nbsp;&nbsp; "
        f"{_lab('generated', korean_ok)}: {now}", body))
    story.append(Spacer(1, 8 * mm))

    # KPI 요약 표
    story.append(Paragraph(_lab("kpi", korean_ok), h2))
    kpi_rows = [
        [_lab("total_inspected", korean_ok), f"{summary.total_inspected}"],
        [_lab("defect_count", korean_ok), f"{summary.defect_count}"],
        [_lab("process_defect_ppm", korean_ok), f"{summary.process_defect_ppm:.3f}"],
        # 수기 입력이 없으면 "-" — 0 으로 찍으면 유출이 없었던 것으로 오독된다.
        [_lab("shipment_leak_ppm", korean_ok),
         ("-" if summary.shipment_leak_ppm is None
          else f"{summary.shipment_leak_ppm:.3f}")],
        [_lab("inspection_defect_rate_pct", korean_ok),
         f"{summary.inspection_defect_rate_pct:.3f}"],
        [_lab("auto_inspection_rate_pct", korean_ok),
         f"{summary.auto_inspection_rate_pct:.3f}"],
        [_lab("storage_mes_rate_pct", korean_ok),
         f"{summary.storage_mes_rate_pct:.3f}"],
        [_lab("avg_proc_time_ms", korean_ok),
         ("-" if summary.avg_proc_time_ms is None else f"{summary.avg_proc_time_ms:.2f}")],
    ] + _detail_rows(summary, korean_ok)
    t = Table(kpi_rows, colWidths=[90 * mm, 70 * mm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
    ]))
    story.append(t)
    story.append(Spacer(1, 6 * mm))

    # 처리속도 분포(p50/p95/p99) — FAT 기준 300ms/ea 는 꼬리까지 봐야 한다.
    pct = proc_time_percentiles(rows)
    story.append(Paragraph(_lab("proc_pct", korean_ok), h2))
    ptab = Table(
        [[_lab("p50", korean_ok), _lab("p95", korean_ok), _lab("p99", korean_ok)],
         [("-" if pct["p50"] is None else f"{pct['p50']:.0f}"),
          ("-" if pct["p95"] is None else f"{pct['p95']:.0f}"),
          ("-" if pct["p99"] is None else f"{pct['p99']:.0f}")]],
        colWidths=[53 * mm, 53 * mm, 54 * mm],
    )
    ptab.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
    ]))
    story.append(ptab)
    story.append(Spacer(1, 6 * mm))

    # KPI 목표 대비 달성 판정(§1.1/§1.2) — 인수 심사용.
    # 달성/미달은 색만이 아니라 기호(✓/✗)+문자를 함께 표기한다(색각 이상 고려).
    story.append(Paragraph(_lab("targets", korean_ok), h2))
    story.append(Paragraph(
        f"{_lab('profile_note', korean_ok)}: {PROFILE_KO[kpi_profile()] if korean_ok else kpi_profile()}",
        body,
    ))
    tgt_rows = [[_lab("kpi_item", korean_ok), _lab("baseline", korean_ok),
                 _lab("target", korean_ok), _lab("actual", korean_ok),
                 _lab("achieved", korean_ok)]]
    tgt_style = [
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 1), (-1, -1), "CENTER"),
    ]
    for i, (key, ko, latin, target_text, passed) in enumerate(
        evaluate_targets(summary, rows), start=1
    ):
        # 기호는 ASCII 로만 쓴다: 한글 CID 폰트에 ✓/✗(U+2713/2717) 글리프가 없어
        # 조용히 빈칸으로 렌더링돼 "색 단독 표기"가 되어버린다(색각 이상 위험).
        if passed is None:
            mark, ink = f"- {_lab('na', korean_ok)}", AXIS_INK
        elif passed:
            mark, ink = f"O {_lab('pass_ko', korean_ok)}", STATUS_GOOD
        else:
            mark, ink = f"X {_lab('fail_ko', korean_ok)}", STATUS_CRITICAL
        tgt_rows.append([
            ko if korean_ok else latin,
            baseline_text(key),
            target_text if korean_ok else target_text.replace(" 이하", " max"),
            target_actual_text(key, summary, rows),
            mark,
        ])
        tgt_style.append(("TEXTCOLOR", (4, i), (4, i), colors.HexColor(ink)))
    tt = Table(tgt_rows, colWidths=[52 * mm, 20 * mm, 28 * mm, 34 * mm, 26 * mm])
    tt.setStyle(TableStyle(tgt_style))
    story.append(tt)
    story.append(Spacer(1, 8 * mm))

    # 일자별 공정불량률 추세(차트) — 표만으로는 추세가 안 보인다(M12 시각화).
    story.append(Paragraph(_lab("trend", korean_ok), h2))
    story.append(_daily_trend_chart(aggregate_daily(rows), font, korean_ok))
    story.append(Spacer(1, 6 * mm))

    # 불량유형별 집계
    story.append(Paragraph(_lab("defect_breakdown", korean_ok), h2))
    breakdown = aggregate_defects(rows)
    story.append(_defect_bar_chart(breakdown, font, korean_ok))
    story.append(Spacer(1, 4 * mm))
    if breakdown:
        data = [[_lab("code", korean_ok), _lab("count", korean_ok)]]
        data += [[_defect_label(c, korean_ok), str(n)] for c, n in breakdown]
    else:
        data = [[_lab("code", korean_ok), _lab("count", korean_ok)],
                [_lab("none", korean_ok), "0"]]
    dt = Table(data, colWidths=[90 * mm, 70 * mm])
    dt.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
    ]))
    story.append(dt)
    story.append(Spacer(1, 8 * mm))

    # 일자별 표
    story.append(Paragraph(_lab("daily", korean_ok), h2))
    daily = aggregate_daily(rows)
    ddata = [[_lab("date", korean_ok), _lab("inspected", korean_ok),
              _lab("defects", korean_ok)]]
    if daily:
        ddata += [[d, str(i), str(x)] for d, i, x in daily]
    else:
        ddata += [[_lab("none", korean_ok), "0", "0"]]
    ddt = Table(ddata, colWidths=[70 * mm, 45 * mm, 45 * mm])
    ddt.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]))
    story.append(ddt)

    doc.build(story)
    return buf.getvalue()


# ---- XLSX -----------------------------------------------------------------


def render_xlsx(summary: KpiSummary, rows: list[Inspection]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDDDDD")

    # 시트 1: KPI 요약 (한글 라벨)
    ws = wb.active
    ws.title = "KPI"
    ws["A1"] = LABELS["title"][0]
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = LABELS["period"][0]
    ws["B2"] = summary.period
    ws["A3"] = LABELS["generated"][0]
    ws["B3"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    r = 5
    kpi_pairs = [
        (LABELS["total_inspected"][0], summary.total_inspected),
        (LABELS["defect_count"][0], summary.defect_count),
        (LABELS["process_defect_ppm"][0], summary.process_defect_ppm),
        (LABELS["shipment_leak_ppm"][0], summary.shipment_leak_ppm),
        (LABELS["inspection_defect_rate_pct"][0], summary.inspection_defect_rate_pct),
        (LABELS["auto_inspection_rate_pct"][0], summary.auto_inspection_rate_pct),
        (LABELS["storage_mes_rate_pct"][0], summary.storage_mes_rate_pct),
        (LABELS["avg_proc_time_ms"][0], summary.avg_proc_time_ms),
    ] + [(label, value) for label, value in _detail_rows(summary, True)]
    ws.cell(r, 1, LABELS["kpi"][0]).font = bold
    r += 1
    for label, value in kpi_pairs:
        ws.cell(r, 1, label)
        ws.cell(r, 2, value)
        r += 1

    # 처리속도 백분위(FAT 기준 300ms/ea 는 꼬리까지 확인해야 한다).
    pct = proc_time_percentiles(rows)
    r += 1
    ws.cell(r, 1, LABELS["proc_pct"][0]).font = bold
    r += 1
    for key in ("p50", "p95", "p99"):
        ws.cell(r, 1, LABELS[key][0])
        ws.cell(r, 2, pct[key])
        r += 1

    # KPI 목표 대비 달성(인수 심사용) — PDF 와 동일 기준.
    r += 1
    ws.cell(r, 1, LABELS["targets"][0]).font = bold
    ws.cell(r, 2, f"{LABELS['profile_note'][0]}: {PROFILE_KO[kpi_profile()]}")
    r += 1
    for col, key in enumerate(
        ("kpi_item", "baseline", "target", "actual", "achieved"), start=1
    ):
        c = ws.cell(r, col, LABELS[key][0])
        c.font = bold
        c.fill = head_fill
    r += 1
    for key, ko, _latin, target_text, passed in evaluate_targets(summary, rows):
        ws.cell(r, 1, ko)
        ws.cell(r, 2, baseline_text(key))
        ws.cell(r, 3, target_text)
        ws.cell(r, 4, target_actual_text(key, summary, rows))
        ws.cell(
            r, 5,
            LABELS["na"][0] if passed is None
            else (LABELS["pass_ko"][0] if passed else LABELS["fail_ko"][0]),
        )
        r += 1

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 22
    ws.column_dimensions["E"].width = 12

    # 시트 2: 불량유형별 집계 (시트명에 / 등 금지문자 사용 불가 -> 안전한 라틴명)
    ws2 = wb.create_sheet("Defects")
    ws2.cell(1, 1, LABELS["code"][0]).font = bold
    ws2.cell(1, 2, LABELS["count"][0]).font = bold
    ws2["A1"].fill = head_fill
    ws2["B1"].fill = head_fill
    rr = 2
    for code, n in aggregate_defects(rows):
        ws2.cell(rr, 1, _defect_label(code, True))
        ws2.cell(rr, 2, n)
        rr += 1
    ws2.column_dimensions["A"].width = 22

    # 시트 3: 일자별 검사/불량 (시트명은 안전한 라틴명)
    ws3 = wb.create_sheet("Daily")
    for ci, key in enumerate(("date", "inspected", "defects"), start=1):
        c = ws3.cell(1, ci, LABELS[key][0])
        c.font = bold
        c.fill = head_fill
    rr = 2
    for day, ins, dfx in aggregate_daily(rows):
        ws3.cell(rr, 1, day)
        ws3.cell(rr, 2, ins)
        ws3.cell(rr, 3, dfx)
        rr += 1
    ws3.column_dimensions["A"].width = 14

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
