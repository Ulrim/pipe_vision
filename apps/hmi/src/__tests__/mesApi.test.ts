import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Role } from "@aivis/shared-types";
import { ApiError, releaseWorkOrder, selectWorkOrder } from "@/api/client";
import {
  MES_UNREACHABLE,
  completeWorkOrder,
  fetchOpenWorkOrders,
} from "@/api/mes";
import { MES_BASE } from "@/lib/config";
import { useAuthStore } from "@/store/authStore";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const html = (status = 200) =>
  new Response("<!doctype html><html></html>", {
    status,
    headers: { "Content-Type": "text/html" },
  });

type Call = [string, RequestInit & { headers: Record<string, string>; body?: string }];
const calls = () => (globalThis.fetch as unknown as { mock: { calls: Call[] } }).mock.calls;

const SESSION = { token: "tok-1", role: Role.OPERATOR, username: "tester" };

beforeEach(() => {
  useAuthStore.setState({ session: SESSION, loginPromptOpen: false });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

async function rejection(p: Promise<unknown>): Promise<ApiError> {
  try {
    await p;
  } catch (e) {
    return e as ApiError;
  }
  throw new Error("실패해야 하는 호출이 성공했다");
}

describe("MES 클라이언트", () => {
  it("진행 중·계획 작업지시를 MES 주소로, 같은 토큰으로 읽는다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json([{ id: 1, wo_no: "WO-1" }])));
    const rows = await fetchOpenWorkOrders();
    expect(rows).toHaveLength(1);
    const [url, init] = calls()[0];
    expect(url).toBe(`${MES_BASE}/work-orders?status=PLANNED,RUNNING`);
    expect(init.headers.Authorization).toBe("Bearer tok-1");
  });

  it("작업 완료는 PATCH {status: DONE}", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ id: 7, wo_no: "WO-7", status: "DONE" })));
    const wo = await completeWorkOrder(7);
    expect(wo.status).toBe("DONE");
    const [url, init] = calls()[0];
    expect(url).toBe(`${MES_BASE}/work-orders/7`);
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body as string)).toEqual({ status: "DONE" });
  });

  it("MES 가 꺼져 있으면(fetch 실패) 한 가지 문구", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const e = await rejection(fetchOpenWorkOrders());
    expect(e).toBeInstanceOf(ApiError);
    expect(e.message).toBe(MES_UNREACHABLE);
  });

  it("프록시가 HTML 을 200 으로 돌려줘도 같은 문구(파싱 오류로 깨지지 않는다)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => html(200)));
    expect((await rejection(fetchOpenWorkOrders())).message).toBe(MES_UNREACHABLE);
  });

  it("프록시의 502 HTML 도 같은 문구로 시작한다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => html(502)));
    expect((await rejection(fetchOpenWorkOrders())).message).toContain(MES_UNREACHABLE);
  });

  it("목록이 배열이 아니면 연결 실패로 본다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ hello: "world" })));
    expect((await rejection(fetchOpenWorkOrders())).message).toBe(MES_UNREACHABLE);
  });

  it("MES 의 401 로 HMI 를 로그아웃시키지 않는다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Not authenticated" }, 401)));
    const e = await rejection(fetchOpenWorkOrders());
    expect(e.status).toBe(401);
    expect(e.message).toMatch(/MES 가 로그인을 받지 않습니다/);
    expect(useAuthStore.getState().session).toEqual(SESSION);
    expect(useAuthStore.getState().loginPromptOpen).toBe(false);
  });

  it("MES 가 거절한 이유(detail)는 그대로 전한다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "권한 없음" }, 403)));
    const e = await rejection(completeWorkOrder(1));
    expect(e.status).toBe(403);
    expect(e.message).toBe("권한 없음");
  });
});

describe("AIVIS 작업지시 선택·해제", () => {
  it("selectWorkOrder — PUT /master/active/work-order 에 셋 다 보낸다", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ item_code: "HP12", lot: "L-1", work_order: "WO-1" })),
    );
    const out = await selectWorkOrder({ item_code: "HP12", lot: "L-1", work_order: "WO-1" });
    expect(out.work_order).toBe("WO-1");
    const [url, init] = calls()[0];
    expect(url).toMatch(/\/master\/active\/work-order$/);
    expect(url.startsWith(MES_BASE)).toBe(false);
    expect(init.method).toBe("PUT");
    expect(init.headers.Authorization).toBe("Bearer tok-1");
    expect(JSON.parse(init.body as string)).toEqual({
      item_code: "HP12",
      lot: "L-1",
      work_order: "WO-1",
    });
  });

  it("selectWorkOrder — 품목이 없으면 404 ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ detail: "품목 없음(검사 기준정보에 먼저 등록)" }, 404)),
    );
    const e = await rejection(
      selectWorkOrder({ item_code: "ZZ", lot: "L-1", work_order: "WO-1" }),
    );
    expect(e.status).toBe(404);
    expect(e.message).toContain("품목 없음");
  });

  it("releaseWorkOrder — DELETE 에 번호를 붙인다(인코딩)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ item_code: "HP12", lot: null, work_order: null })));
    const out = await releaseWorkOrder("WO 1/가");
    expect(out?.work_order).toBeNull();
    const [url, init] = calls()[0];
    expect(url).toMatch(/\/master\/active\/work-order\?work_order=WO%201%2F%EA%B0%80$/);
    expect(init.method).toBe("DELETE");
  });

  it("releaseWorkOrder — 오더가 없으면 null", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(null)));
    expect(await releaseWorkOrder("WO-1")).toBeNull();
  });
});
