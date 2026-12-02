/**
 * 메인 화면의 [작업지시] 버튼 — 현재 걸린 작업지시·LOT·진척, 선택 화면 열기, 적용 후 갱신.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Role } from "@aivis/shared-types";
import App from "@/App";
import { MES_BASE } from "@/lib/config";
import { useAuthStore } from "@/store/authStore";
import { MockWebSocket } from "./mockWebSocket";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const WO = {
  id: 2, wo_no: "WO-2", item_code: "HP12", lot: "L-2", plan_qty: 500, plan_date: null,
  status: "RUNNING", customer: null, so_no: null, good_qty: 120, defect_total: 3,
  progress_pct: 24, last_at: null,
};
const WO1 = { ...WO, id: 1, wo_no: "WO-1", lot: "L-1", status: "PLANNED", good_qty: 0, progress_pct: 0 };

function stub(opts: { active: unknown; mesDown?: boolean }) {
  let active = opts.active;
  const puts: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith(`${MES_BASE}/work-orders`)) {
        if (opts.mesDown) throw new TypeError("Failed to fetch");
        return json([WO1, WO]);
      }
      if (url.includes("/master/active/work-order")) {
        const body = JSON.parse(String(init?.body));
        puts.push(body);
        active = body;
        return json(active);
      }
      if (url.includes("/master/active")) return json(active);
      return json({ detail: "없음" }, 404);
    }),
  );
  return { puts };
}

function renderApp() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <App />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useAuthStore.setState({
    session: { token: "t", role: Role.OPERATOR, username: "tester" },
    loginPromptOpen: false,
  });
  MockWebSocket.reset();
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("[작업지시] 버튼", () => {
  it("걸린 작업지시가 없으면 '선택 안 됨' — 그래도 누를 수 있다", async () => {
    stub({ active: null });
    renderApp();
    const btn = screen.getByTestId("open-work-order");
    expect(btn).toHaveTextContent("작업지시");
    expect(screen.getByTestId("work-order-current")).toHaveTextContent("선택 안 됨");
    expect(btn).toBeEnabled();
  });

  it("[오더 설정] 왼쪽에 있다", () => {
    stub({ active: null });
    renderApp();
    const wo = screen.getByTestId("open-work-order");
    const setup = screen.getByTestId("open-order-setup");
    expect(wo.compareDocumentPosition(setup) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(wo.parentElement).toBe(setup.parentElement);
  });

  it("걸린 작업지시 번호·LOT·진척을 보조 글씨로 보여준다", async () => {
    stub({ active: { item_code: "HP12", lot: "L-2", work_order: "WO-2" } });
    renderApp();
    await waitFor(() =>
      expect(screen.getByTestId("work-order-current")).toHaveTextContent("WO-2 · LOT L-2"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("work-order-progress")).toHaveTextContent("양품 120 / 500 (24%)"),
    );
  });

  it("MES 가 꺼져 있으면 진척만 빠진다 — 오류를 띄우지 않는다", async () => {
    stub({ active: { item_code: "HP12", lot: "L-2", work_order: "WO-2" }, mesDown: true });
    renderApp();
    await waitFor(() =>
      expect(screen.getByTestId("work-order-current")).toHaveTextContent("WO-2 · LOT L-2"),
    );
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByTestId("work-order-progress")).not.toBeInTheDocument();
    expect(screen.queryByText(/MES 서버에 연결할 수 없습니다/)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("골라서 적용하면 닫히고 버튼이 새 작업지시로 바뀐다", async () => {
    const { puts } = stub({ active: { item_code: "HP12", lot: null, work_order: null } });
    renderApp();
    fireEvent.click(screen.getByTestId("open-work-order"));
    fireEvent.click(await screen.findByTestId("wo-row-WO-1"));
    fireEvent.click(screen.getByTestId("wo-apply"));
    await waitFor(() =>
      expect(screen.queryByTestId("work-order-picker")).not.toBeInTheDocument(),
    );
    expect(puts).toEqual([{ item_code: "HP12", lot: "L-1", work_order: "WO-1" }]);
    await waitFor(() =>
      expect(screen.getByTestId("work-order-current")).toHaveTextContent("WO-1 · LOT L-1"),
    );
  });
});
