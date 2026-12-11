/**
 * 새로고침·재부팅·재연결 뒤 이전 기록을 서버에서 다시 읽어 채운다 (M10).
 *
 * 본 것: 화면을 새로고침하면(파이가 재부팅되면) 검사·불량 카운터, 최근 결과 줄, 아직
 * 재확인하지 않은 불량 표시가 전부 0 으로 돌아갔다. 스토어에 채우는 함수는 있었지만
 * 부르는 곳이 없었다. WebSocket 이 끊긴 사이에 지나간 결과도 다시 오지 않는다.
 *
 * **범위: 오늘 0시(KST) 이후 + 현재 LOT + 이 화면의 카메라(?cam=).**
 * - 현재 LOT: 걸린 오더(GET /master/active?cam_id=)의 LOT → 없으면 검사기 하트비트의 LOT →
 *   그것도 모르면 오늘 이 카메라의 가장 최근 검사의 LOT(검사기는 오더에 LOT 이 없으면
 *   자기 설정의 LOT 으로 찍는다).
 * - 읽는 순서: **불량부터**(적고, 미확인 불량 표시가 가장 급하다) → 전체를 최신부터.
 * - 언제: 화면이 뜰 때, WebSocket 이 (다시) 붙을 때마다, 범위(LOT·날짜)가 바뀔 때.
 *   다시 붙었을 때는 마지막으로 본 결과 조금 앞부터만 읽는다(하루치를 매번 다시 받지 않는다).
 * - 같은 검사를 두 번 세지 않는다 — 스토어가 검사 id 로 가린다(store mergeRows).
 * - **실패해도 화면은 그대로 돈다.** 서버가 답하지 않으면 지금까지처럼 0 에서 세고,
 *   잠시 뒤 다시 시도한다. 오류를 화면에 덮지 않는다(카운터 아래 한 줄로만 알린다).
 */
import { useEffect, useRef, useState } from "react";
import type { InspectionResult } from "@aivis/shared-types";
import { fetchInspections, type InspectionQuery } from "@/api/client";
import { useLiveStore } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { kstDayStartMs, msUntilNextKstDay, rowTimeMs } from "@/lib/tally";

/** 한 번에 받는 건수(서버 상한 2000). 파이에서 한 덩어리가 너무 크지 않게 잡는다. */
export const RESTORE_PAGE = 1000;
/** 최대 쪽수 — 넘으면 집계가 실제보다 적다고 표시한다(RESTORE_PAGE × 이 값 = 40,000건). */
export const RESTORE_MAX_PAGES = 40;
/** WebSocket 이 이 시간 안에 붙지 않으면 기다리지 않고 읽는다. */
export const RESTORE_GRACE_MS = 3000;
/** 다시 붙었을 때 마지막으로 본 결과보다 이만큼 앞부터 읽는다(늦게 올라온 결과 대비). */
export const RESTORE_OVERLAP_MS = 10 * 60 * 1000;
/** 실패 뒤 재시도 간격(차례로 늘어난다). */
const RETRY_MS = [5_000, 15_000, 30_000, 60_000];

/** 응답이 검사결과 목록 모양인가. 프록시가 HTML 을 돌려주는 등 엉뚱한 응답을 걸러낸다. */
export function validRows(data: unknown): InspectionResult[] {
  if (!Array.isArray(data)) throw new Error("검사결과 목록이 아닌 응답");
  return data.filter(
    (r): r is InspectionResult =>
      !!r &&
      typeof r === "object" &&
      typeof (r as InspectionResult).inspected_at === "string" &&
      typeof (r as InspectionResult).lot === "string" &&
      typeof (r as InspectionResult).final_verdict === "string",
  );
}

/** 오늘 0시(KST). 자정이 지나면 값이 바뀐다(그때 한 번만 깨운다). */
export function useKstDayStart(): number {
  const [dayStart, setDayStart] = useState(() => kstDayStartMs());
  useEffect(() => {
    const id = setTimeout(
      () => setDayStart(kstDayStartMs()),
      msUntilNextKstDay() + 1000,
    );
    return () => clearTimeout(id);
  }, [dayStart]);
  return dayStart;
}

export interface RestoreRequest {
  camId: string | null;
  /** 알고 있는 현재 LOT. null 이면 오늘 가장 최근 검사에서 찾는다. */
  lot: string | null;
  /** 오늘 0시(KST, ms). */
  sinceMs: number;
  /**
   * 전체 대신 이 시각(ms) 이후만 다시 읽는다(재연결). null 이면 전체.
   * LOT 을 찾아보니 화면이 알던 것과 다르면 무시하고 전체를 읽는다.
   */
  resumeFromMs: number | null;
  /** 그사이 범위가 바뀌었거나 화면이 닫혔으면 false — 결과를 버린다. */
  isCurrent: () => boolean;
}

export interface RestoreOutcome {
  /** 읽은 LOT. 오늘 검사한 것이 없어 찾지 못했으면 null. */
  lot: string | null;
  /** 오늘 것을 처음부터 끝까지 읽었다(이어 읽기가 아니다). */
  full: boolean;
  /** 다 읽지 못했다(쪽수 상한). */
  partial: boolean;
}

/**
 * 한 번의 불러오기. 실패하면 던진다(부르는 쪽이 재시도). 중간까지 읽은 것은 이미 합쳐져 있다
 * — 합치기는 여러 번 해도 결과가 같으므로 다음 시도가 처음부터 다시 읽어도 된다.
 */
export async function restoreLive(req: RestoreRequest): Promise<RestoreOutcome> {
  const store = () => useLiveStore.getState();
  const from = new Date(req.sinceMs).toISOString();
  const base: InspectionQuery = { from };
  if (req.camId) base.cam_id = req.camId;

  let lot = req.lot;
  let resumeFromMs = req.resumeFromMs;
  if (!lot) {
    // LOT 을 모른다 — 오늘 이 카메라의 가장 최근 검사가 찍힌 LOT 이 현재 LOT 이다.
    const probe = validRows(await fetchInspections({ ...base, limit: 1 }));
    if (!req.isCurrent()) return { lot: null, full: false, partial: false };
    lot = probe[0]?.lot ?? null;
    if (!lot) return { lot: null, full: true, partial: false }; // 오늘 검사한 것이 없다.
    if (store().scope.lot !== lot) {
      // 화면이 알던 LOT 이 아니다 — 범위를 바꾸고 처음부터 읽는다.
      store().setScope({ lot, sinceMs: req.sinceMs });
      resumeFromMs = null;
    }
  }
  base.lot = lot;

  /** 조건에 맞는 행을 최신부터 끝까지 읽어 합친다. 상한에 걸리면 true. */
  const readAll = async (q: InspectionQuery): Promise<boolean> => {
    for (let page = 0; page < RESTORE_MAX_PAGES; page += 1) {
      const rows = validRows(
        await fetchInspections({ ...q, limit: RESTORE_PAGE, offset: page * RESTORE_PAGE }),
      );
      if (!req.isCurrent()) return false;
      store().mergeRows(rows);
      if (rows.length < RESTORE_PAGE) return false;
    }
    return true;
  };

  // 1) 불량 — 미확인 불량 목록·배지가 먼저 돌아온다. 재확인은 다른 화면(대시보드)에서도
  //    바뀌므로 다시 붙었을 때도 오늘 것을 전부 읽는다(건수가 적다).
  const ngCut = await readAll({ ...base, verdict: "NG" });
  if (!req.isCurrent()) return { lot, full: false, partial: false };

  // 2) 전체 — 카운터와 최근 결과 줄.
  const resume = resumeFromMs !== null && resumeFromMs > req.sinceMs;
  const allCut = await readAll({
    ...base,
    from: resume ? new Date(resumeFromMs as number).toISOString() : from,
  });
  return { lot, full: !resume, partial: ngCut || allCut };
}

export interface UseLiveRestoreOptions {
  /** 이 화면의 카메라(?cam=). null 이면 전부. */
  camId: string | null;
  /** 알고 있는 현재 LOT(걸린 오더 → 하트비트). 모르면 null. */
  lot: string | null;
  /** 현재 오더 조회가 한 번은 끝났다 — 그 전에는 LOT 을 모르는 것이지 없는 것이 아니다. */
  ready: boolean;
}

export function useLiveRestore({ camId, lot, ready }: UseLiveRestoreOptions): void {
  const token = useAuthStore((s) => s.token());
  const conn = useLiveStore((s) => s.conn);
  const dayStart = useKstDayStart();

  // WebSocket 이 붙을 때마다 하나씩 오른다(다시 붙음 = 그사이 놓친 결과가 있을 수 있다).
  const [openSeq, setOpenSeq] = useState(0);
  useEffect(() => {
    if (conn === "open") setOpenSeq((n) => n + 1);
  }, [conn]);

  // WebSocket 을 잠깐 기다린다 — 붙기 전에 읽으면 읽은 뒤~붙기 전 사이의 결과를 놓친다.
  // 끝내 안 붙어도(프록시가 WebSocket 을 막는 등) 조회는 될 수 있으니 기한이 지나면 읽는다.
  const [graceOver, setGraceOver] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => setGraceOver(true), RESTORE_GRACE_MS);
    return () => clearTimeout(id);
  }, []);
  const trigger = openSeq > 0 ? `open-${openSeq}` : graceOver ? "grace" : "";

  // 실패 뒤 재시도.
  const [retrySeq, setRetrySeq] = useState(0);
  const failures = useRef(0);
  // 이 범위를 처음부터 끝까지 읽은 적이 있는가(있으면 다음부터는 이어 읽기).
  const fullDone = useRef<string | null>(null);

  // 범위를 스토어에 알린다. LOT 을 모르는 동안에는 날짜만 정하고, LOT 은 불러오기가
  // 찾아낸 값을 지킨다(하트비트가 같은 LOT 을 알려 주면 그대로다).
  useEffect(() => {
    if (!ready) return;
    const cur = useLiveStore.getState().scope;
    const keepFound = lot === null && cur.sinceMs === dayStart;
    useLiveStore.getState().setScope({ lot: keepFound ? cur.lot : lot, sinceMs: dayStart });
  }, [ready, lot, dayStart]);

  useEffect(() => {
    if (!ready || !token || !trigger) return;
    const keyOf = (l: string | null) => `${camId ?? ""}|${l ?? ""}|${dayStart}`;
    let alive = true;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const store = useLiveStore.getState();
    // LOT 을 따로 듣지 못했으면 앞서 찾아낸 LOT(스토어 범위)을 기준으로 삼는다.
    const knownLot = lot ?? (store.scope.sinceMs === dayStart ? store.scope.lot : null);
    const first = fullDone.current !== keyOf(knownLot);
    // 이어 읽기: 화면이 아는 가장 최근 결과 조금 앞부터.
    const newest = store.feed[0] ? rowTimeMs(store.feed[0]) : NaN;
    const resumeFromMs =
      !first && Number.isFinite(newest) ? newest - RESTORE_OVERLAP_MS : null;
    if (first) store.setRestore("loading", false);

    restoreLive({ camId, lot, sinceMs: dayStart, resumeFromMs, isCurrent: () => alive })
      .then((out) => {
        if (!alive) return;
        failures.current = 0;
        const s = useLiveStore.getState();
        if (out.full) {
          const again = fullDone.current === keyOf(out.lot);
          fullDone.current = keyOf(out.lot);
          s.setRestore("ready", out.partial);
          // 새로고침으로 사라진 "확인하지 않은 불량" 알람 줄을 되살린다(처음 한 번만 —
          // 다시 붙을 때마다 되살리면 작업자가 [닫기] 한 줄이 자꾸 돌아온다).
          if (!again) s.restoreAlarm();
        } else if (out.partial) {
          s.setRestore("ready", true);
        }
      })
      .catch(() => {
        if (!alive) return;
        // 서버가 답하지 않는다 — 화면은 지금까지 센 것으로 계속 돈다. 조금 뒤 다시.
        if (first) useLiveStore.getState().setRestore("failed");
        const wait = RETRY_MS[Math.min(failures.current, RETRY_MS.length - 1)];
        failures.current += 1;
        retryTimer = setTimeout(() => setRetrySeq((n) => n + 1), wait);
      });

    return () => {
      alive = false;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [ready, token, camId, lot, dayStart, trigger, retrySeq]);
}
