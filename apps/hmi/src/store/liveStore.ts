/**
 * 전역 실시간 상태 (Zustand). CLAUDE.md §5 M6(알람), M10(작업자 UI).
 *
 * - WS /ws/live 로 들어온 검사결과를 최신순 목록으로 유지(마지막 상태 보존).
 * - 연결 상태(끊김/재연결) 인디케이터용 상태.
 * - 연속 NG 카운트 → 임계 초과 시 관리자 확인 요청 알람(M6 "연속 NG 발생 알림").
 *
 * 도메인 타입은 @aivis/shared-types 재사용(신규 정의 금지).
 */
import { create } from "zustand";
import type { InspectionResult } from "@aivis/shared-types";
import { Verdict, MAX_EXPECTED_COUNT } from "@aivis/shared-types";
import type { AlarmEvent, StatusData } from "@/types/ws";

/** WS 연결 상태(인디케이터). */
export type ConnState = "connecting" | "open" | "reconnecting" | "closed";

/** 하단 이력 줄이 보여주는 최대 배치 수(RecentFeed 의 MAX_TILES 와 같은 값). */
export const RECENT_BATCHES = 18;

/** 연속 NG 임계 — 이 횟수 이상 연속되면 관리자 확인 요청 알람(M6). */
export const CONSECUTIVE_NG_THRESHOLD = 3;

/** 목록 보존 최대 건수(현장 디스플레이 메모리 보호).
 *
 * **건수이지 배치 수가 아니다.** 다발 동시 절단이 상시 공정이라 한 배치가
 * 수십 건이다(부록 A.1). 100 으로 두면 64개짜리 배치에서 1.5 배치밖에 남지
 * 않아, 하단 이력 줄이 최대 18 배치를 보여주도록 만들어 놨어도 1~2칸만 뜬다.
 * 그러면 "불량이 몰리는가" 라는 그 줄의 존재 이유가 사라진다.
 *
 * 그래서 **보여줄 배치 수 × 배치 최대 크기**로 잡는다. 행 하나는 작은 JSON
 * 메타데이터라(이미지는 보관하지 않는다) 이 크기는 파이에서도 감당된다.
 */
const MAX_FEED = RECENT_BATCHES * MAX_EXPECTED_COUNT;

export function isNg(r: Pick<InspectionResult, "final_verdict">): boolean {
  return r.final_verdict === Verdict.NG;
}

export interface LiveState {
  /** 최신 검사결과(맨 앞이 최신). */
  feed: InspectionResult[];
  /** 가장 최근 검사결과(카드 강조). */
  latest: InspectionResult | null;
  /** WS 연결 상태. */
  conn: ConnState;
  /** 재연결 시도 횟수(인디케이터/디버그). */
  reconnectAttempts: number;
  /** 연속 NG 카운트(OK 수신 시 0 리셋). */
  consecutiveNg: number;
  /** 마지막 단건 알람(서버 alarm 이벤트). 미확인 시 배너 표시. */
  lastAlarm: AlarmEvent["data"] | null;
  /** 연속 NG 임계 초과 활성 여부(관리자 확인 시 해제). */
  consecutiveAlarmActive: boolean;
  /** 연속 NG 임계. 기본값으로 시작하고, 서버가 알려 주면(consecutive_ng 알람) 그 값을 따른다. */
  consecutiveThreshold: number;
  /** 알람 소리 사용 토글. */
  soundEnabled: boolean;
  /** 워커 라이브니스 하트비트(검사 0건이어도 수신). null=아직 미수신. */
  status: StatusData | null;
  /** status 마지막 수신 시각(Date.now()). 신선도(무신호) 판정용. */
  statusAt: number | null;

  /** WS inspection 이벤트 수신. */
  pushInspection: (r: InspectionResult) => void;
  /** WS alarm 이벤트 수신(서버 NG 단건). */
  pushAlarm: (a: AlarmEvent["data"]) => void;
  /** WS status 이벤트 수신(워커 하트비트). status/statusAt 갱신. */
  pushStatus: (data: StatusData) => void;
  /** 연결 상태 갱신. */
  setConn: (conn: ConnState, attempts?: number) => void;
  /** 단건 알람 배너 닫기(작업자 확인). */
  dismissAlarm: () => void;
  /** 연속 NG 알람 해제(관리자 확인). */
  acknowledgeConsecutive: () => void;
  /** 재확인(review) 응답으로 갱신된 행을 목록에 반영. */
  applyReview: (updated: InspectionResult) => void;
  /** 소리 토글. */
  toggleSound: () => void;
  /** 초기 적재(REST 조회 결과). 최신순 가정. */
  hydrate: (rows: InspectionResult[]) => void;
}

export const useLiveStore = create<LiveState>((set) => ({
  feed: [],
  latest: null,
  conn: "connecting",
  reconnectAttempts: 0,
  consecutiveNg: 0,
  lastAlarm: null,
  consecutiveAlarmActive: false,
  consecutiveThreshold: CONSECUTIVE_NG_THRESHOLD,
  soundEnabled: true,
  status: null,
  statusAt: null,

  pushInspection: (r) =>
    set((s) => {
      const feed = [r, ...s.feed].slice(0, MAX_FEED);
      const ng = isNg(r);
      const consecutiveNg = ng ? s.consecutiveNg + 1 : 0;
      const consecutiveAlarmActive =
        consecutiveNg >= s.consecutiveThreshold
          ? true
          : ng
            ? s.consecutiveAlarmActive
            : false; // OK 수신 시 연속 알람도 자연 해제
      return { feed, latest: r, consecutiveNg, consecutiveAlarmActive };
    }),

  pushAlarm: (a) =>
    set((s) => {
      // 서버의 연속 NG 알람은 '미확인 NG' 가 아니다. 종전에는 이것도 lastAlarm 에 덮어써서
      // 직전 단건 알람의 불량유형이 사라졌다(이 알람에는 id·lot·defect_codes 가 없다).
      //
      // 여기서는 **서버 설정 임계(AIVIS_CONSEC_NG_THRESHOLD)만 배운다** — 화면은 그 값을
      // 달리 알 길이 없어 기본 3 으로 세고 있었다. 몇 건째인지는 화면이 센 수를 그대로
      // 쓴다: 서버의 수는 [관리자 확인] 뒤에도 이어지므로 그대로 따르면 확인을 눌러도
      // 다음 불량마다 알람이 되살아난다.
      if (a.kind === "consecutive_ng") {
        const threshold =
          typeof a.threshold === "number" && a.threshold >= 1
            ? a.threshold
            : s.consecutiveThreshold;
        return {
          consecutiveThreshold: threshold,
          consecutiveAlarmActive:
            s.consecutiveAlarmActive || s.consecutiveNg >= threshold,
        };
      }
      return { lastAlarm: a };
    }),

  pushStatus: (data) => set({ status: data, statusAt: Date.now() }),

  setConn: (conn, attempts) =>
    set((s) => ({
      conn,
      reconnectAttempts:
        attempts ?? (conn === "open" ? 0 : s.reconnectAttempts),
    })),

  dismissAlarm: () => set({ lastAlarm: null }),

  acknowledgeConsecutive: () =>
    set({ consecutiveAlarmActive: false, consecutiveNg: 0 }),

  applyReview: (updated) =>
    set((s) => ({
      feed: s.feed.map((r) => (r.id === updated.id ? updated : r)),
      latest:
        s.latest && s.latest.id === updated.id ? updated : s.latest,
    })),

  toggleSound: () => set((s) => ({ soundEnabled: !s.soundEnabled })),

  hydrate: (rows) =>
    set(() => ({
      feed: rows.slice(0, MAX_FEED),
      latest: rows[0] ?? null,
    })),
}));
