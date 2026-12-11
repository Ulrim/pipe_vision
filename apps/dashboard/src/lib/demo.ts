/**
 * 데모 모드 — 서버 없이 화면만 보여 준다(2026-12-11).
 *
 * 화면(Vercel)만 올리고 API 서버가 없으면 로그인에서 멈춰 아무것도 볼 수 없다.
 * 데모 모드에서는 로그인을 건너뛰고, 저장소에 넣어 둔 **예시 데이터**
 * (시뮬레이터 카메라로 만든 것 — 실제 검사 데이터가 아니다)를 그대로 보여 준다.
 * 저장·수정은 되지 않고, 화면 위에 '데모 화면' 띠가 항상 붙는다.
 *
 * 켜지는 조건(위에서부터):
 * 1) VITE_DEMO_MODE=true|false 가 명시되면 그대로.
 * 2) 주소에 ?demo=1 (끄기 ?demo=0) — 탭을 닫을 때까지 기억.
 * 3) VITE_API_BASE 를 주지 않았고 주소가 *.vercel.app 이면 켠다
 *    (API 주소 없이 Vercel 에 올린 화면은 어차피 연결할 서버가 없다).
 * 현장 파이(http://<파이IP>:5174)와 API 주소를 준 클라우드 배포에서는 켜지지 않는다.
 */
const KEY = "aivis.dashboard.demo";

export function resolveDemoMode(
  env: { VITE_DEMO_MODE?: string; VITE_API_BASE?: string } = (import.meta.env ?? {}) as Record<string, string | undefined>,
  loc: { hostname: string; search: string } | undefined =
    typeof window !== "undefined" ? window.location : undefined,
  store: Pick<Storage, "getItem" | "setItem" | "removeItem"> | undefined =
    typeof window !== "undefined" ? safeSession() : undefined,
): boolean {
  if (env.VITE_DEMO_MODE === "true") return true;
  if (env.VITE_DEMO_MODE === "false") return false;
  const q = loc ? new URLSearchParams(loc.search).get("demo") : null;
  if (q === "1") store?.setItem(KEY, "1");
  if (q === "0") store?.removeItem(KEY);
  if (q === "1" || (q !== "0" && store?.getItem(KEY) === "1")) return true;
  if (q === "0") return false;
  return env.VITE_API_BASE === undefined && !!loc && loc.hostname.endsWith(".vercel.app");
}

function safeSession(): Storage | undefined {
  try {
    return window.sessionStorage;
  } catch {
    return undefined;
  }
}

export const DEMO_MODE: boolean = resolveDemoMode();
