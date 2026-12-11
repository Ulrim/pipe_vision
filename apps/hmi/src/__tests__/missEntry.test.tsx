/**
 * 미검 입력 — 검사기가 양품으로 본 것을 작업자가 실제 불량으로 입력한다 (M10).
 *
 * §1.2 정의: 오검 = AI NG → 재확인 OK, 미검 = AI OK → 재확인 NG. 종전 화면은 불량 건만
 * 재확인할 수 있어 미검을 넣을 길이 없었다(검사불량률 = 오검 + 미검 을 낼 수 없다).
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InspectionStage, Role, Verdict } from "@aivis/shared-types";
import App from "@/App";
import { BatchCard } from "@/components/BatchCard";
import { InspectionCard } from "@/components/InspectionCard";
import { RecentFeed } from "@/components/RecentFeed";
import { ReviewDialog } from "@/components/ReviewDialog";
import { TubePicker } from "@/components/TubePicker";
import { groupFeed } from "@/lib/batching";
import { missCodesOf, missTypeOptions } from "@/lib/stage";
import { useAuthStore } from "@/store/authStore";
import { useLiveStore } from "@/store/liveStore";
import { MockWebSocket } from "./mockWebSocket";
import { makeBatch, makeNg, makeResult } from "./factories";
import { installFakeServer } from "./fakeServer";
import { resetLiveStore } from "./resetStore";

const st = () => useLiveStore.getState();

function withQuery(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>;
}

beforeEach(() => {
  resetLiveStore();
  useAuthStore.setState({
    session: { token: "test-token", role: Role.OPERATOR, username: "tester" },
    loginPromptOpen: false,
  });
  MockWebSocket.reset();
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("불량 유형 후보 — 그 검사 모드가 보는 항목만", () => {
  it("길이 검사는 길이, 표면 검사는 유분기·변색·스크래치, 개수 확인은 개수", () => {
    expect(missTypeOptions(InspectionStage.CUT_LENGTH)).toEqual(["LEN"]);
    expect(missTypeOptions(InspectionStage.POST_WASH_SURFACE)).toEqual(["OIL", "DIS", "SCR"]);
    expect(missTypeOptions(InspectionStage.CRATE_COUNT)).toEqual(["COUNT"]);
    // 모드를 모르면 막지 않고 전부 보여 준다. 복합(MULTI)은 유형이 아니라 후보에 없다.
    expect(missTypeOptions(null)).toEqual(["LEN", "OIL", "DIS", "SCR", "COUNT"]);
  });

  it("유형은 화면에서 고른 값이 먼저, 없으면 모드에서 하나로 정해질 때만", () => {
    const len = makeResult({ inspection_stage: InspectionStage.CUT_LENGTH });
    const surf = makeResult({ inspection_stage: InspectionStage.POST_WASH_SURFACE });
    expect(missCodesOf(len, null)).toEqual(["LEN"]);
    expect(missCodesOf(surf, ["SCR"])).toEqual(["SCR"]);
    // 표면 검사는 셋 중 무엇인지 서버에 남지 않는다 — 모르면 모른다고 둔다.
    expect(missCodesOf(surf, null)).toEqual([]);
  });
});

describe("재확인 화면 — 양품 건(미검 입력)", () => {
  const okRow = (over = {}) =>
    makeResult({ id: 40, inspection_stage: InspectionStage.CUT_LENGTH, ...over });

  it("양품 건에서 [실제 불량] → 유형 → 한 번 더 확인 → 저장. 본문은 기존 재확인과 같다", async () => {
    const row = okRow();
    const srv = installFakeServer({ rows: [row] });
    st().pushInspection(row);
    const onClose = vi.fn();
    render(withQuery(<ReviewDialog result={row} onClose={onClose} />));

    const dlg = screen.getByTestId("review-dialog");
    expect(dlg).toHaveAttribute("data-mode", "miss");
    expect(screen.getByTestId("review-title")).toHaveTextContent("양품 판정 재확인");
    expect(screen.getByTestId("review-ai")).toHaveTextContent("양품");
    // 고르기 전에는 유형도, [다음]도 없다.
    expect(screen.queryByTestId("miss-types")).toBeNull();
    expect(screen.getByTestId("review-submit")).toBeDisabled();

    fireEvent.click(screen.getByTestId("review-ng"));
    // 길이 검사는 고를 것이 하나뿐이라 미리 골라져 있다.
    expect(screen.getByTestId("miss-type-LEN")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("miss-type-LEN")).toHaveTextContent("길이");
    expect(screen.queryByTestId("miss-type-OIL")).toBeNull();
    // 바로 저장되지 않는다 — [저장] 대신 [다음].
    expect(screen.queryByTestId("review-submit")).toBeNull();
    fireEvent.click(screen.getByTestId("review-next"));
    expect(srv.patches).toHaveLength(0);

    // 한 번 더 확인.
    expect(dlg).toHaveAttribute("data-step", "confirm");
    expect(screen.getByTestId("miss-confirm-summary")).toHaveTextContent("실제 불량 — 길이");
    expect(screen.getByTestId("miss-confirm")).toHaveTextContent("미검");
    const save = screen.getByTestId("miss-save");
    expect(save).toHaveTextContent("불량으로 저장");
    // 색 + 아이콘 이중 표기, 장갑 권장 크기.
    expect(save.querySelector('[data-icon="cross"]')).not.toBeNull();
    expect(save.className).toContain("min-h-touch-lg");
    fireEvent.click(save);

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    // 요청 본문 = 기존 재확인 입력 + 고른 불량 유형(기록에 남는다).
    expect(srv.patches).toEqual([
      { id: 40, body: { manual_verdict: "NG", review_flag: false, operator: "kim", manual_defect_codes: ["LEN"] } },
    ]);
    expect(srv.calls).toContain("PATCH /inspection/40/review");
    // 검사기 판정 수는 그대로(불량 0), 미검만 1.
    expect(st().tally.product).toEqual({ n: 1, ng: 0, falseAlarm: 0, miss: 1 });
    expect(st().feed[0].manual_verdict).toBe(Verdict.NG);
    expect(st().feed[0].final_verdict).toBe(Verdict.OK);
    expect(st().missCodes[40]).toEqual(["LEN"]);
  });

  it("표면 검사는 유형을 골라야 [다음]이 켜지고, 여러 개를 고를 수 있다", () => {
    installFakeServer();
    const row = okRow({ inspection_stage: InspectionStage.POST_WASH_SURFACE });
    render(withQuery(<ReviewDialog result={row} onClose={() => {}} />));
    fireEvent.click(screen.getByTestId("review-ng"));
    expect(within(screen.getByTestId("miss-types")).getAllByRole("button")).toHaveLength(3);
    expect(screen.getByTestId("review-next")).toBeDisabled();
    expect(screen.getByTestId("review-hint")).toHaveTextContent("불량 유형을 고르면");
    // 고른 유형은 기록에 남는다 — '화면에만 표시' 안내는 없다.
    expect(screen.queryByTestId("miss-types-note")).toBeNull();

    fireEvent.click(screen.getByTestId("miss-type-OIL"));
    fireEvent.click(screen.getByTestId("miss-type-SCR"));
    const oil = screen.getByTestId("miss-type-OIL");
    expect(oil).toHaveAttribute("aria-pressed", "true");
    // 고른 것은 색만이 아니라 체크 표시로도 구분된다.
    expect(oil.querySelector('[data-icon="check"]')).not.toBeNull();
    expect(screen.getByTestId("miss-type-DIS").querySelector('[data-icon="check"]')).toBeNull();
    // 터치 크기(84px).
    expect(oil.className).toContain("min-h-touch");
    expect(screen.getByTestId("review-next")).toBeEnabled();
    fireEvent.click(screen.getByTestId("review-next"));
    expect(screen.getByTestId("miss-confirm-summary")).toHaveTextContent("실제 불량 — 유분기·스크래치");
  });

  it("개수 확인은 개수, 행에 모드가 없으면 지금 모드를 따른다", () => {
    installFakeServer();
    const { unmount } = render(
      withQuery(
        <ReviewDialog
          result={okRow({ inspection_stage: InspectionStage.CRATE_COUNT })}
          onClose={() => {}}
        />,
      ),
    );
    fireEvent.click(screen.getByTestId("review-ng"));
    expect(screen.getByTestId("miss-type-COUNT")).toHaveTextContent("개수");
    expect(within(screen.getByTestId("miss-types")).getAllByRole("button")).toHaveLength(1);
    unmount();

    render(
      withQuery(
        <ReviewDialog
          result={okRow({ inspection_stage: null })}
          stage={InspectionStage.POST_WASH_SURFACE}
          onClose={() => {}}
        />,
      ),
    );
    fireEvent.click(screen.getByTestId("review-ng"));
    expect(screen.getByTestId("miss-type-DIS")).toHaveTextContent("변색");
    expect(screen.queryByTestId("miss-type-LEN")).toBeNull();
  });

  it("확인 단계에서 [돌아가기]를 누르면 저장하지 않고 고른 값이 남는다", () => {
    const row = okRow({ inspection_stage: InspectionStage.POST_WASH_SURFACE });
    const srv = installFakeServer({ rows: [row] });
    render(withQuery(<ReviewDialog result={row} onClose={() => {}} />));
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("miss-type-DIS"));
    fireEvent.click(screen.getByTestId("review-next"));
    fireEvent.click(screen.getByTestId("miss-back"));
    expect(screen.getByTestId("review-dialog")).toHaveAttribute("data-step", "input");
    expect(screen.getByTestId("review-ng")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("miss-type-DIS")).toHaveAttribute("aria-pressed", "true");
    expect(srv.patches).toHaveLength(0);
  });

  it("양품 건에서 [실제 양품]은 확인 단계 없이 저장한다(검사기 판정이 맞음)", async () => {
    const row = okRow();
    const srv = installFakeServer({ rows: [row] });
    st().pushInspection(row);
    const onClose = vi.fn();
    render(withQuery(<ReviewDialog result={row} onClose={onClose} />));
    fireEvent.click(screen.getByTestId("review-ok"));
    expect(screen.queryByTestId("miss-types")).toBeNull();
    fireEvent.click(screen.getByTestId("review-submit"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(srv.patches[0].body.manual_verdict).toBe("OK");
    expect(st().tally.product).toEqual({ n: 1, ng: 0, falseAlarm: 0, miss: 0 });
  });

  it("잘못 넣은 미검은 [실제 양품]으로 되돌린다 — 미검 수와 적어 둔 유형이 빠진다", async () => {
    const row = okRow({ inspection_stage: InspectionStage.POST_WASH_SURFACE });
    const srv = installFakeServer({ rows: [row] });
    st().pushInspection(row);
    const missed = { ...row, manual_verdict: Verdict.NG, review_flag: false };
    srv.rows[0] = missed;
    st().applyReview(missed, ["SCR"] as never);
    expect(st().tally.product.miss).toBe(1);

    render(withQuery(<ReviewDialog result={missed} onClose={() => {}} />));
    expect(screen.getByTestId("review-previous")).toHaveTextContent("앞서 미검으로 입력됨");
    expect(screen.getByTestId("review-previous")).toHaveTextContent("스크래치");
    fireEvent.click(screen.getByTestId("review-ok"));
    fireEvent.click(screen.getByTestId("review-submit"));
    await waitFor(() => expect(st().tally.product.miss).toBe(0));
    expect(st().missCodes[40]).toBeUndefined();
    expect(st().feed[0].manual_verdict).toBe(Verdict.OK);
  });

  it("저장하지 못하면 확인 단계에 한국어로 알리고 아무것도 바꾸지 않는다", async () => {
    const row = okRow();
    installFakeServer({ rows: [row], down: true });
    st().pushInspection(row);
    const onClose = vi.fn();
    render(withQuery(<ReviewDialog result={row} onClose={onClose} />));
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("review-next"));
    fireEvent.click(screen.getByTestId("miss-save"));
    const err = await screen.findByTestId("review-error");
    expect(err).toHaveTextContent("저장하지 못했습니다");
    expect(err).toHaveTextContent("검사 서버에 연결할 수 없습니다");
    expect(onClose).not.toHaveBeenCalled();
    expect(st().tally.product.miss).toBe(0);
    expect(st().feed[0].manual_verdict).toBeNull();
  });

  it("불량 건의 재확인은 종전 그대로다(유형·확인 단계 없음)", async () => {
    const ng = makeNg({ id: 41 });
    const srv = installFakeServer({ rows: [ng] });
    st().pushInspection(ng);
    render(withQuery(<ReviewDialog result={ng} onClose={() => {}} />));
    expect(screen.getByTestId("review-dialog")).toHaveAttribute("data-mode", "review");
    expect(screen.getByTestId("review-title")).toHaveTextContent("재확인 입력");
    fireEvent.click(screen.getByTestId("review-ng"));
    expect(screen.queryByTestId("miss-types")).toBeNull();
    expect(screen.queryByTestId("review-next")).toBeNull();
    fireEvent.click(screen.getByTestId("review-submit"));
    await waitFor(() => expect(srv.patches).toHaveLength(1));
    await waitFor(() => expect(st().pending).toHaveLength(0));
    // 불량이 맞다고 확인한 것 — 오검도 미검도 아니다.
    expect(st().tally.product).toEqual({ n: 1, ng: 1, falseAlarm: 0, miss: 0 });
  });
});

describe("미검 입력으로 가는 길 — 양품도 누른다", () => {
  it("양품 판정 화면에 조용한 [미검 입력] 버튼이 있다(터치 크기, 무채색)", () => {
    const onReview = vi.fn();
    const row = makeResult({ id: 50 });
    render(withQuery(<InspectionCard result={row} onReview={onReview} />));
    const btn = screen.getByTestId("open-miss");
    expect(btn).toHaveTextContent("실제로는 불량 — 미검 입력");
    expect(btn.className).toContain("min-h-tap");
    // 양품 화면은 조용해야 한다 — 빨강으로 채우지 않는다.
    expect(btn.className).not.toMatch(/(^|\s)bg-ng(\s|$)/);
    expect(screen.queryByTestId("open-review")).toBeNull();
    fireEvent.click(btn);
    expect(onReview).toHaveBeenCalledWith(row);
  });

  it("미검으로 입력한 건은 판정 화면에 '미검 입력됨' 으로 남는다", () => {
    const row = makeResult({
      id: 51,
      inspection_stage: InspectionStage.CUT_LENGTH,
      manual_verdict: Verdict.NG,
    });
    render(withQuery(<InspectionCard result={row} onReview={() => {}} />));
    const note = screen.getByTestId("reviewed-note");
    expect(note).toHaveAttribute("data-miss", "yes");
    expect(note).toHaveTextContent("미검 입력됨 · 실제 불량(길이)");
    expect(note.querySelector('[data-icon="cross"]')).not.toBeNull();
    // 검사기 판정 표시는 그대로 양품이다(검사기가 본 것을 고쳐 쓰지 않는다).
    expect(screen.getByTestId("verdict-text")).toHaveTextContent("양품");
    expect(screen.getByTestId("open-miss")).toHaveTextContent("재확인 다시 입력");
  });

  it("하단 이력의 양품 타일을 누르면 그 건이 열리고, 터치 폭을 지킨다", () => {
    const onSelect = vi.fn();
    const ok = makeResult({ id: 52 });
    render(<RecentFeed batches={groupFeed([ok])} onSelect={onSelect} />);
    const tile = screen.getByTestId("feed-row");
    expect(tile).toBeEnabled();
    expect(tile.className).toContain("min-w-tap");
    expect(tile.className).toContain("h-tap");
    fireEvent.click(tile);
    expect(onSelect).toHaveBeenCalledWith(ok);
  });

  it("미검으로 입력한 건은 이력 타일에 '미검 입력됨' 으로 구분된다(색 + 아이콘 + 글자)", () => {
    const missed = makeResult({
      id: 53,
      inspection_stage: InspectionStage.CUT_LENGTH,
      manual_verdict: Verdict.NG,
    });
    const plain = makeResult({ id: 54, inspected_at: "2026-06-05T10:00:01+09:00" });
    render(<RecentFeed batches={groupFeed([missed, plain])} onSelect={() => {}} />);
    const [a, b] = screen.getAllByTestId("feed-row");
    expect(a).toHaveAttribute("data-miss", "yes");
    expect(a).toHaveTextContent("미검 입력됨");
    expect(a.querySelector('[data-icon="cross"]')).not.toBeNull();
    expect(a.className).toContain("border-ng");
    expect(a).toHaveAttribute("aria-label", expect.stringContaining("미검 입력됨 길이"));
    // 검사기 판정은 그대로 양품으로 남는다.
    expect(a).toHaveAttribute("data-verdict", "OK");
    expect(b).toHaveAttribute("data-miss", "no");
    expect(b.querySelector('[data-icon="check"]')).not.toBeNull();
  });

  it("카운터: 검사기 불량 수는 그대로 두고 '재확인 반영' 을 따로 적는다", () => {
    const rows = [
      makeResult({ id: 60, manual_verdict: Verdict.NG }), // 미검
      makeResult({ id: 61, inspected_at: "2026-06-05T10:00:01+09:00" }),
      makeNg({ id: 62, inspected_at: "2026-06-05T10:00:02+09:00" }),
    ];
    const { unmount } = render(<RecentFeed batches={groupFeed(rows)} />);
    expect(screen.getByTestId("recent-total")).toHaveTextContent("3");
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("1");
    expect(screen.getByTestId("recent-reviewed-ng")).toHaveTextContent("2");
    expect(screen.getByTestId("recent-reviewed")).toHaveTextContent("미검 +1");
    unmount();
    // 재확인 결과가 검사기 판정과 다른 건이 없으면 '재확인 반영' 은 띄우지 않는다.
    render(<RecentFeed batches={groupFeed([makeNg({ id: 63, manual_verdict: Verdict.NG })])} />);
    expect(screen.queryByTestId("recent-reviewed")).toBeNull();
  });

  it("번호판: 양품·불량·미검 입력을 가려 보여 주고 누른 튜브를 넘긴다", () => {
    const tubes = makeBatch(6, { ngIdx: [1, 4] });
    tubes[1] = { ...tubes[1], manual_verdict: Verdict.OK };
    tubes[2] = { ...tubes[2], manual_verdict: Verdict.NG }; // 미검
    const onPick = vi.fn();
    render(<TubePicker batch={groupFeed(tubes)[0]} onPick={onPick} onClose={() => {}} />);
    const btns = screen.getAllByTestId("tube-pick");
    expect(btns).toHaveLength(6);
    expect(btns[0]).toHaveAccessibleName("1번 튜브 양품");
    expect(btns[1]).toHaveAccessibleName("2번 튜브 불량 · 재확인 완료");
    expect(btns[2]).toHaveAccessibleName("3번 튜브 양품 · 미검 입력됨");
    expect(btns[2]).toHaveTextContent("미검");
    expect(btns[2].querySelector('[data-icon="cross"]')).not.toBeNull();
    expect(btns[4].className).toMatch(/(^|\s)bg-ng(\s|$)/); // 아직 안 본 불량만 빨강 채움
    expect(btns[0].className).toContain("h-[5.25rem]"); // 84px
    fireEvent.click(btns[3]);
    expect(onPick.mock.calls[0][0].tube_index).toBe(3);
  });

  it("48개를 넘는 판은 [양품 번호 고르기]로 번호판을 연다", () => {
    const batch = groupFeed(makeBatch(60, { ngIdx: [5] }))[0];
    const onPickTube = vi.fn();
    render(withQuery(<BatchCard batch={batch} onReview={() => {}} onPickTube={onPickTube} />));
    expect(screen.getByTestId("batch-tube-grid")).toHaveAttribute("data-compact", "yes");
    const btn = screen.getByTestId("batch-pick-tube");
    expect(btn).toHaveTextContent("양품 번호 고르기 — 미검 입력");
    expect(btn.className).toContain("min-h-tap");
    fireEvent.click(btn);
    expect(onPickTube).toHaveBeenCalledWith(batch);
  });
});

describe("화면 통합 — 미검 입력", () => {
  function renderApp() {
    return render(withQuery(<App />));
  }

  it("양품 판정 → [미검 입력] → 저장 → 이력·카운터·판정 화면에 반영된다", async () => {
    // 카운터는 오늘 것만 센다 — 지금 시각의 검사로 만든다.
    const row = makeResult({
      id: 70,
      inspection_stage: InspectionStage.CUT_LENGTH,
      inspected_at: new Date().toISOString(),
    });
    const srv = installFakeServer({ rows: [row] });
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    act(() => ws.triggerMessage({ event: "inspection", data: row }));

    fireEvent.click(await screen.findByTestId("open-miss"));
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("review-next"));
    fireEvent.click(screen.getByTestId("miss-save"));
    await waitFor(() => expect(screen.queryByTestId("review-dialog")).toBeNull());

    expect(srv.patches).toHaveLength(1);
    const tile = screen.getByTestId("feed-row");
    expect(tile).toHaveAttribute("data-miss", "yes");
    expect(tile).toHaveTextContent("미검 입력됨");
    // 검사기 판정 카운터는 그대로(불량 0), 재확인 반영 불량 1.
    expect(screen.getByTestId("recent-total")).toHaveTextContent("1");
    expect(screen.getByTestId("recent-ng-count")).toHaveTextContent("0");
    expect(screen.getByTestId("recent-reviewed-ng")).toHaveTextContent("1");
    expect(screen.getByTestId("reviewed-note")).toHaveTextContent("미검 입력됨 · 실제 불량(길이)");
    // 미검은 '확인 안 한 불량' 이 아니다.
    expect(screen.queryByTestId("pending-badge")).toBeNull();
  });

  it("다발: 양품 번호를 눌러 그 튜브를 미검으로 입력한다", async () => {
    const tubes = makeBatch(4, { ngIdx: [1] }).map((t) => ({
      ...t,
      inspection_stage: InspectionStage.CUT_LENGTH,
    }));
    const srv = installFakeServer({ rows: tubes });
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    act(() => {
      for (const t of tubes) ws.triggerMessage({ event: "inspection", data: t });
    });

    const tile = (await screen.findAllByTestId("batch-tube")).find(
      (el) => el.getAttribute("data-tube-index") === "2",
    )!;
    expect(tile).toHaveAttribute("data-verdict", "OK");
    fireEvent.click(tile);
    expect(screen.getByTestId("review-tube")).toHaveTextContent("3번 튜브");
    expect(screen.getByTestId("review-dialog")).toHaveAttribute("data-mode", "miss");
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("review-next"));
    fireEvent.click(screen.getByTestId("miss-save"));
    await waitFor(() => expect(screen.queryByTestId("review-dialog")).toBeNull());

    expect(srv.patches).toEqual([
      { id: 1002, body: { manual_verdict: "NG", review_flag: false, operator: "kim", manual_defect_codes: ["LEN"] } },
    ]);
    const after = screen
      .getAllByTestId("batch-tube")
      .find((el) => el.getAttribute("data-tube-index") === "2")!;
    expect(after).toHaveAttribute("data-miss", "yes");
    expect(after).toHaveTextContent("미검");
    expect(screen.getByTestId("batch-miss-count")).toHaveTextContent("미검 입력 1개");
    expect(screen.getByTestId("feed-miss")).toHaveTextContent("미검 1");
    // 판의 검사기 판정(불량 1개)은 그대로.
    expect(screen.getByTestId("batch-card")).toHaveAttribute("data-ng", "1");
  });

  it("이력의 다발 타일: 안 본 불량이 없으면 번호판이 열리고, 재확인 화면에서 다른 튜브로 옮길 수 있다", async () => {
    const tubes = makeBatch(4).map((t) => ({ ...t, inspection_stage: InspectionStage.CUT_LENGTH }));
    installFakeServer({ rows: tubes });
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    act(() => {
      for (const t of tubes) ws.triggerMessage({ event: "inspection", data: t });
    });

    fireEvent.click(await screen.findByTestId("batch-feed-row"));
    expect(screen.getByTestId("tube-picker")).toBeInTheDocument();
    fireEvent.click(screen.getAllByTestId("tube-pick")[3]);
    expect(screen.queryByTestId("tube-picker")).toBeNull();
    expect(screen.getByTestId("review-tube")).toHaveTextContent("4번 튜브");

    fireEvent.click(screen.getByTestId("review-pick-other"));
    expect(screen.queryByTestId("review-dialog")).toBeNull();
    fireEvent.click(screen.getAllByTestId("tube-pick")[0]);
    // 앞서 고르던 값이 옮겨 가지 않는다.
    expect(screen.getByTestId("review-ng")).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByTestId("review-cancel"));
    expect(screen.queryByTestId("review-dialog")).toBeNull();
    expect(screen.queryByTestId("tube-picker")).toBeNull();
  });
});
