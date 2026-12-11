/**
 * 데모 모드 — 백엔드 없이 내장 데모 데이터로 화면을 보여 준다(2026-12-11, 발표·시연용).
 *
 * 켜지는 조건:
 *  - VITE_DEMO=1 이면 항상, VITE_DEMO=0 이면 끈다.
 *  - 지정이 없으면: API 주소(VITE_API_BASE)가 없는 Vercel 정적 배포(*.vercel.app)일 때.
 *    Vercel 에는 API 가 없으므로 그 배포는 로그인부터 동작할 수 없다 — 그때만 데모로 보여 준다.
 *    실제 운영 배포는 VITE_API_BASE(Render)를 적으므로 데모가 켜지지 않는다.
 *
 * 데이터(fixtures.json)는 실제 API·MES 를 로컬에서 띄워 데모 검사 3,840건과 MES 자료를 넣고
 * 받은 응답 그대로다. 화면 위에 '데모 데이터' 띠를 항상 띄운다 — 실제 검사 결과로 오해하지 않게.
 */
import type { Role } from "@aivis/shared-types";
import { useAuthStore } from "@/store/auth";
import { API_BASE, MES_BASE } from "@/lib/env";

type Json = unknown;
interface Fixtures {
  inspections: Record<string, Json>[];
  api: Record<string, Json>;
  mes: Record<string, Json>;
}

export function isDemo(): boolean {
  const env = import.meta.env as Record<string, string | undefined>;
  if (env.VITE_DEMO === "1") return true;
  if (env.VITE_DEMO === "0") return false;
  if (env.VITE_API_BASE !== undefined) return false;
  return typeof window !== "undefined" && window.location.hostname.endsWith(".vercel.app");
}

const json = (body: Json, status = 200): Response =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function svgImage(id: string, kind: string): Blob {
  const ok = Number(id) % 7 !== 0;
  const tubes = Array.from({ length: 12 }, (_, i) =>
    `<rect x="60" y="${40 + i * 30}" width="680" height="20" rx="10" fill="url(#g)" stroke="${kind === "result" ? (ok ? "#22c55e" : "#ef4444") : "none"}" stroke-width="2"/>`,
  ).join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450">
<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#888"/><stop offset=".45" stop-color="#f4f4f4"/><stop offset="1" stop-color="#666"/></linearGradient></defs>
<rect width="800" height="450" fill="#1b1b1b"/>${tubes}
<text x="20" y="430" fill="#facc15" font-size="16" font-family="sans-serif">데모 이미지 · 검사 #${id} · ${kind === "result" ? "결과" : "원본"}</text></svg>`;
  return new Blob([svg], { type: "image/svg+xml" });
}

function nowify(stations: Json): Json {
  const s = JSON.parse(JSON.stringify(stations)) as { ts: string; stations: Record<string, Json>[] };
  s.ts = new Date().toISOString();
  s.stations = s.stations.map((st, i) => ({
    ...st,
    state: "up",
    last_seen_s: 1 + i,
    proc_time_ms: 96 + i * 7,
    host: { cpu_temp_c: 52 + i * 3, cpu_percent: 38 + i * 5, mem_percent: 41, disk_percent: 33, throttled: false, undervoltage: false },
  }));
  return s;
}

function filterInspections(all: Record<string, Json>[], q: URLSearchParams): Record<string, Json>[] {
  let rows = all;
  const eq = (k: string, f: string = k) => {
    const v = q.get(k);
    if (v) rows = rows.filter((r) => String(r[f] ?? "") === v);
  };
  eq("lot");
  eq("item", "item_code");
  eq("item_code");
  eq("verdict", "final_verdict");
  eq("cam_id");
  eq("stage", "inspection_stage");
  const from = q.get("from");
  const to = q.get("to");
  if (from) rows = rows.filter((r) => String(r.inspected_at) >= from);
  if (to) rows = rows.filter((r) => String(r.inspected_at) <= (to.length <= 10 ? `${to}T23:59:59Z` : to));
  if (q.get("review_flag") === "true") rows = rows.filter((r) => r.review_flag === true);
  const offset = Number(q.get("offset") ?? 0);
  const limit = Number(q.get("limit") ?? 100);
  return rows.slice(offset, offset + limit);
}

function lookup(table: Record<string, Json>, path: string, search: string): Json | undefined {
  if (search && table[path + search] !== undefined) return table[path + search];
  if (table[path] !== undefined) return table[path];
  const keys = Object.keys(table).filter((k) => k.split("?")[0] === path);
  if (keys.length) return table[keys[keys.length - 1]];
  return undefined;
}

export async function installDemo(): Promise<void> {
  const fx = (await import("./fixtures.json")).default as unknown as Fixtures;
  const inspections = fx.inspections;
  useAuthStore.getState().setAuth({ token: "demo-token", username: "데모", role: "admin" as unknown as Role });

  const realFetch = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const abs = new URL(raw, window.location.origin).href;
    const mesRoot = new URL(MES_BASE || "/", window.location.origin).href.replace(/\/$/, "");
    const apiRoot = new URL(API_BASE || "/", window.location.origin).href.replace(/\/$/, "");
    let rest: string;
    let isMes = false;
    if (MES_BASE && abs.startsWith(mesRoot + "/")) {
      isMes = true;
      rest = abs.slice(mesRoot.length);
    } else if (abs.startsWith(apiRoot + "/")) {
      rest = abs.slice(apiRoot.length);
    } else {
      return realFetch(input, init);
    }
    const url = new URL(rest, "http://demo.local");
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.pathname;
    if (path.startsWith("/assets/") || path === "/" || path.endsWith(".svg")) return realFetch(input, init);
    const q = url.searchParams;

    if (path === "/auth/login") return json({ access_token: "demo-token", token_type: "bearer", role: "admin", username: "데모" });

    if (method !== "GET") {
      const m = /^\/inspection\/(\d+)\/review$/.exec(path);
      if (m && init?.body) {
        const row = inspections.find((r) => String(r.id) === m[1]);
        if (row) Object.assign(row, JSON.parse(String(init.body)));
        return json(row ?? {});
      }
      let body: Json = {};
      try {
        body = init?.body ? JSON.parse(String(init.body)) : {};
      } catch {
        /* ignore */
      }
      return json({ ...(body as object), demo: true, status: "ok" });
    }

    if (!isMes) {
      if (path === "/inspection") return json(filterInspections(inspections, q));
      let m = /^\/inspection\/(\d+)$/.exec(path);
      if (m) {
        const row = inspections.find((r) => String(r.id) === m![1]);
        return row ? json(row) : json({ detail: "없음" }, 404);
      }
      m = /^\/inspection\/(\d+)\/images$/.exec(path);
      if (m) return json({ id: Number(m[1]), raw_image_path: `demo/raw/${m[1]}.jpg`, result_image_path: `demo/result/${m[1]}.jpg` });
      m = /^\/inspection\/(\d+)\/images\/(\w+)$/.exec(path);
      if (m) return new Response(svgImage(m[1], m[2]), { headers: { "Content-Type": "image/svg+xml" } });
      if (path === "/system/stations") return json(nowify(fx.api["/system/stations"]));
      if (path.startsWith("/kpi/report") && !path.includes("preview")) {
        return json({ detail: "데모 화면에서는 리포트 파일을 내려받을 수 없습니다." }, 503);
      }
      if (path.startsWith("/system/live")) return json({ detail: "데모: 라이브 뷰 없음" }, 404);
    }
    const hit = lookup(isMes ? fx.mes : fx.api, path, url.search);
    if (hit !== undefined) return json(hit);
    if (isMes) return json([]);
    return json({ detail: "데모 데이터 없음" }, 404);
  };
}
