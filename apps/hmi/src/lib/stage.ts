/**
 * 검사 모드(InspectionStage) 표시와 NG 사유 문장 (M10).
 *
 * 현장 요구(2026-10-05): "한 번에 다 하려니 NG 가 어떻게 나는지 모르겠다."
 * 모드마다 **한 질문**만 하고, NG 면 **무엇이 얼마나** 벗어났는지 숫자로 적는다.
 * 뱃지(LEN/OIL…)만으로는 "유분기 0.62 인데 기준이 0.40" 을 알 수 없다.
 */
import type { InspectionResult, ItemMaster } from "@aivis/shared-types";
import { InspectionStage } from "@aivis/shared-types";

export const STAGE_LABEL: Record<string, string> = {
  [InspectionStage.CUT_LENGTH]: "길이 검사",
  [InspectionStage.POST_WASH_SURFACE]: "표면 검사",
  [InspectionStage.CRATE_COUNT]: "개수 확인",
};

/** 모드 표기. 모르는 값이면 원문을 그대로(숨기지 않는다). */
export function stageLabel(stage: string | null | undefined): string {
  if (!stage) return "모드 미지정";
  return STAGE_LABEL[stage] ?? stage;
}

export function isCountStage(stage: string | null | undefined): boolean {
  return stage === InspectionStage.CRATE_COUNT;
}

export function isSurfaceStage(stage: string | null | undefined): boolean {
  return stage === InspectionStage.POST_WASH_SURFACE;
}

/**
 * 부호 붙인 소수 둘째 자리. 음수는 **진짜 빼기 기호(−, U+2212)** 로 쓴다.
 * 키보드 하이픈(-)은 숫자보다 짧고 낮아 큰 글자에서 "0.18" 로 읽히기 쉽고, 바로 옆의
 * "(허용 −0.10)" 과 모양이 달라 같은 줄에 두 가지 빼기가 섞였다.
 */
export function fmtSigned(v: number): string {
  const abs = Math.abs(v).toFixed(2);
  if (v > 0) return `+${abs}`;
  if (v < 0) return `−${abs}`;
  return abs;
}

function f2(v: number): string {
  return fmtSigned(v);
}

/** 표면 점수 하나를 "유분기 0.62 > 0.40" 로. 임계가 없으면 점수만. */
function scoreLine(
  name: string,
  score: number | null | undefined,
  th: number | null | undefined,
): string {
  if (score === null || score === undefined) return `${name} —`;
  if (th === null || th === undefined) return `${name} ${score.toFixed(2)}`;
  return `${name} ${score.toFixed(2)} > 기준 ${th.toFixed(2)}`;
}

export interface CountInfo {
  detected: number;
  expected: number;
}

/**
 * 이 결과의 개수(검출/기준). **결과 행에 적힌 값**을 쓴다.
 *
 * 종전에는 하트비트(지금 사이클)의 검출 수를 빌려 썼다. 그러면 결과가 뜬 뒤 다음
 * 하트비트가 오는 순간 숫자가 바뀐다 — "개수 18 / 기준 20" 이던 불량 판이, 제품을
 * 치우고 대기 신호(검출 0)가 오자 "개수 0 / 기준 20 (−20)" 으로 바뀌었다(2026-12-11 실측).
 * 화면의 숫자가 그 판정의 숫자가 아니게 된다. 행에 값이 없으면(옛 행) fallback 을 쓰되,
 * App 은 하트비트를 넘기지 않는다 — 모르면 숫자 없이 "개수 불일치" 라고만 적는다.
 */
export function rowCount(
  r: Pick<InspectionResult, "count_detected" | "count_expected">,
  fallback?: CountInfo | null,
): CountInfo | null {
  if (
    typeof r.count_detected === "number" &&
    typeof r.count_expected === "number"
  ) {
    return { detected: r.count_detected, expected: r.count_expected };
  }
  return fallback ?? null;
}

/** 표면 항목 하나 — 이름·점수·기준·초과 여부. 점수가 없으면(안 본 항목) 목록에서 뺀다. */
export interface SurfaceScore {
  code: "OIL" | "DIS" | "SCR";
  name: string;
  score: number;
  threshold: number | null;
  over: boolean;
}

export function surfaceScores(
  r: InspectionResult,
  item: ItemMaster | null | undefined,
): SurfaceScore[] {
  const codes = new Set<string>(r.defect_codes ?? []);
  const rows: Array<[SurfaceScore["code"], string, number | null | undefined, number | null | undefined]> = [
    ["OIL", "유분기", r.oil_score, item?.oil_threshold],
    ["DIS", "변색", r.discolor_score, item?.discolor_threshold],
    ["SCR", "스크래치", r.scratch_score, item?.scratch_threshold],
  ];
  const out: SurfaceScore[] = [];
  for (const [code, name, score, th] of rows) {
    if (score === null || score === undefined) continue;
    // 초과 여부는 **판정(불량 코드)** 을 따른다 — 화면이 기준값으로 다시 계산해 판정과
    // 다른 말을 하면 안 된다(기준정보가 그사이 바뀌었을 수 있다).
    out.push({ code, name, score, threshold: th ?? null, over: codes.has(code) });
  }
  return out;
}

/**
 * NG 사유 문장. 양품이면 null. 모드에 속한 항목만 설명한다.
 * item 이 없으면(기준정보 미조회) 수치는 적되 기준값은 생략한다.
 */
export function ngReason(
  r: InspectionResult,
  item: ItemMaster | null | undefined,
  count?: CountInfo | null,
): string | null {
  if (r.final_verdict !== "NG") return null;
  const codes = new Set<string>(r.defect_codes ?? []);
  const parts: string[] = [];

  if (codes.has("LEN")) {
    const dev = r.deviation_mm;
    if (dev === null || dev === undefined) {
      parts.push("길이 — 끝단을 찾지 못함");
    } else {
      const tol = dev >= 0 ? item?.tol_plus_mm : item?.tol_minus_mm;
      const lim =
        tol === null || tol === undefined
          ? ""
          : ` (허용 ${dev >= 0 ? "+" : "−"}${tol.toFixed(2)})`;
      parts.push(`길이 ${f2(dev)}mm${lim}`);
    }
  }
  if (codes.has("OIL")) parts.push(scoreLine("유분기", r.oil_score, item?.oil_threshold));
  if (codes.has("DIS")) parts.push(scoreLine("변색", r.discolor_score, item?.discolor_threshold));
  if (codes.has("SCR")) parts.push(scoreLine("스크래치", r.scratch_score, item?.scratch_threshold));
  if (codes.has("COUNT")) {
    const c = rowCount(r, count);
    if (c) {
      const d = c.detected - c.expected;
      const diff = d > 0 ? `+${d}` : d < 0 ? `−${Math.abs(d)}` : "0";
      parts.push(`개수 ${c.detected} / 기준 ${c.expected} (${diff})`);
    } else {
      parts.push("개수 불일치");
    }
  }
  if (parts.length === 0) {
    // 코드 없는 NG = 단계 오류(취득/전처리 실패 등) — 재확인 대상.
    return "판정 불가 — 재확인 필요";
  }
  return parts.join(" · ");
}

export const CODE_KO: Record<string, string> = {
  LEN: "길이", OIL: "유분기", DIS: "변색", SCR: "스크래치", COUNT: "개수", MULTI: "복합",
};

/** 불량 코드의 한국어 이름. 모르는 코드는 원문 그대로(숨기지 않는다). */
export function codeLabel(code: string): string {
  return CODE_KO[code] ?? code;
}

/** 배치의 NG 튜브들에서 불량 코드를 세어 "길이 2 · 스크래치 1" 로. MULTI 는 유형이 아니라 뺀다. */
export function tallyCodes(rows: InspectionResult[]): string | null {
  const tally = new Map<string, number>();
  for (const r of rows) {
    if (r.final_verdict !== "NG") continue;
    for (const c of r.defect_codes ?? []) {
      if (c === "MULTI") continue;
      tally.set(c, (tally.get(c) ?? 0) + 1);
    }
  }
  if (tally.size === 0) return null;
  return [...tally.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([c, n]) => `${CODE_KO[c] ?? c} ${n}`)
    .join(" · ");
}

/**
 * 미검 입력 때 고를 수 있는 불량 유형 — **그 검사 모드가 보는 항목만**(§7.2).
 * 길이 검사에서 놓친 불량은 길이, 표면 검사에서는 유분기·변색·스크래치, 개수 확인에서는 개수.
 * 모드를 모르면(단계 구분 이전의 옛 행) 전부 보여 준다 — 고를 수 없게 막는 것보다 낫다.
 */
export function missTypeOptions(stage: string | null | undefined): string[] {
  if (stage === InspectionStage.CUT_LENGTH) return ["LEN"];
  if (stage === InspectionStage.POST_WASH_SURFACE) return ["OIL", "DIS", "SCR"];
  if (stage === InspectionStage.CRATE_COUNT) return ["COUNT"];
  return ["LEN", "OIL", "DIS", "SCR", "COUNT"];
}

/**
 * 미검으로 입력된 행의 불량 유형. 이 화면에서 고른 값(local)이 있으면 그것, 없으면
 * 모드에서 하나로 정해질 때만(길이·개수) 그 값. 표면 검사는 셋 중 무엇이었는지
 * 서버에 남지 않아 새로고침 뒤에는 알 수 없다 → 빈 배열.
 */
export function missCodesOf(
  r: Pick<InspectionResult, "inspection_stage" | "manual_defect_codes">,
  local?: string[] | null,
): string[] {
  if (local && local.length > 0) return local;
  // 서버에 남은 유형(새로고침·다른 화면에서도 같다).
  if (r.manual_defect_codes && r.manual_defect_codes.length > 0) return r.manual_defect_codes;
  const opts = r.inspection_stage ? missTypeOptions(r.inspection_stage) : [];
  return opts.length === 1 ? opts : [];
}

/** "길이" · "유분기·변색" 처럼 유형 이름을 잇는다. 없으면 빈 문자열. */
export function codesText(codes: string[]): string {
  return codes.map(codeLabel).join("·");
}
