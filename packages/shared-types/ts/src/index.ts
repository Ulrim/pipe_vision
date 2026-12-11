/**
 * AIVIS shared types — TypeScript mirror of packages/shared-types/python/aivis_types.
 *
 * Single source of truth for the frontend (apps/hmi, apps/dashboard).
 * Field names and types MUST stay 1:1 with the pydantic models. See CLAUDE.md §7.
 *
 * Datetime fields are ISO-8601 strings over the wire (FastAPI serializes
 * pydantic `datetime` to ISO strings). `date` fields are "YYYY-MM-DD".
 */

/* =========================================================================
 * Enums (CLAUDE.md §7.2 defect codes, §7.1 role, verdict)
 * String enums so values match the Python str-Enum values exactly.
 * ========================================================================= */

/** 불량유형 코드표 (§7.2). MULTI = 2종 이상 복합. */
export enum DefectCode {
  LEN = "LEN",
  OIL = "OIL",
  DIS = "DIS",
  SCR = "SCR",
  /** 개수 불일치(검출 ≠ expected_count) — 개수 확인 모드의 NG 사유. */
  COUNT = "COUNT",
  MULTI = "MULTI",
}

/** 검사 단계 = 검사 모드 (enums.py InspectionStage). 단계마다 그 항목만 판정한다. */
export enum InspectionStage {
  /** 절단 후 길이 — LEN 만 */
  CUT_LENGTH = "CUT_LENGTH",
  /** 세척 후 표면 — OIL/DIS/SCR 만 */
  POST_WASH_SURFACE = "POST_WASH_SURFACE",
  /** 크레이트 단면 개수 — COUNT 만 */
  CRATE_COUNT = "CRATE_COUNT",
}

/** 판정 결과 — 길이/표면/종합 공통. */
export enum Verdict {
  OK = "OK",
  NG = "NG",
}

/** 사용자 권한 3역할 (§5 M14, §7.1). */
export enum Role {
  OPERATOR = "operator",
  QUALITY = "quality",
  ADMIN = "admin",
}

/** 시스템 로그 분류 (§7.1 sys_log.category). */
export enum LogCategory {
  INSPECT = "inspect",
  DB = "db",
  MES = "mes",
  ERROR = "error",
  USER = "user",
}

/** 촬영 구도 (부록 A.1). */
export enum CameraView {
  END = "END",
  SIDE = "SIDE",
}

/* =========================================================================
 * Master / inspection (mirror of inspection.py)
 * ========================================================================= */

/** 품목/기준정보 (item_master 테이블, §7.1). */
/** 한 프레임당 튜브 개수의 상한. 서버(aivis_types)·분할기(MAX_TUBES_HARD)와
 *  같은 값이어야 한다. 넘으면 분할기가 조용히 깎아 수량이 틀어진다. */
export const MAX_EXPECTED_COUNT = 64;

export interface ItemMaster {
  item_code: string;
  item_name: string;
  ref_length_mm: number;
  tol_plus_mm: number;
  tol_minus_mm: number;
  px_to_mm_scale: number;
  oil_threshold?: number | null;
  discolor_threshold?: number | null;
  scratch_threshold?: number | null;
  capture_recipe?: Record<string, unknown> | null;
  expected_count: number;
  outer_diameter_mm?: number | null;
  version: number;
  updated_by?: string | null;
  updated_at?: string | null; // ISO datetime
}

/** 기준정보 등록 입력(version/updated_* 제외). */
export interface ItemMasterCreate {
  item_code: string;
  item_name: string;
  ref_length_mm: number;
  tol_plus_mm: number;
  tol_minus_mm: number;
  px_to_mm_scale: number;
  oil_threshold?: number | null;
  discolor_threshold?: number | null;
  scratch_threshold?: number | null;
  capture_recipe?: Record<string, unknown> | null;
  expected_count?: number;
  outer_diameter_mm?: number | null;
}

/** 기준정보 수정 입력(부분 갱신). 변경 시 version 자동 증가. */
/** 오더 교체용 치수 사양 — 기준길이·공차만. 보정계수·표면 임계는 못 바꾼다. */
export interface ItemSpecUpdate {
  ref_length_mm: number;
  tol_plus_mm: number;
  tol_minus_mm: number;
  /** 한 프레임당 튜브 수(생략 시 유지). */
  expected_count?: number;
}

export interface ItemMasterUpdate {
  item_name?: string | null;
  ref_length_mm?: number | null;
  tol_plus_mm?: number | null;
  tol_minus_mm?: number | null;
  px_to_mm_scale?: number | null;
  oil_threshold?: number | null;
  discolor_threshold?: number | null;
  scratch_threshold?: number | null;
  capture_recipe?: Record<string, unknown> | null;
  expected_count?: number | null;
  outer_diameter_mm?: number | null;
}

/** 웹 자기보정 입력 (POST /master/items/{item_code}/calibrate, §5 M13).
 * px_to_mm_scale := 기존 scale × (actual_mm / measured_mm). */
export interface CalibrationRequest {
  measured_mm: number;
  actual_mm: number;
}

/** 검사 결과 (inspection 테이블, 제품 1개 = 1행, §7.1). */
export interface InspectionResult {
  id?: number | null; // 적재 시 미지정, 조회 응답에 포함

  // 식별/메타
  lot: string;
  work_order?: string | null;
  item_code: string;
  cam_id: string;
  /** 검사 단계(=모드). 어느 질문에 답한 행인지 — 없으면 단계 구분 이전 데이터. */
  inspection_stage?: InspectionStage | string | null;
  inspected_at: string; // ISO datetime
  tube_index?: number; // 배치 내 튜브 순번(0=단일 튜브/현행, 서버 기본값). 자연키 구성요소(§7.1)
  /** 다발 사진 속 이 튜브의 위치 [x0,y0,x1,y1](원본 화소). 단일 튜브면 없음. */
  tube_bbox?: number[] | null;
  /** 개수 확인(CRATE_COUNT) 실제 개수 / 기준 개수 — MES 포장 실적(2026-10-14). */
  count_detected?: number | null;
  count_expected?: number | null;
  shift?: string | null;
  operator?: string | null;

  // 길이
  ref_length_mm?: number | null;
  meas_length_mm?: number | null;
  deviation_mm?: number | null;
  /** 길이 측정 시 제품 온도(°C, 2026-10-20). 있으면 길이·편차는 20°C 환산값. null = 환산 안 함. */
  meas_temp_c?: number | null;
  length_verdict?: Verdict | null;

  // 표면 (0~1 신뢰도)
  oil_score?: number | null;
  discolor_score?: number | null;
  scratch_score?: number | null;

  // 종합
  final_verdict: Verdict;
  defect_codes: DefectCode[];
  confidence?: number | null;

  raw_image_path?: string | null;
  result_image_path?: string | null;
  proc_time_ms?: number | null;

  // 운영/재확인
  review_flag: boolean;
  manual_verdict?: Verdict | null;
  /** 재확인에서 '실제 불량'으로 넣을 때 작업자가 고른 불량유형(미검 입력). 검사기 판정(defect_codes)은 그대로다. */
  manual_defect_codes?: DefectCode[] | null;
  mes_synced: boolean;
}

/** 재확인 입력 (PATCH /inspection/{id}/review, M10). */
export interface ReviewUpdate {
  manual_verdict: Verdict;
  review_flag?: boolean | null;
  operator?: string | null;
  /** '실제 불량'(manual_verdict=NG)일 때 고른 불량유형. 생략하면 종전 값 유지, OK 면 서버가 비운다. */
  manual_defect_codes?: DefectCode[] | null;
}

/** 검사 이미지 경로 응답 (GET /inspection/{id}/images, M8). */
export interface InspectionImages {
  id: number;
  raw_image_path?: string | null;
  result_image_path?: string | null;
}

/* =========================================================================
 * Vision pipeline intermediate/aggregate outputs (mirror of vision.py)
 * vision-ai produces these; backend stores the InspectionResult.
 * ========================================================================= */

/** 길이 측정 결과 (M3). */
export interface LengthResult {
  ref_length_mm: number;
  meas_length_mm?: number | null;
  deviation_mm?: number | null;
  /** 제품 온도(°C). 있으면 측정 길이는 20°C 환산값. */
  meas_temp_c?: number | null;
  length_verdict: Verdict;
  edge_detected: boolean;
  proc_time_ms: number;
}

/** 표면 결함 판정 결과 (M4). */
export interface SurfaceResult {
  oil_score?: number | null;
  discolor_score?: number | null;
  scratch_score?: number | null;
  surface_verdict: Verdict;
  defect_codes: DefectCode[];
  proc_time_ms: number;
}

/** 종합 판정 결과 (M5) — InspectionResult 적재 직전 비전 최종 산출물. */
export interface VerdictResult {
  final_verdict: Verdict;
  defect_codes: DefectCode[];
  confidence?: number | null;
  review_flag: boolean;
  length: LengthResult;
  surface: SurfaceResult;
  proc_time_ms: number;
}

/* =========================================================================
 * KPI (mirror of kpi.py)
 * ========================================================================= */

/** 비자동 KPI 입력 (kpi_manual 테이블, §1.1). */
export interface KpiManual {
  period: string; // "YYYY-MM-DD" (월 1일)
  claim_count?: number | null;
  workload_index?: number | null;
  lead_time_days?: number | null;
  /** 총 출하수량 — 출하유출불량률(계약 지표) 분모. */
  shipped_qty?: number | null;
  /** 출하 후 고객에서 발견된 부적합 수량 — 출하유출불량률 분자. */
  leak_defect_qty?: number | null;
  note?: string | null;
}

/** KPI 요약 응답 (GET /kpi/summary, §1.1). */
export interface KpiSummary {
  period: string; // 예 "2026-06"

  total_inspected: number;
  defect_count: number;
  process_defect_ppm: number;

  auto_inspected: number;
  auto_inspection_rate_pct: number;

  misjudge_count: number;
  miss_count: number;
  inspection_defect_rate_pct: number;

  stored_count: number;
  mes_synced_count: number;
  storage_mes_rate_pct: number;

  avg_proc_time_ms?: number | null;

  claim_count?: number | null;
  workload_index?: number | null;
  lead_time_days?: number | null;
  shipped_qty?: number | null;
  leak_defect_qty?: number | null;
  /** 출하유출불량률(ppm). 수기 입력이 없으면 null. */
  shipment_leak_ppm?: number | null;

  /** 재확인 대기(재확인 대상인데 아직 사람이 안 봄). 미검이 아니다. */
  pending_review_count?: number | null;
  /** 사람이 재확인한 건수 — 오검·미검을 알 수 있는 표본. */
  audited_count?: number | null;
  /** 오검률(%) = AI NG → 사람 OK, ÷ 총검사. */
  misjudge_rate_pct?: number | null;
  /** 미검률(%) = AI OK → 사람 NG, ÷ 총검사. */
  miss_rate_pct?: number | null;
  /** MES 연계를 무엇으로 셌나: table | rest | rest_fake(가짜 전송 — 증빙 아님). */
  mes_mode?: string | null;
  /** MES 가 실제로 받아갔음이 확인된 건수. */
  mes_consumed_count?: number | null;
  /** 수신 기준 연계율(%) = MES 수신 확인 건수/전체 × 100 (2026-12-01). */
  mes_consumed_rate_pct?: number | null;
  /** 연계율 합격 판정 기준: consumed(MES 수신 확인) | synced(스테이징·전송). */
  mes_rate_basis?: string | null;
  /** Claim 연 누계(해당 연도 1월~해당 월). */
  claim_count_ytd?: number | null;
  /** 이 달 수집용 LOT(TRAIN-…) 으로 빠진 건수 — KPI 에 안 들어갔다. */
  excluded_training_count?: number | null;
  /** 그 달에 검사했지만 아직 DB 에 저장되지 않은 건수(파일 백업, 자동 재처리 대기). 저장·연계율 분모에 들어간다. */
  store_pending_count?: number | null;
}

/* =========================================================================
 * Auth / logs (mirror of auth.py)
 * ========================================================================= */

/** 사용자 등록 입력 (POST /auth/users, M14). */
export interface UserCreate {
  username: string;
  password: string;
  role: Role;
  active: boolean;
}

/** 사용자 공개 정보(비밀번호 제외). */
export interface UserPublic {
  username: string;
  role: Role;
  active: boolean;
}

/** 로그인 입력 (POST /auth/login). */
export interface LoginRequest {
  username: string;
  password: string;
}

/** JWT 토큰 응답. */
export interface TokenResponse {
  access_token: string;
  token_type: string;
  role: Role;
  username: string;
}

/** 시스템 로그 (sys_log 테이블, GET /logs, M15). */
export interface SysLog {
  id?: number | null;
  ts?: string | null; // ISO datetime
  level?: string | null;
  category: LogCategory;
  message?: string | null;
  payload?: Record<string, unknown> | null;
}

/**
 * 라이브 뷰 상태 (GET /system/live/{cam_id}, 2026-10-20).
 * 설치할 때 카메라 위치·초점·노출·검사 영역을 맞추는 화면이 읽는다.
 * 영상은 API 메모리에만 있다 — 검사 기록이 아니다.
 */
export interface LiveViewState {
  cam_id: string;
  /** 화면이 켜 둔 상태(워커가 아직 안 보냈어도 true). */
  requested: boolean;
  /** 최근 몇 초 안에 프레임이 왔다. */
  streaming: boolean;
  requested_until?: string | null;
  /** 한 번 켜서 볼 수 있는 남은 시간(초). 0 이면 다시 켜야 한다. */
  session_left_s?: number | null;
  frame_at?: string | null;
  age_s?: number | null;
  /** 프레임 번호 — 바뀌면 frame.jpg 를 다시 받는다. */
  seq: number;
  capture_pending: boolean;
  /** 초점 지수(검사 영역 라플라시안 분산). 절대값보다 최고값 대비가 의미 있다. */
  focus?: number | null;
  focus_peak?: number | null;
  brightness?: number | null;
  saturated_pct?: number | null;
  dark_pct?: number | null;
  width?: number | null;
  height?: number | null;
  /** 검사 영역 [x0,y0,x1,y1] 화면 비율. 없으면 전체. */
  roi?: number[] | null;
  trigger?: { mode?: string; motion?: number; change?: number } | null;
}
