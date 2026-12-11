import { describe, expect, it } from "vitest";
import { resolveDemoMode } from "./demo";

function mem(): Pick<Storage, "getItem" | "setItem" | "removeItem"> {
  const m = new Map<string, string>();
  return {
    getItem: (k) => m.get(k) ?? null,
    setItem: (k, v) => void m.set(k, v),
    removeItem: (k) => void m.delete(k),
  };
}
const loc = (hostname: string, search = "") => ({ hostname, search });

describe("resolveDemoMode", () => {
  it("현장 파이·로컬에서는 켜지지 않는다", () => {
    expect(resolveDemoMode({}, loc("192.168.0.10"), mem())).toBe(false);
    expect(resolveDemoMode({}, loc("localhost"), mem())).toBe(false);
  });
  it("API 주소 없이 vercel.app 에 올리면 켜진다", () => {
    expect(resolveDemoMode({}, loc("pipevision.vercel.app"), mem())).toBe(true);
  });
  it("API 주소를 준 클라우드 배포에서는 켜지지 않는다", () => {
    expect(
      resolveDemoMode({ VITE_API_BASE: "https://api.example.com" }, loc("pipevision.vercel.app"), mem()),
    ).toBe(false);
  });
  it("VITE_DEMO_MODE 가 명시되면 그대로", () => {
    expect(resolveDemoMode({ VITE_DEMO_MODE: "true" }, loc("localhost"), mem())).toBe(true);
    expect(resolveDemoMode({ VITE_DEMO_MODE: "false" }, loc("x.vercel.app", "?demo=1"), mem())).toBe(false);
  });
  it("?demo=1 은 탭 안에서 기억되고 ?demo=0 으로 꺼진다", () => {
    const s = mem();
    expect(resolveDemoMode({}, loc("localhost", "?demo=1"), s)).toBe(true);
    expect(resolveDemoMode({}, loc("localhost"), s)).toBe(true);
    expect(resolveDemoMode({}, loc("localhost", "?demo=0"), s)).toBe(false);
    expect(resolveDemoMode({}, loc("localhost"), s)).toBe(false);
  });
  it("?demo=0 은 vercel.app 자동 켜짐도 끈다", () => {
    expect(resolveDemoMode({}, loc("x.vercel.app", "?demo=0"), mem())).toBe(false);
  });
});
