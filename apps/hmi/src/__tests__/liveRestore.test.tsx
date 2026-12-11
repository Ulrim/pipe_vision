/**
 * 새로고침·재부팅·재연결 뒤에도 카운터·최근 결과·미확인 불량이 남는다 (M10).
 *
 * 본 것: 화면을 새로고침하면 검사·불량 카운터, 하단 이력 줄, 아직 재확인하지 않은 불량
 * 표시가 0 으로 돌아갔다(스토어의 채우는 함수를 부르는 곳이 없었다).
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InspectionStage, Role, Verdict } from "@aivis/shared-types";
import type { InspectionResult } from "@aivis/shared-types";
import App from "@/App";
import {
  RESTORE_MAX_PAGES,
  RESTORE_PAGE,
  restoreLive,
  useLiveRestore,
  validRows,
} from "@/hooks/useLiveRestore";
import { MAX_FEED, useLiveStore } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { kstDayStartMs } from "@/lib/tally";
import { MockWebSocket } from "./mockWebSocket";
import { makeBatch, makeNg, makeResult } from "./factories";
import { installFakeServer } from "./fakeServer";
import { resetLiveStore } from "./resetStore";

/** 시험의 '지금' — 2026-12-11 10:00 KST. 오늘 0시(KST) = 2026-12-10T15:00:00Z. */
const NOW = "2026-12-11T10:00:00+09:00";
const TODAY_FROM = "2026-12-10T15:00:00.000Z";
/** 오늘 09:00 KST 에서 n초 뒤. */
const at = (sec: number) => new Date(Date.parse("2026-12-11T09:00:00+09:00") + sec * 1000).toISOString();

const st = () => useLiveStore.getState();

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
  // 날짜만 고정한다(타이머는 진짜) — '오늘' 의 경계가 시험을 돌리는 시각에 흔들리지 않게.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(NOW));
  resetLiveStore();
  useAuthStore.setState({
    session: { token: "test-token", role: Role.OPERATOR, username: "tester" },
    loginPromptOpen: false,
  });
  MockWebSocket.reset();
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("스토어 — 서버에서 다시 읽은 것과 WebSocket 으로 온 것을 한 번만 센다", () => {
  it("다시 읽은 뒤 같은 검사가 WebSocket 으로 또 와도 두 번 세지 않는다", () => {
    const a = makeResult({ id: 1, inspected_at: at(1) });
    const b = makeNg({ id: 2, inspected_at: at(2) });
    st().mergeRows([b, a]);
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
    st().pushInspection(b); // 같은 id
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
    expect(st().feed.filter((r) => r.id === 2)).toHaveLength(1);
    expect(st().pending.map((r) => r.id)).toEqual([2]);
    // 새 검사는 센다.
    st().pushInspection(makeResult({ id: 3, inspected_at: at(3) }));
    expect(st().tally.product).toMatchObject({ n: 3, ng: 1 });
  });

  it("WebSocket 으로 먼저 받고 나중에 다시 읽어도 결과가 같다(순서 무관·여러 번 합쳐도 같다)", () => {
    const a = makeResult({ id: 1, inspected_at: at(1) });
    const b = makeNg({ id: 2, inspected_at: at(2) });
    st().pushInspection(a);
    st().pushInspection(b);
    st().mergeRows([b, a]);
    st().mergeRows([b, a]);
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
    expect(st().feed.map((r) => r.id)).toEqual([2, 1]);
    expect(st().latest?.id).toBe(2);
  });

  it("다시 읽은 행은 최신이 앞으로 정렬되고, 가장 최근 것이 최신 결과가 된다", () => {
    st().mergeRows([
      makeResult({ id: 1, inspected_at: at(10) }),
      makeResult({ id: 3, inspected_at: at(30) }),
      makeResult({ id: 2, inspected_at: at(20) }),
    ]);
    expect(st().feed.map((r) => r.id)).toEqual([3, 2, 1]);
    expect(st().latest?.id).toBe(3);
    // 이미 더 새 결과를 보고 있으면 옛 행이 그 자리를 빼앗지 않는다.
    st().pushInspection(makeResult({ id: 9, inspected_at: at(90) }));
    st().mergeRows([makeResult({ id: 4, inspected_at: at(40) })]);
    expect(st().latest?.id).toBe(9);
    expect(st().feed.map((r) => r.id)).toEqual([9, 4, 3, 2, 1]);
  });

  it("목록(feed)은 잘라도 집계와 미확인 불량은 줄지 않는다", () => {
    const rows: InspectionResult[] = [];
    for (let i = 0; i < MAX_FEED + 300; i += 1) {
      // 가장 오래된 것 하나가 아직 안 본 불량.
      rows.push(
        i === 0
          ? makeNg({ id: 10_000 + i, inspected_at: at(i) })
          : makeResult({ id: 10_000 + i, inspected_at: at(i) }),
      );
    }
    st().mergeRows(rows.slice().reverse()); // 서버는 최신부터 준다
    expect(st().feed).toHaveLength(MAX_FEED);
    expect(st().tally.product).toMatchObject({ n: MAX_FEED + 300, ng: 1 });
    // 목록에서 밀려난 불량도 미확인 목록에는 남는다.
    expect(st().feed.some((r) => r.id === 10_000)).toBe(false);
    expect(st().pending.map((r) => r.id)).toEqual([10_000]);
  });

  it("화면이 방금 저장한 재확인을, 먼저 떠난 조회 응답이 지우지 않는다", () => {
    const ng = makeNg({ id: 5, inspected_at: at(5) });
    st().mergeRows([ng]);
    st().applyReview({ ...ng, manual_verdict: Verdict.OK, review_flag: false });
    expect(st().pending).toHaveLength(0);
    expect(st().tally.product.falseAlarm).toBe(1);
    st().mergeRows([ng]); // 재확인 전의 옛 응답이 뒤늦게 도착
    expect(st().feed[0].manual_verdict).toBe(Verdict.OK);
    expect(st().pending).toHaveLength(0);
    expect(st().tally.product.falseAlarm).toBe(1);
  });

  it("다른 화면(대시보드)에서 넣은 재확인은 다시 읽을 때 반영된다", () => {
    const ng = makeNg({ id: 6, inspected_at: at(6) });
    st().mergeRows([ng]);
    expect(st().pending).toHaveLength(1);
    st().mergeRows([{ ...ng, manual_verdict: Verdict.NG, review_flag: false }]);
    expect(st().pending).toHaveLength(0);
    expect(st().tally.product).toMatchObject({ n: 1, ng: 1, falseAlarm: 0 });
  });

  it("범위(LOT)가 바뀌면 새 LOT 것만 다시 세고, 범위 밖 결과는 보여 주되 세지 않는다", () => {
    const since = kstDayStartMs();
    st().setScope({ lot: "LOT-A", sinceMs: since });
    st().pushInspection(makeResult({ id: 1, lot: "LOT-A", inspected_at: at(1) }));
    st().pushInspection(makeNg({ id: 2, lot: "LOT-A", inspected_at: at(2) }));
    // 검사기가 아직 옛 LOT 으로 찍은 결과 — 화면에는 뜨지만 이 LOT 수에는 안 들어간다.
    st().pushInspection(makeNg({ id: 3, lot: "LOT-OLD", inspected_at: at(3) }));
    expect(st().latest?.id).toBe(3);
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
    expect(st().pending.map((r) => r.id)).toEqual([2]);

    st().setScope({ lot: "LOT-OLD", sinceMs: since });
    expect(st().tally.product).toMatchObject({ n: 1, ng: 1 });
    expect(st().pending.map((r) => r.id)).toEqual([3]);
    // 어제 것은 세지 않는다.
    st().mergeRows([makeResult({ id: 4, lot: "LOT-OLD", inspected_at: "2026-12-10T23:00:00+09:00" })]);
    expect(st().tally.product.n).toBe(1);
  });

  it("개수 확인(크레이트 1판)은 제품 수에 넣지 않는다", () => {
    st().mergeRows([
      makeResult({ id: 1, inspected_at: at(1) }),
      makeNg({ id: 2, inspected_at: at(2), inspection_stage: InspectionStage.CRATE_COUNT }),
    ]);
    expect(st().tally.product).toMatchObject({ n: 1, ng: 0 });
    expect(st().tally.crate).toMatchObject({ n: 1, ng: 1 });
  });

  it("미확인 불량이 남아 있으면 알람 줄을 되살리되 소리 표시는 하지 않는다", () => {
    st().mergeRows([makeNg({ id: 8, inspected_at: at(8) })]);
    st().restoreAlarm();
    expect(st().lastAlarm).toMatchObject({ id: 8, restored: true, defect_codes: ["LEN"] });
    // 이미 알람이 있으면 덮어쓰지 않는다.
    st().pushAlarm({ kind: "ng", id: 99, lot: "L", defect_codes: [] });
    st().restoreAlarm();
    expect(st().lastAlarm?.id).toBe(99);
  });
});

describe("restoreLive — 무엇을 어떻게 읽는가", () => {
  const isCurrent = () => true;

  it("오늘 0시(KST) 이후 + 현재 LOT + 자기 카메라로, 불량부터 읽는다", async () => {
    const srv = installFakeServer({
      rows: [
        makeResult({ id: 1, lot: "LOT-A", cam_id: "PI-CAM1", inspected_at: at(1) }),
        makeNg({ id: 2, lot: "LOT-A", cam_id: "PI-CAM1", inspected_at: at(2) }),
        makeResult({ id: 3, lot: "LOT-B", cam_id: "PI-CAM1", inspected_at: at(3) }), // 다른 LOT
        makeResult({ id: 4, lot: "LOT-A", cam_id: "PI-CAM2", inspected_at: at(4) }), // 다른 카메라
        makeNg({ id: 5, lot: "LOT-A", cam_id: "PI-CAM1", inspected_at: "2026-12-10T22:00:00+09:00" }), // 어제
      ],
    });
    st().setScope({ lot: "LOT-A", sinceMs: kstDayStartMs() });
    const out = await restoreLive({
      camId: "PI-CAM1",
      lot: "LOT-A",
      sinceMs: kstDayStartMs(),
      resumeFromMs: null,
      isCurrent,
    });
    expect(out).toEqual({ lot: "LOT-A", full: true, partial: false });
    const calls = srv.listCalls();
    expect(calls).toHaveLength(2);
    for (const q of calls) {
      expect(q.get("from")).toBe(TODAY_FROM);
      expect(q.get("lot")).toBe("LOT-A");
      expect(q.get("cam_id")).toBe("PI-CAM1");
      expect(q.get("limit")).toBe(String(RESTORE_PAGE));
    }
    expect(calls[0].get("verdict")).toBe("NG");
    expect(calls[1].get("verdict")).toBeNull();
    // 작업자 권한이 필요한 조회다 — 토큰을 실어 보낸다.
    expect(srv.auth.every((a) => a === "Bearer test-token")).toBe(true);
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
    expect(st().feed.map((r) => r.id)).toEqual([2, 1]);
    expect(st().pending.map((r) => r.id)).toEqual([2]);
  });

  it("한 번에 다 못 받으면 다음 쪽을 이어 읽는다", async () => {
    const rows: InspectionResult[] = [];
    const total = RESTORE_PAGE * 2 + 37;
    for (let i = 0; i < total; i += 1) {
      rows.push(makeResult({ id: 1 + i, lot: "LOT-A", inspected_at: at(i) }));
    }
    const srv = installFakeServer({ rows });
    const out = await restoreLive({
      camId: null,
      lot: "LOT-A",
      sinceMs: kstDayStartMs(),
      resumeFromMs: null,
      isCurrent,
    });
    expect(out.partial).toBe(false);
    expect(st().tally.product.n).toBe(total);
    const offsets = srv.listCalls().filter((q) => !q.get("verdict")).map((q) => q.get("offset"));
    expect(offsets).toEqual(["0", String(RESTORE_PAGE), String(RESTORE_PAGE * 2)]);
    // 카메라를 고정하지 않은 화면은 cam_id 를 보내지 않는다.
    expect(srv.listCalls()[0].get("cam_id")).toBeNull();
  });

  it("LOT 을 모르면 오늘 가장 최근 검사의 LOT 을 현재 LOT 으로 삼는다", async () => {
    const srv = installFakeServer({
      rows: [
        makeResult({ id: 1, lot: "LOT-OLD", inspected_at: at(1) }),
        makeResult({ id: 2, lot: "LOT-NEW", inspected_at: at(2) }),
        makeNg({ id: 3, lot: "LOT-NEW", inspected_at: at(3) }),
      ],
    });
    st().setScope({ lot: null, sinceMs: kstDayStartMs() });
    const out = await restoreLive({
      camId: null,
      lot: null,
      sinceMs: kstDayStartMs(),
      resumeFromMs: null,
      isCurrent,
    });
    expect(out.lot).toBe("LOT-NEW");
    expect(srv.listCalls()[0].get("limit")).toBe("1");
    expect(srv.listCalls()[0].get("lot")).toBeNull();
    expect(st().scope.lot).toBe("LOT-NEW");
    expect(st().tally.product).toMatchObject({ n: 2, ng: 1 });
  });

  it("오늘 검사한 것이 없으면 0 으로 끝난다(오류 아님)", async () => {
    installFakeServer({ rows: [makeResult({ id: 1, inspected_at: "2026-12-10T20:00:00+09:00" })] });
    const out = await restoreLive({
      camId: null,
      lot: null,
      sinceMs: kstDayStartMs(),
      resumeFromMs: null,
      isCurrent,
    });
    expect(out).toEqual({ lot: null, full: true, partial: false });
    expect(st().tally.product.n).toBe(0);
  });

  it("다시 붙었을 때는 마지막으로 본 결과 조금 앞부터만 읽는다(불량은 오늘 것 전부)", async () => {
    const srv = installFakeServer({ rows: [] });
    const resume = Date.parse(at(600));
    const out = await restoreLive({
      camId: null,
      lot: "LOT-A",
      sinceMs: kstDayStartMs(),
      resumeFromMs: resume,
      isCurrent,
    });
    expect(out.full).toBe(false);
    const [ng, all] = srv.listCalls();
    expect(ng.get("from")).toBe(TODAY_FROM);
    expect(all.get("from")).toBe(new Date(resume).toISOString());
  });

  it("쪽수 상한에 걸리면 '일부만 셌다' 고 알린다", async () => {
    // 서버가 끝없이 가득 찬 쪽을 돌려주는 상황(하루 수만 건).
    let id = 1;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const q = new URL(String(input)).searchParams;
        const n = q.get("verdict") ? 0 : Number(q.get("limit"));
        const rows = Array.from({ length: n }, () => ({
          id: id++,
          lot: "LOT-A",
          inspected_at: at(0),
          final_verdict: "OK",
        }));
        return new Response(JSON.stringify(rows), { status: 200 });
      }),
    );
    const out = await restoreLive({
      camId: null,
      lot: "LOT-A",
      sinceMs: kstDayStartMs(),
      resumeFromMs: null,
      isCurrent,
    });
    expect(out.partial).toBe(true);
    expect(st().tally.product.n).toBe(RESTORE_PAGE * RESTORE_MAX_PAGES);
  });

  it("목록이 아닌 응답(프록시 HTML·오류 객체)은 실패로 본다 — 화면에 넣지 않는다", () => {
    expect(() => validRows({ detail: "x" })).toThrow();
    expect(() => validRows("<!doctype html>")).toThrow();
    // 모양이 다른 원소는 버린다.
    expect(validRows([{ wo_no: "WO-1" }, makeResult({ id: 1 })])).toHaveLength(1);
  });
});

describe("useLiveRestore — 언제 읽는가", () => {
  function Probe(props: { lot: string | null; ready: boolean }) {
    useLiveRestore({ camId: null, lot: props.lot, ready: props.ready });
    return null;
  }

  it("WebSocket 이 붙으면 읽고, 다시 붙을 때마다 다시 읽는다", async () => {
    const srv = installFakeServer({
      rows: [makeResult({ id: 1, lot: "LOT-A", inspected_at: at(1) })],
    });
    render(<Probe lot="LOT-A" ready />);
    expect(srv.listCalls()).toHaveLength(0); // 아직 안 붙었다 — 잠깐 기다린다
    act(() => st().setConn("open"));
    await waitFor(() => expect(st().restore).toBe("ready"));
    expect(st().tally.product.n).toBe(1);
    const firstCalls = srv.listCalls().length;

    // 끊긴 사이에 지나간 결과.
    srv.rows.push(makeNg({ id: 2, lot: "LOT-A", inspected_at: at(2) }));
    act(() => st().setConn("reconnecting", 1));
    act(() => st().setConn("open"));
    await waitFor(() => expect(st().tally.product.n).toBe(2));
    expect(srv.listCalls().length).toBeGreaterThan(firstCalls);
    expect(st().pending.map((r) => r.id)).toEqual([2]);
  });

  it("현재 오더를 아직 모르면(ready=false) 읽지 않는다", async () => {
    const srv = installFakeServer({ rows: [] });
    const { rerender } = render(<Probe lot={null} ready={false} />);
    act(() => st().setConn("open"));
    await new Promise((r) => setTimeout(r, 30));
    expect(srv.listCalls()).toHaveLength(0);
    rerender(<Probe lot="LOT-A" ready />);
    await waitFor(() => expect(st().restore).toBe("ready"));
    expect(st().scope).toEqual({ lot: "LOT-A", sinceMs: kstDayStartMs() });
  });

  it("LOT 이 바뀌면(오더 교체) 새 LOT 으로 다시 센다", async () => {
    installFakeServer({
      rows: [
        makeResult({ id: 1, lot: "LOT-A", inspected_at: at(1) }),
        makeResult({ id: 2, lot: "LOT-A", inspected_at: at(2) }),
        makeNg({ id: 3, lot: "LOT-B", inspected_at: at(3) }),
      ],
    });
    const { rerender } = render(<Probe lot="LOT-A" ready />);
    act(() => st().setConn("open"));
    await waitFor(() => expect(st().tally.product.n).toBe(2));
    rerender(<Probe lot="LOT-B" ready />);
    await waitFor(() => expect(st().tally.product).toMatchObject({ n: 1, ng: 1 }));
    expect(st().scope.lot).toBe("LOT-B");
  });

  it("서버가 답하지 않으면 '실패' 로 두고 화면 상태는 건드리지 않는다", async () => {
    installFakeServer({ down: true });
    render(<Probe lot="LOT-A" ready />);
    act(() => st().setConn("open"));
    await waitFor(() => expect(st().restore).toBe("failed"));
    expect(st().tally.product.n).toBe(0);
    expect(st().feed).toHaveLength(0);
    // 그동안 WebSocket 으로 온 결과는 평소처럼 센다.
    act(() => st().pushInspection(makeResult({ id: 1, lot: "LOT-A", inspected_at: at(1) })));
    expect(st().tally.product.n).toBe(1);
  });
});

describe("화면 — 새로고침한 뒤", () => {
  const todayRows = () => [
    makeResult({ id: 101, lot: "LOT-A", inspected_at: at(1) }),
    makeNg({ id: 102, lot: "LOT-A", inspected_at: at(2) }), // 아직 안 본 불량
    makeNg({ id: 103, lot: "LOT-A", inspected_at: at(3), manual_verdict: Verdict.NG, review_flag: false }),
    makeResult({ id: 104, lot: "LOT-A", inspected_at: at(4) }),
    makeResult({ id: 105, lot: "LOT-A", inspected_at: at(5) }),
    makeResult({ id: 201, lot: "LOT-OTHER", inspected_at: at(6) }), // 다른 LOT
    makeNg({ id: 301, lot: "LOT-A", inspected_at: "2026-12-10T18:00:00+09:00" }), // 어제
  ];
  const active = { item_code: "HP12", lot: "LOT-A", work_order: "WO-1" };

  it("카운터·최근 결과·미확인 불량이 서버에서 다시 채워진다", async () => {
    installFakeServer({ rows: todayRows(), active });
    renderApp();
    MockWebSocket.last().triggerOpen();

    await waitFor(() => expect(screen.getByTestId("recent-total")).toHaveTextContent("5"));
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("2");
    expect(screen.getByTestId("recent-scope")).toHaveTextContent("오늘 · 이 LOT");
    // 최근 결과 줄: 오늘·이 LOT 의 5건(최신이 왼쪽).
    const tiles = screen.getAllByTestId("feed-row");
    expect(tiles).toHaveLength(5);
    expect(tiles.map((t) => t.getAttribute("data-verdict"))).toEqual(["OK", "OK", "NG", "NG", "OK"]);
    // 아직 재확인하지 않은 불량: 배지 + 빨강으로 채운 타일 + 알람 줄.
    expect(screen.getByTestId("pending-badge")).toHaveAttribute("data-count", "1");
    expect(screen.getByTestId("pending-count")).toHaveTextContent("1");
    expect(tiles[3]).toHaveAttribute("data-reviewed", "no");
    expect(tiles[2]).toHaveAttribute("data-reviewed", "yes");
    expect(screen.getByTestId("ng-alarm")).toHaveTextContent("확인하지 않은 불량");
    // 본문은 가장 최근 결과.
    expect(screen.getByTestId("inspection-card")).toHaveAttribute("data-verdict", "OK");
  });

  it("다시 읽은 검사가 WebSocket 으로 또 와도 카운터가 두 번 오르지 않는다", async () => {
    const rows = todayRows();
    installFakeServer({ rows, active });
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    await waitFor(() => expect(screen.getByTestId("recent-total")).toHaveTextContent("5"));

    act(() => ws.triggerMessage({ event: "inspection", data: rows[4] })); // id 105 다시
    expect(screen.getByTestId("recent-total")).toHaveTextContent("5");
    expect(screen.getAllByTestId("feed-row")).toHaveLength(5);

    act(() =>
      ws.triggerMessage({
        event: "inspection",
        data: makeNg({ id: 106, lot: "LOT-A", inspected_at: at(7) }),
      }),
    );
    expect(screen.getByTestId("recent-total")).toHaveTextContent("6");
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("3");
    expect(screen.getByTestId("pending-badge")).toHaveAttribute("data-count", "2");
  });

  it("미확인 불량 배지를 누르면 그 불량의 재확인이 열리고, 저장하면 배지가 사라진다", async () => {
    const srv = installFakeServer({ rows: todayRows(), active });
    renderApp();
    MockWebSocket.last().triggerOpen();
    const badge = await screen.findByTestId("pending-badge");
    act(() => badge.click());
    expect(screen.getByTestId("review-dialog")).toHaveAttribute("data-mode", "review");
    act(() => screen.getByTestId("review-ok").click());
    act(() => screen.getByTestId("review-submit").click());
    await waitFor(() => expect(screen.queryByTestId("pending-badge")).toBeNull());
    expect(srv.patches).toEqual([
      { id: 102, body: { manual_verdict: "OK", review_flag: false, operator: "kim" } },
    ]);
    // 검사기 판정 수는 그대로, 재확인 반영 수만 바뀐다(2 − 불량 아님 1 = 1).
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("2");
    expect(screen.getByTestId("recent-reviewed-ng")).toHaveTextContent("1");
    expect(screen.getByTestId("recent-reviewed")).toHaveTextContent("불량 아님 −1");
    expect(screen.queryByTestId("ng-alarm")).toBeNull();
  });

  it("다발도 판 단위로 되살아난다(튜브 수로 세고, 타일은 판 하나)", async () => {
    installFakeServer({
      rows: makeBatch(20, { lot: "LOT-A", inspected_at: at(10), ngIdx: [3, 7], baseId: 500 }),
      active,
    });
    renderApp();
    MockWebSocket.last().triggerOpen();
    await waitFor(() => expect(screen.getByTestId("recent-total")).toHaveTextContent("20"));
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("2");
    expect(screen.getAllByTestId("batch-feed-row")).toHaveLength(1);
    expect(screen.getByTestId("batch-card")).toHaveAttribute("data-ng", "2");
    expect(screen.getByTestId("pending-badge")).toHaveAttribute("data-count", "2");
  });

  it("개수 확인 스테이션은 '판' 으로 세고 제품 카운터를 띄우지 않는다", async () => {
    installFakeServer({
      rows: [
        makeResult({ id: 1, lot: "LOT-A", inspected_at: at(1), inspection_stage: InspectionStage.CRATE_COUNT, count_detected: 20, count_expected: 20 }),
        makeNg({ id: 2, lot: "LOT-A", inspected_at: at(2), inspection_stage: InspectionStage.CRATE_COUNT, defect_codes: ["COUNT"] as never, count_detected: 18, count_expected: 20 }),
      ],
      active,
    });
    renderApp();
    MockWebSocket.last().triggerOpen();
    await waitFor(() => expect(screen.getByTestId("recent-crate-total")).toHaveTextContent("2판"));
    expect(screen.getByTestId("recent-crate-ng")).toHaveTextContent("1");
    expect(screen.queryByTestId("recent-total")).toBeNull();
  });

  it("서버가 답하지 않아도 화면은 멈추지 않는다 — 0 에서 세고 사실대로 적는다", async () => {
    installFakeServer({ down: true });
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    await waitFor(() =>
      expect(screen.getByTestId("recent-scope")).toHaveTextContent("이전 기록을 불러오지 못했습니다"),
    );
    // 본문은 평소의 대기 화면 그대로 — 오류로 덮이지 않는다.
    expect(screen.getByTestId("inspection-card-empty")).toHaveTextContent("검사 대기 중");
    expect(screen.getByTestId("recent-total")).toHaveTextContent("0");
    expect(screen.queryByRole("alert")).toBeNull();
    // 새 결과는 평소처럼 들어온다.
    act(() =>
      ws.triggerMessage({ event: "inspection", data: makeNg({ id: 1, inspected_at: at(1) }) }),
    );
    expect(screen.getByTestId("recent-total")).toHaveTextContent("1");
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("1");
    expect(screen.getByTestId("inspection-card")).toHaveAttribute("data-verdict", "NG");
  });
});
