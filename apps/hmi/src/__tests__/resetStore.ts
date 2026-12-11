/** 시험용 — 실시간 스토어를 처음 상태로(집계·원장·미확인 목록 포함). */
import { useLiveStore, CONSECUTIVE_NG_THRESHOLD } from "@/store/liveStore";
import { NO_SCOPE, ZERO_TALLY } from "@/lib/tally";

export function resetLiveStore(): void {
  useLiveStore.setState({
    feed: [],
    latest: null,
    conn: "connecting",
    reconnectAttempts: 0,
    consecutiveNg: 0,
    lastAlarm: null,
    consecutiveAlarmActive: false,
    consecutiveThreshold: CONSECUTIVE_NG_THRESHOLD,
    soundEnabled: false,
    status: null,
    statusAt: null,
    scope: NO_SCOPE,
    tally: ZERO_TALLY,
    ledger: new Map(),
    pending: [],
    restore: "idle",
    restorePartial: false,
    missCodes: {},
  });
}
