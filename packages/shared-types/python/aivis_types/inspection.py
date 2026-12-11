"""검사결과 / 기준정보 스키마 (CLAUDE.md §7.1, §5 M7,M8,M13).

InspectionResult 는 inspection 테이블(제품 1개 = 1행)과 1:1 매핑된다.
ItemMaster 는 item_master 테이블 컬럼을 그대로 미러링한다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import DefectCode, InspectionStage, Verdict


#: 한 프레임당 튜브 개수의 상한. vision 의 MAX_TUBES_HARD 와 같은 값이어야
#: 한다 — 분할기가 조용히 깎는 대신 설정 시점에 거부하기 위한 경계다.
MAX_EXPECTED_COUNT = 64


class ItemMaster(BaseModel):
    """품목/기준정보 (item_master 테이블, §7.1)."""

    model_config = ConfigDict(use_enum_values=True)

    item_code: str = Field(..., description="품목 코드(PK)")
    item_name: str = Field(..., description="품목명")
    ref_length_mm: float = Field(..., description="기준 길이(mm)")
    tol_plus_mm: float = Field(..., description="허용 공차 +(mm)")
    tol_minus_mm: float = Field(..., description="허용 공차 -(mm)")
    px_to_mm_scale: float = Field(..., description="픽셀-mm 환산 계수(품목별 보정)")
    oil_threshold: Optional[float] = Field(None, description="유분기 임계 0~1")
    discolor_threshold: Optional[float] = Field(None, description="변색 임계 0~1")
    scratch_threshold: Optional[float] = Field(None, description="스크래치 임계 0~1")
    capture_recipe: Optional[Dict[str, Any]] = Field(
        None, description="촬영 레시피(노출/게인/조명) JSON"
    )
    expected_count: int = Field(
        1,
        ge=1,
        le=MAX_EXPECTED_COUNT,
        description="한 프레임(오더)당 튜브 개수. 기본 1(단일 튜브)",
    )
    outer_diameter_mm: Optional[float] = Field(
        None, description="튜브 외경(mm). 단면/직경 검증·세그멘테이션 힌트용"
    )
    version: int = Field(1, ge=1, description="기준정보 버전(변경 시 증가)")
    updated_by: Optional[str] = Field(None, description="최종 수정자")
    updated_at: Optional[datetime] = Field(None, description="최종 수정 시각")


class ItemMasterCreate(BaseModel):
    """기준정보 등록 입력(version/updated_* 제외)."""

    model_config = ConfigDict(use_enum_values=True)

    item_code: str
    item_name: str
    ref_length_mm: float
    tol_plus_mm: float
    tol_minus_mm: float
    px_to_mm_scale: float
    oil_threshold: Optional[float] = None
    discolor_threshold: Optional[float] = None
    scratch_threshold: Optional[float] = None
    capture_recipe: Optional[Dict[str, Any]] = None
    expected_count: int = Field(1, ge=1, le=MAX_EXPECTED_COUNT)
    outer_diameter_mm: Optional[float] = None


class ItemMasterUpdate(BaseModel):
    """기준정보 수정 입력(부분 갱신). 변경 시 version 자동 증가."""

    model_config = ConfigDict(use_enum_values=True)

    item_name: Optional[str] = None
    ref_length_mm: Optional[float] = None
    tol_plus_mm: Optional[float] = None
    tol_minus_mm: Optional[float] = None
    px_to_mm_scale: Optional[float] = None
    oil_threshold: Optional[float] = None
    discolor_threshold: Optional[float] = None
    scratch_threshold: Optional[float] = None
    capture_recipe: Optional[Dict[str, Any]] = None
    expected_count: Optional[int] = Field(None, ge=1, le=MAX_EXPECTED_COUNT)
    outer_diameter_mm: Optional[float] = None


class ItemSpecUpdate(BaseModel):
    """오더 교체용 치수 사양 입력 — 기준길이와 허용공차만 바꾼다.

    ItemMasterUpdate 와 따로 두는 이유: 오더가 바뀔 때 현장에서 고치는 것은
    **이 세 값뿐**이다. 전체 갱신 스키마를 라인에 열어주면 px→mm 보정계수나
    표면 임계값까지 실수로 바꿀 수 있다. 바꿀 수 있는 것을 좁혀 사고를 막는다.

    셋 다 필수다. 부분 입력을 허용하면 "공차는 그대로겠지" 하고 넘어간 값이
    실제로는 이전 오더 값인 채로 판정이 돈다.
    """

    ref_length_mm: float = Field(..., gt=0, description="기준 길이(mm)")
    tol_plus_mm: float = Field(..., ge=0, description="허용 공차 + (mm)")
    tol_minus_mm: float = Field(..., ge=0, description="허용 공차 − (mm)")
    #: 한 프레임당 튜브 수. 길이·공차와 달리 **선택**이다 — 빼먹어도 개수
    #: 불일치로 드러나 NG 가 뜨지만, 공차를 빼먹으면 틀린 기준으로 조용히
    #: 합격 판정이 난다. 사고의 무게가 달라 필수 여부를 다르게 둔다.
    expected_count: Optional[int] = Field(
        None, ge=1, le=MAX_EXPECTED_COUNT, description="한 프레임당 튜브 수(생략 시 유지)"
    )

    @model_validator(mode="after")
    def _check(self) -> "ItemSpecUpdate":
        if self.tol_plus_mm <= 0 and self.tol_minus_mm <= 0:
            raise ValueError("공차가 양쪽 모두 0 이면 전부 불량이 된다")
        if self.tol_plus_mm >= self.ref_length_mm or self.tol_minus_mm >= self.ref_length_mm:
            raise ValueError("공차가 기준 길이보다 크거나 같다 — 입력을 확인하라")
        return self


class CalibrationRequest(BaseModel):
    """웹 자기보정 입력 (POST /master/items/{item_code}/calibrate, §5 M13).

    기준품(알려진 길이)을 검사해 시스템이 낸 measured_mm 와 실제값 actual_mm 을
    입력하면 px_to_mm_scale 을 `기존 scale × (actual_mm / measured_mm)` 로 갱신한다.
    """

    model_config = ConfigDict(use_enum_values=True)

    measured_mm: float = Field(..., gt=0, description="시스템이 측정한 길이(mm)")
    actual_mm: float = Field(..., gt=0, description="기준품의 실제 길이(mm)")


class InspectionResult(BaseModel):
    """검사 결과 (inspection 테이블, 제품 1개 = 1행, §7.1).

    비전 워커가 POST /inspection 으로 적재하는 본문 + DB 조회 응답에 공통 사용.
    id/mes_synced 는 적재 시 미지정(서버가 채움), 조회 응답엔 포함.
    """

    model_config = ConfigDict(use_enum_values=True)

    id: Optional[int] = Field(None, description="PK(BIGSERIAL). 적재 시 미지정")

    # 식별/메타 (§7.1, M7)
    lot: str = Field(..., description="LOT 번호")
    work_order: Optional[str] = Field(None, description="작업지시 번호")
    item_code: str = Field(..., description="품목 코드(item_master FK)")
    cam_id: str = Field(..., description="카메라 ID")
    inspection_stage: Optional[InspectionStage] = Field(
        None,
        description=(
            "검사 단계(CUT_LENGTH=절단 후 길이 / POST_WASH_SURFACE=세척 후 표면). "
            "데이터 정의서 5-3 필수 항목 — 워커 설정으로 스테이션마다 고정한다."
        ),
    )
    inspected_at: datetime = Field(..., description="검사 시각")
    tube_index: int = Field(
        0,
        ge=0,
        description="배치 내 튜브 순번(0=단일 튜브/현행). 같은 프레임의 튜브 N개를 "
        "구분하는 자연키 구성요소(§7.1)",
    )
    tube_bbox: Optional[list[int]] = Field(
        None,
        description="다발 사진에서 이 튜브의 위치 [x0,y0,x1,y1](원본 화소). 단일 튜브면 없음. "
        "라벨링 화면 강조·데이터셋 튜브 단위 자르기에 쓴다(2026-10-11)",
    )
    count_detected: Optional[int] = Field(
        None, ge=0, description="개수 확인(CRATE_COUNT) 실제 개수 — MES 포장 실적(2026-10-14)"
    )
    count_expected: Optional[int] = Field(
        None, ge=0, description="개수 확인(CRATE_COUNT) 기준 개수"
    )
    shift: Optional[str] = Field(None, description="작업 교대")
    operator: Optional[str] = Field(None, description="작업자")

    # 길이
    ref_length_mm: Optional[float] = Field(None, description="기준 길이(mm)")
    meas_length_mm: Optional[float] = Field(None, description="측정 길이(mm)")
    deviation_mm: Optional[float] = Field(None, description="편차(mm)")
    meas_temp_c: Optional[float] = Field(
        None,
        description="길이 측정 시 제품 온도(°C, 2026-10-20). 있으면 meas_length_mm·deviation_mm 은 "
        "20°C 환산값. None = 환산 안 함.",
    )
    length_verdict: Optional[Verdict] = Field(None, description="길이 판정 OK/NG")

    # 표면 (0~1 신뢰도)
    oil_score: Optional[float] = Field(None, ge=0.0, le=1.0, description="유분기 신뢰도")
    discolor_score: Optional[float] = Field(None, ge=0.0, le=1.0, description="변색 신뢰도")
    scratch_score: Optional[float] = Field(None, ge=0.0, le=1.0, description="스크래치 신뢰도")

    # 종합
    final_verdict: Verdict = Field(..., description="최종 판정 OK/NG")
    defect_codes: List[DefectCode] = Field(
        default_factory=list, description="불량유형 코드 배열(§7.2)"
    )
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="종합 신뢰도")

    raw_image_path: Optional[str] = Field(None, description="원본 이미지 경로(MinIO/NAS)")
    result_image_path: Optional[str] = Field(None, description="판정 오버레이 이미지 경로")
    proc_time_ms: Optional[int] = Field(
        None, ge=0, description="이미지 취득~저장 처리시간(ms). 처리속도 KPI"
    )

    # 운영/재확인
    review_flag: bool = Field(False, description="오검/미검 후보(재확인 대상)")
    manual_verdict: Optional[Verdict] = Field(None, description="작업자 재확인 결과")
    manual_defect_codes: Optional[List[DefectCode]] = Field(
        None,
        description="작업자가 재확인에서 '실제 불량'으로 넣을 때 고른 불량유형(미검 입력, 2026-12-11). "
        "검사기 판정(defect_codes)은 바뀌지 않는다",
    )
    mes_synced: bool = Field(False, description="MES 연계 완료 여부")


class ReviewUpdate(BaseModel):
    """검사결과 재확인 입력 (PATCH /inspection/{id}/review, M10)."""

    model_config = ConfigDict(use_enum_values=True)

    manual_verdict: Verdict = Field(..., description="작업자 재확인 판정 OK/NG")
    review_flag: Optional[bool] = Field(
        None, description="재확인 처리 후 플래그(미지정 시 False로 해제)"
    )
    operator: Optional[str] = Field(None, description="재확인 수행 작업자")
    manual_defect_codes: Optional[List[DefectCode]] = Field(
        None,
        description="'실제 불량'(manual_verdict=NG)으로 넣을 때 작업자가 고른 불량유형. "
        "생략하면 종전 값을 그대로 둔다. manual_verdict=OK 면 서버가 비운다",
    )


class InspectionImages(BaseModel):
    """검사 이미지 경로 응답 (GET /inspection/{id}/images, M8)."""

    id: int
    raw_image_path: Optional[str] = None
    result_image_path: Optional[str] = None
