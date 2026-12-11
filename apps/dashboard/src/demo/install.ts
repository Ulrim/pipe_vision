/**
 * 데모 모드의 가짜 서버 — window.fetch 를 감싸 예시 데이터(fixtures.json)로 답한다.
 *
 * - 조회(GET): 기록해 둔 응답. 같은 주소가 없으면 같은 경로(쿼리 무시) →
 *   숫자 ID 만 다른 같은 모양의 경로 순으로 찾는다. 없으면 404 + 안내 문구.
 * - 저장·수정(POST/PUT/PATCH/DELETE): 403 + "데모 화면에서는 저장되지 않습니다".
 *   성공한 척하지 않는다.
 * - 시각: 기록 시점과 지금의 차이만큼 ISO 시각을 밀어 '방금 찍힌 것'처럼 보이게 한다
 *   (실시간 현황이 전부 '끊김'으로 나오지 않게). 날짜만 있는 값은 그대로다.
 * - 사진: public/demo/ 의 시뮬레이터 합성 이미지.
 *
 * 예시 데이터는 scripts/aivis-selftest.py 흐름을 시뮬레이터 카메라로 돌려 기록한 것이다.
 * 실제 검사 데이터도, 인수 증빙도 아니다.
 */
import { API_BASE, MES_BASE } from "@/lib/env";
import type { Role } from "@aivis/shared-types";
import { useAuthStore } from "@/store/auth";
import fixtures from "./fixtures.json";

type Fixture = { recorded_at: string; responses: Record<string, unknown> };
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

const json = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export function installDemo(): void {
  const real = window.fetch.bind(window);
  const offset = Date.now() - Date.parse(FX.recorded_at);

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const hit = classify(url);
    if (!hit) return real(input, init);
    const method = (init?.method ?? (typeof input === "object" && "method" in input ? input.method : "GET")).toUpperCase();
    if (method !== "GET") {
      return json(403, { detail: "데모 화면입니다 — 저장·수정은 되지 않습니다." });
    }
    const found = findFixture(hit.svc, hit.path);
    if (found === undefined) {
      return json(404, { detail: "데모 화면에는 이 데이터가 없습니다." });
    }
    if (found && typeof found === "object" && "__file" in (found as Record<string, unknown>)) {
      return real((found as { __file: string }).__file);
    }
    return new Response(shiftTimes(JSON.stringify(found), offset), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  // 로그인 없이 전 메뉴를 본다. 로그아웃돼도(401 처리 등) 다시 채운다.
  const login = (): void =>
    useAuthStore.getState().setAuth({ token: "demo", username: "데모", role: "admin" as Role });
  login();
  useAuthStore.subscribe((s) => {
    if (!s.token) login();
  });
}
