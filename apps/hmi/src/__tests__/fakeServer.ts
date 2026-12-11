/**
 * 시험용 가짜 검사 서버 — fetch 를 대신한다.
 *
 * GET /inspection 은 실제 서버(services/api/routers/inspection.py list_inspections)와 같은
 * 규칙으로 거른다: lot·verdict·cam_id 일치, from 이상, 검사 시각 최신순, limit/offset.
 * PATCH /inspection/{id}/review 는 manual_verdict·review_flag 를 고쳐 그 행을 돌려준다.
 */
import { vi } from "vitest";
import type { InspectionResult } from "@aivis/shared-types";

export interface FakeServer {
  rows: InspectionResult[];
  /** GET /master/active 응답(null = 오더 없음). */
  active: Record<string, unknown> | null;
  /** true 면 모든 요청이 망 오류로 실패한다(서버 꺼짐). */
  down: boolean;
  /** "METHOD /path?query" 기록. */
  calls: string[];
  /** 요청별 Authorization 헤더. */
  auth: Array<string | undefined>;
  /** PATCH 본문 기록. */
  patches: Array<{ id: number; body: Record<string, unknown> }>;
  /** 목록 조회(GET /inspection)만 추린다. */
  listCalls: () => URLSearchParams[];
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

export function installFakeServer(init: Partial<Pick<FakeServer, "rows" | "active" | "down">> = {}): FakeServer {
  const srv: FakeServer = {
    rows: init.rows ?? [],
    active: init.active ?? null,
    down: init.down ?? false,
    calls: [],
    auth: [],
    patches: [],
    listCalls: () =>
      srv.calls
        .filter((c) => c.startsWith("GET /inspection?") || c === "GET /inspection")
        .map((c) => new URLSearchParams(c.split("?")[1] ?? "")),
  };
  const impl = async (input: RequestInfo | URL, req?: RequestInit) => {
    const url = new URL(String(input), "http://localhost:8000");
    const method = req?.method ?? "GET";
    srv.calls.push(`${method} ${url.pathname}${url.search}`);
    srv.auth.push((req?.headers as Record<string, string> | undefined)?.Authorization);
    if (srv.down) throw new TypeError("Failed to fetch");
    if (url.pathname.includes("/images/")) {
      return new Response(new Blob([]), {
        status: 200,
        headers: { "Content-Type": "image/jpeg" },
      });
    }
    if (url.pathname === "/master/active") return json(srv.active);
    if (url.pathname === "/inspection" && method === "GET") {
      const q = url.searchParams;
      const from = q.get("from") ? Date.parse(q.get("from") as string) : -Infinity;
      const limit = Number(q.get("limit") ?? 200);
      const offset = Number(q.get("offset") ?? 0);
      const hit = srv.rows
        .filter(
          (r) =>
            (!q.get("lot") || r.lot === q.get("lot")) &&
            (!q.get("verdict") || r.final_verdict === q.get("verdict")) &&
            (!q.get("cam_id") || r.cam_id === q.get("cam_id")) &&
            Date.parse(r.inspected_at) >= from,
        )
        .sort((a, b) => Date.parse(b.inspected_at) - Date.parse(a.inspected_at));
      return json(hit.slice(offset, offset + limit));
    }
    const m = url.pathname.match(/^\/inspection\/(\d+)\/review$/);
    if (m && method === "PATCH") {
      const id = Number(m[1]);
      const body = JSON.parse(String(req?.body ?? "{}")) as Record<string, unknown>;
      srv.patches.push({ id, body });
      const i = srv.rows.findIndex((r) => r.id === id);
      if (i < 0) return json({ detail: "검사결과 없음" }, 404);
      const updated = {
        ...srv.rows[i],
        manual_verdict: body.manual_verdict,
        review_flag: Boolean(body.review_flag),
      } as InspectionResult;
      srv.rows[i] = updated;
      return json(updated);
    }
    return json({ detail: "없음" }, 404);
  };
  vi.stubGlobal("fetch", vi.fn(impl));
  return srv;
}
