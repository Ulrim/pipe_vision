/**
 * 집계(lib/tally) — 같은 검사는 한 번만, 제품과 판은 따로, 재확인은 옆에 따로.
 */
import { describe, expect, it } from "vitest";
import { InspectionStage, Verdict } from "@aivis/shared-types";
import {
  ZERO_TALLY,
  actualNg,
  applyBits,
  inScope,
  isFalseAlarm,
  isMiss,
  isPendingNg,
  kstDayStartMs,
  msUntilNextKstDay,
  rowBits,
  rowKey,
  tallyRows,
} from "@/lib/tally";
import { makeNg, makeResult } from "./factories";

describe("tally — 세는 규칙", () => {
  it("제품은 검사·불량을, 개수 확인(크레이트 1판)은 따로 센다", () => {
    const t = tallyRows([
      makeResult({ id: 1 }),
      makeNg({ id: 2 }),
      makeResult({ id: 3, inspection_stage: InspectionStage.CRATE_COUNT }),
      makeNg({ id: 4, inspection_stage: InspectionStage.CRATE_COUNT }),
    ]);
    expect(t.product).toEqual({ n: 2, ng: 1, falseAlarm: 0, miss: 0 });
    // 크레이트 판은 제품 수에 넣지 않는다(§7.2).
    expect(t.crate).toEqual({ n: 2, ng: 1, falseAlarm: 0, miss: 0 });
  });

  it("같은 검사(id)가 두 번 들어와도 한 번만 센다", () => {
    const a = makeNg({ id: 7 });
    expect(tallyRows([a, { ...a }, a]).product).toEqual({ n: 1, ng: 1, falseAlarm: 0, miss: 0 });
  });

  it("id 가 없으면 자연키(LOT·품목·시각·카메라·튜브 번호)로 가린다", () => {
    const a = makeResult({ id: null, tube_index: 0 });
    const b = makeResult({ id: null, tube_index: 1 });
    expect(rowKey(a)).not.toBe(rowKey(b));
    expect(rowKey(a)).toBe(rowKey({ ...a }));
    expect(tallyRows([a, b, { ...a }]).product.n).toBe(2);
  });

  it("오검 = 검사기 불량 → 재확인 양품, 미검 = 검사기 양품 → 재확인 불량 (§1.2 정의)", () => {
    const falseAlarm = makeNg({ id: 1, manual_verdict: Verdict.OK });
    const confirmed = makeNg({ id: 2, manual_verdict: Verdict.NG });
    const miss = makeResult({ id: 3, manual_verdict: Verdict.NG });
    const audited = makeResult({ id: 4, manual_verdict: Verdict.OK });
    const waiting = makeNg({ id: 5 });
    expect(isFalseAlarm(falseAlarm)).toBe(true);
    expect(isFalseAlarm(confirmed)).toBe(false);
    expect(isMiss(miss)).toBe(true);
    expect(isMiss(audited)).toBe(false);
    // 안 본 불량은 오검도 미검도 아니다 — '재확인 대기'.
    expect(isPendingNg(waiting)).toBe(true);
    expect(isPendingNg(confirmed)).toBe(false);

    const t = tallyRows([falseAlarm, confirmed, miss, audited, waiting]).product;
    // 검사기 판정 수는 재확인으로 바뀌지 않는다.
    expect(t).toEqual({ n: 5, ng: 3, falseAlarm: 1, miss: 1 });
    // 재확인 반영 = 3 − 1(불량 아님) + 1(미검).
    expect(actualNg(t)).toBe(3);
  });

  it("재확인이 바뀌면 차이만 더하고 뺀다(같은 행을 다시 세지 않는다)", () => {
    const before = makeResult({ id: 9 });
    const after = { ...before, manual_verdict: Verdict.NG };
    let t = applyBits(ZERO_TALLY, 0, rowBits(before));
    t = applyBits(t, rowBits(before), rowBits(after));
    expect(t.product).toEqual({ n: 1, ng: 0, falseAlarm: 0, miss: 1 });
    // 되돌리면(양품으로) 미검이 빠진다.
    t = applyBits(t, rowBits(after), rowBits({ ...before, manual_verdict: Verdict.OK }));
    expect(t.product).toEqual({ n: 1, ng: 0, falseAlarm: 0, miss: 0 });
    // 같은 값이면 객체도 그대로(쓸데없는 렌더를 만들지 않는다).
    expect(applyBits(t, 5, 5)).toBe(t);
  });
});

describe("tally — 범위(오늘 0시 KST 이후 + 현재 LOT)", () => {
  it("오늘 0시(KST)는 UTC 전날 15시다", () => {
    // 2026-12-11 08:30 KST = 2026-12-10 23:30 UTC
    const now = Date.parse("2026-12-10T23:30:00Z");
    expect(new Date(kstDayStartMs(now)).toISOString()).toBe("2026-12-10T15:00:00.000Z");
    // 자정 1초 전·정각.
    expect(new Date(kstDayStartMs(Date.parse("2026-12-11T14:59:59Z"))).toISOString()).toBe(
      "2026-12-10T15:00:00.000Z",
    );
    expect(new Date(kstDayStartMs(Date.parse("2026-12-11T15:00:00Z"))).toISOString()).toBe(
      "2026-12-11T15:00:00.000Z",
    );
    expect(msUntilNextKstDay(Date.parse("2026-12-11T14:59:59Z"))).toBe(1000);
  });

  it("다른 LOT·어제 것은 범위 밖이다", () => {
    const scope = { lot: "LOT-A", sinceMs: Date.parse("2026-12-10T15:00:00Z") };
    const row = (lot: string, at: string) => makeResult({ lot, inspected_at: at });
    expect(inScope(scope, row("LOT-A", "2026-12-11T09:00:00+09:00"))).toBe(true);
    expect(inScope(scope, row("LOT-B", "2026-12-11T09:00:00+09:00"))).toBe(false);
    expect(inScope(scope, row("LOT-A", "2026-12-10T23:59:59+09:00"))).toBe(false);
    // 범위를 모르면 가리지 않는다.
    expect(inScope({ lot: null, sinceMs: null }, row("LOT-B", "2020-01-01T00:00:00Z"))).toBe(true);
  });
});
