import { describe, expect, it } from "vitest";
import { findFixture, shiftTimes } from "./install";
import fixtures from "./fixtures.json";

describe("findFixture", () => {
  const r = {
    "api /kpi/summary?period=2026-12": { a: 1 },
    "mes /work-orders/3/operations": [{ seq: 10 }],
    "mes /work-orders": [],
  };
  it("정확히 같은 주소", () => {
    expect(findFixture("api", "/kpi/summary?period=2026-12", r)).toEqual({ a: 1 });
  });
  it("쿼리가 달라도 같은 경로", () => {
    expect(findFixture("api", "/kpi/summary?period=2027-01", r)).toEqual({ a: 1 });
  });
  it("숫자 ID 만 다른 경로", () => {
    expect(findFixture("mes", "/work-orders/99/operations", r)).toEqual([{ seq: 10 }]);
  });
  it("서비스가 다르면 찾지 않는다 · 없으면 undefined", () => {
    expect(findFixture("api", "/work-orders", r)).toBeUndefined();
    expect(findFixture("mes", "/nope", r)).toBeUndefined();
  });
});

describe("shiftTimes", () => {
  it("ISO 시각만 밀고 날짜만 있는 값은 그대로", () => {
    const out = shiftTimes('{"a":"2026-12-11T04:00:00Z","b":"2026-12-11","c":"2026-12-11T04:00:00.500"}', 3_600_000);
    expect(JSON.parse(out)).toEqual({
      a: "2026-12-11T05:00:00.000Z",
      b: "2026-12-11",
      c: "2026-12-11T05:00:00.500",
    });
  });
});

describe("예시 데이터", () => {
  it("첫 화면과 MES 화면이 쓰는 응답이 들어 있다", () => {
    const keys = Object.keys((fixtures as { responses: object }).responses).map((k) => k.split("?")[0]);
    for (const k of ["api /system/stations", "api /inspection", "mes /work-orders", "mes /stock", "mes /equipment"]) {
      expect(keys).toContain(k);
    }
  });
  it("비밀값이 들어 있지 않다", () => {
    const text = JSON.stringify(fixtures);
    expect(text).not.toMatch(/pw_hash|access_token|password|eyJ[A-Za-z0-9_-]{10,}\./);
  });
});
