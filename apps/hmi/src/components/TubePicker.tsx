/**
 * 다발(한 판)에서 다시 확인할 튜브를 고른다 (M10 — 재확인·미검 입력).
 *
 * 왜 필요한가: 하단 이력 줄의 타일 하나는 **한 판**(튜브 수십 개)이다. 불량 튜브는 타일을
 * 누르면 바로 재확인이 열리지만, **검사기가 양품으로 본 튜브**(미검 입력 대상)는 몇 번인지
 * 고를 곳이 없었다. 본문의 번호 타일도 48개를 넘는 판은 불량 번호만 보여 준다.
 *
 * - 번호는 사진의 튜브 순서(1번부터). 불량은 ✕ + 빨강, 양품은 ✓ + 무채색(색+아이콘 이중 표기).
 * - 아직 재확인하지 않은 불량만 빨강으로 채운다(눌러야 할 것). 재확인을 마친 것은 "확인",
 *   미검으로 입력한 것은 "미검" 표시가 붙는다.
 * - 버튼은 장갑 손가락 크기(84px). 64개(한 판 상한)도 한 화면에 들어온다 — 넘치면 목록만 스크롤.
 */
import type { InspectionResult } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import type { BatchGroup } from "@/lib/batching";
import { isMiss } from "@/lib/tally";
import { CheckIcon, CrossIcon } from "./Icons";

export interface TubePickerProps {
  batch: BatchGroup;
  onPick: (tube: InspectionResult) => void;
  onClose: () => void;
}

export function TubePicker({ batch, onPick, onClose }: TubePickerProps) {
  const time = new Date(batch.inspected_at).toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="다시 확인할 튜브 고르기"
      data-testid="tube-picker"
    >
      <div className="flex max-h-full w-full max-w-6xl flex-col gap-4 rounded-3xl bg-white p-6 shadow-2xl">
        <div className="flex items-start gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-hmi-num font-black text-gray-900">몇 번 튜브입니까?</h2>
            <p className="mt-1 text-hmi-sub font-bold text-gray-600" data-testid="tube-picker-target">
              품목 {batch.item_code} · LOT {batch.lot} · {time} · 총 {batch.total}개 중 불량{" "}
              {batch.ngCount}개
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="min-h-touch flex-none rounded-2xl border-4 border-gray-400 px-10 text-hmi-body font-black text-gray-700 active:scale-95"
            data-testid="tube-picker-close"
          >
            닫기
          </button>
        </div>

        <p className="text-hmi-sub font-bold text-gray-700">
          <span className="mr-1 text-ng">
            <CrossIcon />
          </span>
          불량 번호는 재확인,
          <span className="ml-3 mr-1 text-gray-500">
            <CheckIcon />
          </span>
          양품 번호는 놓친 불량(미검)을 입력합니다
        </p>

        <ul
          className="flex min-h-0 flex-1 flex-wrap content-start gap-2 overflow-y-auto overscroll-contain"
          data-testid="tube-picker-grid"
        >
          {batch.tubes.map((t, i) => {
            const index = t.tube_index ?? i;
            const isNg = t.final_verdict === Verdict.NG;
            const miss = isMiss(t);
            const reviewed = !!t.manual_verdict;
            const tone = isNg
              ? reviewed
                ? "border-ng bg-white text-ng-fg"
                : "border-ng bg-ng text-white"
              : miss
                ? "border-ng bg-white text-ng-fg"
                : "border-gray-300 bg-white text-gray-600";
            const mark = miss ? "미검" : reviewed ? "확인" : null;
            return (
              <li key={t.id ?? `tube-${i}`}>
                <button
                  type="button"
                  onClick={() => onPick(t)}
                  data-testid="tube-pick"
                  data-tube-index={index}
                  data-verdict={t.final_verdict}
                  data-miss={miss ? "yes" : "no"}
                  aria-label={`${index + 1}번 튜브 ${isNg ? "불량" : "양품"}${
                    miss ? " · 미검 입력됨" : reviewed ? " · 재확인 완료" : ""
                  }`}
                  className={`flex h-[5.25rem] min-w-[5.25rem] items-center justify-center gap-1 rounded-xl border-4 px-3 text-hmi-body font-black tabular-nums active:scale-95 ${tone}`}
                >
                  <span className="text-hmi-sub">
                    {isNg || miss ? <CrossIcon /> : <CheckIcon />}
                  </span>
                  {index + 1}
                  {mark && (
                    <span className="ml-1 rounded bg-gray-800 px-1.5 text-hmi-cap font-bold text-white">
                      {mark}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
