/**
 * 현재 품목의 기준정보(공차·표면 임계·한 판 개수) 조회.
 *
 * 공차 밴드 게이지가 "허용 범위"를 그리려면 tol_plus/tol_minus 가 필요한데
 * 검사결과(InspectionResult)에는 없다. 실패해도 화면이 멈추면 안 되므로 조용히 null 을
 * 돌려준다(게이지만 안 그려지고 숫자는 그대로 나온다).
 *
 * **길게 캐시하지 않는다(2026-12-11).** 종전에는 "품목이 바뀌기 전까지 고정값" 이라며
 * 5분 캐시만 했다. 그런데 이 값은 오더마다 바뀐다 — 이 화면의 [오더 설정]에서도, 사무실
 * 대시보드에서도, 옆 라인 화면에서도. 바뀐 뒤 5분 동안 옛 공차로 밴드와 "(허용 …)" 을
 * 그렸다. 저장 직후에는 App 이 캐시를 바로 갈아 끼우고, 다른 곳에서 바꾼 것은 30초
 * 주기로 따라간다.
 */
import { useQuery } from "@tanstack/react-query";
import type { ItemMaster } from "@aivis/shared-types";
import { fetchItem } from "@/api/client";

export const ITEM_MASTER_KEY = "item-master";

export function useItemMaster(itemCode: string | null | undefined): ItemMaster | null {
  const { data } = useQuery({
    queryKey: [ITEM_MASTER_KEY, itemCode],
    queryFn: () => fetchItem(itemCode as string),
    enabled: Boolean(itemCode),
    staleTime: 15_000,
    refetchInterval: 30_000,
    retry: 1,
  });
  return data ?? null;
}
