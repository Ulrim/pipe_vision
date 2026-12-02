/**
 * MES(품질·생산실적) 클라이언트 — services/mes (기본 :8100). 작업자 화면이 쓰는 것만.
 *
 * AIVIS API 와 **다른 서버**다. 토큰은 같은 것을 쓴다(MES 가 AIVIS JWT 를 같은 서명키로
 * 검증). 대시보드 `apps/dashboard/src/api/mes.ts` 의 requestMes 와 같은 규칙:
 *
 * - MES 가 없을 때의 모양(꺼짐 = fetch 실패, 프록시 경로 없음 = HTML 200, 죽음 = 502 HTML)을
 *   전부 한 문구("MES 서버에 연결할 수 없습니다")로 모은다.
 * - MES 의 401 로는 **로그아웃하지 않는다** — 대개 MES 의 JWT_SECRET 설정이 검사기와 다른
 *   것이고, 그때 로그인을 비우면 작업지시 화면을 열 때마다 검사 화면에서 쫓겨난다.
 *
 * 타입은 services/mes 의 응답 중 화면이 쓰는 필드만(MES 는 @aivis/shared-types 범위 밖).
 */
import { MES_BASE } from "@/lib/config";
import { getAuthToken } from "@/store/authStore";
import { ApiError } from "./client";

/** MES 를 못 찾았을 때(꺼짐·미배포·프록시 경로 없음) 화면에 그대로 띄우는 문구. */
export const MES_UNREACHABLE = "MES 서버에 연결할 수 없습니다";

/** MES 가 토큰을 거부했을 때 — 대개 MES 의 JWT_SECRET 이 검사기(AIVIS)와 다르다. */
export const MES_AUTH_REJECTED =
  "MES 가 로그인을 받지 않습니다 — 관리자에게 MES 서버 설정 확인을 요청하세요";

export type WoStatus = "PLANNED" | "RUNNING" | "DONE" | "CANCELLED";

/** 작업지시 1건(목록 요약). 날짜는 "YYYY-MM-DD", 시각은 ISO 문자열. */
export interface MesWorkOrder {
  id: number;
  wo_no: string;
  item_code: string;
  lot: string;
  plan_qty: number;
  plan_date: string | null;
  /** 서버 응답 모델은 str — 알려진 값은 WoStatus. */
  status: string;
  customer: string | null;
  so_no: string | null;
  good_qty: number;
  defect_total: number;
  progress_pct: number | null;
  last_at: string | null;
}

/** FastAPI 의 detail — HTTPException 은 문자열, 입력 검증(422)은 [{loc, msg}] 배열. */
function detailText(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d as { msg?: unknown })?.msg)
      .filter((m): m is string => typeof m === "string");
    if (msgs.length) return msgs.join("; ");
  }
  return fallback;
}

function isJson(res: Response): boolean {
  return (res.headers.get("content-type") ?? "").toLowerCase().includes("json");
}

/** MES JSON 요청. base 는 MES_BASE, 토큰은 HMI 로그인 그대로. */
export async function requestMes<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init?.headers as Record<string, string>) ?? {}),
  };
  const token = getAuthToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(`${MES_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, MES_UNREACHABLE);
  }
  if (!res.ok) {
    // 401 이어도 세션은 그대로 둔다(위 주석).
    if (res.status === 401) throw new ApiError(401, MES_AUTH_REJECTED);
    if (!isJson(res)) {
      throw new ApiError(res.status, `${MES_UNREACHABLE} (HTTP ${res.status})`);
    }
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* 본문이 깨진 JSON — statusText 로 대신 */
    }
    throw new ApiError(res.status, detailText(body, res.statusText || `HTTP ${res.status}`));
  }
  if (!isJson(res)) throw new ApiError(res.status, MES_UNREACHABLE);
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError(res.status, MES_UNREACHABLE);
  }
}

/** GET /work-orders?status=PLANNED,RUNNING — 진행 중·계획 작업지시. */
export async function fetchOpenWorkOrders(): Promise<MesWorkOrder[]> {
  const rows = await requestMes<unknown>("/work-orders?status=PLANNED,RUNNING");
  // 프록시가 엉뚱한 JSON 을 돌려줘도 화면이 깨지지 않게(목록은 반드시 배열).
  if (!Array.isArray(rows)) throw new ApiError(200, MES_UNREACHABLE);
  return rows as MesWorkOrder[];
}

/** PATCH /work-orders/{id} {status:"DONE"} — 작업 완료(작업자 허용). */
export function completeWorkOrder(id: number): Promise<MesWorkOrder> {
  return requestMes<MesWorkOrder>(`/work-orders/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ status: "DONE" }),
  });
}
