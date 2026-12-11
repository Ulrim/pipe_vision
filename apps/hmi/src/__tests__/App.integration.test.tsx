import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "@/App";
import { useLiveStore, CONSECUTIVE_NG_THRESHOLD } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { MockWebSocket } from "./mockWebSocket";
import { makeResult, makeNg } from "./factories";
import type { InspectionResult } from "@aivis/shared-types";
import { Role } from "@aivis/shared-types";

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

function resetStore() {
  useLiveStore.setState({
    feed: [],
    latest: null,
    conn: "connecting",
    reconnectAttempts: 0,
    consecutiveNg: 0,
    lastAlarm: null,
    consecutiveAlarmActive: false,
    consecutiveThreshold: CONSECUTIVE_NG_THRESHOLD,
    soundEnabled: false, // 테스트에서 비프 비활성
  });
  // 쓰기(재확인)는 인증을 요구한다(§7.4) → 기본 작업자 세션을 주입.
  // (미인증/401 유도 흐름은 auth.test.tsx 에서 별도 검증.)
  useAuthStore.setState({
    session: { token: "test-token", role: Role.OPERATOR, username: "tester" },
    loginPromptOpen: false,
  });
}

beforeEach(() => {
  resetStore();
  MockWebSocket.reset();
  vi.stubGlobal("WebSocket", MockWebSocket as unknown as typeof WebSocket);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("App 통합 (WS → 카드 / NG 알람 / 재확인 PATCH)", () => {
  it("WS open 시 상단 상태 배지가 '연결 중' 을 벗어난다", async () => {
    // 재설계: 별도 연결 배지 대신 상단 바의 상태 배지 하나로 통합했다
    // (480px 화면에서 배지를 여러 개 둘 자리가 없다). 처음 붙는 동안은 '연결 중'
    // (아직 끊긴 적이 없으니 빨간 '연결 끊김' 이 아니다), 연결 후에는 하트비트 유무에
    // 따라 '대기 중'/'검사 중' 이 된다.
    renderApp();
    const health = () => screen.getByTestId("header-health");
    expect(health()).toHaveTextContent("연결 중");
    expect(health()).toHaveAttribute("data-tone", "idle");
    // 처음 붙는 중에는 경고 띠도 없다.
    expect(screen.queryByTestId("link-banner")).toBeNull();
    MockWebSocket.last().triggerOpen();
    await waitFor(() => expect(health()).not.toHaveTextContent("연결 중"));
  });

  it("연결이 끊기면 경고 띠를 띄우고 마지막 판정을 '지금 판정이 아님' 으로 표시한다", async () => {
    // 2026-12-11 실측: 끊겨도 구석의 작은 배지만 바뀌고 본문은 마지막 "양품" 을 그대로
    // 크게 띄웠다 — 2m 거리에서는 정상 화면과 구별되지 않는다.
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    ws.triggerMessage({ event: "inspection", data: makeResult({ id: 21 }) });
    await waitFor(() =>
      expect(screen.getByTestId("inspection-card")).toHaveAttribute("data-frozen", "no"),
    );
    expect(screen.queryByTestId("link-banner")).toBeNull();

    ws.triggerServerClose();
    await waitFor(() => expect(screen.getByTestId("link-banner")).toBeInTheDocument());
    expect(screen.getByTestId("link-banner")).toHaveTextContent("연결이 끊겼습니다");
    expect(screen.getByTestId("link-banner")).toHaveTextContent("마지막으로 받은 결과");
    expect(screen.getByTestId("header-health")).toHaveTextContent("연결 끊김");
    // 마지막 결과는 남는다(마지막 상태 유지) — 다만 표지가 붙는다.
    expect(screen.getByTestId("inspection-card")).toHaveAttribute("data-frozen", "yes");
    expect(screen.getByTestId("frozen-tag")).toHaveTextContent("지금 판정이 아닙니다");
    expect(screen.getByTestId("verdict-text")).toHaveTextContent("양품");
  });

  it("inspection 메시지 수신 시 검사 카드가 렌더된다", async () => {
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    ws.triggerMessage({ event: "inspection", data: makeResult({ id: 11 }) });
    await waitFor(() =>
      expect(screen.getByTestId("inspection-card")).toBeInTheDocument(),
    );
    const card = screen.getByTestId("inspection-card");
    expect(card).toHaveAttribute("data-verdict", "OK");
    // 재설계: LOT 는 결과마다 반복하지 않고 **상단 바**에 한 번만 둔다
    // (한 오더 내내 같은 값이라 판정 영역의 자리를 쓸 이유가 없다).
    expect(screen.getByTestId("header-lot")).toHaveTextContent("LOT-001");
  });

  it("alarm 메시지 수신 시 NG 알람 배너를 보여준다", async () => {
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    ws.triggerMessage({
      event: "alarm",
      data: { id: 3, lot: "LOT-NG", defect_codes: ["SCR"] },
    });
    await waitFor(() =>
      expect(screen.getByTestId("ng-alarm")).toBeInTheDocument(),
    );
    // 재설계: LOT 는 상단 바에 이미 있어 알람 줄에서는 뺐다(좁은 줄에서 잘렸다).
    // 이 줄의 역할은 '아직 확인하지 않은 NG 가 있다'를 붙잡아 두는 것.
    expect(screen.getByTestId("ng-alarm")).toHaveTextContent("확인하지 않은 불량");
    // 불량유형은 작업자의 말로(코드 SCR 이 아니라 스크래치).
    expect(screen.getByTestId("ng-alarm")).toHaveTextContent("스크래치");
    expect(screen.getByTestId("ng-alarm")).not.toHaveTextContent("SCR");
  });

  it("서버의 연속 NG 알람은 '확인하지 않은 불량' 을 덮어쓰지 않고, 서버 임계를 따르게 한다", async () => {
    // 서버는 임계에 닿으면 kind=consecutive_ng 를 추가로 보낸다(id·lot·defect_codes 없음).
    // 종전에는 이것이 직전 단건 알람을 덮어써 불량유형 뱃지가 사라졌다(2026-12-11 실측).
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    // 불량 2건 — 화면 기본 임계(3)로는 아직 알람이 아니다.
    ws.triggerMessage({ event: "inspection", data: makeNg({ id: 61 }) });
    ws.triggerMessage({ event: "inspection", data: makeNg({ id: 62 }) });
    ws.triggerMessage({
      event: "alarm",
      data: { kind: "ng", id: 62, lot: "LOT-001", defect_codes: ["SCR"] },
    });
    expect(screen.queryByTestId("consecutive-alarm")).toBeNull();
    // 서버 임계는 2 — 서버가 알려 주면 그 값을 따른다.
    ws.triggerMessage({
      event: "alarm",
      data: { kind: "consecutive_ng", cam_id: "CAM-1", count: 2, threshold: 2 },
    });
    await waitFor(() =>
      expect(screen.getByTestId("consecutive-alarm")).toHaveTextContent("연속 NG 2건"),
    );
    expect(useLiveStore.getState().consecutiveThreshold).toBe(2);
    // 단건 알람(불량유형 포함)은 그대로 남아 있다.
    expect(useLiveStore.getState().lastAlarm?.id).toBe(62);
    expect(useLiveStore.getState().lastAlarm?.defect_codes).toEqual(["SCR"]);

    // [관리자 확인] 뒤에는 서버의 연속 수(계속 이어진다)만으로 알람이 되살아나지 않는다.
    fireEvent.click(screen.getByTestId("ack-consecutive"));
    ws.triggerMessage({ event: "inspection", data: makeNg({ id: 63 }) });
    ws.triggerMessage({
      event: "alarm",
      data: { kind: "consecutive_ng", cam_id: "CAM-1", count: 3, threshold: 2 },
    });
    expect(screen.queryByTestId("consecutive-alarm")).toBeNull();
    // 확인 뒤 다시 임계(2)만큼 이어지면 다시 뜬다.
    ws.triggerMessage({ event: "inspection", data: makeNg({ id: 64 }) });
    await waitFor(() =>
      expect(screen.getByTestId("consecutive-alarm")).toHaveTextContent("연속 NG 2건"),
    );
  });

  it("연속 NG 임계 초과 시 관리자 확인 배너가 뜨고 확인 시 사라진다", async () => {
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    for (let i = 0; i < CONSECUTIVE_NG_THRESHOLD; i++) {
      ws.triggerMessage({ event: "inspection", data: makeNg({ id: 50 + i }) });
    }
    await waitFor(() =>
      expect(screen.getByTestId("consecutive-alarm")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("ack-consecutive"));
    await waitFor(() =>
      expect(screen.queryByTestId("consecutive-alarm")).not.toBeInTheDocument(),
    );
  });

  it("WS 서버 종료 시 재연결 상태로 전환된다(자동 재연결)", async () => {
    vi.useFakeTimers();
    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    expect(useLiveStore.getState().conn).toBe("open");
    ws.triggerServerClose();
    // onclose → scheduleReconnect → setConn("reconnecting")
    expect(useLiveStore.getState().conn).toBe("reconnecting");
    vi.useRealTimers();
  });

  it("재확인 다이얼로그에서 PATCH /review 가 호출되고 store 가 갱신된다", async () => {
    const ng = makeNg({ id: 77 });
    const updated: InspectionResult = {
      ...ng,
      manual_verdict: ng.final_verdict,
      review_flag: false,
    };
    const reviewMock = vi.fn();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      // ImageView(useAuthedImage)가 검사 이미지 바이트를 요청한다 → 빈 응답으로 흘려보냄.
      if (url.includes("/images/")) {
        return new Response(new Blob([]), {
          status: 200,
          headers: { "Content-Type": "image/jpeg" },
        });
      }
      // 기준정보·현재 오더 조회(화면이 스스로 읽는 것)는 재확인 호출로 세지 않는다.
      if (url.includes("/master/")) {
        return new Response(JSON.stringify({ detail: "없음" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }
      // 화면이 뜰 때 이전 기록을 다시 읽는 조회(GET /inspection?…)도 재확인 호출이 아니다.
      if (url.includes("/inspection?")) {
        return new Response("[]", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      reviewMock();
      expect(url).toContain("/inspection/77/review");
      expect(init?.method).toBe("PATCH");
      const body = JSON.parse(String(init?.body));
      expect(body.manual_verdict).toBe("NG");
      return new Response(JSON.stringify(updated), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderApp();
    const ws = MockWebSocket.last();
    ws.triggerOpen();
    ws.triggerMessage({ event: "inspection", data: ng });

    await waitFor(() =>
      expect(screen.getByTestId("open-review")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("open-review"));
    await waitFor(() =>
      expect(screen.getByTestId("review-dialog")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("review-ng"));
    fireEvent.click(screen.getByTestId("review-submit"));

    await waitFor(() => expect(reviewMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(useLiveStore.getState().latest?.review_flag).toBe(false),
    );
  });
});
