/**
 * 검사기·연결 상태 한 줄 요약 — 상단바 배지와 본문 경고 띠가 같이 쓴다 (M6/M10).
 *
 * 우선순위(위가 먼저): 연결 끊김 → 아직 신호 없음 → 검사기 응답 없음 → 카메라 오류 →
 * 제품 대기 → 제품 못 찾음 → 검사 중.
 *
 * 문구는 작업자의 말로 쓴다. 종전 "워커 응답 없음"·"취득 오류"·"미검출" 은 개발자의
 * 말이었다 — 현장에서 '워커' 는 사람이고, '취득' 은 무엇을 가리키는지 알 수 없다.
 */
import { useEffect, useState } from "react";
import { useLiveStore } from "@/store/liveStore";

/** 이 시간(ms) 넘게 하트비트가 없으면 검사기가 멈춘 것으로 본다. */
export const STALE_MS = 6000;

export type HealthKind =
  | "connecting"
  | "disconnected"
  | "idle"
  | "stale"
  | "error"
  | "waiting"
  | "nodetect"
  | "ok";

export type HealthTone = "ok" | "warn" | "bad" | "idle";
export type HealthMark = "check" | "cross" | "warn" | "dot";

export interface LiveHealth {
  kind: HealthKind;
  mark: HealthMark;
  /** 상단바 배지 문구(짧게). */
  text: string;
  tone: HealthTone;
  /**
   * 화면의 판정이 **지금 것이 아닐 수 있다** — 새 결과가 들어올 길이 막혔다.
   * 본문에 경고 띠를 띄우고 마지막 판정을 흐리게 한다.
   */
  frozen: boolean;
}

const TABLE: Record<HealthKind, Omit<LiveHealth, "kind">> = {
  connecting: { mark: "dot", text: "연결 중", tone: "idle", frozen: false },
  disconnected: { mark: "cross", text: "연결 끊김", tone: "bad", frozen: true },
  idle: { mark: "dot", text: "대기 중", tone: "idle", frozen: false },
  stale: { mark: "warn", text: "검사기 응답 없음", tone: "bad", frozen: true },
  error: { mark: "warn", text: "카메라 오류", tone: "bad", frozen: true },
  waiting: { mark: "dot", text: "제품 대기", tone: "idle", frozen: false },
  nodetect: { mark: "warn", text: "제품 못 찾음", tone: "warn", frozen: false },
  ok: { mark: "check", text: "검사 중", tone: "ok", frozen: false },
};

export function useLiveHealth(): LiveHealth {
  const conn = useLiveStore((s) => s.conn);
  const status = useLiveStore((s) => s.status);
  const statusAt = useLiveStore((s) => s.statusAt);

  // 무신호 전환을 감지하되 **매초 리렌더하지 않는다**: 정확히 만료 시점
  // 한 번만 깨운다. 이 화면은 파이에서 24시간 켜져 있어서, 1초마다 헤더를
  // 다시 그리면 종일 헛된 렌더가 쌓인다(약한 CPU 에서 특히 아깝다).
  const [staleAt, setStaleAt] = useState<number | null>(null);
  useEffect(() => {
    setStaleAt(null);
    if (statusAt == null) return;
    const remain = statusAt + STALE_MS - Date.now();
    if (remain <= 0) {
      setStaleAt(statusAt);
      return;
    }
    const id = setTimeout(() => setStaleAt(statusAt), remain);
    return () => clearTimeout(id);
  }, [statusAt]);

  let kind: HealthKind;
  // 처음 붙는 중(connecting)은 '끊김' 이 아니다 — 화면을 켜자마자 빨간 배지가 번쩍이면
  // 매번 고장처럼 보인다. 한 번이라도 실패하면 reconnecting 이 되고 그때부터 끊김이다.
  if (conn === "connecting") kind = "connecting";
  else if (conn !== "open") kind = "disconnected";
  else if (statusAt == null) kind = "idle";
  else if (staleAt === statusAt) kind = "stale";
  else if (status?.error) kind = "error";
  // 근접센서·영상 트리거: 제품이 안 와서 안 찍은 것 — 이상이 아니다(무채색).
  else if (status?.waiting) kind = "waiting";
  else if (status && status.detected === 0) kind = "nodetect";
  else kind = "ok";

  return { kind, ...TABLE[kind] };
}
