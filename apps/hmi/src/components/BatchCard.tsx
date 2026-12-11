/**
 * 다중 튜브 배치 결과 — 현장 고정화면용 (CLAUDE.md §5 M10, 부록 A.1).
 *
 * 설계 근거(파이 7" 800x480 실측 후 재설계):
 * - 작업자의 질문은 **"이번 판에 불량이 몇 개 있고 어느 것인가?"** 다. 그래서
 *   좌측에 "NG n개 / 총 m개"를 초대형으로 두고, 튜브별 상태는 **번호 타일**로
 *   압축한다. 이전의 큰 카드 그리드는 480px 안에 들어가지 않아 스크롤을 유발했다.
 * - **다발이 커지면 전량 타일을 포기한다.** 에이엠피는 다발 동시 절단이 상시
 *   공정이라 한 판에 수십 개가 들어온다(부록 A.1). 장갑 터치를 위해 타일이
 *   44px 이상이어야 하는데, 좌측 패널 폭(약 376px)에는 한 줄에 7개뿐이라
 *   64개면 10줄이 되어 480px 화면을 넘긴다. 임계를 넘으면 **NG 번호만** 보여준다
 *   — 어차피 작업자가 눌러야 하는 것은 NG 타일뿐이고, 양품은 개수로 충분하다.
 * - NG 타일만 누를 수 있고(재확인 대상), 타일은 장갑 터치를 고려해 최소 44px.
 * - 원본 토글은 뺐다 — 작은 화면에서 원본은 판독에 도움이 안 되고(관리자
 *   웹에서 확인), 오조작만 늘린다.
 *
 * **색 사용 규칙(고성능 HMI / ISA-101)**: 전량 양품이면 무채색, NG 가 있을
 * 때만 화면이 빨강으로 바뀐다. 늘 초록인 화면은 작업자를 색에 둔감하게
 * 만들어 정작 NG 를 놓치게 하기 때문이다.
 *
 * **2026-12-11 (15.6" FHD 실제 화면을 보고 다듬음)**
 * - NG 일 때 좌측 패널 전체가 포화 빨강이었다. 단일 카드(InspectionCard)가 스스로 금지한
 *   바로 그 모양이다 — 연속 NG 알람 띠보다 패널이 더 세게 읽혔다. 단일 카드와 같이
 *   연한 빨강 바탕 + 빨강 테두리로 맞추고, **불량 번호 타일만** 빨강으로 채운다. 그러면
 *   조용한 타일 줄에서 눌러야 할 번호가 튄다.
 * - 번호 타일이 44px(7.8mm)이라 장갑 손가락으로 옆 번호가 눌렸다 → 84px(15mm).
 *   30개를 넘는 판은 자리가 모자라 56px 로 줄인다(넘치면 목록만 스크롤).
 * - "NG 3" → "불량 3개" (단일 카드의 "불량" 과 같은 말). "빨간 번호를 누르면" 은 색을
 *   못 보는 사람에게 통하지 않아 "✕ 번호를 누르면" 으로.
 * - 다발 사진이야말로 작아서 안 보인다 → 단일 카드처럼 눌러서 크게 본다.
 * - 재확인한 번호는 타일에 표시가 남는다.
 *
 * **미검 입력**: 양품 번호도 누른다 — 검사기가 양품으로 본 튜브가 실제로는 불량일 때다.
 * 누르면 재확인 화면에서 불량 유형을 고르고 한 번 더 확인받는다. 입력한 번호에는 "미검" 이
 * 붙는다. 48개를 넘는 판은 불량 번호만 보이므로 [양품 번호 고르기]로 번호판을 연다.
 */
import type { InspectionResult } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import { tallyCodes } from "@/lib/stage";
import { isMiss } from "@/lib/tally";
import type { BatchGroup } from "@/lib/batching";
import { CheckIcon, CrossIcon } from "./Icons";
import { ImageView } from "./ImageView";
import { FrozenTag, ZoomHint } from "./InspectionCard";

/** 전량 타일을 보여줄 수 있는 최대 개수.
 *
 * 15.6" 1920x1080 기준: 좌측 패널이 약 940px. 84px 타일은 한 줄에 10개(30개 = 3줄),
 * 30개를 넘으면 56px 타일로 한 줄에 15개(48개 = 4줄) — 본문 높이에 들어간다.
 * (7" 800x480 일 때는 한 줄 7개·4줄이라 24 였다.) */
export const ALL_TILES_LIMIT = 48;
/** 임계를 넘었을 때 보여줄 NG 타일 최대 수. 더 있으면 "외 n개" 로 접는다. */
export const NG_TILES_LIMIT = 24;
/** 이 개수까지는 타일을 장갑 터치 크기(84px)로 그린다. */
export const BIG_TILES_LIMIT = 30;

export interface BatchCardProps {
  batch: BatchGroup;
  onReview?: (r: InspectionResult) => void;
  /** 판정 이미지를 크게 보기 — 대표 튜브(모든 튜브가 같은 사진을 공유)를 넘긴다. */
  onZoomImage?: (r: InspectionResult) => void;
  /** 번호판을 열어 튜브를 고르게 한다 — 불량 번호만 보이는 큰 판에서 양품 튜브의 미검 입력. */
  onPickTube?: (batch: BatchGroup) => void;
  /** 새 결과가 들어올 길이 막혔다 — 마지막 판정을 흐리고 표지를 붙인다. */
  frozen?: boolean;
}

export function BatchCard({
  batch,
  onReview,
  onZoomImage,
  onPickTube,
  frozen = false,
}: BatchCardProps) {
  const isNg = batch.verdict === Verdict.NG;
  const tally = tallyCodes(batch.tubes);

  // 다발이 크면 전량 타일이 화면을 넘긴다 → NG 번호만 추린다.
  const compact = batch.tubes.length > ALL_TILES_LIMIT;
  const candidates = compact
    ? batch.tubes.filter((t) => t.final_verdict === Verdict.NG)
    : batch.tubes;
  const shown = compact ? candidates.slice(0, NG_TILES_LIMIT) : candidates;
  const hiddenNg = compact ? candidates.length - shown.length : 0;
  const big = shown.length <= BIG_TILES_LIMIT;
  const representative =
    batch.tubes.find((t) => t.id === batch.representativeId) ?? batch.tubes[0] ?? null;
  const pendingReview = batch.tubes.filter(
    (t) => t.final_verdict === Verdict.NG && !t.manual_verdict,
  ).length;
  const missCount = batch.tubes.filter(isMiss).length;

  return (
    <section
      className="flex min-h-0 flex-1 gap-2 portrait:flex-col"
      data-testid="batch-card"
      data-verdict={batch.verdict}
      data-total={batch.total}
      data-ng={batch.ngCount}
      data-frozen={frozen ? "yes" : "no"}
      aria-label={`배치 검사결과 ${batch.item_code}, 총 ${batch.total}개 중 불량 ${batch.ngCount}개`}
    >
      {/* 좌: 이번 판의 결론 + 튜브별 상태. */}
      <div
        className={`flex min-h-0 min-w-0 flex-[1.05] flex-col gap-3 overflow-hidden rounded-2xl border-4 p-3 ${
          isNg ? "border-ng bg-ng-bg" : "border-gray-300 bg-white"
        }`}
      >
        {frozen && <FrozenTag />}

        <div className={`flex flex-none items-center gap-4 ${frozen ? "opacity-50 grayscale" : ""}`}>
          <span
            className={`text-verdict leading-none ${isNg ? "text-ng" : "text-ok"}`}
            data-testid="verdict-icon"
          >
            {isNg ? <CrossIcon strokeWidth={4.5} /> : <CheckIcon strokeWidth={4.5} />}
          </span>
          <div className="min-w-0">
            <div
              className={`whitespace-nowrap text-verdict font-black leading-none tracking-tight ${
                isNg ? "text-ng-fg" : "text-gray-800"
              }`}
              data-testid="batch-verdict-text"
            >
              {isNg ? `불량 ${batch.ngCount}개` : "전량 양품"}
            </div>
            <div
              className={`mt-2 text-hmi-body font-bold ${isNg ? "text-ng-fg" : "text-gray-600"}`}
            >
              총 {batch.total}개 검사 · 양품 {batch.okCount}개
            </div>
            {/* 무엇 때문에 NG 인가 — 번호만으로는 모른다. 유형별 개수를 적는다. */}
            {isNg && tally && (
              <div
                className="text-hmi-body font-black text-ng-fg"
                data-testid="batch-ng-tally"
              >
                불량 사유: {tally}
              </div>
            )}
          </div>
        </div>

        {/* 튜브별 상태 타일 — 어느 번호가 불량인지 한눈에. 넘치면 이 목록만 스크롤한다. */}
        <ul
          className={`flex min-h-0 flex-1 flex-wrap content-start gap-2 overflow-y-auto overscroll-contain ${
            frozen ? "opacity-50 grayscale" : ""
          }`}
          data-testid="batch-tube-grid"
          data-compact={compact ? "yes" : "no"}
          data-size={big ? "big" : "small"}
        >
          {shown.map((t, i) => (
            <TubeTile
              key={t.id ?? `tube-${i}`}
              tube={t}
              index={t.tube_index ?? i}
              onReview={onReview}
              big={big}
            />
          ))}
          {hiddenNg > 0 && (
            <li
              className="flex h-tap items-center px-3 text-hmi-body font-black text-ng-fg"
              data-testid="batch-tube-more"
            >
              외 {hiddenNg}개
            </li>
          )}
        </ul>

        {(compact || onReview) && (
          <div className="flex-none text-hmi-sub font-bold text-gray-700">
            {compact && (
              <p data-testid="batch-compact-note">
                불량 번호만 표시 · 양품 {batch.okCount}개
              </p>
            )}
            {isNg && onReview && (
              <p data-testid="batch-review-hint">
                <span className="mr-1 text-ng">
                  <CrossIcon />
                </span>
                번호를 누르면 재확인을 입력합니다
                {pendingReview < batch.ngCount && (
                  <span className="ml-2 text-gray-600">
                    · 재확인 {batch.ngCount - pendingReview}/{batch.ngCount} 완료
                  </span>
                )}
              </p>
            )}
            {/* 양품 튜브의 미검 입력. 번호가 다 보이면 그 번호를 누르고, 안 보이면 번호판을 연다. */}
            {onReview && !compact && (
              <p data-testid="batch-miss-hint">
                <span className="mr-1 text-gray-500">
                  <CheckIcon />
                </span>
                양품 번호를 누르면 놓친 불량(미검)을 입력합니다
                {missCount > 0 && (
                  <span className="ml-2 text-ng-fg" data-testid="batch-miss-count">
                    · 미검 입력 {missCount}개
                  </span>
                )}
              </p>
            )}
            {compact && onPickTube && (
              <button
                type="button"
                onClick={() => onPickTube(batch)}
                className="mt-2 min-h-tap w-full rounded-xl border-4 border-gray-400 bg-white px-4 text-hmi-body font-black text-gray-800 active:scale-95"
                data-testid="batch-pick-tube"
              >
                양품 번호 고르기 — 미검 입력
                {missCount > 0 && (
                  <span className="ml-2 text-ng-fg" data-testid="batch-miss-count">
                    (입력 {missCount}개)
                  </span>
                )}
              </button>
            )}
          </div>
        )}
      </div>

      {/* 우: 배치 오버레이(모든 튜브가 박스로 표기된 판정 이미지). 눌러서 전체 화면으로. */}
      <button
        type="button"
        onClick={onZoomImage && representative ? () => onZoomImage(representative) : undefined}
        disabled={!onZoomImage || !representative}
        aria-label="판정 이미지 크게 보기"
        className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border-4 border-gray-300 bg-white text-left enabled:active:scale-[0.99]"
        data-testid="zoom-image"
      >
        <ImageView
          label="판정 이미지"
          inspectionId={batch.representativeId}
          kind="result"
          fill
        />
        {onZoomImage && representative && <ZoomHint />}
      </button>
    </section>
  );
}

function TubeTile({
  tube,
  index,
  onReview,
  big,
}: {
  tube: InspectionResult;
  index: number;
  onReview?: (r: InspectionResult) => void;
  big: boolean;
}) {
  const isNg = tube.final_verdict === Verdict.NG;
  // 양품 번호도 누른다 — 검사기가 놓친 불량(미검)을 입력하는 길이다.
  const clickable = !!onReview;
  const reviewed = isNg && !!tube.manual_verdict;
  const miss = isMiss(tube);
  const size = big ? "h-tap min-w-tap px-3" : "h-14 min-w-[3.5rem] px-2";
  // 불량 = 빨강 채움(눌러야 할 것). 재확인을 마친 불량·미검으로 입력한 양품 = 흰 바탕 +
  // 빨강 테두리(끝난 것).
  const tone = isNg
    ? reviewed
      ? "border-ng bg-white text-ng-fg"
      : "border-ng bg-ng text-white"
    : miss
      ? "border-ng bg-white text-ng-fg"
      : "border-gray-300 bg-white text-gray-500";
  return (
    <li>
      <button
        type="button"
        disabled={!clickable}
        onClick={() => clickable && onReview?.(tube)}
        data-testid="batch-tube"
        data-verdict={tube.final_verdict}
        data-tube-index={index}
        data-reviewed={reviewed ? "yes" : "no"}
        data-miss={miss ? "yes" : "no"}
        aria-label={`${index + 1}번 튜브 ${isNg ? "불량" : "양품"}${
          reviewed ? ` · 재확인 ${tube.manual_verdict === Verdict.OK ? "양품" : "불량"}` : ""
        }${miss ? " · 미검 입력됨" : ""}`}
        className={`flex items-center justify-center gap-1 rounded-xl border-4 text-hmi-body font-black tabular-nums ${size} ${tone} ${
          clickable ? "active:scale-95" : "cursor-default"
        }`}
      >
        <span className="text-hmi-sub">{isNg || miss ? <CrossIcon /> : <CheckIcon />}</span>
        {index + 1}
        {reviewed && (
          <span className="ml-1 rounded bg-gray-800 px-1.5 text-hmi-cap font-bold text-white">
            확인
          </span>
        )}
        {miss && (
          <span className="ml-1 rounded bg-gray-800 px-1.5 text-hmi-cap font-bold text-white">
            미검
          </span>
        )}
      </button>
    </li>
  );
}
