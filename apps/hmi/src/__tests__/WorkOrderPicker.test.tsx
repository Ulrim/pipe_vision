import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Role } from "@aivis/shared-types";
import type { ActiveOrderView } from "@/api/client";
import type { MesWorkOrder } from "@/api/mes";
import { WorkOrderPicker, sortWorkOrders } from "@/components/WorkOrderPicker";
import { MES_BASE } from "@/lib/config";
import { useAuthStore } from "@/store/authStore";

function wo(over: Partial<MesWorkOrder> = {}): MesWorkOrder {
  return {
    id: 1,
    wo_no: "WO-1",
    item_code: "HP12",
    lot: "L-1",
    plan_qty: 500,
    plan_date: "2026-12-02",
    status: "PLANNED",
    customer: null,
    so_no: null,
    good_qty: 0,
    defect_total: 0,
    progress_pct: null,
    last_at: null,
    ...over,
  };
}

const ROWS: MesWorkOrder[] = [
  wo({ id: 1, wo_no: "WO-1", lot: "L-1", status: "PLANNED" }),
  wo({
    id: 2, wo_no: "WO-2", lot: "L-2", status: "RUNNING", customer: "한빛공조",
    plan_qty: 1000, good_qty: 240, progress_pct: 24,
  }),
  wo({ id: 3, wo_no: "WO-3", lot: "L-3", item_code: "HP20", status: "RUNNING" }),
];

const ACTIVE: ActiveOrderView = { item_code: "HP12", lot: "L-2", work_order: "WO-2" };

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

interface Routes {
  list?: () => Response | Promise<Response>;
  select?: () => Response;
  release?: () => Response;
  patch?: () => Response;
}
interface Seen { url: string; method: string; body: unknown }

/** MES(목록·완료)와 AIVIS(적용·떼기)를 주소로 갈라 답하는 fetch. */
function stubServers(routes: Routes = {}) {
  const seen: Seen[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    seen.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.startsWith(`${MES_BASE}/work-orders`)) {
      if (method === "PATCH") return (routes.patch ?? (() => json({ ...ROWS[1], status: "DONE" })))();
      return (routes.list ?? (() => json(ROWS)))();
    }
    if (url.includes("/master/active/work-order")) {
      if (method === "DELETE") {
        return (routes.release ?? (() => json({ item_code: "HP12", lot: null, work_order: null })))();
      }
      return (routes.select ?? (() => json({ item_code: "HP12", lot: "L-1", work_order: "WO-1" })))();
    }
    return json({ detail: "없음" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  const of = (method: string) => seen.filter((s) => s.method === method);
  return { seen, of };
}

function renderPicker(props: Partial<React.ComponentProps<typeof WorkOrderPicker>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onClose = vi.fn();
  const onApplied = vi.fn();
  const onReleased = vi.fn();
  render(
    <QueryClientProvider client={qc}>
      <WorkOrderPicker
        active={null}
        onClose={onClose}
        onApplied={onApplied}
        onReleased={onReleased}
        {...props}
      />
    </QueryClientProvider>,
  );
  return { onClose, onApplied, onReleased };
}

const SESSION = { token: "tok", role: Role.OPERATOR, username: "tester" };

beforeEach(() => {
  useAuthStore.setState({ session: SESSION, loginPromptOpen: false });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("sortWorkOrders", () => {
  it("걸린 작업지시가 맨 위, 그다음 진행 중, 계획 — 묶음 안은 서버 순서", () => {
    expect(sortWorkOrders(ROWS, "WO-1").map((w) => w.wo_no)).toEqual(["WO-1", "WO-2", "WO-3"]);
    expect(sortWorkOrders(ROWS, "WO-3").map((w) => w.wo_no)).toEqual(["WO-3", "WO-2", "WO-1"]);
    expect(sortWorkOrders(ROWS, null).map((w) => w.wo_no)).toEqual(["WO-2", "WO-3", "WO-1"]);
  });
});

describe("WorkOrderPicker — 목록", () => {
  it("번호·품목·LOT·고객·지시수량·진척·상태를 보여준다", async () => {
    stubServers();
    renderPicker();
    const row = await screen.findByTestId("wo-row-WO-2");
    expect(row).toHaveTextContent("WO-2");
    expect(row).toHaveTextContent("품목 HP12 · LOT L-2 · 한빛공조");
    expect(row).toHaveTextContent("지시 1,000개");
    expect(within(row).getByTestId("wo-progress")).toHaveTextContent("양품 240 / 1,000 (24%)");
    // 상태는 색만이 아니라 기호 + 글자.
    expect(row).toHaveTextContent("▶ 진행 중");
    expect(screen.getByTestId("wo-row-WO-1")).toHaveTextContent("○ 계획");
    // 진척률을 모르면 % 를 적지 않는다.
    expect(within(screen.getByTestId("wo-row-WO-1")).getByTestId("wo-progress")).toHaveTextContent(
      "양품 0 / 500",
    );
    expect(screen.getByTestId("wo-row-WO-1")).not.toHaveTextContent("%");
  });

  it("지금 걸린 작업지시는 맨 위 + '검사 중' + 완료/떼기 버튼", async () => {
    stubServers();
    renderPicker({ active: ACTIVE });
    const list = await screen.findByTestId("wo-list");
    const first = list.querySelector("[data-testid^='wo-row-']");
    expect(first).toHaveAttribute("data-testid", "wo-row-WO-2");
    expect(first).toHaveAttribute("data-active", "yes");
    expect(within(first as HTMLElement).getByTestId("wo-active-badge")).toHaveTextContent("● 검사 중");
    expect(within(first as HTMLElement).getByTestId("wo-complete")).toBeInTheDocument();
    expect(within(first as HTMLElement).getByTestId("wo-release")).toBeInTheDocument();
    expect(screen.getAllByTestId("wo-active-badge")).toHaveLength(1);
    expect(screen.getByTestId("wo-current")).toHaveTextContent("검사 중: WO-2 · LOT L-2");
  });

  it("비어 있으면 등록 안내", async () => {
    stubServers({ list: () => json([]) });
    renderPicker();
    expect(await screen.findByTestId("wo-empty")).toHaveTextContent(
      "진행 중인 작업지시가 없습니다 — 사무실에서 MES 작업지시를 등록하세요",
    );
  });

  it("열려 있는 동안 주기적으로 다시 읽는다", async () => {
    const { of } = stubServers();
    renderPicker({ pollMs: 40 });
    await screen.findByTestId("wo-list");
    await waitFor(() => expect(of("GET").length).toBeGreaterThanOrEqual(3));
  });

  it("MES 연결 실패 — 문구와 [다시 시도], 로그인은 그대로", async () => {
    let up = false;
    stubServers({
      list: () => {
        if (!up) throw new TypeError("Failed to fetch");
        return json(ROWS);
      },
    });
    renderPicker({ pollMs: 60_000 });
    const box = await screen.findByTestId("wo-mes-error");
    expect(box).toHaveTextContent("MES 서버에 연결할 수 없습니다");
    expect(screen.queryByTestId("wo-empty")).not.toBeInTheDocument();
    expect(useAuthStore.getState().session).toEqual(SESSION);

    up = true;
    fireEvent.click(screen.getByTestId("wo-retry"));
    await screen.findByTestId("wo-row-WO-1");
    expect(screen.queryByTestId("wo-mes-error")).not.toBeInTheDocument();
  });

  it("MES 가 401 을 줘도 로그아웃하지 않는다", async () => {
    stubServers({ list: () => json({ detail: "Not authenticated" }, 401) });
    renderPicker();
    expect(await screen.findByTestId("wo-mes-error")).toHaveTextContent("MES 가 로그인을 받지 않습니다");
    expect(useAuthStore.getState().session).toEqual(SESSION);
  });

  it("걸린 작업지시가 MES 목록에 없어도 뗄 수 있다", async () => {
    const { of } = stubServers({ list: () => json([ROWS[0]]) });
    const { onReleased } = renderPicker({ active: { item_code: "HP12", lot: "L-9", work_order: "WO-9" } });
    const orphan = await screen.findByTestId("wo-orphan");
    expect(orphan).toHaveTextContent("WO-9");
    fireEvent.click(screen.getByTestId("wo-orphan-release"));
    fireEvent.click(screen.getByTestId("wo-release-confirm"));
    await waitFor(() => expect(onReleased).toHaveBeenCalled());
    expect(of("DELETE")[0].url).toContain("work_order=WO-9");
    expect(of("PATCH")).toHaveLength(0);
  });
});

describe("WorkOrderPicker — 적용", () => {
  it("행을 눌러도 바로 바뀌지 않고 확인을 거친다", async () => {
    const { of } = stubServers();
    const { onClose } = renderPicker();
    fireEvent.click(await screen.findByTestId("wo-row-WO-1"));
    const confirm = screen.getByTestId("wo-confirm-select");
    expect(confirm).toHaveTextContent("이 작업지시로 검사합니다");
    expect(confirm).toHaveTextContent("품목 HP12 · LOT L-1 · 지시 500개");
    expect(of("PUT")).toHaveLength(0);

    fireEvent.click(screen.getByTestId("wo-cancel"));
    expect(await screen.findByTestId("wo-list")).toBeInTheDocument();
    expect(of("PUT")).toHaveLength(0);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("[적용] → 품목·LOT·작업지시를 보내고, 닫고, 상위에 알린다", async () => {
    const { of } = stubServers();
    const { onClose, onApplied } = renderPicker();
    fireEvent.click(await screen.findByTestId("wo-row-WO-1"));
    fireEvent.click(screen.getByTestId("wo-apply"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(onApplied).toHaveBeenCalledWith({ item_code: "HP12", lot: "L-1", work_order: "WO-1" });
    expect(of("PUT")[0].body).toEqual({ item_code: "HP12", lot: "L-1", work_order: "WO-1" });
  });

  it("품목이 기준정보에 없으면(404) 크게 안내하고 닫지 않는다", async () => {
    stubServers({ select: () => json({ detail: "품목 없음(검사 기준정보에 먼저 등록)" }, 404) });
    const { onClose, onApplied } = renderPicker();
    fireEvent.click(await screen.findByTestId("wo-row-WO-3"));
    fireEvent.click(screen.getByTestId("wo-apply"));
    expect(await screen.findByTestId("wo-item-missing")).toHaveTextContent(
      "검사 기준정보에 품목 HP20 가 없습니다 — 품질관리자에게 등록을 요청하세요",
    );
    expect(onClose).not.toHaveBeenCalled();
    expect(onApplied).not.toHaveBeenCalled();
  });

  it("그 밖의 실패는 이유를 보여준다", async () => {
    stubServers({ select: () => json({ detail: "권한 없음" }, 403) });
    const { onClose } = renderPicker();
    fireEvent.click(await screen.findByTestId("wo-row-WO-1"));
    fireEvent.click(screen.getByTestId("wo-apply"));
    expect(await screen.findByTestId("wo-error")).toHaveTextContent("권한 없음");
    expect(screen.queryByTestId("wo-item-missing")).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("WorkOrderPicker — 작업 완료·떼기", () => {
  it("[작업 완료] → 확인 → MES 완료 뒤에 검사기에서 뗀다", async () => {
    const { seen, of } = stubServers();
    const { onReleased, onClose } = renderPicker({ active: ACTIVE });
    fireEvent.click(await screen.findByTestId("wo-complete"));
    const confirm = screen.getByTestId("wo-confirm-complete");
    expect(confirm).toHaveTextContent("완료하면 검사기에서 이 작업지시를 뗍니다.");
    expect(confirm).toHaveTextContent("양품 240 / 지시 1,000");
    expect(of("PATCH")).toHaveLength(0);

    fireEvent.click(screen.getByTestId("wo-complete-confirm"));
    await waitFor(() => expect(onReleased).toHaveBeenCalled());
    const writes = seen.filter((s) => s.method !== "GET");
    expect(writes.map((s) => s.method)).toEqual(["PATCH", "DELETE"]);
    expect(writes[0].url).toBe(`${MES_BASE}/work-orders/2`);
    expect(writes[0].body).toEqual({ status: "DONE" });
    expect(writes[1].url).toContain("/master/active/work-order?work_order=WO-2");
    // 닫지 않고 목록으로 — 바로 다음 작업지시를 고른다.
    expect(onClose).not.toHaveBeenCalled();
    expect(await screen.findByTestId("wo-notice")).toHaveTextContent("WO-2 완료");
    expect(screen.getByTestId("wo-current")).toHaveTextContent("검사기에 걸린 작업지시 없음");
  });

  it("MES 완료가 실패하면 검사기는 건드리지 않는다", async () => {
    const { of } = stubServers({ patch: () => json({ detail: "이미 취소된 작업지시" }, 409) });
    const { onReleased } = renderPicker({ active: ACTIVE });
    fireEvent.click(await screen.findByTestId("wo-complete"));
    fireEvent.click(screen.getByTestId("wo-complete-confirm"));
    expect(await screen.findByTestId("wo-error")).toHaveTextContent("이미 취소된 작업지시");
    expect(of("DELETE")).toHaveLength(0);
    expect(onReleased).not.toHaveBeenCalled();
  });

  it("MES 는 됐는데 떼기가 실패하면 알리고, 다시 시도는 떼기만 한다", async () => {
    let fail = true;
    const { of } = stubServers({
      release: () =>
        fail ? json({ detail: "서버 오류" }, 500) : json({ item_code: "HP12", lot: null, work_order: null }),
    });
    const { onReleased } = renderPicker({ active: ACTIVE });
    fireEvent.click(await screen.findByTestId("wo-complete"));
    fireEvent.click(screen.getByTestId("wo-complete-confirm"));

    expect(await screen.findByTestId("wo-error")).toHaveTextContent(
      "MES 에는 완료로 기록했지만 검사기에서 떼지 못했습니다",
    );
    expect(onReleased).not.toHaveBeenCalled();

    fail = false;
    fireEvent.click(screen.getByTestId("wo-release-retry"));
    await waitFor(() => expect(onReleased).toHaveBeenCalled());
    expect(of("PATCH")).toHaveLength(1); // 완료를 두 번 보내지 않는다.
    expect(of("DELETE")).toHaveLength(2);
  });

  it("[검사기에서 떼기] 는 MES 를 완료 처리하지 않는다", async () => {
    const { of } = stubServers();
    const { onReleased } = renderPicker({ active: ACTIVE });
    fireEvent.click(await screen.findByTestId("wo-release"));
    expect(screen.getByTestId("wo-confirm-release")).toHaveTextContent("완료 처리하지 않고");
    expect(of("DELETE")).toHaveLength(0);
    fireEvent.click(screen.getByTestId("wo-release-confirm"));
    await waitFor(() => expect(onReleased).toHaveBeenCalled());
    expect(of("PATCH")).toHaveLength(0);
    expect(of("DELETE")[0].url).toContain("work_order=WO-2");
  });
});
