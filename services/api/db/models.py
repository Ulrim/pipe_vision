"""SQLAlchemy 2.0 ORM 모델 — CLAUDE.md §7.1 스키마 그대로 매핑.

테이블: item_master, inspection, kpi_manual, app_user, sys_log, mes_quality_if(§7.3),
active_order(현재 검사 오더 단일 행, 0005 마이그레이션),
inspection_label(사람이 붙인 정답 라벨, 0007 마이그레이션).
인덱스: ix_insp_lot, ix_insp_time, ix_insp_item_verdict (§7.1),
ux_insp_natkey (자연키 멱등 유니크, 0002 마이그레이션).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base
from db.types import JsonB, StringArray, UTCDateTime


class ItemMaster(Base):
    """품목/기준정보 (item_master)."""

    __tablename__ = "item_master"

    item_code: Mapped[str] = mapped_column(Text, primary_key=True)
    item_name: Mapped[str] = mapped_column(Text, nullable=False)
    ref_length_mm: Mapped[float] = mapped_column(Numeric(10, 3), nullable=False)
    tol_plus_mm: Mapped[float] = mapped_column(Numeric(10, 3), nullable=False)
    tol_minus_mm: Mapped[float] = mapped_column(Numeric(10, 3), nullable=False)
    px_to_mm_scale: Mapped[float] = mapped_column(Numeric(12, 6), nullable=False)
    oil_threshold: Mapped[float | None] = mapped_column(Numeric(5, 4))
    discolor_threshold: Mapped[float | None] = mapped_column(Numeric(5, 4))
    scratch_threshold: Mapped[float | None] = mapped_column(Numeric(5, 4))
    capture_recipe: Mapped[dict | None] = mapped_column(JsonB)
    expected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    outer_diameter_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), server_default=func.now(), onupdate=func.now()
    )


class ActiveOrder(Base):
    """현재 검사 오더 (active_order, 단일 행 id=1).

    발주마다 품목(모양/외경/개수)·절단 길이가 달라지므로 "지금 검사할 오더"를
    웹(대시보드)에서 설정하면 워커가 폴링(15s 핫리로드 주기)해 재시작 없이
    품목/LOT/작업지시를 전환한다. env AIVIS_ITEM_CODE 고정 방식을 대체한다.
    """

    __tablename__ = "active_order"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    item_code: Mapped[str] = mapped_column(
        Text, ForeignKey("item_master.item_code"), nullable=False
    )
    lot: Mapped[str | None] = mapped_column(Text)
    work_order: Mapped[str | None] = mapped_column(Text)
    #: 검사 단계(=모드) 덮어쓰기. NULL 이면 워커 env(AIVIS_INSPECTION_STAGE).
    #: 한 대로 길이→표면→개수를 번갈아 보는 벤치에서 재시작 없이 바꾸는 용도.
    inspection_stage: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class StationConfig(Base):
    """스테이션(카메라)별 설정 — 검사 모드, (선택) 그 스테이션만의 오더 (station_config).

    2026-10-08: 파이+카메라가 **2대 이상** 설치된다. 오더(품목/LOT)는 두 스테이션이
    같은 것을 보지만 **모드는 스테이션마다 다르다**(컨베이어=길이, 크레이트=개수).
    active_order.inspection_stage 하나로는 한 화면에서 모드를 바꾸면 두 대가
    같이 바뀐다. 그래서 모드만 cam_id 로 분리한다.

    해석 순서(워커): station_config[cam_id] > active_order.inspection_stage > env.
    """

    __tablename__ = "station_config"

    cam_id: Mapped[str] = mapped_column(Text, primary_key=True)
    inspection_stage: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # ---- 스테이션별 오더(2026-12-11, 0015) — 비어 있으면(item_code NULL) 전역 오더를 따른다 ----
    # 2대 구성에서 절단 라인(길이)은 다음 LOT 으로 넘어갔는데 크레이트(개수) 스테이션은 아직 앞 LOT 을
    # 세고 있다. 오더가 전역 하나뿐이면 앞 LOT 의 크레이트가 새 작업지시 실적으로 들어간다.
    # `PUT /master/active/work-order` 에 cam_id 를 주면 그 스테이션만 바뀐다(모드와 같은 방식).
    item_code: Mapped[str | None] = mapped_column(Text)
    lot: Mapped[str | None] = mapped_column(Text)
    work_order: Mapped[str | None] = mapped_column(Text)
    order_updated_by: Mapped[str | None] = mapped_column(Text)
    order_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Inspection(Base):
    """검사 결과 (inspection, 제품 1개 = 1행)."""

    __tablename__ = "inspection"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    lot: Mapped[str] = mapped_column(Text, nullable=False)
    work_order: Mapped[str | None] = mapped_column(Text)
    item_code: Mapped[str | None] = mapped_column(
        Text, ForeignKey("item_master.item_code")
    )
    cam_id: Mapped[str] = mapped_column(Text, nullable=False)
    #: 검사 단계(CUT_LENGTH|POST_WASH_SURFACE). 데이터 정의서 5-3 필수 항목.
    #: 기존 행은 NULL — 단계 구분이 없던 시절의 데이터라 사후 추정하지 않는다.
    inspection_stage: Mapped[str | None] = mapped_column(Text)
    inspected_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False
    )
    # 배치 내 튜브 순번(0=단일 튜브/현행). 자연키 구성요소(ux_insp_natkey).
    tube_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 다발 사진 속 이 튜브의 위치 [x0,y0,x1,y1](원본 화소). 라벨링 강조·튜브 단위 학습셋.
    tube_bbox: Mapped[list | None] = mapped_column(JsonB)
    # 개수 확인(CRATE_COUNT) 결과 — 크레이트에 실제로 담긴 수 / 기준 수(2026-10-14).
    # MES 생산실적의 양품(포장) 수량이 된다. 다른 모드에서는 NULL.
    count_detected: Mapped[int | None] = mapped_column(Integer)
    count_expected: Mapped[int | None] = mapped_column(Integer)
    shift: Mapped[str | None] = mapped_column(Text)
    operator: Mapped[str | None] = mapped_column(Text)

    # 길이
    ref_length_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    meas_length_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    deviation_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    # 길이 측정 시 제품 온도(°C, 2026-10-20). 값이 있으면 길이·편차는 20°C 환산값이다.
    meas_temp_c: Mapped[float | None] = mapped_column(Numeric(5, 2))
    length_verdict: Mapped[str | None] = mapped_column(Text)

    # 표면 (0~1 신뢰도)
    oil_score: Mapped[float | None] = mapped_column(Numeric(5, 4))
    discolor_score: Mapped[float | None] = mapped_column(Numeric(5, 4))
    scratch_score: Mapped[float | None] = mapped_column(Numeric(5, 4))

    # 종합
    final_verdict: Mapped[str] = mapped_column(Text, nullable=False)
    defect_codes: Mapped[list[str] | None] = mapped_column(StringArray)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    raw_image_path: Mapped[str | None] = mapped_column(Text)
    result_image_path: Mapped[str | None] = mapped_column(Text)
    proc_time_ms: Mapped[int | None] = mapped_column(Integer)

    # 운영/재확인
    review_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_verdict: Mapped[str | None] = mapped_column(Text)
    #: 재확인에서 '실제 불량'으로 넣을 때 작업자가 고른 불량유형(미검 입력, 2026-12-11, 0016).
    #: 검사기 판정(defect_codes)은 건드리지 않는다 — 둘을 섞으면 오검·미검을 다시 셀 수 없다.
    manual_defect_codes: Mapped[list[str] | None] = mapped_column(StringArray)
    mes_synced: Mapped[bool] = mapped_column(Boolean, default=False)
    #: MES 수신 확인 시각의 **사본**(2026-12-11, 0015). 평소엔 NULL — 수신 여부는 연계 행
    #: (mes_quality_if.consumed)이 말한다. 수신이 끝난 연계 행을 보관기한(MES_IF_RETENTION_DAYS)으로
    #: 정리할 때 그 행의 consumed_at 을 여기 옮겨 적는다 → 정리 뒤에도 KPI·증빙의 '수신 확인' 이 남는다.
    mes_consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        Index("ix_insp_lot", "lot"),
        Index("ix_insp_time", "inspected_at"),
        # 워치독이 10초마다 '미전송(mes_synced=false) 중 오래된 것' 을 찾는다(2026-12-11, 0015).
        # 색인이 없어 미전송이 0건이어도 매번 표 전체를 훑었다.
        Index("ix_insp_mes_pending", "mes_synced", "inspected_at"),
        Index("ix_insp_item_verdict", "item_code", "final_verdict"),
        # 단계별 정확도·불량률 집계가 기본 조회 축이 된다(품목 × 단계).
        Index("ix_insp_stage", "inspection_stage", "final_verdict"),
        # 자연키 멱등(POST /inspection 재전송 중복 방지, MES idem_key 와 동일 구성).
        # cam_id+inspected_at 선두 → 자연키 동등 조회가 인덱스만으로 즉시 좁혀짐.
        # tube_index 포함: 같은 프레임(배치)의 튜브 N개(0..N-1)를 별도 행으로 저장.
        Index(
            "ux_insp_natkey",
            "cam_id",
            "inspected_at",
            "lot",
            "item_code",
            "tube_index",
            unique=True,
        ),
    )


class KpiManual(Base):
    """KPI 비자동 항목 (kpi_manual)."""

    __tablename__ = "kpi_manual"

    period: Mapped[datetime] = mapped_column(DateTime(timezone=False), primary_key=True)
    claim_count: Mapped[int | None] = mapped_column(Integer)
    workload_index: Mapped[float | None] = mapped_column(Numeric)
    lead_time_days: Mapped[float | None] = mapped_column(Numeric)
    # 출하유출불량률(계약 성과지표) 산출용 — 시스템이 알 수 없는 값이라 수기 입력.
    shipped_qty: Mapped[int | None] = mapped_column(Integer)
    leak_defect_qty: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)


class InspectionLabel(Base):
    """사람이 붙인 정답 라벨 (inspection_label) — 부록 A.5, M16.

    **왜 별도 테이블인가**: inspection.manual_verdict 는 현장 작업자가 NG 를
    재확인한 OK/NG 한 글자다. 모델 학습에는 그것으로 부족하다. "왜 불량인가"
    (유분기인지 변색인지 스크래치인지), "경계 사례인가"까지 있어야 항목별
    정확도(§1.2 목표 95%)를 측정하고 학습셋을 만들 수 있다. 검사 판정을 담는
    inspection 행을 사람이 덧칠하지 않고 별도로 쌓아, 언제든 원 판정과 대조할 수
    있게 한다.

    labels 는 배열이다(부록 A.5): 복합불량은 ["OIL","DIS"] 처럼 기록되고
    §7.2 defect_codes 에 그대로 매핑된다. 빈 배열 = 정상(OK).
    """

    __tablename__ = "inspection_label"

    inspection_id: Mapped[int] = mapped_column(
        ForeignKey("inspection.id", ondelete="CASCADE"), primary_key=True
    )
    labels: Mapped[list[str]] = mapped_column(StringArray, default=list)
    #: 작업자도 OK/NG 가 갈리는 경계 샘플(부록 A.2) — 정확도 95% 돌파의 핵심이라
    #: 버리지 않고 따로 표시해 모은다.
    border: Mapped[bool] = mapped_column(Boolean, default=False)
    #: 길이 정답(mm). 측정 정확도 검증용이라 길이 라벨링 시에만 채운다.
    length_mm_gt: Mapped[float | None] = mapped_column(Numeric(10, 3))
    note: Mapped[str | None] = mapped_column(Text)
    labeled_by: Mapped[str | None] = mapped_column(Text)
    labeled_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )


class AppUser(Base):
    """사용자/권한 (app_user)."""

    __tablename__ = "app_user"

    username: Mapped[str] = mapped_column(Text, primary_key=True)
    pw_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (
        CheckConstraint(
            "role IN ('operator','quality','admin')", name="ck_app_user_role"
        ),
    )


class SysLog(Base):
    """시스템 로그 (sys_log)."""

    __tablename__ = "sys_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )
    level: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JsonB)


class MesQualityIf(Base):
    """MES 연계 스테이징 테이블 (mes_quality_if, §7.3).

    DB 인터페이스 테이블 방식: 검사결과 식별자+판정 핵심값을 INSERT 하면
    MES 가 폴링/트리거로 적재한다.
    멱등키 = lot|item_code|inspected_at|cam_id|tube_index (5요소 — 다발의 튜브마다 한 행).
    """

    __tablename__ = "mes_quality_if"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    inspection_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inspection.id")
    )
    # 멱등키 구성 요소
    lot: Mapped[str] = mapped_column(Text, nullable=False)
    item_code: Mapped[str | None] = mapped_column(Text)
    inspected_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False
    )
    cam_id: Mapped[str] = mapped_column(Text, nullable=False)
    idem_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # 판정 핵심값
    work_order: Mapped[str | None] = mapped_column(Text)
    final_verdict: Mapped[str] = mapped_column(Text, nullable=False)
    defect_codes: Mapped[list[str] | None] = mapped_column(StringArray)
    meas_length_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    deviation_mm: Mapped[float | None] = mapped_column(Numeric(10, 3))
    # MES 생산실적용(2026-10-14): 어느 모드의 결과인지, 다발 몇 번째인지, 재확인 결과,
    # 크레이트 개수. 재확인이 바뀌면 이 행을 고치고 consumed=false 로 되돌린다.
    inspection_stage: Mapped[str | None] = mapped_column(Text)
    tube_index: Mapped[int | None] = mapped_column(Integer)
    manual_verdict: Mapped[str | None] = mapped_column(Text)
    count_detected: Mapped[int | None] = mapped_column(Integer)
    count_expected: Mapped[int | None] = mapped_column(Integer)
    # 연계 상태
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # ---- AIVIS 내부용(2026-12-01, rest 모드 재시도 상태) — **MES 가 읽는 계약 컬럼이 아니다** ----
    # retry_count(위) = 행 거부 횟수. 상대 장애(연결 실패·5xx)로는 오르지 않는다.
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    # 보류: 행 거부가 MES_MAX_RETRY 를 넘었다. 지우지 않는다(mes_synced=false 로 남는다).
    held: Mapped[bool | None] = mapped_column(Boolean, default=False)
    held_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    __table_args__ = (
        Index("ix_mesif_consumed", "consumed"),
        # 재확인 되돌림·워치독·연계 상태가 모두 inspection_id 로 연계 행을 찾는다(2026-12-11, 0015).
        # 색인이 없어 매번 표 전체를 훑었다 — 30만 행에서 1건 22ms(색인 뒤 0.15ms), 행 수에 비례.
        Index("ix_mesif_inspection", "inspection_id"),
    )
