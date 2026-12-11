/**
 * 데모 모드의 가짜 서버 — window.fetch 를 감싸 예시 데이터(fixtures.json)로 답한다.
 *
 * - 조회(GET): 기록해 둔 응답. 같은 주소가 없으면 같은 경로(쿼리 무시) →
 *   숫자 ID 만 다른 같은 모양의 경로 순으로 찾는다. 없으면 404 + 안내 문구.
 * - 기록만으로는 틀리게 보이는 조회는 기록에서 **계산해** 답한다(demoReply):
 *   검사이력의 조건 검색·쪽 넘김, LOT 종합 판정, 작업지시 상세(번호가 맞게),
 *   목록의 status·item_type 같은 조건, 검사 사진(판정에 맞는 것), 라벨링 대기열.
 *   새 숫자를 지어내지 않는다 — 전부 기록된 행에서 고르거나 센 것이다.
 * - 저장·수정(POST/PUT/PATCH/DELETE): 403 + "저장·수정은 되지 않습니다".
 *   성공한 척하지 않는다. (새 버전 확인은 아무것도 바꾸지 않는 조회라 답한다.)
 * - 시각: 예시 데이터는 2026-11-02 ~ 12-11 의 **지난 기록**이다. 시각을 앞으로 밀지 않는다
 *   (밀면 LOT 번호·계획일·월 집계와 검사 시각이 날마다 하루씩 어긋난다). 다만 기록에는
 *   그날 저녁분까지 미리 만든 행이 있어, 그 시각이 아직 오지 않은 동안에는 **미래로 찍히지
 *   않게** 뒤로만 당긴다(가장 늦은 검사가 '20분 전'). 날짜만 있는 값은 그대로다.
 * - 고른 달·조건의 자료가 기록에 없으면 다른 달 숫자를 대신 보여 주지 않고 없다고 답한다.
 * - 사진: public/demo/ 의 시뮬레이터 합성 이미지.
 *
 * 예시 데이터는 scripts/aivis-selftest.py 흐름을 시뮬레이터 카메라로 돌려 기록한 것이다.
 * 실제 검사 데이터도, 인수 증빙도 아니다.
 */
import { API_BASE, MES_BASE } from "@/lib/env";
import type { Role } from "@aivis/shared-types";
import { useAuthStore } from "@/store/auth";
import { currentPeriod, setDefaultPeriod } from "@/lib/format";
import fixtures from "./fixtures.json";

type ImagePair = { raw?: string; result?: string };
/** 판정별 예시 사진 쌍(길이 검사 양품 / 길이 NG). */
export type DemoImages = { length_ok?: ImagePair; length_ng?: ImagePair };
type Fixture = { recorded_at: string; responses: Record<string, unknown>; images?: DemoImages };
const FX = fixtures as unknown as Fixture;

const ISO = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?/g;
const normalize = (p: string): string => p.replace(/\/\d+(?=\/|$)/g, "/:n");

/** 기록해 둔 응답 찾기: 정확히 → 같은 경로 → 숫자 ID 만 다른 경로. */
export function findFixture(
  svc: "api" | "mes",
  pathWithQuery: string,
  responses: Record<string, unknown> = FX.responses,
): unknown {
  const exact = `${svc} ${pathWithQuery}`;
  if (exact in responses) return responses[exact];
  const path = pathWithQuery.split("?")[0];
  const keys = Object.keys(responses);
  const samePath = keys.find((k) => k.split("?")[0] === `${svc} ${path}`);
  if (samePath) return responses[samePath];
  const norm = `${svc} ${normalize(path)}`;
  const sameShape = keys.find((k) => normalize(k.split("?")[0]) === norm);
  return sameShape ? responses[sameShape] : undefined;
}

/** ISO 시각을 offsetMs 만큼 민다(시간대 표기가 없으면 UTC 로 읽고, 원래 꼴로 돌려준다). */
export function shiftTimes(json: string, offsetMs: number): string {
  if (!offsetMs) return json;
  return json.replace(ISO, (s) => {
    const hasZone = /(?:Z|[+-]\d{2}:\d{2})$/.test(s);
    const t = Date.parse(hasZone ? s : `${s}Z`);
    if (Number.isNaN(t)) return s;
    const out = new Date(t + offsetMs).toISOString();
    return hasZone ? out : out.replace(/Z$/, "");
  });
}

function classify(url: string): { svc: "api" | "mes"; path: string } | null {
  const origin = window.location.origin;
  const strip = (u: string, base: string): string | null => {
    const full = base.startsWith("http") ? base : `${origin}${base}`;
    const abs = u.startsWith("http") ? u : `${origin}${u}`;
    return abs.startsWith(`${full}/`) ? abs.slice(full.length) : null;
  };
  const mes = strip(url, MES_BASE);
  if (mes !== null && MES_BASE !== "") return { svc: "mes", path: mes };
  const api = strip(url, API_BASE);
  if (api === null) return null;
  if (api.startsWith("/demo/") || api.startsWith("/assets/")) return null;
  return { svc: "api", path: api };
}

/* ------------------------------------------------------------------ */
/* 기록에서 계산해 답하는 조회                                          */
/* ------------------------------------------------------------------ */

type Row = Record<string, unknown>;
type Responses = Record<string, unknown>;

export interface DemoReply {
  status: number;
  body?: unknown;
  /** 정적 파일(사진)로 답한다. */
  file?: string;
}

const STAGE_KO: Record<string, string> = {
  CUT_LENGTH: "길이 검사",
  POST_WASH_SURFACE: "표면 검사",
  CRATE_COUNT: "개수 확인",
};

/** 기록된 검사 행 전부(쪽 순서대로, 중복 없이). 서버와 같은 최신순이다. */
export function recordedInspections(responses: Responses): Row[] {
  const pages = Object.keys(responses)
    .filter((k) => k.startsWith("api /inspection?"))
    .map((k) => ({ k, offset: Number(new URLSearchParams(k.split("?")[1]).get("offset") ?? 0) }))
    .sort((a, b) => a.offset - b.offset);
  const seen = new Set<unknown>();
  const out: Row[] = [];
  for (const { k } of pages) {
    for (const r of (responses[k] as Row[]) ?? []) {
      if (seen.has(r.id)) continue;
      seen.add(r.id);
      out.push(r);
    }
  }
  return out;
}

/** 예시 데이터에서 가장 늦은 시각(ms). 없으면 NaN. */
export function newestTime(responses: Responses): number {
  let max = NaN;
  for (const m of JSON.stringify(responses).matchAll(ISO)) {
    const s = m[0];
    const t = Date.parse(/(?:Z|[+-]\d{2}:\d{2})$/.test(s) ? s : `${s}Z`);
    if (!Number.isNaN(t) && !(t <= max)) max = t;
  }
  return max;
}

/** 가장 늦은 검사가 지금으로부터 이만큼 전에 찍힌 것으로 보이게 한다(라인은 지금 쉬는 중). */
export const DEMO_IDLE_GAP_MS = 20 * 60_000;

/**
 * 시각을 얼마나 밀지(ms, 0 이하). 예시 데이터의 가장 늦은 시각이 아직 오지 않았으면
 * 그것이 '20분 전'이 되게 뒤로 당기고, 이미 지났으면 밀지 않는다(지난 기록 그대로).
 */
export function demoOffset(now: number, recordedAt: string, responses: Responses): number {
  const rec = Date.parse(recordedAt);
  const newest = newestTime(responses);
  const anchor = Number.isNaN(newest) ? rec : Number.isNaN(rec) ? newest : Math.max(rec, newest);
  return Number.isNaN(anchor) ? 0 : Math.min(0, now - DEMO_IDLE_GAP_MS - anchor);
}

const timeOf = (v: unknown): number => {
  if (typeof v !== "string") return NaN;
  return Date.parse(/(?:Z|[+-]\d{2}:\d{2})$/.test(v) ? v : `${v}Z`);
};

/** GET /inspection — 기록된 행에서 조건 검색 + 쪽 넘김(서버와 같은 규칙). */
function listInspections(q: URLSearchParams, responses: Responses, offsetMs: number): Row[] {
  const eq = (key: string, field: string, upper = false) => {
    const v = q.get(key);
    return v ? (r: Row) => String(r[field] ?? "") === (upper ? v.toUpperCase() : v) : null;
  };
  const from = q.get("from") ? Date.parse(q.get("from") as string) : NaN;
  const to = q.get("to") ? Date.parse(q.get("to") as string) : NaN;
  const tests = [
    eq("lot", "lot"),
    eq("item", "item_code"),
    eq("verdict", "final_verdict"),
    eq("cam_id", "cam_id"),
    eq("stage", "inspection_stage", true),
    // 화면에는 민 시각이 보이므로 기간도 민 시각으로 견준다.
    Number.isNaN(from) ? null : (r: Row) => timeOf(r.inspected_at) + offsetMs >= from,
    Number.isNaN(to) ? null : (r: Row) => timeOf(r.inspected_at) + offsetMs <= to,
  ].filter((t): t is (r: Row) => boolean => t !== null);
  const rows = recordedInspections(responses).filter((r) => tests.every((t) => t(r)));
  const limit = Number(q.get("limit") ?? 200);
  const offset = Number(q.get("offset") ?? 0);
  return rows.slice(offset, offset + limit);
}

/** GET /inspection/lot-summary — 서버(routers/inspection.py lot_summary)와 같은 규칙으로 센다. */
function lotSummary(lot: string, responses: Responses): Row {
  const rows = recordedInspections(responses).filter((r) => r.lot === lot);
  const order = Object.keys(STAGE_KO);
  const byStage = new Map<string, Row[]>();
  for (const r of rows) {
    const st = (r.inspection_stage as string) || "UNSPECIFIED";
    byStage.set(st, [...(byStage.get(st) ?? []), r]);
  }
  const rank = (s: string) => (order.includes(s) ? order.indexOf(s) : 99);
  const stages: Row[] = [];
  const reasons: string[] = [];
  let anyNg = false;
  for (const st of [...byStage.keys()].sort((a, b) => rank(a) - rank(b))) {
    const rs = byStage.get(st) as Row[];
    const ng = rs.filter((r) => r.final_verdict === "NG");
    const codes: Record<string, number> = {};
    for (const r of ng) for (const c of (r.defect_codes as string[]) ?? []) codes[c] = (codes[c] ?? 0) + 1;
    const pending = rs.filter((r) => r.review_flag && r.manual_verdict == null).length;
    const times = rs.map((r) => r.inspected_at as string).filter(Boolean).sort();
    const label = STAGE_KO[st] ?? (st === "UNSPECIFIED" ? "모드 미지정" : st);
    const sorted = Object.fromEntries(Object.entries(codes).sort(([a], [b]) => a.localeCompare(b)));
    stages.push({
      stage: st,
      label,
      cam_ids: [...new Set(rs.map((r) => r.cam_id as string))].sort(),
      total: rs.length,
      ng: ng.length,
      ng_rate_pct: rs.length ? Math.round((ng.length / rs.length) * 100_000) / 1000 : 0,
      by_code: sorted,
      pending_review: pending,
      first_at: times[0] ?? null,
      last_at: times[times.length - 1] ?? null,
    });
    if (ng.length) {
      anyNg = true;
      const unit = st === "CRATE_COUNT" ? "판" : "개";
      const detail = Object.entries(sorted)
        .filter(([k]) => k !== "MULTI")
        .map(([k, v]) => `${k} ${v}`)
        .join(", ");
      reasons.push(`${label} NG ${ng.length}${unit} / ${rs.length}${unit}${detail ? ` (${detail})` : ""}`);
    }
    if (pending) reasons.push(`${label} 재확인 대기 ${pending}건`);
  }
  return {
    lot,
    item_codes: [...new Set(rows.map((r) => r.item_code as string).filter(Boolean))].sort(),
    final_verdict: rows.length === 0 ? "NONE" : anyNg ? "NG" : "OK",
    reasons,
    required_stages: [],
    missing_stages: [],
    stages,
  };
}

/**
 * 검사 사진 — 예시 사진은 시뮬레이터의 길이 검사 장면뿐이다(양품 / 길이 NG).
 * 기록에 그 번호의 사진이 있으면 그것, 없으면 **행의 판정에 맞는** 길이 검사 사진을 고른다
 * (전에는 번호와 상관없이 첫 사진이 나와 NG 행에도 'VERDICT: OK' 그림이 떴다).
 * 표면 검사 행은 맞는 판정 그림이 없다 — 원본만 보여 주고 결과 사진은 없다고 답한다.
 * 그림 안의 수치는 시뮬레이터 장면의 것이라 그 행의 측정값과 다르다.
 */
function inspectionImage(id: number, kind: "raw" | "result", responses: Responses, images: DemoImages): DemoReply {
  const none: DemoReply = { status: 404, body: { detail: "사진이 없습니다." } };
  const exact = responses[`api /inspection/${id}/images/${kind}`] as { __file?: string } | undefined;
  if (exact?.__file) return { status: 200, file: exact.__file };
  const row = recordedInspections(responses).find((r) => r.id === id);
  if (!row) return none;
  const length = row.inspection_stage === "CUT_LENGTH";
  if (!length && kind === "result") return none;
  const pair = length && row.final_verdict === "NG" ? images.length_ng : images.length_ok;
  const file = pair?.[kind];
  return file ? { status: 200, file } : none;
}

/** 라벨링 대기열 — 기록된 행에서 재확인 대상 → NG → 최근 양품 순(서버와 같은 순서). */
function labelQueue(q: URLSearchParams, responses: Responses): Row[] {
  const limit = Number(q.get("limit") ?? 30);
  const item = q.get("item_code");
  // 예시 사진이 길이 검사뿐이라 길이 검사 행만 올린다(표면 행은 보여 줄 판정 그림이 없다).
  const rows = recordedInspections(responses).filter(
    (r) => r.inspection_stage === "CUT_LENGTH" && (!item || r.item_code === item),
  );
  const rank = (r: Row) => (r.review_flag ? 0 : r.final_verdict === "NG" ? 1 : 2);
  return rows
    .map((r, i) => ({ r, i }))
    .sort((a, b) => rank(a.r) - rank(b.r) || a.i - b.i)
    .slice(0, Math.min(limit, LABEL_QUEUE_MAX))
    .map(({ r }) => ({
      inspection_id: r.id,
      lot: r.lot,
      item_code: r.item_code,
      inspected_at: r.inspected_at,
      final_verdict: r.final_verdict,
      defect_codes: r.defect_codes ?? [],
      review_flag: !!r.review_flag,
      meas_length_mm: r.meas_length_mm ?? null,
      has_result_image: true,
      has_raw_image: true,
      cam_id: r.cam_id,
      inspection_stage: r.inspection_stage,
      tube_index: 0,
      frame_total: 1,
      tube_bbox: null,
      training: false,
    }));
}
/** 데모 라벨링 대기열에 올릴 예시 건수. */
export const LABEL_QUEUE_MAX = 12;

/** 작업지시 상세 — 목록의 그 줄을 쓴다(번호만 다른 상세를 그대로 주면 다른 지시가 떴다). */
function workOrderDetail(id: number, responses: Responses): Row | undefined {
  const exact = responses[`mes /work-orders/${id}`] as Row | undefined;
  if (exact) return exact;
  const list = (responses["mes /work-orders"] as Row[] | undefined) ?? [];
  const wo = list.find((w) => w.id === id);
  const tmplKey = Object.keys(responses).find((k) => /^mes \/work-orders\/\d+$/.test(k));
  const tmpl = tmplKey ? (responses[tmplKey] as { work_order: Row; production: Row }) : undefined;
  if (!wo || !tmpl) return undefined;
  const p = tmpl.production;
  // 집계가 같은 지시끼리만 틀을 빌린다(검사 수·양품·불량이 같아야 단계별 숫자도 같다).
  const same = p.inspected_rows === wo.inspected_rows && p.good_qty === wo.good_qty && p.defect_total === wo.defect_total;
  if (!same) return undefined;
  return { work_order: wo, production: { ...p, first_at: wo.started_at ?? p.first_at, last_at: wo.last_at ?? p.last_at } };
}

/** 그 경로로 기록된 달(YYYY-MM) 목록(오름차순). */
export function recordedPeriods(svc: "api" | "mes", path: string, responses: Responses): string[] {
  const out = new Set<string>();
  for (const k of Object.keys(responses)) {
    const [p, qs = ""] = k.split("?");
    const period = new URLSearchParams(qs).get("period");
    if (p === `${svc} ${path}` && period) out.add(period);
  }
  return [...out].sort();
}

/** 기록에서 가장 늦은 달 — 그 뒤의 달에 화면을 열면 이 달을 먼저 보여 준다. */
export function latestPeriod(responses: Responses): string | null {
  const all = recordedPeriods("api", "/kpi/summary", responses);
  return all.length ? all[all.length - 1] : null;
}

const SKIP_FILTER = new Set(["limit", "offset", "period", "date_from", "date_to"]);

/**
 * 목록 조건 — 같은 경로의 기록을 쿼리로 거른다(status=DONE, item_type=FG, item_code=…).
 * 줄에 그 이름의 값이 있을 때만 거른다. 쉼표는 '이 중 하나'.
 */
export function filterList(found: unknown, q: URLSearchParams): unknown {
  if (!Array.isArray(found)) return found;
  let rows = found as Row[];
  for (const [k, v] of q) {
    if (SKIP_FILTER.has(k) || v === "") continue;
    if (!rows.some((r) => r && typeof r === "object" && k in r)) continue;
    const want = v.split(",");
    rows = rows.filter((r) => want.includes(String(r[k])));
  }
  const limit = Number(q.get("limit"));
  return Number.isInteger(limit) && limit > 0 ? rows.slice(0, limit) : rows;
}

/** 요청 하나에 대한 답. 기록·계산 어디에도 없으면 404. */
export function demoReply(
  svc: "api" | "mes",
  method: string,
  pathWithQuery: string,
  responses: Responses = FX.responses,
  offsetMs = 0,
  images: DemoImages = FX.images ?? {},
): DemoReply {
  const [path, qs = ""] = pathWithQuery.split("?");
  const q = new URLSearchParams(qs);

  if (method !== "GET") {
    // 새 버전 확인은 아무것도 바꾸지 않는다(POST 지만 조회) — 최신이라고 답한다.
    if (svc === "api" && method === "POST" && path === "/system/update/check") {
      const cur = (responses["api /system/update"] as { current?: Row } | undefined)?.current;
      return {
        status: 200,
        body: { reachable: true, behind: 0, latest_date: cur?.date ?? null, latest_subject: cur?.subject ?? null, error: null },
      };
    }
    return { status: 403, body: { detail: "저장·수정은 되지 않습니다." } };
  }

  if (svc === "api") {
    if (path === "/inspection") return { status: 200, body: listInspections(q, responses, offsetMs) };
    if (path === "/inspection/lot-summary") return { status: 200, body: lotSummary(q.get("lot") ?? "", responses) };
    const img = /^\/inspection\/(\d+)\/images\/(raw|result)$/.exec(path);
    if (img) return inspectionImage(Number(img[1]), img[2] as "raw" | "result", responses, images);
    if (path === "/labels/queue") return { status: 200, body: labelQueue(q, responses) };
    if (path === "/labels/progress") {
      const rec = (responses["api /labels/progress"] as Row | undefined) ?? {};
      return { status: 200, body: { ...rec, unlabeled_total: labelQueue(new URLSearchParams(), responses).length } };
    }
    if (path === "/kpi/report") {
      return { status: 404, body: { detail: "이 화면에서는 파일을 만들 수 없습니다 — 검사기에 연결된 대시보드에서 내려받으세요." } };
    }
  } else {
    const wo = /^\/work-orders\/(\d+)$/.exec(path);
    if (wo) {
      const body = workOrderDetail(Number(wo[1]), responses);
      return body ? { status: 200, body } : { status: 404, body: { detail: "작업지시가 없습니다." } };
    }
    // 전용 라우팅이 없는 품목(공통 '*' 포함)은 서버가 공정 목록 순서를 그대로 준다(source=processes).
    const routing = /^\/routings\/([^/]+)$/.exec(path);
    if (routing && !(`mes ${path}` in responses)) {
      const common = Object.entries(responses).find(
        ([k, v]) => k.startsWith("mes /routings/") && (v as Row | null)?.source === "processes",
      )?.[1] as Row | undefined;
      if (common) return { status: 200, body: { ...common, item_code: decodeURIComponent(routing[1]) } };
    }
    // 설비 상태 이력: 예시 설비는 상태를 기록한 적이 없다(state=null) — 빈 이력이 맞는 답이다.
    const ev = /^\/equipment\/([^/]+)\/events$/.exec(path);
    if (ev && !(`mes ${path}` in responses)) {
      const eq = ((responses["mes /equipment"] as Row[] | undefined) ?? []).find(
        (e) => e.code === decodeURIComponent(ev[1]),
      );
      if (eq && eq.state == null) return { status: 200, body: [] };
    }
    const sub = /^\/work-orders\/(\d+)\/(operations|materials)$/.exec(path);
    if (sub && !(`mes ${path}` in responses)) {
      // 공정·자재는 품목 라우팅에서 나와 지시마다 모양이 같다 — 번호만 그 지시로 바꾼다.
      const id = Number(sub[1]);
      const found = findFixture("mes", path, responses);
      const fix = (o: Row): Row => ("wo_id" in o ? { ...o, wo_id: id } : o);
      if (Array.isArray(found)) return { status: 200, body: (found as Row[]).map(fix) };
      if (found && typeof found === "object") return { status: 200, body: fix(found as Row) };
    }
  }

  const exact = `${svc} ${pathWithQuery}`;
  if (exact in responses) return fromFixture(responses[exact]);

  // 달(period)로 나뉜 자료: 그 달이 기록에 없으면 다른 달 숫자를 그 달 이름으로 보여 주지 않는다.
  const period = q.get("period");
  if (period) {
    const have = recordedPeriods(svc, path, responses);
    if (have.length > 0 && !have.includes(period)) {
      return { status: 404, body: { detail: `이 달에는 자료가 없습니다 (자료가 있는 달: ${have.join(", ")}).` } };
    }
  }
  // 통계는 전체 집계만 기록돼 있다 — 조건을 걸었는데 전체 숫자를 그대로 주면 틀린 답이다.
  if (svc === "api" && path === "/inspection/stats" && [...q.values()].some((v) => v !== "")) {
    return { status: 404, body: { detail: "조건별 집계 자료가 없습니다 — 조건을 비우면 전체 집계가 보입니다." } };
  }
  const found = findFixture(svc, pathWithQuery, responses);
  if (found === undefined) return { status: 404, body: { detail: "데이터가 없습니다." } };
  return fromFixture(filterList(found, q));
}

function fromFixture(found: unknown): DemoReply {
  if (found && typeof found === "object" && "__file" in (found as Row)) {
    return { status: 200, file: (found as { __file: string }).__file };
  }
  return { status: 200, body: found };
}

/**
 * 자동 업데이트의 실행 시각(초)을 '오늘 새벽 03:30'(그 시각 전이면 어제)으로 맞춘다.
 * 다른 시각처럼 밀면 "매일 03:30 경" 이라는 안내와 어긋난 시각이 찍힌다.
 */
export function pinAutoRun(body: unknown, now: number): unknown {
  const auto = (body as { auto?: Row | null } | null)?.auto;
  if (!auto || typeof auto.last_run_at !== "number") return body;
  const d = new Date(now);
  d.setHours(3, 30, 20, 0);
  if (d.getTime() > now) d.setDate(d.getDate() - 1);
  const run = Math.floor(d.getTime() / 1000);
  const day = 86_400;
  const applied = typeof auto.last_applied_at === "number" ? run - 2 * day + 75 : auto.last_applied_at;
  return { ...(body as Row), auto: { ...auto, last_run_at: run, last_applied_at: applied } };
}

/**
 * '지금'에 묶인 값 — 기록 시점의 값을 그대로 두면 화면을 여는 때와 어긋난다.
 * - MES 자동 가져오기의 마지막 실행: 동작 중이므로 방금(1.5초 전).
 * - 모니터의 '최근 1시간 / 오늘' 검사 수: 기록된 행을 지금 기준으로 다시 센다.
 * 반환값은 shiftTimes 로 밀기 **전** 값이다(밀린 뒤에 의도한 시각이 되게 offset 을 뺀다).
 */
export function pinLive(
  svc: "api" | "mes",
  path: string,
  body: unknown,
  now: number,
  offsetMs: number,
  responses: Responses,
): unknown {
  if (!body || typeof body !== "object") return body;
  if (svc === "mes" && path === "/intake/status" && (body as Row).poller_running) {
    return { ...(body as Row), last_poll_at: new Date(now - 1500 - offsetMs).toISOString() };
  }
  if (svc === "api" && path === "/system/status" && (body as Row).inspection) {
    const midnight = new Date(now);
    midnight.setHours(0, 0, 0, 0);
    const count = (since: number) => {
      const rs = recordedInspections(responses).filter((r) => {
        const t = timeOf(r.inspected_at) + offsetMs;
        return t >= since && t <= now;
      });
      const ng = rs.filter((r) => r.final_verdict === "NG").length;
      return { total: rs.length, ng, ng_rate_pct: rs.length ? Math.round((ng / rs.length) * 10_000) / 100 : 0 };
    };
    const insp = (body as { inspection: Row }).inspection;
    return {
      ...(body as Row),
      inspection: { ...insp, last_hour: count(now - 3_600_000), today: count(midnight.getTime()) },
    };
  }
  return body;
}

const json = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export function installDemo(): void {
  const real = window.fetch.bind(window);
  const offset = demoOffset(Date.now(), FX.recorded_at, FX.responses);
  // 기록이 끝난 달 뒤에 열면(다음 달·내년) 자료가 있는 마지막 달을 먼저 보여 준다.
  const last = latestPeriod(FX.responses);
  if (last && currentPeriod() > last) setDefaultPeriod(last);

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const hit = classify(url);
    if (!hit) return real(input, init);
    const method = (init?.method ?? (typeof input === "object" && "method" in input ? input.method : "GET")).toUpperCase();
    const reply = demoReply(hit.svc, method, hit.path, FX.responses, offset);
    if (reply.file) return real(reply.file);
    if (reply.status !== 200) return json(reply.status, reply.body);
    const now = Date.now();
    const path = hit.path.split("?")[0];
    const body =
      hit.svc === "api" && path === "/system/update"
        ? pinAutoRun(reply.body, now)
        : pinLive(hit.svc, path, reply.body, now, offset, FX.responses);
    return new Response(shiftTimes(JSON.stringify(body), offset), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  // 로그인 없이 전 메뉴를 본다. 로그아웃돼도(401 처리 등) 다시 채운다.
  const login = (): void =>
    useAuthStore.getState().setAuth({ token: "demo", username: "관리자", role: "admin" as Role });
  login();
  useAuthStore.subscribe((s) => {
    if (!s.token) login();
  });
}
