import { describe, expect, it } from "vitest";
import { currentPeriod, dayEndIso, dayStartIso, fmtFixed, fmtSigned, prettyNumberText, setDefaultPeriod } from "./format";

describe("fmtFixed / fmtSigned — 표의 숫자 열(자리 고정)", () => {
  it("소수 자리를 고정하고 천 단위를 끊는다", () => {
    expect(fmtFixed(380, 3)).toBe("380.000");
    expect(fmtFixed(379.96, 3)).toBe("379.960");
    expect(fmtFixed(12345.6, 1)).toBe("12,345.6");
    expect(fmtFixed(null, 3)).toBe("-");
    expect(fmtFixed(Number.NaN, 3)).toBe("-");
  });
  it("편차는 부호를 붙인다(0 은 부호 없음, 빼기는 진짜 빼기 기호)", () => {
    expect(fmtSigned(0.055, 3)).toBe("+0.055");
    expect(fmtSigned(-0.093, 3)).toBe("−0.093");
    expect(fmtSigned(0, 3)).toBe("0.000");
    expect(fmtSigned(-0.0001, 3)).toBe("0.000"); // 반올림해 0 이면 "−0.000" 이라 쓰지 않는다
    expect(fmtSigned(undefined, 3)).toBe("-");
  });
});

describe("prettyNumberText — 서버가 글로 준 수치(리포트 표)", () => {
  it("천 단위 구분을 넣고 뜻 없는 소수 0 을 뗀다. 값은 바꾸지 않는다", () => {
    expect(prettyNumberText("3125.000")).toBe("3,125");
    expect(prettyNumberText("4.600")).toBe("4.6");
    expect(prettyNumberText("0.042")).toBe("0.042");
    expect(prettyNumberText("2000")).toBe("2,000");
    expect(prettyNumberText("600 이하")).toBe("600 이하");
    expect(prettyNumberText("100.000 (MES 수신 기준 / 스테이징 99.500)")).toBe(
      "100 (MES 수신 기준 / 스테이징 99.5)",
    );
    expect(prettyNumberText("-")).toBe("-");
    expect(prettyNumberText(null)).toBe("-");
  });
});

describe("dayStartIso / dayEndIso — 날짜 칸을 서버에 보낼 시각으로", () => {
  it("시작일은 그 날 0시, 종료일은 그 날 끝(현지 시각) — 종료일 하루가 빠지지 않는다", () => {
    const from = new Date(dayStartIso("2026-12-04"));
    const to = new Date(dayEndIso("2026-12-04"));
    expect([from.getFullYear(), from.getMonth(), from.getDate(), from.getHours(), from.getMinutes()]).toEqual(
      [2026, 11, 4, 0, 0],
    );
    expect([to.getDate(), to.getHours(), to.getMinutes(), to.getSeconds()]).toEqual([4, 23, 59, 59]);
    // 같은 날을 시작·종료로 고르면 하루 전체(24시간 − 1ms)가 범위다.
    expect(to.getTime() - from.getTime()).toBe(24 * 3600 * 1000 - 1);
  });
  it("빈 값은 빈 값, 날짜 꼴이 아니면 그대로 둔다", () => {
    expect(dayStartIso("")).toBe("");
    expect(dayEndIso(undefined)).toBe("");
    expect(dayEndIso("2026-12-04T10:00:00Z")).toBe("2026-12-04T10:00:00Z");
  });
});

describe("currentPeriod / setDefaultPeriod", () => {
  it("고정하지 않으면 이번 달, 고정하면 그 달", () => {
    const now = new Date();
    const thisMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    expect(currentPeriod()).toBe(thisMonth);
    setDefaultPeriod("2026-12");
    expect(currentPeriod()).toBe("2026-12");
    setDefaultPeriod(null);
    expect(currentPeriod()).toBe(thisMonth);
  });
});
