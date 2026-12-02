import { describe, expect, it } from "vitest";
import {
  defaultApiBase,
  resolveCamId,
  resolveMesBase,
  resolveWsUrl,
  withWsToken,
} from "@/lib/config";

describe("defaultApiBase (실사용: 접속 호스트 기준 API 결정)", () => {
  it("파이 LCD(localhost) → localhost:8000", () => {
    expect(defaultApiBase({ protocol: "http:", hostname: "localhost" })).toBe(
      "http://localhost:8000",
    );
  });

  it("사무실 PC(파이 IP 접속) → 같은 IP 의 :8000 (localhost 고정 금지 회귀)", () => {
    expect(
      defaultApiBase({ protocol: "http:", hostname: "192.168.0.42" }),
    ).toBe("http://192.168.0.42:8000");
  });

  it("비브라우저 환경 폴백 → localhost:8000", () => {
    expect(defaultApiBase(undefined)).toBe("http://localhost:8000");
  });
});

describe("withWsToken", () => {
  it("토큰을 query 로 부착", () => {
    expect(withWsToken("ws://h:8000/ws/live", "T")).toBe(
      "ws://h:8000/ws/live?token=T",
    );
  });
});

describe("resolveCamId (2대 구성: 이 화면이 보는 카메라)", () => {
  it("URL ?cam= 이 최우선 — 같은 빌드를 두 파이가 주소만 다르게 쓴다", () => {
    expect(resolveCamId("?cam=PI-CAM2", "PI-CAM1")).toBe("PI-CAM2");
  });
  it("URL 에 없으면 VITE_CAM_ID", () => {
    expect(resolveCamId("", "PI-CAM1")).toBe("PI-CAM1");
    expect(resolveCamId("?x=1", "PI-CAM1")).toBe("PI-CAM1");
  });
  it("둘 다 없으면 null — 전부 받는다(단일 구성·사무실 전체 보기)", () => {
    expect(resolveCamId("", undefined)).toBeNull();
    expect(resolveCamId("?cam=", "")).toBeNull();
    expect(resolveCamId("?cam=%20", undefined)).toBeNull();
  });
});


describe("resolveWsUrl — 한 도메인 배포(/api)·역프록시(\"\")도 절대 주소로", () => {
  const https = { protocol: "https:", host: "aivis.example.com" };
  it("절대 API 주소 → http(s)→ws(s)", () => {
    expect(resolveWsUrl("https://api.x.com", undefined, https)).toBe("wss://api.x.com/ws/live");
    expect(resolveWsUrl("http://192.168.0.42:8000", undefined, https)).toBe(
      "ws://192.168.0.42:8000/ws/live",
    );
  });
  it("같은 출처 경로 → 페이지 주소 기준 절대 주소", () => {
    expect(resolveWsUrl("/api", undefined, https)).toBe("wss://aivis.example.com/api/ws/live");
    expect(resolveWsUrl("", undefined, { protocol: "http:", host: "pi:8080" })).toBe(
      "ws://pi:8080/ws/live",
    );
  });
  it("VITE_WS_URL 이 있으면 그대로", () => {
    expect(resolveWsUrl("/api", "wss://ws.x.com/live", https)).toBe("wss://ws.x.com/live");
  });
});

describe("resolveMesBase — 대시보드와 같은 규칙(MES 는 다른 서버)", () => {
  const pi = { protocol: "http:", hostname: "192.168.0.42", port: "5173" };
  it("VITE_MES_API_BASE 가 있으면 그대로(끝의 / 제거)", () => {
    expect(resolveMesBase("https://mes.example.com/", pi)).toBe("https://mes.example.com");
  });
  it("빈 문자열도 명시로 본다(같은 출처 루트)", () => {
    expect(resolveMesBase("", pi)).toBe("");
  });
  it("독립형(파이 :5173) → 같은 호스트의 :8100", () => {
    expect(resolveMesBase(undefined, pi)).toBe("http://192.168.0.42:8100");
    expect(
      resolveMesBase(undefined, { protocol: "http:", hostname: "localhost", port: "5173" }),
    ).toBe("http://localhost:8100");
  });
  it("80/443/포트 없음(역프록시 배포) → /mes-api", () => {
    for (const port of ["", "80", "443"]) {
      expect(
        resolveMesBase(undefined, { protocol: "https:", hostname: "aivis.example.com", port }),
      ).toBe("/mes-api");
    }
  });
});
