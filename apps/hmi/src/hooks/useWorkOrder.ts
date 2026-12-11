/**
 * 지금 검사기에 걸린 오더(작업지시)와 그 진척 — 작업지시 버튼·선택 화면이 같이 쓴다.
 *
 * - 현재 오더: AIVIS `GET /master/active` 15초 폴링. 실패해도 화면이 멈추면 안 되므로
 *   조용히 null("선택 안 됨"으로 보인다).
 * - 진척: MES 작업지시 목록에서 같은 번호를 찾는다(30초 폴링). MES 가 꺼져 있으면
 *   진척만 빠진다 — 오류를 띄우지 않는다. 걸린 작업지시가 없으면 MES 를 부르지 않는다.
 */
import { useQuery } from "@tanstack/react-query";
import { fetchActiveOrder, type ActiveOrderView } from "@/api/client";
import { fetchOpenWorkOrders, type MesWorkOrder } from "@/api/mes";

export const ACTIVE_ORDER_KEY = "active-order";
export const MES_WORK_ORDERS_KEY = "mes-work-orders";

export interface ActiveOrderState {
  order: ActiveOrderView | null;
  /** 첫 응답(성공이든 실패든)을 받았다 — "아직 모름" 과 "오더 없음" 을 가른다. */
  settled: boolean;
}

export function useActiveOrderState(camId: string | null): ActiveOrderState {
  const { data, isFetched } = useQuery({
    queryKey: [ACTIVE_ORDER_KEY, camId],
    queryFn: () => fetchActiveOrder(camId),
    refetchInterval: 15_000,
    retry: false,
  });
  // 응답이 오더 모양이 아니면(프록시 오류 등) 없는 것으로 본다.
  const order = data && typeof data.item_code === "string" ? data : null;
  return { order, settled: isFetched };
}

export function useActiveOrder(camId: string | null): ActiveOrderView | null {
  return useActiveOrderState(camId).order;
}

export function useWorkOrderProgress(woNo: string | null | undefined): MesWorkOrder | null {
  const { data } = useQuery({
    queryKey: [MES_WORK_ORDERS_KEY],
    queryFn: fetchOpenWorkOrders,
    enabled: Boolean(woNo),
    refetchInterval: 30_000,
    retry: false,
  });
  if (!woNo || !data) return null;
  return data.find((w) => w.wo_no === woNo) ?? null;
}

/** "양품 120 / 500 (24%)" 의 숫자 부분. 진척률을 모르면 % 를 뺀다. */
export function progressText(wo: Pick<MesWorkOrder, "good_qty" | "plan_qty" | "progress_pct">): string {
  const pct =
    typeof wo.progress_pct === "number" && Number.isFinite(wo.progress_pct)
      ? ` (${Math.round(wo.progress_pct)}%)`
      : "";
  return `${wo.good_qty.toLocaleString()} / ${wo.plan_qty.toLocaleString()}${pct}`;
}
