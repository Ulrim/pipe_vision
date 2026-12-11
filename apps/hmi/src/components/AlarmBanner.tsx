/**
 * NG 알람 배너 (CLAUDE.md §5 M6).
 * - 단건 NG: 서버 alarm 이벤트(lastAlarm) 표시 + 작업자 닫기.
 * - 연속 NG: consecutiveAlarmActive 시 강조 배너 + 관리자 확인 요청.
 * - 소리: NG 발생 시 비프(소리 켜짐 시). 토글 UI 는 상단 ⋯ 메뉴로 이동했다
 *   (좁은 현장 화면에서 자리를 아끼고 오조작을 줄이기 위해).
 * - 색약 고려 — 색+아이콘+텍스트 3중 표기.
 * - 단건 줄에서 바로 [재확인 입력]을 열 수 있다. 재확인을 마치면 줄이 스스로 사라진다.
 */
import { useEffect, useRef } from "react";
import { useLiveStore } from "@/store/liveStore";
import { useBatches } from "@/hooks/useBatches";
import type { InspectionResult } from "@aivis/shared-types";
import { DefectBadges } from "./DefectBadges";
import { CrossIcon, WarnIcon } from "./Icons";

export interface AlarmBannerProps {
  /** 그 불량의 재확인 입력을 바로 연다(알람이 가리키는 결과가 화면 이력에 있을 때). */
  onReview?: (r: InspectionResult) => void;
}

/** WebAudio 비프(자원 사전로딩 불필요). 실패해도 무시. */
function beep() {
  try {
    const Ctx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext })
        .webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.value = 880;
    gain.gain.value = 0.08;
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.25);
    osc.onended = () => ctx.close();
  } catch {
    /* 오디오 미지원/차단 — 무시 */
  }
}

export function AlarmBanner({ onReview }: AlarmBannerProps = {}) {
  const lastAlarm = useLiveStore((s) => s.lastAlarm);
  const latest = useLiveStore((s) => s.latest);
  const consecutiveActive = useLiveStore((s) => s.consecutiveAlarmActive);
  const consecutiveNg = useLiveStore((s) => s.consecutiveNg);
  const soundEnabled = useLiveStore((s) => s.soundEnabled);
  const dismissAlarm = useLiveStore((s) => s.dismissAlarm);
  const acknowledge = useLiveStore((s) => s.acknowledgeConsecutive);
  const feed = useLiveStore((s) => s.feed);
  const pending = useLiveStore((s) => s.pending);
  const batches = useBatches();
  const latestBatch = batches[0] ?? null;

  // 새 알람 도착 시 비프(소리 켜짐).
  const lastAlarmId = useRef<number | null | undefined>(undefined);
  useEffect(() => {
    if (!lastAlarm) return;
    if (lastAlarm.id !== lastAlarmId.current) {
      lastAlarmId.current = lastAlarm.id;
      // 새로고침 뒤 화면이 되살린 알람은 이미 한 번 울린 불량이다 — 다시 울리지 않는다.
      if (soundEnabled && !lastAlarm.restored) beep();
    }
  }, [lastAlarm, soundEnabled]);

  // 알람이 가리키는 불량이 다발(다중 튜브)의 한 개였으면 **그 판** 단위로 요약한다
  // (N개 중 M개 불량). 그 판이 이미 화면에서 지나갔어도 이력에서 찾는다.
  const alarmBatch =
    lastAlarm && lastAlarm.id != null
      ? (batches.find((b) => b.tubes.some((t) => t.id === lastAlarm.id)) ?? null)
      : null;
  const batchAlarm = alarmBatch?.isBatch && alarmBatch.ngCount > 0 ? alarmBatch : null;

  // 알람이 가리키는 결과(화면 이력에 있으면). 재확인을 마쳤으면 붙잡아 둘 이유가 없다.
  // 이력에서 밀려난 오래된 불량은 미확인 목록에서 찾는다(새로고침 뒤 되살린 알람).
  const alarmRow =
    lastAlarm && lastAlarm.id != null
      ? (feed.find((r) => r.id === lastAlarm.id) ??
        pending.find((r) => r.id === lastAlarm.id) ??
        null)
      : null;
  // 다발이면 그 판의 불량을 **전부** 재확인했을 때.
  const alreadyReviewed = batchAlarm
    ? batchAlarm.tubes.every((t) => t.final_verdict !== "NG" || !!t.manual_verdict)
    : !!alarmRow?.manual_verdict;
  // 재확인 버튼이 여는 대상: 다발이면 아직 안 본 첫 불량.
  const reviewTarget = batchAlarm
    ? (batchAlarm.tubes.find((t) => t.final_verdict === "NG" && !t.manual_verdict) ?? alarmRow)
    : alarmRow;

  // 현재 화면이 이미 NG 를 크게 띄우고 있으면 단건 알람 줄은 **중복**이다
  // (같은 사실을 두 번 말하면서 재확인 버튼까지 가린다 — 800x480 실측 확인).
  // 이 줄의 존재 이유는 "NG 뒤에 양품이 지나가 화면이 조용해진 뒤에도 미확인
  // NG 를 붙잡아 두는 것"이므로, 화면의 판정이 NG 가 아닐 때만 띄운다.
  //
  // 다발은 **판 전체의 판정**으로 본다. 종전에는 마지막에 들어온 튜브 하나만 봐서,
  // 20개 중 3개가 불량인 판에서 20번 튜브가 양품이면 "불량 3개" 화면 아래에
  // "미확인 NG 3/20개" 가 또 떴다(2026-12-11 실측).
  const screenIsNg = latestBatch?.isBatch
    ? latestBatch.verdict === "NG"
    : latest?.final_verdict === "NG";
  const showLastAlarm = !!lastAlarm && !screenIsNg && !alreadyReviewed;
  if (!showLastAlarm && !consecutiveActive) return null;

  // 이 알람은 App 에서 **본문 흐름 안**(판정 영역과 하단 스트립 사이)에 둔다.
  // 오버레이로 겹치면 판정·재확인 버튼을 가려버린다(실측 확인). 흐름에 두면
  // 판정 영역이 그만큼 줄어들 뿐 스크롤은 생기지 않는다(min-h-0 flex).
  //
  // 버튼은 장갑 손가락 크기(84px, 낮은 화면은 비례 축소) — 종전 44px 은 7.8mm 였다.
  return (
    <div className="flex flex-col gap-2">
      {consecutiveActive && (
        <div
          role="alert"
          data-testid="consecutive-alarm"
          className="flex items-center gap-3 rounded-xl border-4 border-white bg-ng px-3 py-2 text-white shadow-xl"
        >
          <span className="flex-none text-hmi-num">
            <WarnIcon markColor="#b91c1c" />
          </span>
          <span className="min-w-0 flex-1 text-hmi-body font-black">
            연속 NG {consecutiveNg}건 — 관리자 확인 필요
          </span>
          <button
            type="button"
            onClick={acknowledge}
            className="min-h-tap flex-none rounded-xl bg-white px-8 text-hmi-body font-black text-ng-fg active:scale-95"
            data-testid="ack-consecutive"
          >
            관리자 확인
          </button>
        </div>
      )}

      {showLastAlarm && lastAlarm && (
        <div
          role="alert"
          data-testid="ng-alarm"
          className="flex items-center gap-3 rounded-xl border-4 border-ng bg-ng-bg px-3 py-2 shadow-lg"
        >
          <span className="flex-none text-hmi-num text-ng">
            <CrossIcon />
          </span>
          {/* 판정 패널은 '최신' 결과만 보여준다 — NG 뒤에 양품이 지나가면
              화면이 조용해지므로, 확인 전까지 이 줄이 NG 를 붙잡아 둔다. */}
          <span className="min-w-0 flex-1 truncate text-hmi-body font-black text-ng-fg">
            {batchAlarm ? (
              <span data-testid="ng-alarm-batch">
                확인하지 않은 불량 · {batchAlarm.ngCount}/{batchAlarm.total}개
              </span>
            ) : (
              <>확인하지 않은 불량이 있습니다</>
            )}
          </span>
          <DefectBadges codes={lastAlarm.defect_codes} />
          {onReview && reviewTarget && (
            <button
              type="button"
              onClick={() => onReview(reviewTarget)}
              className="min-h-tap flex-none rounded-xl bg-ng px-6 text-hmi-body font-black text-white active:scale-95"
              data-testid="alarm-review"
            >
              재확인 입력
            </button>
          )}
          <button
            type="button"
            onClick={dismissAlarm}
            className="min-h-tap flex-none rounded-xl border-4 border-ng bg-white px-6 text-hmi-body font-black text-ng-fg active:scale-95"
            data-testid="dismiss-alarm"
          >
            닫기
          </button>
        </div>
      )}
    </div>
  );
}
