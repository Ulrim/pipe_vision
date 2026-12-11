/**
 * 검사·불량 집계와 그 범위 (M10 — 하단 카운터·미확인 불량).
 *
 * **왜 목록(feed)에서 세지 않는가.** 종전 카운터는 화면에 남은 목록을 그때그때 셌다.
 * 그 목록은 (1) 새로고침·재부팅하면 비고, (2) 메모리 보호를 위해 잘라 두므로 하루치를
 * 담지 못한다. 그래서 집계를 따로 둔다 — 행마다 "어떻게 셌는가" 를 작은 수(bits)로
 * 적어 두고(원장), 같은 행이 다시 오면(서버에서 다시 읽음·WebSocket 중복·재확인 반영)
 * 그 차이만 더하고 뺀다. 같은 검사가 두 번 세어질 길이 없다.
 *
 * **범위**: 오늘 0시(KST) 이후 + 현재 LOT. 새로고침 뒤 서버에서 다시 읽는 범위와 같아야
 * 새로고침 앞뒤로 숫자가 달라지지 않는다. 스테이션(카메라)은 들어오는 길목
 * (useLiveSocket 의 ?cam= 필터, 조회의 cam_id)에서 이미 갈린다.
 *
 * **제품 수와 판 수를 섞지 않는다.** 개수 확인(CRATE_COUNT) 행은 크레이트 1판이지 제품
 * 1개가 아니다(CLAUDE.md §7.2 — KPI 도 제품 수에서 뺀다). 따로 센다.
 */
import type { InspectionResult } from "@aivis/shared-types";
import { InspectionStage, Verdict } from "@aivis/shared-types";

/** 한 묶음의 집계. 판정 수는 **검사기 판정 그대로**, 재확인 결과는 옆에 따로 센다. */
export interface Counts {
  /** 검사한 수. */
  n: number;
  /** 검사기가 불량으로 본 수. */
  ng: number;
  /** 검사기 불량 → 재확인 양품(오검). */
  falseAlarm: number;
  /** 검사기 양품 → 재확인 불량(미검). */
  miss: number;
}

export interface Tally {
  /** 제품(길이·표면 검사). */
  product: Counts;
  /** 크레이트 판(개수 확인). */
  crate: Counts;
}

const ZERO_COUNTS: Counts = { n: 0, ng: 0, falseAlarm: 0, miss: 0 };
export const ZERO_TALLY: Tally = { product: ZERO_COUNTS, crate: ZERO_COUNTS };

/** 재확인을 반영한 실제 불량 수 = 검사기 불량 − 불량 아님(오검) + 놓친 불량(미검). */
export function actualNg(c: Counts): number {
  return c.ng - c.falseAlarm + c.miss;
}

/** 집계 범위. null 은 '가리지 않음'. */
export interface Scope {
  lot: string | null;
  /** 이 시각(ms) 이후만. */
  sinceMs: number | null;
}

export const NO_SCOPE: Scope = { lot: null, sinceMs: null };

/** 검사 시각(ms). 읽을 수 없으면 NaN. */
export function rowTimeMs(r: Pick<InspectionResult, "inspected_at">): number {
  return Date.parse(r.inspected_at);
}

export function inScope(
  scope: Scope,
  r: Pick<InspectionResult, "lot" | "inspected_at">,
): boolean {
  if (scope.lot !== null && r.lot !== scope.lot) return false;
  if (scope.sinceMs !== null) {
    const t = rowTimeMs(r);
    // 시각을 읽을 수 없는 행은 버리지 않는다 — 모르는 것을 숨기는 쪽이 더 위험하다.
    if (Number.isFinite(t) && t < scope.sinceMs) return false;
  }
  return true;
}

export type RowKey = number | string;

/** 같은 검사인가 — 서버가 준 id. id 가 없으면(옛 서버·시험) 자연키(§7.1)로 가린다. */
export function rowKey(
  r: Pick<InspectionResult, "id" | "lot" | "item_code" | "inspected_at" | "cam_id" | "tube_index">,
): RowKey {
  if (r.id !== null && r.id !== undefined) return r.id;
  return `${r.lot}|${r.item_code}|${r.inspected_at}|${r.cam_id}|${r.tube_index ?? 0}`;
}

export function isCrateRow(r: Pick<InspectionResult, "inspection_stage">): boolean {
  return r.inspection_stage === InspectionStage.CRATE_COUNT;
}

/** 아직 재확인하지 않은 불량. */
export function isPendingNg(
  r: Pick<InspectionResult, "final_verdict" | "manual_verdict">,
): boolean {
  return r.final_verdict === Verdict.NG && !r.manual_verdict;
}

/** 미검 — 검사기는 양품, 사람이 다시 보니 불량(§1.2 정의). */
export function isMiss(
  r: Pick<InspectionResult, "final_verdict" | "manual_verdict">,
): boolean {
  return r.final_verdict === Verdict.OK && r.manual_verdict === Verdict.NG;
}

/** 오검 — 검사기는 불량, 사람이 다시 보니 양품(§1.2 정의). */
export function isFalseAlarm(
  r: Pick<InspectionResult, "final_verdict" | "manual_verdict">,
): boolean {
  return r.final_verdict === Verdict.NG && r.manual_verdict === Verdict.OK;
}

/* 원장에 적는 값. 0 = 세지 않은 행. */
const COUNTED = 1;
const CRATE = 2;
const AI_NG = 4;
const MANUAL_OK = 8;
const MANUAL_NG = 16;

/** 이 행을 어떻게 세는가(원장 값). 항상 0 이 아니다. */
export function rowBits(
  r: Pick<InspectionResult, "inspection_stage" | "final_verdict" | "manual_verdict">,
): number {
  let b = COUNTED;
  if (isCrateRow(r)) b |= CRATE;
  if (r.final_verdict === Verdict.NG) b |= AI_NG;
  if (r.manual_verdict === Verdict.OK) b |= MANUAL_OK;
  else if (r.manual_verdict === Verdict.NG) b |= MANUAL_NG;
  return b;
}

/** 원장 값에 재확인 결과가 들어 있는가. */
export function bitsReviewed(bits: number): boolean {
  return (bits & (MANUAL_OK | MANUAL_NG)) !== 0;
}

function addBits(c: Counts, bits: number, sign: 1 | -1): Counts {
  const aiNg = (bits & AI_NG) !== 0;
  return {
    n: c.n + sign,
    ng: c.ng + (aiNg ? sign : 0),
    falseAlarm: c.falseAlarm + (aiNg && bits & MANUAL_OK ? sign : 0),
    miss: c.miss + (!aiNg && bits & MANUAL_NG ? sign : 0),
  };
}

function applyOne(t: Tally, bits: number, sign: 1 | -1): Tally {
  if (!(bits & COUNTED)) return t;
  return bits & CRATE
    ? { product: t.product, crate: addBits(t.crate, bits, sign) }
    : { product: addBits(t.product, bits, sign), crate: t.crate };
}

/** 한 행의 셈이 oldBits → newBits 로 바뀌었을 때의 집계. 같으면 그대로 돌려준다. */
export function applyBits(t: Tally, oldBits: number, newBits: number): Tally {
  if (oldBits === newBits) return t;
  return applyOne(applyOne(t, oldBits, -1), newBits, 1);
}

/** 목록을 처음부터 센다(같은 행은 한 번). 범위는 가리지 않는다. */
export function tallyRows(rows: InspectionResult[]): Tally {
  const seen = new Set<RowKey>();
  let t = ZERO_TALLY;
  for (const r of rows) {
    const k = rowKey(r);
    if (seen.has(k)) continue;
    seen.add(k);
    t = applyBits(t, 0, rowBits(r));
  }
  return t;
}

const KST_OFFSET_MS = 9 * 60 * 60 * 1000;
const DAY_MS = 24 * 60 * 60 * 1000;

/** 오늘 0시(KST)의 시각(ms). 한국은 서머타임이 없어 +9시간 고정이다. */
export function kstDayStartMs(nowMs: number = Date.now()): number {
  return Math.floor((nowMs + KST_OFFSET_MS) / DAY_MS) * DAY_MS - KST_OFFSET_MS;
}

/** 다음 0시(KST)까지 남은 시간(ms). */
export function msUntilNextKstDay(nowMs: number = Date.now()): number {
  return kstDayStartMs(nowMs) + DAY_MS - nowMs;
}
