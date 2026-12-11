/**
 * 전역 실시간 상태 (Zustand). CLAUDE.md §5 M6(알람), M10(작업자 UI).
 *
 * - WS /ws/live 로 들어온 검사결과를 최신순 목록으로 유지(마지막 상태 보존).
 * - 연결 상태(끊김/재연결) 인디케이터용 상태.
 * - 연속 NG 카운트 → 임계 초과 시 관리자 확인 요청 알람(M6 "연속 NG 발생 알림").
 * - 검사·불량 집계와 미확인 불량 목록 — 목록(feed)과 따로 둔다(lib/tally). 새로고침·
 *   재연결 때 서버에서 다시 읽어 채우고(mergeRows), 같은 검사는 한 번만 센다.
 *
 * 도메인 타입은 @aivis/shared-types 재사용(신규 정의 금지).
 */
import { create } from "zustand";
import type { DefectCode, InspectionResult } from "@aivis/shared-types";
import { Verdict, MAX_EXPECTED_COUNT } from "@aivis/shared-types";
import type { AlarmEvent, StatusData } from "@/types/ws";
import {
  NO_SCOPE,
  ZERO_TALLY,
  applyBits,
  bitsReviewed,
  inScope,
  isMiss,
  isPendingNg,
  rowBits,
  rowKey,
  rowTimeMs,
  type RowKey,
  type Scope,
  type Tally,
} from "@/lib/tally";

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
export const MAX_FEED = RECENT_BATCHES * MAX_EXPECTED_COUNT;

/** 미확인 불량 목록 보존 최대 건수. 불량은 드물어 평소 한 자릿수다 — 폭주 때의 안전판. */
export const MAX_PENDING = 500;

/**
 * 이전 기록(오늘·이 LOT) 불러오기 상태 — 하단 카운터가 "무엇을 센 숫자인지" 말하는 데 쓴다.
 * idle = 아직 시도 전, loading = 읽는 중, ready = 채웠다, failed = 못 읽었다(화면을 켠 뒤부터 센 수).
 */
export type RestoreState = "idle" | "loading" | "ready" | "failed";

/** 최신이 앞. 시각이 같으면(같은 판의 튜브들) 원래 순서를 지킨다. 시각을 못 읽는 행은 뒤로. */
function byNewest(a: InspectionResult, b: InspectionResult): number {
  const ta = rowTimeMs(a);
  const tb = rowTimeMs(b);
  if (ta === tb) return 0;
  if (!Number.isFinite(ta)) return 1;
  if (!Number.isFinite(tb)) return -1;
  return tb - ta;
}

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

  /** 집계 범위(오늘 0시 KST 이후 + 현재 LOT). 정해지기 전에는 가리지 않는다. */
  scope: Scope;
  /** 범위 안의 검사·불량 집계. 목록(feed)이 잘려도 줄지 않는다. */
  tally: Tally;
  /**
   * 원장 — 행마다 어떻게 셌는지(lib/tally rowBits). 같은 검사를 두 번 세지 않기 위한 것.
   * 화면이 그리는 값이 아니라서 **제자리에서 고친다**(하루 수만 건을 매번 복사하지 않는다).
   */
  ledger: Map<RowKey, number>;
  /** 아직 재확인하지 않은 불량(범위 안, 최신이 앞). 목록(feed)에서 밀려나도 남는다. */
  pending: InspectionResult[];
  /** 이전 기록 불러오기 상태. */
  restore: RestoreState;
  /** 하루치가 너무 많아 다 읽지 못했다 — 집계가 실제보다 적다(숫자 뒤에 + 를 붙인다). */
  restorePartial: boolean;
  /**
   * 이 화면에서 입력한 미검의 불량 유형(검사 id → 유형). **화면에만 남는다** —
   * 재확인 API(PATCH /inspection/{id}/review)에 유형을 실을 자리가 없다.
   */
  missCodes: Record<number, DefectCode[]>;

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
  /**
   * 재확인(review) 응답으로 갱신된 행을 목록·집계·미확인 목록에 반영.
   * missCodes: 미검으로 입력했을 때 작업자가 고른 불량 유형(화면 표시용).
   */
  applyReview: (updated: InspectionResult, missCodes?: DefectCode[]) => void;
  /** 소리 토글. */
  toggleSound: () => void;
  /**
   * 집계 범위를 정한다. 바뀌면 집계·원장·미확인 목록을 비우고 화면에 남은 목록에서
   * 다시 센다(나머지는 mergeRows 가 채운다). 같으면 아무것도 하지 않는다.
   */
  setScope: (scope: Scope) => void;
  /**
   * 서버에서 다시 읽은 행을 합친다(새로고침·재연결). 순서·중복에 상관없이 여러 번 불러도
   * 결과가 같다 — 이미 아는 검사(같은 id)는 다시 세지 않고 내용만 새것으로 바꾼다.
   */
  mergeRows: (rows: InspectionResult[]) => void;
  /** 이전 기록 불러오기 상태 갱신. */
  setRestore: (state: RestoreState, partial?: boolean) => void;
  /**
   * 미확인 불량이 남아 있는데 알람 줄이 비어 있으면 가장 최근 것으로 되살린다
   * (새로고침으로 알람이 사라졌을 때). 소리는 내지 않는다.
   */
  restoreAlarm: () => void;
}

/** 미확인 목록 정리 — 최신이 앞, 상한까지만. */
function sortedPending(map: Map<RowKey, InspectionResult>): InspectionResult[] {
  return [...map.values()].sort(byNewest).slice(0, MAX_PENDING);
}

function pendingMap(rows: InspectionResult[]): Map<RowKey, InspectionResult> {
  const m = new Map<RowKey, InspectionResult>();
  for (const r of rows) m.set(rowKey(r), r);
  return m;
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
  scope: NO_SCOPE,
  tally: ZERO_TALLY,
  ledger: new Map<RowKey, number>(),
  pending: [],
  restore: "idle",
  restorePartial: false,
  missCodes: {},

  pushInspection: (r) =>
    set((s) => {
      // 같은 검사가 이미 목록에 있으면(서버에서 다시 읽은 직후 WebSocket 으로 또 옴)
      // 한 줄 더 만들지 않고 그 자리의 것을 바꾼다.
      const key = rowKey(r);
      const at =
        r.id === null || r.id === undefined
          ? -1
          : s.feed.findIndex((x) => x.id === r.id);
      const feed =
        at >= 0
          ? s.feed.map((x, i) => (i === at ? r : x))
          : [r, ...s.feed].slice(0, MAX_FEED);
      // 집계 — 원장에 없던 행만 새로 센다(이미 센 행은 차이만 반영).
      const oldBits = s.ledger.get(key) ?? 0;
      const newBits = inScope(s.scope, r) ? rowBits(r) : 0;
      const tally = applyBits(s.tally, oldBits, newBits);
      if (newBits) s.ledger.set(key, newBits);
      else s.ledger.delete(key);
      let pending = s.pending;
      const wasPending = pending.some((p) => rowKey(p) === key);
      const nowPending = newBits !== 0 && isPendingNg(r);
      if (wasPending || nowPending) {
        pending = pending.filter((p) => rowKey(p) !== key);
        if (nowPending) pending = [r, ...pending].sort(byNewest).slice(0, MAX_PENDING);
      }
      const ng = isNg(r);
      const consecutiveNg = ng ? s.consecutiveNg + 1 : 0;
      const consecutiveAlarmActive =
        consecutiveNg >= s.consecutiveThreshold
          ? true
          : ng
            ? s.consecutiveAlarmActive
            : false; // OK 수신 시 연속 알람도 자연 해제
      return { feed, latest: r, consecutiveNg, consecutiveAlarmActive, tally, pending };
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

  applyReview: (updated, codes) =>
    set((s) => {
      const key = rowKey(updated);
      // 이미 센 행만 고쳐 센다 — 재확인이 검사 수를 늘리지는 않는다.
      const oldBits = s.ledger.get(key) ?? 0;
      const newBits = oldBits ? rowBits(updated) : 0;
      const tally = applyBits(s.tally, oldBits, newBits);
      if (newBits) s.ledger.set(key, newBits);
      let pending = s.pending;
      if (pending.some((p) => rowKey(p) === key)) {
        pending = isPendingNg(updated)
          ? pending.map((p) => (rowKey(p) === key ? updated : p))
          : pending.filter((p) => rowKey(p) !== key);
      }
      let missCodes = s.missCodes;
      if (updated.id !== null && updated.id !== undefined) {
        const had = updated.id in missCodes;
        if (isMiss(updated) && codes && codes.length > 0) {
          missCodes = { ...missCodes, [updated.id]: codes };
        } else if (had && !isMiss(updated)) {
          // 미검 입력을 되돌렸다(양품으로) — 적어 둔 유형도 지운다.
          missCodes = { ...missCodes };
          delete missCodes[updated.id];
        }
      }
      return {
        feed: s.feed.map((r) => (r.id === updated.id ? updated : r)),
        latest: s.latest && s.latest.id === updated.id ? updated : s.latest,
        tally,
        pending,
        missCodes,
      };
    }),

  toggleSound: () => set((s) => ({ soundEnabled: !s.soundEnabled })),

  setScope: (scope) =>
    set((s) => {
      if (s.scope.lot === scope.lot && s.scope.sinceMs === scope.sinceMs) return {};
      // 범위가 바뀌었다(오더 교체·자정) — 화면에 남은 목록에서 새 범위의 것만 다시 센다.
      const ledger = new Map<RowKey, number>();
      const pend = new Map<RowKey, InspectionResult>();
      let tally = ZERO_TALLY;
      for (const r of s.feed) {
        const key = rowKey(r);
        if (ledger.has(key) || !inScope(scope, r)) continue;
        const bits = rowBits(r);
        ledger.set(key, bits);
        tally = applyBits(tally, 0, bits);
        if (isPendingNg(r)) pend.set(key, r);
      }
      return { scope, ledger, tally, pending: sortedPending(pend) };
    }),

  mergeRows: (rows) =>
    set((s) => {
      if (rows.length === 0) return {};
      const at = new Map<RowKey, number>();
      s.feed.forEach((r, i) => at.set(rowKey(r), i));
      // 목록이 가득 찼으면 그보다 오래된 행은 목록에 넣지 않는다(집계에만 들어간다).
      const oldestMs =
        s.feed.length >= MAX_FEED ? rowTimeMs(s.feed[s.feed.length - 1]) : -Infinity;
      const pend = pendingMap(s.pending);
      const fresh = new Map<RowKey, InspectionResult>();
      let feed = s.feed;
      let tally = s.tally;
      for (const row of rows) {
        const key = rowKey(row);
        const oldBits = s.ledger.get(key) ?? 0;
        // 화면이 방금 저장한 재확인을, 그보다 먼저 떠난 조회 응답이 지우지 않게 한다.
        // (서버에서 재확인 결과가 다시 비는 일은 없다.)
        if (bitsReviewed(oldBits) && !row.manual_verdict) continue;
        const i = at.get(key);
        if (i !== undefined) {
          if (feed === s.feed) feed = [...s.feed];
          feed[i] = row;
        } else if (!(rowTimeMs(row) < oldestMs)) {
          fresh.set(key, row);
        }
        const newBits = inScope(s.scope, row) ? rowBits(row) : 0;
        tally = applyBits(tally, oldBits, newBits);
        if (newBits) s.ledger.set(key, newBits);
        else s.ledger.delete(key);
        if (newBits && isPendingNg(row)) pend.set(key, row);
        else pend.delete(key);
      }
      if (fresh.size > 0) {
        feed = [...feed, ...fresh.values()].sort(byNewest).slice(0, MAX_FEED);
      }
      // 최신 결과: 지금 것(내용이 바뀌었으면 새것으로)과 목록 맨 앞 중 더 나중 것.
      let latest = s.latest;
      if (latest) {
        const lk = rowKey(latest);
        latest = feed.find((r) => rowKey(r) === lk) ?? latest;
      }
      const head = feed[0] ?? null;
      if (head && (!latest || rowTimeMs(head) > rowTimeMs(latest))) latest = head;
      return { feed, latest, tally, pending: sortedPending(pend) };
    }),

  setRestore: (state, partial) =>
    set((s) => ({ restore: state, restorePartial: partial ?? s.restorePartial })),

  restoreAlarm: () =>
    set((s) => {
      const p = s.pending[0];
      if (s.lastAlarm || !p) return {};
      return {
        lastAlarm: {
          kind: "ng",
          id: p.id ?? null,
          lot: p.lot,
          defect_codes: p.defect_codes,
          cam_id: p.cam_id,
          restored: true,
        },
      };
    }),
}));
