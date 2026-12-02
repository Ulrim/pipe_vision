/**
 * 런타임 설정 — API/WS 베이스 URL은 env 로 주입(VITE_API_BASE, VITE_WS_URL).
 *
 * VITE_API_BASE 미지정(독립형/현장 기본 빌드) 시에는 빌드 시점이 아니라
 * **접속한 브라우저의 호스트 기준**으로 API(:8000)를 찾는다:
 *   - 파이 LCD 키오스크(localhost:5173) → http://localhost:8000
 *   - 사무실 PC(http://<파이IP>:5173)   → http://<파이IP>:8000
 * "localhost:8000" 을 고정하면 PC 브라우저에서 PC 자신을 가리켜 전부
 * 실패한다(실사용 결함) — 재빌드 없이 어느 호스트에서 열어도 동작해야 한다.
 * 클라우드 배포(다른 출처)는 VITE_API_BASE 를 명시해 이 기본값을 덮는다.
 */

/** 독립형 API 포트(런처 API_PORT 기본과 동일). 다르면 VITE_API_BASE 명시. */
const DEFAULT_API_PORT = 8000;

export function defaultApiBase(
  loc: { protocol: string; hostname: string } | undefined =
    typeof window !== "undefined" ? window.location : undefined,
): string {
  if (loc?.hostname) {
    return `${loc.protocol}//${loc.hostname}:${DEFAULT_API_PORT}`;
  }
  return `http://localhost:${DEFAULT_API_PORT}`; // 테스트/비브라우저 폴백.
}

export const API_BASE: string =
  import.meta.env.VITE_API_BASE?.replace(/\/$/, "") ?? defaultApiBase();

/**
 * WS URL 우선순위: VITE_WS_URL → API_BASE 에서 http(s)→ws(s) 변환 + /ws/live.
 *
 * API_BASE 가 같은 출처 경로(`/api` — Vercel services 한 도메인 배포, `""` — 역프록시)면
 * 접속한 페이지 주소로 절대 주소를 만든다(`wss://<호스트>/api/ws/live`). 상대 주소를
 * 받지 못하는 브라우저(구형 키오스크 Chromium)가 있다.
 */
export function resolveWsUrl(
  base: string = API_BASE,
  explicit: string | undefined = import.meta.env.VITE_WS_URL,
  loc: { protocol: string; host: string } | undefined =
    typeof window !== "undefined" ? window.location : undefined,
): string {
  if (explicit) return explicit;
  if (/^https?:\/\//.test(base)) return `${base.replace(/^http/, "ws")}/ws/live`;
  if (loc?.host) {
    const scheme = loc.protocol === "https:" ? "wss" : "ws";
    return `${scheme}://${loc.host}${base}/ws/live`;
  }
  return `${base}/ws/live`;
}

export const WS_URL: string = resolveWsUrl();

/**
 * WS URL 에 JWT 를 query 로 부착(`?token=<JWT>`).
 * 백엔드 /ws/live?token= 에서 검증(유효해야 accept, 아니면 1008 close).
 * - 토큰은 URL 인코딩.
 * - 이미 query 가 있으면 `&` 로 연결.
 * - 토큰이 비어 있으면 원본 URL 그대로 반환(부착 안 함).
 */
export function withWsToken(baseUrl: string, token: string | null): string {
  if (!token) return baseUrl;
  const sep = baseUrl.includes("?") ? "&" : "?";
  return `${baseUrl}${sep}token=${encodeURIComponent(token)}`;
}

/**
 * 이 화면이 보는 스테이션(카메라) — 2대 구성(2026-10-08).
 *
 * 파이가 2대면 하나의 API 에 두 워커가 붙고 WS 에는 두 스테이션의 결과가
 * 섞여 온다. 길이 스테이션 앞 화면에 크레이트 개수 결과가 번갈아 뜨면
 * 작업자는 어느 판정이 자기 라인 것인지 알 수 없다. 그래서 화면마다 보는
 * 카메라를 고정한다. 우선순위: URL `?cam=PI-CAM1` → `VITE_CAM_ID` → null(전부).
 * URL 을 우선하는 이유: 같은 빌드를 두 파이의 키오스크가 쓰면서 주소만
 * 다르게 적으면 되기 때문이다(재빌드 없음).
 */
export function resolveCamId(
  search: string = typeof window !== "undefined" ? window.location.search : "",
  envCam: string | undefined = import.meta.env.VITE_CAM_ID,
): string | null {
  const fromUrl = new URLSearchParams(search).get("cam");
  const v = (fromUrl ?? envCam ?? "").trim();
  return v ? v : null;
}

export const CAM_ID: string | null = resolveCamId();

/** 독립형 MES 포트(services/mes 기본 — `uvicorn mes_app.main:app --port 8100`). */
const DEFAULT_MES_PORT = 8100;

/**
 * MES API base URL — 대시보드(apps/dashboard/src/lib/env.ts resolveMesBase)와 **같은 규칙**.
 *
 * MES 는 AIVIS API 와 별도 프로세스(services/mes)다. 작업자 화면은 작업지시 목록을
 * 여기서 읽는다(2026-12-02 작업지시 선택).
 * 1) VITE_MES_API_BASE 가 **명시**되면 그대로(후행 / 제거, 빈 문자열도 허용).
 * 2) 미지정 + 포트 80/443/없음(역프록시 배포) → "/mes-api". 프록시에 이 경로가 없으면
 *    SPA 의 index.html 이 돌아오는데, requestMes 가 "MES 서버에 연결할 수 없습니다" 로 바꾼다.
 * 3) 그 외(독립형 파이 :5173 등) → 같은 호스트의 :8100.
 */
export function resolveMesBase(
  raw: string | undefined = import.meta.env?.VITE_MES_API_BASE as string | undefined,
  loc: { protocol: string; hostname: string; port: string } | undefined =
    typeof window !== "undefined" ? window.location : undefined,
): string {
  if (raw !== undefined) return raw.replace(/\/$/, "");
  if (loc?.hostname) {
    if (loc.port === "" || loc.port === "80" || loc.port === "443") {
      return "/mes-api"; // 프록시 배포(80/443) = 역프록시 경로.
    }
    return `${loc.protocol}//${loc.hostname}:${DEFAULT_MES_PORT}`;
  }
  return "/mes-api"; // 비브라우저 폴백 = 역프록시 경로.
}

export const MES_BASE: string = resolveMesBase();
