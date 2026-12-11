/**
 * REST 클라이언트 (CLAUDE.md §7.4). HMI 가 쓰는 엔드포인트만 노출.
 * 타입은 packages/shared-types(@aivis/shared-types) 재사용 — 신규 정의 금지.
 */
import type {
  InspectionResult,
  ItemMaster,
  ItemSpecUpdate,
  LiveViewState,
  LoginRequest,
  ReviewUpdate,
  TokenResponse,
} from "@aivis/shared-types";
import { API_BASE } from "@/lib/config";
import { getAuthToken } from "@/store/authStore";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** 서버에 닿지 못했을 때(꺼짐·망 끊김) 화면에 그대로 띄우는 문구. */
export const SERVER_UNREACHABLE = "검사 서버에 연결할 수 없습니다 — 잠시 뒤 다시 시도하세요";

/**
 * 오류 응답 → 화면 문구.
 *
 * FastAPI 의 detail 은 HTTPException 이면 문자열, 입력 검증(422)이면 [{loc, msg}] 배열이다.
 * 배열을 그대로 문자열로 만들면 "[object Object]" 가 되고, 본문이 없으면 영어 상태 문구
 * ("Internal Server Error")가 화면에 나온다. 둘 다 작업자가 읽을 수 없으므로 한국어로 바꾼다.
 */
export function errorText(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d as { msg?: unknown })?.msg)
      .filter((m): m is string => typeof m === "string" && m.length > 0);
    if (msgs.length) return `입력값을 확인하세요 — ${msgs.join("; ")}`;
  }
  if (status === 401) return "로그인이 만료되었습니다 — 다시 로그인하세요";
  if (status === 403) return "권한이 없습니다 — 관리자에게 문의하세요";
  if (status === 404) return "대상을 찾을 수 없습니다";
  if (status === 422) return "입력값을 확인하세요";
  if (status >= 500) return `검사 서버 오류입니다(${status}) — 잠시 뒤 다시 시도하세요`;
  return `요청을 처리하지 못했습니다(${status})`;
}

interface RequestOptions {
  /** true 면 현재 토큰을 Authorization: Bearer 로 첨부(쓰기/보호 엔드포인트). */
  auth?: boolean;
}

async function request<T>(
  path: string,
  init?: RequestInit,
  opts: RequestOptions = {},
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init?.headers as Record<string, string>) ?? {}),
  };
  if (opts.auth) {
    const token = getAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    // 서버가 꺼졌거나 망이 끊겼다. 브라우저의 원문("Failed to fetch")을 그대로 띄우면
    // 작업자는 무슨 일인지 알 수 없다(로그인·재확인·오더 설정 화면에 그대로 보였다).
    throw new ApiError(0, SERVER_UNREACHABLE);
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* non-json error body */
    }
    throw new ApiError(res.status, errorText(res.status, body));
  }
  return (await res.json()) as T;
}

/**
 * POST /auth/login — JSON 본문 로그인. 토큰/역할 응답.
 * (인증 헤더 불필요.)
 */
export function login(body: LoginRequest): Promise<TokenResponse> {
  return request<TokenResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/**
 * 파이 자체 화면 자동 로그인(작업자 권한). POST /auth/kiosk.
 *
 * 서버가 **루프백 요청일 때만** 토큰을 준다. 즉 파이에 붙은 7인치 화면에서는
 * 통과하고, 사무실 PC 에서 파이 IP 로 접속하면 403 → 일반 로그인 화면으로
 * 넘어간다. 현장 작업자가 교대마다 장갑 낀 손으로 터치 키보드에 아이디·
 * 비밀번호를 치던 문제를 없애기 위한 경로다.
 */
export function kioskLogin(): Promise<TokenResponse> {
  return request<TokenResponse>("/auth/kiosk", { method: "POST" });
}

export interface InspectionQuery {
  lot?: string;
  item?: string;
  /** ISO 시각. 이 시각 이후(포함). */
  from?: string;
  to?: string;
  verdict?: string;
  /** 스테이션(카메라) — 2대 구성에서 자기 라인 것만. */
  cam_id?: string;
  /** 한 번에 받을 건수(서버 기본 200, 상한 2000). */
  limit?: number;
  offset?: number;
}

/**
 * GET /inspection — 필터 조회(서버 페이지네이션, 검사 시각 최신순). 새로고침·재연결 뒤
 * 카운터·최근 목록·미확인 불량을 다시 채우는 데 쓴다(hooks/useLiveRestore).
 *
 * 작업자 이상 권한이 필요하다 → Authorization: Bearer 첨부. (종전에는 토큰 없이 불러
 * 401 이 났을 것이다 — 부르는 곳이 없어 드러나지 않았다.)
 */
export function fetchInspections(
  q: InspectionQuery = {},
): Promise<InspectionResult[]> {
  const params = new URLSearchParams();
  Object.entries(q).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  });
  const qs = params.toString();
  return request<InspectionResult[]>(`/inspection${qs ? `?${qs}` : ""}`, undefined, {
    auth: true,
  });
}

/**
 * GET /master/items/{code} — 품목 기준정보(공차 등).
 *
 * 화면에 **공차 밴드**를 그리려면 허용 범위를 알아야 하는데, 검사결과에는
 * 기준길이·편차만 있고 공차는 기준정보에만 있다. 품목이 바뀔 때까지 변하지
 * 않는 값이라 한 번 받아 캐시한다.
 */
export function fetchItem(itemCode: string): Promise<ItemMaster> {
  return request<ItemMaster>(
    `/master/items/${encodeURIComponent(itemCode)}`,
    undefined,
    { auth: true },
  );
}

/**
 * PATCH /inspection/{id}/review — 재확인 결과 입력(M10).
 * operator+ 권한 필요 → Authorization: Bearer 첨부(auth:true).
 * 응답은 갱신된 InspectionResult.
 *
 * 불량 건의 재확인(실제 양품이면 오검)과 **양품 건의 미검 입력**(검사기는 양품, 실제 불량 →
 * manual_verdict=NG)이 같은 요청이다. 서버는 어느 판정의 행이든 받는다. 본문(ReviewUpdate)에
 * **불량 유형을 실을 자리는 없다** — 미검의 유형은 서버에 남지 않는다(store missCodes 참조).
 */
export function submitReview(
  id: number,
  body: ReviewUpdate,
): Promise<InspectionResult> {
  return request<InspectionResult>(
    `/inspection/${id}/review`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
    { auth: true },
  );
}

/**
 * PUT /master/items/{code}/spec — 오더 교체용 치수 사양 변경.
 *
 * 전체 갱신과 달리 기준길이·공차·개수만 바뀐다. px→mm 보정계수나 표면
 * 임계값은 서버가 받지 않는다 — 라인에서 급히 고치다 엉뚱한 값을 흔드는
 * 사고를 구조적으로 막기 위함이다.
 */
/** 현재 검사 오더(모드 포함). 미설정이면 null. */
export interface ActiveOrderView {
  item_code: string;
  lot?: string | null;
  work_order?: string | null;
  inspection_stage?: string | null;
  /** 모드가 어디서 왔나: "station"(이 카메라만) | "order"(전역) | null(미설정). */
  stage_source?: "station" | "order" | null;
}

/** 현재 오더. camId 를 주면 그 스테이션의 모드(station_config)가 우선 적용된 값. */
export function fetchActiveOrder(camId?: string | null): Promise<ActiveOrderView | null> {
  const qs = camId ? `?cam_id=${encodeURIComponent(camId)}` : "";
  return request<ActiveOrderView | null>(`/master/active${qs}`, undefined, { auth: true });
}

/**
 * 검사 모드만 바꾼다 — PUT /master/active/stage (작업자 권한).
 * 길이→표면→개수를 한 대로 번갈아 보는 벤치에서 재시작 없이 전환한다.
 *
 * camId 를 주면 **그 스테이션만** 바뀐다(2대 구성: 길이 스테이션 화면에서
 * 모드를 눌렀는데 크레이트 스테이션까지 따라오면 안 된다). 비우면 전역.
 */
export function setActiveStage(
  itemCode: string,
  stage: string,
  camId?: string | null,
): Promise<ActiveOrderView> {
  const body: Record<string, string> = { item_code: itemCode, inspection_stage: stage };
  if (camId) body.cam_id = camId;
  return request<ActiveOrderView>(
    "/master/active/stage",
    { method: "PUT", body: JSON.stringify(body) },
    { auth: true },
  );
}

/**
 * 작업지시 선택 — PUT /master/active/work-order (작업자 권한, 2026-12-02).
 *
 * 작업자가 MES 작업지시 목록에서 하나를 고르면 그 품목·LOT·작업지시 번호로 검사 오더를
 * 바꾼다(셋 다 필수). 검사 모드는 바뀌지 않는다. 404 = 검사 기준정보에 그 품목이 없음.
 */
export function selectWorkOrder(body: {
  item_code: string;
  lot: string;
  work_order: string;
}): Promise<ActiveOrderView> {
  return request<ActiveOrderView>(
    "/master/active/work-order",
    { method: "PUT", body: JSON.stringify(body) },
    { auth: true },
  );
}

/**
 * 작업지시를 검사기에서 뗀다 — DELETE /master/active/work-order?work_order= (작업자 권한).
 *
 * LOT·작업지시 번호만 비운다(품목·모드 유지). 번호를 함께 보내므로 그사이 다른
 * 작업지시로 바뀌었으면 서버가 건드리지 않는다. 오더가 없으면 null.
 */
export function releaseWorkOrder(workOrder: string): Promise<ActiveOrderView | null> {
  return request<ActiveOrderView | null>(
    `/master/active/work-order?work_order=${encodeURIComponent(workOrder)}`,
    { method: "DELETE" },
    { auth: true },
  );
}

export function updateItemSpec(
  itemCode: string,
  body: ItemSpecUpdate,
): Promise<ItemMaster> {
  return request<ItemMaster>(
    `/master/items/${encodeURIComponent(itemCode)}/spec`,
    { method: "PUT", body: JSON.stringify(body) },
    { auth: true },
  );
}

/*
 * 라이브 뷰·1장 촬영 (2026-10-20). 영상은 API 가 중계한다 — 화면이 파이에 직접 붙지 않는다.
 * 켜면 워커가 다음 하트비트(대기 중 최대 5초)에서 알아차리고 보내기 시작한다.
 */
const livePath = (camId: string) => `/system/live/${encodeURIComponent(camId)}`;

export function startLive(camId: string): Promise<LiveViewState> {
  return request<LiveViewState>(`${livePath(camId)}/start`, { method: "POST" }, { auth: true });
}

export function stopLive(camId: string): Promise<LiveViewState> {
  return request<LiveViewState>(`${livePath(camId)}/stop`, { method: "POST" }, { auth: true });
}

/** 상태·지표. 읽는 동안 서버는 '보고 있다' 로 기한을 연장한다. */
export function fetchLiveState(camId: string): Promise<LiveViewState> {
  return request<LiveViewState>(livePath(camId), undefined, { auth: true });
}

/** 지금 1장 찍어 평소처럼 검사·저장(설치 확인·학습 데이터 수집). */
export function requestCapture(camId: string): Promise<{ status: string }> {
  return request<{ status: string }>(`${livePath(camId)}/capture`, { method: "POST" }, { auth: true });
}

/** 최신 프레임 JPEG(인증 필요라 <img src> 대신 blob 으로). 없으면 null. */
export async function fetchLiveFrame(camId: string): Promise<Blob | null> {
  const headers: Record<string, string> = {};
  const token = getAuthToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}${livePath(camId)}/frame.jpg`, { headers, cache: "no-store" });
  if (!res.ok) return null;
  return res.blob();
}
