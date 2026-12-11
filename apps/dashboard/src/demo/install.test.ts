import { describe, expect, it } from "vitest";
import {
  DEMO_IDLE_GAP_MS,
  LABEL_QUEUE_MAX,
  demoOffset,
  demoReply,
  filterList,
  findFixture,
  latestPeriod,
  newestTime,
  pinAutoRun,
  pinLive,
  recordedInspections,
  shiftTimes,
} from "./install";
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

/* ---- 기록에서 계산해 답하는 조회 (2026-12-11 다듬기) ---- */

const row = (id: number, over: Record<string, unknown> = {}) => ({
  id,
  lot: "L1",
  item_code: "HP16",
  cam_id: "PI-CAM1",
  inspection_stage: "CUT_LENGTH",
  inspected_at: `2026-12-0${(id % 9) + 1}T10:00:00Z`,
  final_verdict: "OK",
  defect_codes: [],
  review_flag: false,
  manual_verdict: null,
  ...over,
});
const R = {
  "api /inspection?limit=2&offset=0": [row(5), row(4, { final_verdict: "NG", defect_codes: ["LEN"], lot: "L2" })],
  "api /inspection?limit=2&offset=2": [
    row(3, { inspection_stage: "POST_WASH_SURFACE", cam_id: "PI-CAM2", final_verdict: "NG", defect_codes: ["DIS"], review_flag: true, lot: "L2" }),
    row(2, { item_code: "HP12" }),
  ],
  "api /inspection/900/images/result": { __file: "/demo/own.jpg" },
  "api /labels/progress": { labeled_total: 0, unlabeled_total: 0, border_count: 0, by_class: {} },
  "api /system/update": { current: { date: "2026-12-11T04:49:26+00:00", subject: "s" }, progress: {} },
  "mes /work-orders": [
    { id: 1, wo_no: "WO-1", status: "RUNNING", inspected_rows: 24, good_qty: 12, defect_total: 0, started_at: "2026-12-10T01:00:00Z", last_at: "2026-12-10T02:00:00Z" },
    { id: 2, wo_no: "WO-2", status: "DONE", inspected_rows: 24, good_qty: 12, defect_total: 0, started_at: "2026-12-11T01:00:00Z", last_at: "2026-12-11T02:00:00Z" },
    { id: 3, wo_no: "WO-3", status: "RUNNING", inspected_rows: 24, good_qty: 11, defect_total: 1, started_at: null, last_at: null },
  ],
  "mes /work-orders/1": {
    work_order: { id: 1, wo_no: "WO-1" },
    production: { inspected_rows: 24, good_qty: 12, defect_total: 0, first_at: "a", last_at: "b", stages: [] },
  },
  "mes /work-orders/1/operations": [{ id: 10, wo_id: 1, seq: 10 }],
  "mes /stock": [
    { item_code: "A", item_type: "RAW" },
    { item_code: "B", item_type: "FG" },
  ],
};
const IMAGES = {
  length_ok: { raw: "/demo/ok-raw.jpg", result: "/demo/ok.jpg" },
  length_ng: { raw: "/demo/ng-raw.jpg", result: "/demo/ng.jpg" },
};
const ids = (reply: { body?: unknown }) => (reply.body as Array<{ id: number }>).map((r) => r.id);

describe("demoReply — 검사이력", () => {
  it("기록된 쪽을 이어 붙여 조건으로 거르고 쪽을 넘긴다(끝을 지나면 빈 목록 — 첫 쪽으로 되돌아가지 않는다)", () => {
    expect(recordedInspections(R).map((r) => r.id)).toEqual([5, 4, 3, 2]);
    expect(ids(demoReply("api", "GET", "/inspection?limit=3&offset=0", R))).toEqual([5, 4, 3]);
    expect(ids(demoReply("api", "GET", "/inspection?limit=3&offset=3", R))).toEqual([2]);
    expect(ids(demoReply("api", "GET", "/inspection?limit=3&offset=6", R))).toEqual([]);
    expect(ids(demoReply("api", "GET", "/inspection?verdict=NG&limit=25", R))).toEqual([4, 3]);
    expect(ids(demoReply("api", "GET", "/inspection?stage=post_wash_surface&cam_id=PI-CAM2", R))).toEqual([3]);
    expect(ids(demoReply("api", "GET", "/inspection?item=HP12&lot=L1", R))).toEqual([2]);
  });
  it("기간은 화면에 보이는(민) 시각으로 견준다", () => {
    // id 4 → 2026-12-05T10:00Z. 하루 밀면 12-06 에 보인다.
    const day = 86_400_000;
    const q = "/inspection?from=2026-12-06T00:00:00Z&to=2026-12-06T23:59:59Z";
    expect(ids(demoReply("api", "GET", q, R, 0))).toEqual([5]);
    expect(ids(demoReply("api", "GET", q, R, day))).toEqual([4]);
  });
  it("LOT 종합 판정을 서버와 같은 규칙으로 센다", () => {
    const s = demoReply("api", "GET", "/inspection/lot-summary?lot=L2", R).body as {
      final_verdict: string; reasons: string[]; stages: Array<{ stage: string; total: number; ng: number; pending_review: number }>;
    };
    expect(s.final_verdict).toBe("NG");
    expect(s.stages.map((x) => [x.stage, x.total, x.ng, x.pending_review])).toEqual([
      ["CUT_LENGTH", 1, 1, 0],
      ["POST_WASH_SURFACE", 1, 1, 1],
    ]);
    expect(s.reasons).toEqual([
      "길이 검사 NG 1개 / 1개 (LEN 1)",
      "표면 검사 NG 1개 / 1개 (DIS 1)",
      "표면 검사 재확인 대기 1건",
    ]);
    expect((demoReply("api", "GET", "/inspection/lot-summary?lot=NOPE", R).body as { final_verdict: string }).final_verdict).toBe("NONE");
    expect((demoReply("api", "GET", "/inspection/lot-summary?lot=L1", R).body as { final_verdict: string }).final_verdict).toBe("OK");
  });
});

describe("demoReply — 검사 사진", () => {
  const img = (id: number, kind: string) => demoReply("api", "GET", `/inspection/${id}/images/${kind}`, R, 0, IMAGES);
  it("행의 판정에 맞는 사진을 고른다(NG 행에 양품 그림이 뜨지 않게)", () => {
    expect(img(5, "result").file).toBe("/demo/ok.jpg");
    expect(img(5, "raw").file).toBe("/demo/ok-raw.jpg");
    expect(img(4, "result").file).toBe("/demo/ng.jpg");
  });
  it("표면 검사 행은 원본만 — 맞는 판정 그림이 없으면 없다고 답한다", () => {
    expect(img(3, "raw").file).toBe("/demo/ok-raw.jpg");
    expect(img(3, "result").status).toBe(404);
  });
  it("그 번호로 기록된 사진이 있으면 그것, 모르는 번호는 404", () => {
    expect(img(900, "result").file).toBe("/demo/own.jpg");
    expect(img(12345, "raw").status).toBe(404);
  });
});

describe("demoReply — 라벨링·MES·저장", () => {
  it("라벨링 대기열은 길이 검사 행에서 NG 먼저, 남은 수도 같이 맞춘다", () => {
    const q = demoReply("api", "GET", "/labels/queue?limit=30", R).body as Array<{ inspection_id: number }>;
    expect(q.map((x) => x.inspection_id)).toEqual([4, 5, 2]);
    expect(q.length).toBeLessThanOrEqual(LABEL_QUEUE_MAX);
    expect((demoReply("api", "GET", "/labels/progress", R).body as { unlabeled_total: number }).unlabeled_total).toBe(3);
  });
  it("작업지시 상세는 그 번호의 지시다(다른 지시의 상세를 그대로 주지 않는다)", () => {
    const d2 = demoReply("mes", "GET", "/work-orders/2", R).body as {
      work_order: { wo_no: string }; production: { last_at: string; good_qty: number };
    };
    expect(d2.work_order.wo_no).toBe("WO-2");
    expect(d2.production.last_at).toBe("2026-12-11T02:00:00Z");
    expect((demoReply("mes", "GET", "/work-orders/1", R).body as { work_order: { wo_no: string } }).work_order.wo_no).toBe("WO-1");
    // 집계가 다른 지시는 남의 숫자를 빌리지 않는다.
    expect(demoReply("mes", "GET", "/work-orders/3", R).status).toBe(404);
    expect(demoReply("mes", "GET", "/work-orders/99", R).status).toBe(404);
    expect(demoReply("mes", "GET", "/work-orders/2/operations", R).body).toEqual([{ id: 10, wo_id: 2, seq: 10 }]);
  });
  it("전용 라우팅이 없는 품목은 공통 공정 순서로 답한다(품목 코드는 물은 것)", () => {
    const P = { "mes /routings/HP12": { item_code: "HP12", source: "processes", steps: [{ seq: 10 }] } };
    expect(demoReply("mes", "GET", "/routings/%2A", P).body).toEqual({ item_code: "*", source: "processes", steps: [{ seq: 10 }] });
    expect(demoReply("mes", "GET", "/routings/HP12", P).body).toEqual(P["mes /routings/HP12"]);
  });
  it("상태를 기록한 적 없는 설비의 이력은 빈 목록, 모르는 설비는 404", () => {
    const P = { "mes /equipment": [{ code: "SAW-01", state: null }, { code: "X-1", state: "RUN" }] };
    expect(demoReply("mes", "GET", "/equipment/SAW-01/events?limit=50", P).body).toEqual([]);
    expect(demoReply("mes", "GET", "/equipment/X-1/events", P).status).toBe(404);
    expect(demoReply("mes", "GET", "/equipment/NOPE/events", P).status).toBe(404);
  });
  it("목록 조건(status·item_type)을 기록에서 거른다", () => {
    const wo = demoReply("mes", "GET", "/work-orders?status=PLANNED%2CRUNNING", R).body as Array<{ id: number }>;
    expect(wo.map((w) => w.id)).toEqual([1, 3]);
    expect((demoReply("mes", "GET", "/stock?item_type=FG", R).body as unknown[]).length).toBe(1);
    expect(filterList([{ a: 1 }, { a: 2 }], new URLSearchParams("limit=1&period=2026-12&zzz=9"))).toEqual([{ a: 1 }]);
    expect(filterList({ a: 1 }, new URLSearchParams("a=2"))).toEqual({ a: 1 });
  });
  it("저장·수정은 403(성공한 척하지 않는다). 새 버전 확인만 '최신'이라고 답한다", () => {
    expect(demoReply("api", "PUT", "/master/active", R).status).toBe(403);
    expect(demoReply("mes", "POST", "/orders", R).status).toBe(403);
    const chk = demoReply("api", "POST", "/system/update/check", R);
    expect(chk.status).toBe(200);
    expect(chk.body).toMatchObject({ reachable: true, behind: 0 });
  });
  it("기록에 없는 달·조건은 다른 숫자로 대신하지 않고 없다고 답한다", () => {
    const P = {
      "api /kpi/summary?period=2026-11": { period: "2026-11" },
      "api /kpi/summary?period=2026-12": { period: "2026-12" },
      "api /inspection/stats": { total: 10 },
    };
    expect(demoReply("api", "GET", "/kpi/summary?period=2026-12", P).body).toEqual({ period: "2026-12" });
    const miss = demoReply("api", "GET", "/kpi/summary?period=2026-10", P);
    expect(miss.status).toBe(404);
    expect((miss.body as { detail: string }).detail).toContain("2026-11, 2026-12");
    expect(latestPeriod(P)).toBe("2026-12");
    expect(demoReply("api", "GET", "/inspection/stats", P).body).toEqual({ total: 10 });
    expect(demoReply("api", "GET", "/inspection/stats?item=HP16", P).status).toBe(404);
  });
  it("기록에 없는 조회는 404", () => {
    expect(demoReply("api", "GET", "/nope", R).status).toBe(404);
    expect(demoReply("api", "GET", "/kpi/report?period=2026-12&fmt=pdf", R).status).toBe(404);
  });
});

describe("시각 밀기", () => {
  it("아직 오지 않은 시각이 있으면 뒤로 당긴다(가장 늦은 검사가 20분 전) — 미래로 찍히지 않는다", () => {
    const now = Date.parse("2026-12-11T05:00:00Z");
    const res = { a: [{ t: "2026-12-11T14:22:11Z" }, { t: "2026-12-01T00:00:00" }] };
    expect(newestTime(res)).toBe(Date.parse("2026-12-11T14:22:11Z"));
    const off = demoOffset(now, "2026-12-11T04:30:40Z", res);
    expect(Date.parse("2026-12-11T14:22:11Z") + off).toBe(now - DEMO_IDLE_GAP_MS);
  });
  it("기록이 이미 지난 뒤에는 밀지 않는다 — LOT 번호·계획일·월 집계와 검사 시각이 어긋나지 않게", () => {
    const res = { a: [{ t: "2026-12-11T14:22:11Z" }] };
    expect(demoOffset(Date.parse("2026-12-13T00:00:00Z"), "2026-12-11T04:30:40Z", res)).toBe(0);
    expect(demoOffset(Date.parse("2027-02-01T00:00:00Z"), "2026-12-11T04:30:40Z", res)).toBe(0);
  });
  it("예시 데이터의 어떤 시각도 지금보다 늦지 않다", () => {
    const fx = fixtures as unknown as { recorded_at: string; responses: Record<string, unknown> };
    const now = Date.now();
    expect(newestTime(fx.responses) + demoOffset(now, fx.recorded_at, fx.responses)).toBeLessThanOrEqual(now);
  });
  it("'지금'에 묶인 값: MES 자동 가져오기는 방금, 모니터의 검사 수는 지금 기준으로 다시 센다", () => {
    const now = Date.parse("2026-12-06T10:30:00Z");
    const poll = pinLive("mes", "/intake/status", { poller_running: true, last_poll_at: "x" }, now, -1000, R) as { last_poll_at: string };
    expect(Date.parse(poll.last_poll_at) + -1000).toBe(now - 1500);
    const st = pinLive("api", "/system/status", { inspection: { last_hour: { total: 96 }, today: { total: 96 }, mes_pending: 0 } }, now, 0, R) as {
      inspection: { last_hour: { total: number; ng: number }; today: { total: number }; mes_pending: number };
    };
    // R 에서 12-06T10:00Z 에 찍힌 행은 id 5 하나(양품).
    expect(st.inspection.last_hour).toEqual({ total: 1, ng: 0, ng_rate_pct: 0 });
    expect(st.inspection.today.total).toBeGreaterThanOrEqual(1);
    expect(st.inspection.mes_pending).toBe(0);
    expect(pinLive("api", "/kpi/targets", [1], now, 0, R)).toEqual([1]);
  });
  it("자동 업데이트 실행 시각은 오늘(또는 어제) 새벽 03:30 으로 맞춘다", () => {
    const body = { current: {}, auto: { last_run_at: 1, last_applied_at: 1, result: "up_to_date" } };
    const at = (h: number) => new Date(2026, 11, 11, h, 0, 0).getTime();
    const run = (now: number) => new Date(((pinAutoRun(body, now) as typeof body).auto.last_run_at) * 1000);
    expect([run(at(14)).getDate(), run(at(14)).getHours(), run(at(14)).getMinutes()]).toEqual([11, 3, 30]);
    expect([run(at(2)).getDate(), run(at(2)).getHours()]).toEqual([10, 3]);
    const applied = (pinAutoRun(body, at(14)) as typeof body).auto.last_applied_at;
    expect(applied).toBeLessThan((pinAutoRun(body, at(14)) as typeof body).auto.last_run_at);
    expect(pinAutoRun({ current: {} }, at(14))).toEqual({ current: {} });
  });
});

describe("예시 데이터 — 화면에 그대로 보이는 값", () => {
  const fx = fixtures as unknown as { responses: Record<string, unknown>; images?: Record<string, { raw?: string; result?: string }> };
  it("'데모' 표시가 값에 박혀 있지 않다(띠·배지를 숨겼는데 값에서 새면 안 된다)", () => {
    const text = JSON.stringify(fx.responses).replace(/\/demo\/[0-9a-f]+\.jpg/g, "");
    expect(text).not.toMatch(/데모|[Dd]emo/);
  });
  it("자동 업데이트 카드가 보이도록 예시 상태가 들어 있다", () => {
    const u = fx.responses["api /system/update"] as { auto?: { installed: boolean; enabled: boolean; result: string } };
    expect(u.auto).toMatchObject({ installed: true, enabled: true, result: "up_to_date" });
  });
  it("기준정보 품목이 검사 행의 기준길이와 맞는다", () => {
    const items = fx.responses["api /master/items"] as Array<{ item_code: string; ref_length_mm: number }>;
    const ref = new Map(items.map((i) => [i.item_code, i.ref_length_mm]));
    for (const r of recordedInspections(fx.responses)) {
      if (r.ref_length_mm != null) expect(r.ref_length_mm).toBe(ref.get(r.item_code as string));
    }
  });
  it("MES 작업지시의 품목이 그 LOT 검사 행의 품목과 같다", () => {
    const lotItem = new Map(recordedInspections(fx.responses).map((r) => [r.lot, r.item_code]));
    for (const w of fx.responses["mes /work-orders"] as Array<{ lot: string; item_code: string }>) {
      expect(w.item_code).toBe(lotItem.get(w.lot));
    }
  });
  it("판정별 예시 사진 쌍이 있고, 기록된 모든 행이 사진을 받는다(길이 검사)", () => {
    expect(fx.images?.length_ok?.result).toMatch(/^\/demo\//);
    expect(fx.images?.length_ng?.result).toMatch(/^\/demo\//);
    const first = recordedInspections(fx.responses).find((r) => r.inspection_stage === "CUT_LENGTH");
    expect(demoReply("api", "GET", `/inspection/${first?.id}/images/result`).file).toMatch(/^\/demo\//);
  });
});
