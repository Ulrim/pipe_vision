/**
 * AIVIS 대시보드 엔드포인트 (CLAUDE.md §7.4, docs/API.md).
 * 모든 응답 타입은 @aivis/shared-types. 신규 타입 정의 금지(쿼리 입력만 로컬 정의).
 */
import type {
  InspectionResult,
  InspectionImages,
  ItemMaster,
  ItemMasterUpdate,
  CalibrationRequest,
  KpiSummary,
  KpiManual,
  LiveViewState,
  LoginRequest,
  TokenResponse,
} from "@aivis/shared-types";
import { requestJson, requestBlob, requestImageBlob, toQuery } from "./client";

/* ---------------- 인증 (§7 7) ---------------- */
export function login(body: LoginRequest): Promise<TokenResponse> {
  return requestJson<TokenResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/* ---------------- 검사이력 (M11, M8) ---------------- */
export interface InspectionQuery {
  lot?: string;
  item?: string;
  from?: string;
  to?: string;
  verdict?: string;
  /** 스테이션(카메라) — 2대 구성에서 라인별로 본다. */
  cam_id?: string;
  /** 검사 모드(CUT_LENGTH|POST_WASH_SURFACE|CRATE_COUNT). */
  stage?: string;
  limit?: number;
  offset?: number;
}

/** GET /inspection — 필터 조회(서버 페이지네이션). */
export function fetchInspections(
  q: InspectionQuery = {},
): Promise<InspectionResult[]> {
  return requestJson<InspectionResult[]>(`/inspection${toQuery({ ...q })}`);
}

/** GET /inspection/stats 응답 — 서버가 전 건을 집계(표본 아님). */
export interface InspectionStatsResponse {
  total: number;
  ng: number;
  by_code: { code: string; count: number }[];
  /** 한국 시각 기준 월. */
  monthly: { month: string; total: number; ng: number; defect_rate_pct: number }[];
}

export interface InspectionStatsQuery {
  item?: string;
  from?: string;
  to?: string;
  cam_id?: string;
  stage?: string;
}

/**
 * GET /inspection/stats — 불량유형 분포·월별 불량률(서버 집계).
 * 종전에는 행 5,000건을 받아 화면에서 셌는데 목록 API 상한(2,000)을 넘어
 * 요청이 실패했다(2026-10-10 점검). 행을 내려받지 않는다.
 */
export function fetchInspectionStats(
  q: InspectionStatsQuery = {},
): Promise<InspectionStatsResponse> {
  return requestJson<InspectionStatsResponse>(`/inspection/stats${toQuery({ ...q })}`);
}

/** LOT 종합 판정의 모드(스테이션)별 집계. */
export interface LotStageSummary {
  stage: string;
  label: string;
  cam_ids: string[];
  total: number;
  ng: number;
  ng_rate_pct: number;
  by_code: Record<string, number>;
  pending_review: number;
  first_at: string | null;
  last_at: string | null;
}

/** GET /inspection/lot-summary — LOT 단위 통합 판정(모드별 결과를 합친 결론). */
export interface LotSummary {
  lot: string;
  item_codes: string[];
  final_verdict: "OK" | "NG" | "INCOMPLETE" | "NONE";
  reasons: string[];
  required_stages: string[];
  missing_stages: string[];
  stages: LotStageSummary[];
}

export function fetchLotSummary(lot: string): Promise<LotSummary> {
  return requestJson<LotSummary>(`/inspection/lot-summary${toQuery({ lot })}`);
}

/** GET /inspection/{id} — 단건. */
export function fetchInspection(id: number): Promise<InspectionResult> {
  return requestJson<InspectionResult>(`/inspection/${id}`);
}

/** GET /inspection/{id}/images — 원본/결과 이미지 경로. */
export function fetchInspectionImages(id: number): Promise<InspectionImages> {
  return requestJson<InspectionImages>(`/inspection/${id}/images`);
}

/** 검사 이미지 종류(raw=원본, result=판정 오버레이). */
export type InspectionImageKind = "raw" | "result";

/**
 * GET /inspection/{id}/images/{kind} — 이미지 바이트(image/jpeg, JWT 필요).
 * <img src> 는 Authorization 헤더를 못 싣으므로 fetch→Blob→objectURL 경로 사용.
 */
export function fetchInspectionImageBlob(
  id: number,
  kind: InspectionImageKind,
): Promise<Blob> {
  return requestImageBlob(`/inspection/${id}/images/${kind}`);
}

/* ---------------- KPI (M12, §1.1) ---------------- */
/** GET /kpi/summary?period=YYYY-MM. */
export function fetchKpiSummary(period: string): Promise<KpiSummary> {
  return requestJson<KpiSummary>(`/kpi/summary${toQuery({ period })}`);
}

/** 인수 기준 목표치 1행 (GET /kpi/targets). 서버가 단일 출처. */
export interface KpiTarget {
  key: string;
  label: string;
  label_en: string;
  target_text: string;
  target_value: number;
  direction: "lower" | "higher";
  /** 구축 전 기준값(전후 비교). 구축 전 수치가 없는 지표는 null. */
  baseline_value?: number | null;
  /** 목표 출처: plan(사업계획서·개발지침) | contract(협약 성과지표). */
  profile?: "plan" | "contract";
}

/** GET /kpi/targets — 리포트와 화면이 공유하는 목표치. */
export function fetchKpiTargets(): Promise<KpiTarget[]> {
  return requestJson<KpiTarget[]>("/kpi/targets");
}

/** POST /kpi/manual — 작업공수/리드타임/Claim/출하수량 upsert(quality+). */
export function upsertKpiManual(body: KpiManual): Promise<KpiManual> {
  return requestJson<KpiManual>("/kpi/manual", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/* ---------------- 월간 리포트 미리보기 (M12) ---------------- */

/** §1.1/§1.2 목표 대비 달성 1행. achieved: null = 판정보류(실적 없음). */
export interface ReportTarget {
  key: string;
  label: string;
  label_en: string;
  target: string;
  /** 구축 전 기준값 문자열("-" = 구축 전 수치 없음). */
  baseline?: string;
  actual: string;
  achieved: boolean | null;
}

export interface ReportDefect {
  code: string;
  label: string;
  count: number;
}

export interface ReportDaily {
  date: string;
  inspected: number;
  defects: number;
  /** 일자별 공정불량률(ppm) — 추세 차트용. */
  ppm: number;
}

/**
 * GET /kpi/report/preview 응답. PDF/XLSX 와 **동일한 서버 집계**를 그대로
 * 받아 화면에 그린다(화면과 파일의 숫자가 어긋나지 않게 단일 산출원 사용).
 */
export interface ReportPreview {
  period: string;
  summary: KpiSummary;
  proc_time: { p50: number | null; p95: number | null; p99: number | null };
  targets: ReportTarget[];
  defects: ReportDefect[];
  daily: ReportDaily[];
}

/** GET /kpi/report/preview?period= — 리포트 미리보기 데이터. */
export function fetchKpiReportPreview(period: string): Promise<ReportPreview> {
  return requestJson<ReportPreview>(`/kpi/report/preview${toQuery({ period })}`);
}

export type ReportFormat = "pdf" | "xlsx";

/** GET /kpi/report?period=&fmt= — 월간 리포트 파일(Blob). */
export function fetchKpiReport(
  period: string,
  fmt: ReportFormat,
): Promise<{ blob: Blob; filename: string | null }> {
  return requestBlob(`/kpi/report${toQuery({ period, fmt })}`);
}

/* ---------------- 기준정보 (M13) ---------------- */
/** GET /master/items — 목록. */
export function fetchItems(): Promise<ItemMaster[]> {
  return requestJson<ItemMaster[]>("/master/items");
}

/** GET /master/items/{code} — 단건. */
export function fetchItem(code: string): Promise<ItemMaster> {
  return requestJson<ItemMaster>(`/master/items/${encodeURIComponent(code)}`);
}

/** PUT /master/items/{code} — 부분 갱신(version +1). quality+ 권한 토큰 필요. */
export function updateItem(
  code: string,
  body: ItemMasterUpdate,
): Promise<ItemMaster> {
  return requestJson<ItemMaster>(`/master/items/${encodeURIComponent(code)}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/**
 * POST /master/items/{code}/calibrate — 웹 자기보정(quality+ 권한).
 * px_to_mm_scale := 기존 scale × (actual_mm / measured_mm), version +1.
 * 갱신된 ItemMaster 반환.
 */
export function calibrateItem(
  code: string,
  body: CalibrationRequest,
): Promise<ItemMaster> {
  return requestJson<ItemMaster>(
    `/master/items/${encodeURIComponent(code)}/calibrate`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}

/* ---------------- 현재 검사 오더 (발주 기반 전환) ---------------- */

/**
 * 현재 검사 오더. 발주마다 품목(모양/외경/개수)·절단 길이가 달라지므로,
 * 여기서 설정하면 라즈베리파이 워커가 폴링(15초 주기)해 재시작 없이
 * 품목/LOT/작업지시를 전환한다. 미설정이면 워커는 env 기본 품목 유지.
 */
export interface ActiveOrder {
  item_code: string;
  lot: string | null;
  work_order: string | null;
  updated_by: string | null;
  updated_at: string | null;
  /** 수집용 LOT(TRAIN-…) — 이 오더의 결과는 KPI·MES 에서 빠진다. */
  training?: boolean;
}

export interface ActiveOrderIn {
  item_code: string;
  lot: string | null;
  work_order: string | null;
}

/** GET /master/active — 미설정이면 null. */
export function fetchActiveOrder(): Promise<ActiveOrder | null> {
  return requestJson<ActiveOrder | null>("/master/active");
}

/** PUT /master/active — 오더 설정(quality+). 404=품목 없음. */
export function putActiveOrder(body: ActiveOrderIn): Promise<ActiveOrder> {
  return requestJson<ActiveOrder>("/master/active", {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/**
 * DELETE /master/active/work-order — 작업지시를 검사기에서 뗀다(작업자+, 2026-12-02).
 * LOT·작업지시 번호만 비운다(품목·검사 모드는 그대로). woNo 를 주면 지금 걸린 것이 그 번호일
 * 때만 뗀다. 완료·취소한 작업지시의 LOT 으로 검사 결과가 계속 쌓이지 않게 한다.
 */
export function releaseWorkOrder(woNo?: string): Promise<ActiveOrder | null> {
  const qs = woNo ? `?work_order=${encodeURIComponent(woNo)}` : "";
  return requestJson<ActiveOrder | null>(`/master/active/work-order${qs}`, { method: "DELETE" });
}

/** DELETE /master/active — 오더 해제(quality+). */
export function clearActiveOrder(): Promise<void> {
  return requestJson<void>("/master/active", { method: "DELETE" });
}

/* ---------------- 시스템 모니터링 (현장 라즈베리파이 원격 감시) ---------------- */

/** 라즈베리파이 하드웨어 자원. 측정 불가 항목은 null(0 과 구분해야 함). */
export interface SystemResources {
  cpu_temp_c: number | null;
  cpu_percent: number | null;
  load_1m: number | null;
  mem_total_mb: number | null;
  mem_used_mb: number | null;
  mem_percent: number | null;
  disk_total_gb: number | null;
  disk_used_gb: number | null;
  disk_percent: number | null;
  /** true = 전원 부족/과열로 CPU 스로틀 감지. */
  throttled: boolean | null;
}

export type WorkerState = "up" | "stale" | "down";

/** 스테이션(카메라) 하나의 워커 상태 — 2대 구성에서 한 대만 죽어도 보이게. */
export interface WorkerStatus {
  cam_id: string;
  state: WorkerState;
  last_seen_s: number | null;
  /** 그 스테이션이 지금 도는 검사 모드(하트비트). 모르면 null. */
  stage: string | null;
}

/** 워커는 하트비트 지연을 stale 로 구분(정지와 다름). */
export interface SystemServices {
  db: "up" | "down";
  /** 가장 최근에 응답한 스테이션 기준(단일 구성 호환). 2대 이상이면 workers 를 본다. */
  worker: WorkerState;
  worker_last_seen_s: number | null;
  /** 스테이션별 상태(cam_id 순). 하트비트가 한 번도 없으면 빈 배열. */
  workers: WorkerStatus[];
}

export interface SystemInspectionWindow {
  total: number;
  ng: number;
  ng_rate_pct: number;
}

export interface SystemInspection {
  last_hour: SystemInspectionWindow;
  today: SystemInspectionWindow;
  avg_proc_time_ms: number | null;
  p95_proc_time_ms: number | null;
  last_inspected_at: string | null;
  mes_pending: number;
}

export interface SystemError {
  ts: string;
  message: string;
}

/** GET /system/status 응답(operator+). */
export interface SystemStatus {
  ts: string;
  system: SystemResources;
  services: SystemServices;
  inspection: SystemInspection;
  active_order: {
    item_code: string;
    lot: string | null;
    work_order: string | null;
  } | null;
  recent_errors: SystemError[];
}

/* ---------------- 실시간 현황: 파이 여러 대 (GET /system/stations) ---------------- */

export interface StationWindow {
  total: number;
  ng: number;
  ng_rate_pct: number;
}

/** NG 사유를 수치로 적기 위한 그 품목의 기준. */
export interface StationLimits {
  ref_length_mm: number | null;
  tol_plus_mm: number | null;
  tol_minus_mm: number | null;
  oil_threshold: number | null;
  discolor_threshold: number | null;
  scratch_threshold: number | null;
  expected_count: number | null;
}

/** 스테이션의 마지막 검사 1건(다발이면 NG 튜브가 대표). */
export interface StationLatest {
  id: number;
  inspected_at: string;
  lot: string;
  item_code: string | null;
  inspection_stage: string | null;
  final_verdict: string;
  defect_codes: string[];
  meas_length_mm: number | null;
  deviation_mm: number | null;
  length_verdict: string | null;
  oil_score: number | null;
  discolor_score: number | null;
  scratch_score: number | null;
  review_flag: boolean;
  has_result_image: boolean;
  has_raw_image: boolean;
  frame_total: number;
  frame_ng: number;
  limits: StationLimits | null;
}

/** 그 파이 자신의 상태(하트비트). 구 워커면 null. */
export interface StationHost {
  cpu_temp_c: number | null;
  cpu_percent: number | null;
  load_1m: number | null;
  mem_percent: number | null;
  disk_percent: number | null;
  disk_free_gb: number | null;
  throttled: boolean | null;
  /** 제품 온도(길이 20°C 환산용, 2026-10-20). 온도계를 안 쓰면 없음. */
  product_temp_c?: number | null;
  temp_source?: string | null;
  /** 온도계를 쓰는데 값이 없는 사유 — 이때 길이는 환산되지 않는다. */
  temp_error?: string | null;
  /** 현장 NAS 사진 보관(2026-10-21). 안 쓰면 없음. */
  nas_ok?: boolean | null;
  nas_pending?: number | null;
  nas_dropped?: number | null;
  nas_error?: string | null;
}

export interface StationLive {
  cam_id: string;
  state: WorkerState;
  last_seen_s: number | null;
  stage: string | null;
  item_code: string | null;
  expected: number | null;
  detected: number | null;
  mismatch: boolean | null;
  error: string | null;
  proc_time_ms: number | null;
  /** 마지막 사이클 단계별 ms(취득·판정·저장·전체·1개당·개수·직전 전송). */
  timings?: {
    grab_ms?: number; infer_ms?: number; save_ms?: number; total_ms?: number;
    per_ea_ms?: number; n?: number; post_ms?: number;
  } | null;
  /** 센서 트리거 대기 중(제품 없음 — 촬영 안 함). */
  waiting?: boolean;
  /** 지금 찍고 있는 LOT. */
  lot?: string | null;
  /** 수집용 LOT(TRAIN-…) 촬영 중 — KPI·MES 에서 빠진다. */
  training?: boolean;
  host: StationHost | null;
  last_hour: StationWindow;
  today: StationWindow;
  latest: StationLatest | null;
}

export interface StationsResponse {
  ts: string;
  stations: StationLive[];
}

/** GET /system/stations — 스테이션별 실시간 현황(operator+). */
export function fetchStations(): Promise<StationsResponse> {
  return requestJson<StationsResponse>("/system/stations");
}

/** GET /system/status — 현장 장비 상태 스냅샷(5초 주기 폴링용). */
export function fetchSystemStatus(): Promise<SystemStatus> {
  return requestJson<SystemStatus>("/system/status");
}

/* ---------------- 프로그램 업데이트 (현장 사용자용, admin 전용) ---------------- */

/**
 * 현재 설치본 정보. 현장 담당자에게 커밋 해시는 의미가 없으므로 화면은
 * date(설치 날짜)·subject(한 줄 설명)를 앞세우고 commit/branch 는 보조로만 쓴다.
 * available=false = 자동 업데이트가 불가한 설치 형태(git 체크아웃 아님).
 */
export interface UpdateVersion {
  available: boolean;
  commit: string | null;
  date: string | null;
  subject: string | null;
  branch: string | null;
  /**
   * 업데이트 후 프로그램이 **스스로 다시 시작할 수 있는 설치인가**
   * (부팅 자동시작 유닛 등록 여부). false 면 파일만 갱신되고 재시작을
   * 건너뛰므로, 화면에 "완료"가 떠도 실행 중인 프로그램은 이전 버전이다.
   * 비개발자는 이를 알아챌 수 없으므로 화면이 반드시 미리 안내해야 한다.
   */
  restart_supported: boolean;
}

/** 업데이트 진행 상태(화면이 3초 주기로 폴링해 그대로 표시). */
export interface UpdateProgress {
  state: "idle" | "running" | "success" | "failed";
  started_at: number | null;
  finished_at: number | null;
  exit_code: number | null;
  log_tail: string[];
}

/** 자동 업데이트(매일 새벽 타이머 — scripts/aivis-autoupdate.sh) 상태. */
export interface UpdateAuto {
  /** 타이머가 설치돼 있는가. false 면 켜져 있어도 돌지 않는다(설치 안내를 보여 준다). */
  installed: boolean;
  enabled: boolean;
  /** 환경변수(AIVIS_AUTO_UPDATE=off)로 꺼 둔 경우 — 화면에서 켤 수 없다. */
  locked_off?: boolean;
  schedule: string | null;
  last_run_at: number | null;
  result: "updated" | "up_to_date" | "skipped" | "rolled_back" | "failed" | null;
  message: string | null;
  last_applied_at: number | null;
}

export interface UpdateInfo {
  current: UpdateVersion;
  progress: UpdateProgress;
  /** 옛 서버에는 없다. */
  auto?: UpdateAuto | null;
}

/** PUT /system/update/auto — 자동 업데이트 켜기·끄기(admin). */
export function setUpdateAuto(enabled: boolean): Promise<UpdateAuto> {
  return requestJson<UpdateAuto>("/system/update/auto", {
    method: "PUT",
    body: JSON.stringify({ enabled }),
  });
}

/** 원격 최신본 확인 결과. behind=0 이면 최신, reachable=false 면 인터넷/저장소 접근 실패. */
export interface UpdateRemote {
  reachable: boolean;
  behind: number | null;
  latest_date: string | null;
  latest_subject: string | null;
  error: string | null;
}

export interface UpdateStartResult {
  started: boolean;
  message: string;
}

/**
 * GET /system/update — 현재 버전 + 진행 상태(admin).
 * 네트워크를 쓰지 않아 가볍다. 업데이트 중에는 이 요청이 API 재시작으로
 * 잠시 실패할 수 있으며, 화면은 그 구간을 정상(재시작 중)으로 처리한다.
 */
export function fetchUpdateInfo(): Promise<UpdateInfo> {
  return requestJson<UpdateInfo>("/system/update");
}

/** POST /system/update/check — 새 버전 확인만(원격 조회, 설치본 미변경, admin). */
export function checkUpdate(): Promise<UpdateRemote> {
  return requestJson<UpdateRemote>("/system/update/check", { method: "POST" });
}

/**
 * POST /system/update/start — 업데이트 시작(admin).
 * 분리 프로세스로 수 분간 진행되고 완료 후 서비스(API 포함)가 자동 재시작된다.
 */
export function startUpdate(): Promise<UpdateStartResult> {
  return requestJson<UpdateStartResult>("/system/update/start", {
    method: "POST",
  });
}

/* ---------------- 정답 라벨링 (부록 A.2/A.5, M16) ---------------- */

/** 라벨링 대기 1건 (GET /labels/queue). */
export interface LabelQueueItem {
  inspection_id: number;
  lot: string;
  item_code?: string | null;
  inspected_at: string;
  final_verdict?: string | null;
  defect_codes: string[];
  review_flag: boolean;
  meas_length_mm?: number | null;
  has_result_image: boolean;
  has_raw_image: boolean;
  cam_id?: string | null;
  inspection_stage?: string | null;
  /** 다발 사진 안의 튜브 순서(0-base). 화면·오버레이 표기는 #(tube_index+1). */
  tube_index?: number;
  /** 같은 사진의 튜브 수. 1 이면 단일 제품 사진. */
  frame_total?: number;
  /** 이 튜브의 원본 프레임 픽셀 박스 [x0, y0, x1, y1]. */
  tube_bbox?: number[] | null;
  /** 수집용 LOT(TRAIN-…) — KPI·MES 에서 빠진다. */
  training?: boolean;
}

/** 저장된 라벨 1건. labels 빈 배열 = 정상(OK). */
export interface LabelOut {
  inspection_id: number;
  labels: string[];
  border: boolean;
  length_mm_gt?: number | null;
  note?: string | null;
  labeled_by?: string | null;
  labeled_at?: string | null;
}

/** 클래스별 라벨링 진척 vs 부록 A.2 목표수량. */
export interface LabelProgress {
  labeled_total: number;
  unlabeled_total: number;
  border_count: number;
  by_class: Record<string, { count: number; target: number }>;
}

/**
 * GET /labels/queue — 값이 큰 것부터(재확인 대상 → NG → 나머지).
 * 라벨링은 사람 시간이 드는 일이라 순서가 곧 비용이다.
 */
export function fetchLabelQueue(limit = 30, itemCode?: string): Promise<LabelQueueItem[]> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (itemCode) q.set("item_code", itemCode);
  return requestJson<LabelQueueItem[]>(`/labels/queue?${q.toString()}`);
}

/** GET /labels/progress — 무엇이 부족한지. */
export function fetchLabelProgress(): Promise<LabelProgress> {
  return requestJson<LabelProgress>("/labels/progress");
}

/** GET /labels/export 응답 — labeling.cli dataset --manifest 에 그대로 넣는다. */
export interface LabelExport {
  generated_at: string;
  item_code: string | null;
  count: number;
  items: Record<string, unknown>[];
}

/** GET /labels/export — 정답 매니페스트(quality+). */
export function fetchLabelExport(itemCode?: string): Promise<LabelExport> {
  return requestJson<LabelExport>(`/labels/export${toQuery({ item_code: itemCode })}`);
}

/** PUT /labels/{id} — 라벨 저장(quality+). */
export function putLabel(
  inspectionId: number,
  body: { labels: string[]; border: boolean; length_mm_gt?: number | null; note?: string | null },
): Promise<LabelOut> {
  return requestJson<LabelOut>(`/labels/${inspectionId}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/* ---------------- 라이브 뷰·1장 촬영 (2026-10-20) ----------------
 * 영상은 API 가 중계한다(대시보드가 클라우드에 있어도 파이에 직접 붙지 않는다). 켜면 워커가
 * 다음 하트비트(대기 중 최대 5초)에서 알아차리고, 화면이 상태를 안 읽으면 서버 기한이 지나 멈춘다.
 */
const livePath = (camId: string) => `/system/live/${encodeURIComponent(camId)}`;

export function startLive(camId: string): Promise<LiveViewState> {
  return requestJson<LiveViewState>(`${livePath(camId)}/start`, { method: "POST" });
}

export function stopLive(camId: string): Promise<LiveViewState> {
  return requestJson<LiveViewState>(`${livePath(camId)}/stop`, { method: "POST" });
}

export function fetchLiveState(camId: string): Promise<LiveViewState> {
  return requestJson<LiveViewState>(livePath(camId));
}

export function requestCapture(camId: string): Promise<{ status: string }> {
  return requestJson<{ status: string }>(`${livePath(camId)}/capture`, { method: "POST" });
}

export function fetchLiveFrame(camId: string): Promise<Blob> {
  return requestImageBlob(`${livePath(camId)}/frame.jpg`, { cache: "no-store" });
}
