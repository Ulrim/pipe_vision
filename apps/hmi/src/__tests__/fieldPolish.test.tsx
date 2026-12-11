/**
 * 2026-12-11 — 15.6" FHD 실제 화면을 띄워 보고 찾은 결함의 회귀 시험.
 *
 * 각 시험 머리에 그때 화면에서 본 것을 적는다(무엇이 왜 문제였는지).
 */
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ItemMaster } from "@aivis/shared-types";
import { Role, Verdict } from "@aivis/shared-types";
import App from "@/App";
import { errorText, fetchItem, SERVER_UNREACHABLE } from "@/api/client";
import { LoginScreen } from "@/components/LoginScreen";
import { ReviewDialog } from "@/components/ReviewDialog";
import { RecentFeed } from "@/components/RecentFeed";
import { diffLines } from "@/components/OrderSetup";
import { DefectBadges } from "@/components/DefectBadges";
import { groupFeed } from "@/lib/batching";
import { useAuthStore } from "@/store/authStore";
import { useLiveStore } from "@/store/liveStore";
import { makeBatch, makeNg, makeResult } from "./factories";
import { MockWebSocket } from "./mockWebSocket";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const ITEM: ItemMaster = {
  item_code: "HP12",
  item_name: "헤더파이프",
  ref_length_mm: 250,
  tol_plus_mm: 0.1,
  tol_minus_mm: 0.1,
  px_to_mm_scale: 0.1,
  oil_threshold: 0.4,
  discolor_threshold: 0.4,
  scratch_threshold: 0.4,
  capture_recipe: null,
  expected_count: 20,
  outer_diameter_mm: null,
  version: 1,
  updated_by: "t",
  updated_at: "2026-12-11T00:00:00Z",
} as ItemMaster;

function withQuery(ui: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>;
}

function operator() {
  useAuthStore.setState({
    session: { token: "t", role: Role.OPERATOR, username: "tester" },
    loginPromptOpen: false,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("로그인 — 개발 서버(StrictMode)에서 '준비하는 중…' 에 멈추지 않는다", () => {
  // 본 것: 개발 서버로 화면을 열면 "검사 화면을 준비하는 중…" 에서 영영 넘어가지 않았다.
  // StrictMode 가 effect 를 한 번 정리했다 다시 돌리는데, 자동 로그인 요청의 '살아 있음'
  // 표시는 첫 정리에서 꺼지고 요청은 다시 보내지 않아 결과를 버렸다.
  beforeEach(() => {
    useAuthStore.setState({ session: null, loginPromptOpen: false });
  });

  it("자동 로그인이 거절되면(사무실 PC) 로그인 폼이 뜬다", async () => {
    const fetchMock = vi.fn(async () => json({ detail: "이 장비의 화면에서만" }, 403));
    vi.stubGlobal("fetch", fetchMock);
    render(<StrictMode>{withQuery(<LoginScreen />)}</StrictMode>);
    expect(await screen.findByTestId("login-screen")).toBeInTheDocument();
    // 요청은 한 번만(두 번 돌아도 다시 보내지 않는다).
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("자동 로그인이 되면(파이 화면) 세션이 잡힌다", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        json({ access_token: "kiosk-tok", token_type: "bearer", role: "operator", username: "kiosk" }),
      ),
    );
    render(<StrictMode>{withQuery(<LoginScreen />)}</StrictMode>);
    await waitFor(() => expect(useAuthStore.getState().session?.username).toBe("kiosk"));
  });

  it("입력 칸과 버튼은 터치 크기다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "x" }, 403)));
    render(withQuery(<LoginScreen />));
    expect((await screen.findByTestId("login-username")).className).toContain("min-h-tap");
    expect(screen.getByTestId("login-submit").className).toContain("min-h-tap");
  });
});

describe("오류 문구 — 브라우저·서버의 원문을 그대로 띄우지 않는다", () => {
  // 본 것: 서버가 꺼지면 재확인·오더 설정·로그인 화면에 "Failed to fetch" 가 떴다.
  it("서버에 닿지 못하면 한국어로 알린다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(fetchItem("HP12")).rejects.toMatchObject({
      status: 0,
      message: SERVER_UNREACHABLE,
    });
    expect(SERVER_UNREACHABLE).not.toMatch(/fetch/i);
  });

  it("서버가 준 한국어 사유는 그대로 쓴다", () => {
    expect(errorText(403, { detail: "권한 없음" })).toBe("권한 없음");
  });

  it("입력 검증 배열(422)은 [object Object] 가 되지 않는다", () => {
    const t = errorText(422, { detail: [{ loc: ["body", "x"], msg: "값이 너무 큽니다" }] });
    expect(t).toBe("입력값을 확인하세요 — 값이 너무 큽니다");
    expect(t).not.toContain("[object");
  });

  it("본문이 없으면 영어 상태 문구 대신 한국어", () => {
    expect(errorText(500, null)).toContain("검사 서버 오류");
    expect(errorText(401, null)).toContain("로그인이 만료");
    expect(errorText(418, {})).toContain("418");
  });
});

describe("재확인 입력 — 무엇을 다시 보는지 보여 준다", () => {
  beforeEach(() => {
    operator();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).includes("/master/items/") ? json(ITEM) : json({ detail: "없음" }, 404),
      ),
    );
  });

  it("검사기가 왜 불량으로 봤는지(수치·기준)와 몇 번 튜브인지 적는다", async () => {
    // 본 것: 상자에 품목·LOT 뿐이라, 다발에서 몇 번을 다시 봐야 하는지 알 수 없었다.
    const tube = makeNg({
      id: 31, tube_index: 4, tube_bbox: [0, 0, 10, 10], deviation_mm: -0.18, meas_length_mm: 249.82,
    });
    render(withQuery(<ReviewDialog result={tube} onClose={() => {}} />));
    expect(screen.getByTestId("review-tube")).toHaveTextContent("5번 튜브");
    const ai = screen.getByTestId("review-ai");
    expect(ai).toHaveTextContent("검사기 판정");
    expect(ai).toHaveTextContent("불량");
    // 기준정보가 오면 허용치까지.
    await waitFor(() => expect(ai).toHaveTextContent("길이 −0.18mm (허용 −0.10)"));
  });

  it("단일 튜브에는 튜브 번호를 붙이지 않는다", () => {
    render(withQuery(<ReviewDialog result={makeNg({ id: 32 })} onClose={() => {}} />));
    expect(screen.queryByTestId("review-tube")).toBeNull();
  });

  it("고른 쪽은 색만이 아니라 '선택됨' 글자와 아이콘으로도 구분된다", () => {
    render(withQuery(<ReviewDialog result={makeNg({ id: 33 })} onClose={() => {}} />));
    const ok = screen.getByTestId("review-ok");
    const ng = screen.getByTestId("review-ng");
    expect(ok.querySelector('[data-icon="check"]')).not.toBeNull();
    expect(ng.querySelector('[data-icon="cross"]')).not.toBeNull();
    expect(screen.getByTestId("review-submit")).toBeDisabled();
    fireEvent.click(ok);
    expect(ok).toHaveAttribute("aria-pressed", "true");
    expect(ok).toHaveTextContent("선택됨");
    expect(ng).not.toHaveTextContent("선택됨");
    expect(screen.getByTestId("review-submit")).toBeEnabled();
  });

  it("앞서 입력한 재확인이 있으면 알려 준다", () => {
    render(
      withQuery(
        <ReviewDialog result={makeNg({ id: 34, manual_verdict: Verdict.OK })} onClose={() => {}} />,
      ),
    );
    expect(screen.getByTestId("review-previous")).toHaveTextContent("실제 양품");
  });

  it("서버가 꺼져 저장하지 못하면 한국어로 알린다", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    render(withQuery(<ReviewDialog result={makeNg({ id: 35 })} onClose={() => {}} />));
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("review-submit"));
    const err = await screen.findByTestId("review-error");
    expect(err).toHaveTextContent("저장하지 못했습니다");
    expect(err).toHaveTextContent("검사 서버에 연결할 수 없습니다");
    expect(err).not.toHaveTextContent("Failed to fetch");
  });
});

describe("하단 이력 줄 — 터치 크기·작업자의 말", () => {
  it("불량 타일은 코드(LEN)가 아니라 한국어 이름을 적고, 터치 크기다", () => {
    // 본 것: 타일이 44px(7.8mm)이고 "✕ LEN" 이라고 적혀 있었다.
    const batches = groupFeed([makeNg({ id: 41 }), makeResult({ id: 42, inspected_at: "2026-06-05T10:00:01+09:00" })]);
    render(<RecentFeed batches={batches} onSelect={() => {}} />);
    const ng = screen.getAllByTestId("feed-row").find((el) => el.getAttribute("data-verdict") === "NG")!;
    expect(ng).toHaveTextContent("길이");
    expect(ng).not.toHaveTextContent("LEN");
    expect(screen.getByTestId("feed-defect")).toHaveAttribute("data-defect", "LEN");
    expect(ng.className).toContain("h-tap");
    expect(ng.querySelector('[data-icon="cross"]')).not.toBeNull();
  });

  it("재확인을 마친 불량은 조용해진다(아직 안 본 것만 빨강 채움)", () => {
    const done = groupFeed([makeNg({ id: 43, manual_verdict: Verdict.NG })]);
    const { unmount } = render(<RecentFeed batches={done} onSelect={() => {}} />);
    const tile = screen.getByTestId("feed-row");
    expect(tile).toHaveAttribute("data-reviewed", "yes");
    expect(tile.className).not.toMatch(/(^|\s)bg-ng(\s|$)/);
    unmount();
    render(<RecentFeed batches={groupFeed([makeNg({ id: 44 })])} onSelect={() => {}} />);
    expect(screen.getByTestId("feed-row").className).toMatch(/(^|\s)bg-ng(\s|$)/);
  });

  it("다발 타일을 누르면 아직 재확인하지 않은 첫 불량을 연다", () => {
    const tubes = makeBatch(4, { ngIdx: [1, 3] });
    tubes[1] = { ...tubes[1], manual_verdict: Verdict.OK };
    const onSelect = vi.fn();
    render(<RecentFeed batches={groupFeed(tubes)} onSelect={onSelect} />);
    fireEvent.click(screen.getByTestId("batch-feed-row"));
    expect(onSelect.mock.calls[0][0].tube_index).toBe(3);
  });

  it("결과가 없을 때의 문구는 쉬운 말로", () => {
    render(<RecentFeed batches={[]} />);
    expect(screen.getByTestId("recent-feed")).toHaveTextContent("아직 검사한 제품이 없습니다");
  });
});

describe("불량유형 뱃지·오더 변경 확인", () => {
  it("뱃지는 한국어 이름만 적는다(코드는 data-defect 에)", () => {
    render(<DefectBadges codes={["OIL", "MULTI"] as never} />);
    const box = screen.getByTestId("defect-badges");
    expect(box).toHaveTextContent("유분기");
    expect(box).toHaveTextContent("복합");
    expect(box).not.toHaveTextContent("OIL");
    expect(box.querySelector('[data-defect="OIL"]')).not.toBeNull();
  });

  it("변경 확인에는 바뀌는 항목만 적는다", () => {
    expect(diffLines(ITEM, { len: 250, plus: 0.2, minus: 0.1, count: 20 })).toEqual([
      "공차 +0.1/−0.1 → +0.2/−0.1 mm",
    ]);
    expect(diffLines(ITEM, { len: 300, plus: 0.1, minus: 0.1, count: 24 })).toEqual([
      "기준 길이 250 → 300 mm",
      "한 판 개수 20 → 24개",
    ]);
  });
});

describe("오더 설정 — 저장한 값이 바로 화면에 반영된다", () => {
  // 본 것: 공차를 +0.2 로 저장하고 다시 열자 +0.1(옛 값)이 보였고, 메인 버튼과 공차 밴드도
  // 5분 동안 옛 공차였다 — 기준정보를 5분 캐시만 하고 저장 뒤에 갈아 끼우지 않았다.
  beforeEach(() => {
    operator();
    useLiveStore.setState({
      feed: [], latest: null, conn: "connecting", reconnectAttempts: 0, consecutiveNg: 0,
      lastAlarm: null, consecutiveAlarmActive: false, soundEnabled: false, status: null, statusAt: null,
    });
    MockWebSocket.reset();
    vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
  });

  it("저장 직후 메인 버튼의 공차가 새 값이고, 다시 열어도 새 값이다", async () => {
    let item = { ...ITEM };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes("/master/items/HP12/spec")) {
          item = { ...item, ...JSON.parse(String(init?.body)), version: 2 };
          return json(item);
        }
        // 서버가 늦게 따라오는 상황: 조회는 계속 **옛 값**을 준다 — 그래도 화면은 저장 응답을 쓴다.
        if (url.includes("/master/items/HP12")) return json(ITEM);
        if (url.includes("/master/active")) return json(null);
        return json({ detail: "없음" }, 404);
      }),
    );
    render(withQuery(<App />));
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    ws.triggerMessage({ event: "inspection", data: makeResult({ id: 51 }) });

    const btn = await screen.findByTestId("open-order-setup");
    await waitFor(() => expect(btn).toHaveTextContent("250mm +0.1/−0.1"));

    fireEvent.click(btn);
    fireEvent.click(screen.getByTestId("spec-field-plus"));
    fireEvent.click(screen.getByTestId("numpad-inc")); // 0.1 → 0.2
    fireEvent.click(screen.getByTestId("spec-review"));
    expect(screen.getByTestId("spec-diff")).toHaveTextContent("공차 +0.1/−0.1 → +0.2/−0.1 mm");
    fireEvent.click(screen.getByTestId("spec-save"));

    await waitFor(() => expect(screen.queryByTestId("order-setup")).toBeNull());
    expect(screen.getByTestId("open-order-setup")).toHaveTextContent("250mm +0.2/−0.1");

    fireEvent.click(screen.getByTestId("open-order-setup"));
    expect(screen.getByTestId("spec-field-plus")).toHaveTextContent("0.2");
    expect(screen.getByTestId("spec-review")).toHaveTextContent("변경 없음");
  });

  it("첫 제품이 지나가기 전에도(하트비트만 와도) 오더 설정을 열 수 있다", async () => {
    // 본 것: 결과가 한 건 들어오기 전에는 [오더 설정]이 잠겨 길이·모드를 미리 못 맞췄다.
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/master/items/HP12")) return json(ITEM);
        if (url.includes("/master/active")) return json(null);
        return json({ detail: "없음" }, 404);
      }),
    );
    render(withQuery(<App />));
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    expect(screen.getByTestId("open-order-setup")).toBeDisabled();
    ws.triggerMessage({
      event: "status",
      data: {
        cam_id: "CAM-1", item_code: "HP12", expected: 20, detected: 0, ng: 0, mismatch: false,
        proc_time_ms: 0, ts: "2026-12-11T00:00:00Z", error: null, waiting: true, stage: "CUT_LENGTH",
      },
    });
    await waitFor(() => expect(screen.getByTestId("open-order-setup")).toBeEnabled());
    expect(screen.queryByTestId("inspection-card")).toBeNull();
  });
});
