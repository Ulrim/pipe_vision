/**
 * 최신 검사결과 — 현장 고정화면용 (CLAUDE.md §5 M10).
 *
 * 설계 근거(파이 7" 800x480 실측 후 재설계):
 * - 작업자가 이 화면에서 얻어야 할 답은 **"이 제품 통과인가?"** 하나다.
 *   따라서 판정(OK/NG)을 화면 좌측 절반에 초대형으로 두어 1~2m 거리에서
 *   0.5초 안에 읽히게 한다. 이전 디자인은 판정이 접힘선 아래에 있었다.
 * - 이미지는 **판정 오버레이 1장만**. 작은 화면에 원본까지 나란히 두면 둘 다
 *   못 알아본다. 원본 대조는 관리자 웹(검사이력)의 일이다.
 * - 카메라ID·처리시간(ms)·초 단위 시각은 뺐다 — 작업자 판단에 쓰이지 않고
 *   자리만 차지한다(관리자 웹에서 확인 가능).
 * - NG 면 패널 전체가 빨강으로 바뀌고 재확인 버튼이 64px 이상으로 나온다
 *   (장갑 낀 손 터치).
 *
 * **색 사용 규칙(고성능 HMI / ISA-101)**: 정상(양품)은 **무채색**으로 두고
 * 색은 이상 상태에만 쓴다. 화면이 늘 초록이면 작업자가 색에 둔감해져
 * 정작 NG 가 떴을 때 눈에 안 들어오기 때문이다(업계에서 반복 지적되는
 * 실수). 그래서 양품일 때 화면은 조용한 회색이고, NG 일 때만 화면이
 * 빨강으로 확 바뀐다 — 이 **변화 자체**가 작업자의 주의를 끄는 신호다.
 *
 * **다만 빨강을 화면에 들이붓지는 않는다.** 처음에는 NG 일 때 좌측 패널 전체를
 * 빨강으로 칠했는데, 하단 알람바·이력 칩까지 더해 화면의 절반 이상이 포화
 * 빨강이 됐다. 그러면 카메라 고장이나 디스크 가득처럼 **더 급한 상황이 생겨도
 * 올릴 단계가 남지 않는다.** 색은 가리키는 것이지 뒤덮는 것이 아니다. 그래서
 * 지금은 패널 본문을 연한 빨강으로 두고 테두리와 글자로 강조한다 — 멀리서도
 * 빨간 화면으로 보이되, 진짜 경보(알람 밴드)가 뜨면 그쪽이 더 강하게 읽힌다.
 *
 * **숫자는 편차가 주인공이다.** 작업자가 판단에 쓰는 값은 "기준에서 얼마나
 * 벗어났나" 이지 측정 절대값이 아니다. 전에는 측정과 편차가 같은 크기였다.
 * 지금은 편차를 크게, 측정을 보조로 두고, 그 아래 공차 밴드를 그려 암산 없이
 * 벗어난 정도가 보이게 한다.
 *
 * **2026-12-11 (15.6" FHD 실제 화면을 보고 다듬음)**
 * - 수치가 36px(6.4mm)·보조 20px 이라 패널 절반이 빈 채로 2m 에서 읽히지 않았다 →
 *   편차·검출을 72px, 보조를 28px 로.
 * - 표면 검사 모드에서 "편차 — mm / 측정 — / 기준 —" 빈 칸이 나왔다 → 모드에 맞춰
 *   유분기·변색·스크래치 점수와 기준을 보여 준다.
 * - 개수 모드의 숫자가 다음 하트비트에 바뀌었다 → 결과 행의 값을 쓴다(lib/stage rowCount).
 * - 재확인을 저장해도 화면에 아무 흔적이 없었다 → "재확인 완료 · 실제 양품" 을 남긴다.
 * - 불량유형 뱃지는 사유 문장과 같은 말이라 뺐다(사유 문장이 유형·수치·기준을 다 말한다).
 * - ✓/✕ 는 글꼴에 따라 깨져 SVG 아이콘으로 바꿨다(components/Icons).
 *
 * **미검 입력**: 양품 판정에도 아래에 조용한(무채색) 버튼을 둔다 — 검사기가 양품으로 본
 * 제품이 실제로는 불량일 때 누른다. 누르면 재확인 화면이 열리고, 거기서 불량 유형을 고르고
 * 한 번 더 확인받는다(잘못 눌러도 바로 저장되지 않는다). 입력한 뒤에는 "미검 입력됨" 이 남는다.
 */
import type { InspectionResult, ItemMaster } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import { CheckIcon, CrossIcon, ZoomIcon } from "./Icons";
import { ImageView } from "./ImageView";
import { ToleranceGauge } from "./ToleranceGauge";
import { isMiss } from "@/lib/tally";
import {
  codesText,
  fmtSigned,
  isCountStage,
  isSurfaceStage,
  ngReason,
  missCodesOf,
  rowCount,
  stageLabel,
  surfaceScores,
  type CountInfo,
  type SurfaceScore,
} from "@/lib/stage";

function fmtMm(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : v.toFixed(2);
}

function fmtDeviation(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return fmtSigned(v);
}

export interface InspectionCardProps {
  result: InspectionResult | null;
  onReview?: (r: InspectionResult) => void;
  /** 허용 공차(mm). 기준정보에서 온다. 없으면 공차 밴드를 그리지 않는다. */
  tolPlusMm?: number | null;
  tolMinusMm?: number | null;
  /** 판정 이미지를 크게 보기(작은 화면에서는 눌러야 결함이 보인다). */
  onZoomImage?: (r: InspectionResult) => void;
  /** 기준정보 — NG 사유에 기준값(공차·임계)을 함께 적기 위해. */
  item?: ItemMaster | null;
  /** 지금 모드. 결과의 inspection_stage 가 비어 있을 때(옛 행) 보조로 쓴다. */
  stage?: string | null;
  /** 개수 모드: 결과 행에 개수가 없을 때만 쓰는 보조값(옛 행·시험). */
  count?: CountInfo | null;
  /** 이 건을 미검으로 입력할 때 작업자가 고른 불량 유형(이 화면에만 남는다). */
  missCodes?: string[] | null;
  /**
   * 새 결과가 들어올 길이 막혔다(연결 끊김·검사기 응답 없음·카메라 오류).
   * 마지막 판정은 남기되 **지금 판정처럼 보이지 않게** 흐리고 표지를 붙인다.
   */
  frozen?: boolean;
}

/** 멈춘 화면 표지 — 패널 왼쪽 위. */
export function FrozenTag() {
  return (
    <div
      className="flex-none self-start rounded-lg border-2 border-amber-600 bg-amber-100 px-3 py-1 text-hmi-sub font-black text-amber-950"
      data-testid="frozen-tag"
    >
      마지막 결과 — 지금 판정이 아닙니다
    </div>
  );
}

/**
 * 재확인 결과 한 줄. AI 판정과 같은지 다른지를 말로 적는다.
 * 검사기가 양품으로 본 것을 불량으로 입력한 건(미검)은 "미검 입력됨" 이라고 적는다 —
 * 하단 이력 줄·튜브 번호의 표시와 같은 말이어야 같은 것으로 읽힌다.
 */
export function ReviewedNote({
  result,
  missCodes,
}: {
  result: InspectionResult;
  missCodes?: string[] | null;
}) {
  if (!result.manual_verdict) return null;
  const manualOk = result.manual_verdict === Verdict.OK;
  const same = result.manual_verdict === result.final_verdict;
  const miss = isMiss(result);
  const types = miss ? codesText(missCodesOf(result, missCodes)) : "";
  return (
    <div
      className={`flex items-center gap-2 rounded-xl border-2 bg-white px-3 py-2 text-hmi-body font-black ${
        miss ? "border-ng text-ng-fg" : "border-gray-700 text-gray-900"
      }`}
      data-testid="reviewed-note"
      data-manual={result.manual_verdict}
      data-miss={miss ? "yes" : "no"}
    >
      <span className={manualOk ? "text-ok" : "text-ng"}>
        {manualOk ? <CheckIcon /> : <CrossIcon />}
      </span>
      <span className="min-w-0 truncate">
        {miss ? (
          <>미검 입력됨 · 실제 불량{types && `(${types})`}</>
        ) : (
          <>재확인 완료 · 실제 {manualOk ? "양품" : "불량"}</>
        )}
        <span className="ml-2 text-hmi-sub font-bold text-gray-600">
          {same ? "검사기 판정과 같음" : "검사기 판정과 다름"}
        </span>
      </span>
    </div>
  );
}

export function InspectionCard({
  result,
  onReview,
  tolPlusMm,
  tolMinusMm,
  onZoomImage,
  item,
  stage,
  count,
  missCodes,
  frozen = false,
}: InspectionCardProps) {
  if (!result) {
    return (
      <div
        className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 rounded-2xl border-4 border-dashed border-gray-300 bg-white p-4 text-center"
        data-testid="inspection-card-empty"
        data-frozen={frozen ? "yes" : "no"}
      >
        {/* 길이 막혔는데 "제품이 들어오면…" 이라고 하면 거짓말이다 — 위 경고 띠를 가리킨다. */}
        <span className="text-hmi-big font-black text-gray-500">
          {frozen ? "검사가 멈춰 있습니다" : "검사 대기 중"}
        </span>
        <span className="text-hmi-body font-bold text-gray-500">
          {frozen
            ? "위 안내를 확인하세요 — 다시 연결되면 판정이 여기에 표시됩니다"
            : "제품이 들어오면 판정이 여기에 크게 표시됩니다"}
        </span>
      </div>
    );
  }

  const isNg = result.final_verdict === Verdict.NG;
  const curStage = result.inspection_stage ?? stage ?? null;
  const countMode = isCountStage(curStage);
  const cnt = countMode ? rowCount(result, count) : null;
  // 표면 모드이거나, 길이를 재지 않았는데 표면 점수만 있는 행 — 길이 칸을 비워 두지 않는다.
  const scores = surfaceScores(result, item);
  const hasLength =
    result.meas_length_mm !== null && result.meas_length_mm !== undefined;
  const surfaceMode =
    !countMode && (isSurfaceStage(curStage) || (!hasLength && scores.length > 0 && !curStage));
  const reason = ngReason(result, item, count);
  const reviewed = !!result.manual_verdict;

  return (
    <section
      className="flex min-h-0 flex-1 gap-2 portrait:flex-col"
      data-testid="inspection-card"
      data-verdict={result.final_verdict}
      data-stage={curStage ?? ""}
      data-frozen={frozen ? "yes" : "no"}
      aria-label={`검사결과 ${result.item_code} ${isNg ? "불량" : "정상"}`}
    >
      {/* 좌: 판정 — 화면의 주인공. */}
      <div
        className={`verdict-panel flex min-h-0 min-w-0 flex-[1.05] flex-col gap-2 overflow-hidden rounded-2xl border-4 p-3 ${
          isNg ? "border-ng bg-ng-bg" : "border-gray-300 bg-white"
        }`}
      >
        {frozen && <FrozenTag />}

        <div
          className={`flex min-h-0 flex-1 flex-col gap-2 ${frozen ? "opacity-50 grayscale" : ""}`}
        >
          {/* 판정 — 남는 높이를 차지하고 세로 중앙에 둔다(시선이 먼저 닿는 자리). */}
          <div className="flex min-h-0 flex-1 items-center gap-4">
            <span
              className={`verdict-fit text-verdict leading-none ${isNg ? "text-ng" : "text-ok"}`}
              data-testid="verdict-icon"
            >
              {isNg ? <CrossIcon strokeWidth={4.5} /> : <CheckIcon strokeWidth={4.5} />}
            </span>
            <span
              className={`verdict-fit whitespace-nowrap text-verdict font-black leading-none tracking-tight ${
                isNg ? "text-ng-fg" : "text-gray-800"
              }`}
              data-testid="verdict-text"
            >
              {isNg ? "불량" : "양품"}
            </span>
          </div>

          {/* NG 사유 — 무엇이 얼마나 벗어났는지 숫자로 적는다. */}
          {isNg && reason && (
            <div
              className="flex-none rounded-xl border-2 border-ng bg-white px-3 py-2 text-hmi-body font-black tabular-nums text-ng-fg"
              data-testid="ng-reason"
            >
              {reason}
            </div>
          )}

          {/* 개수 모드: 길이 수치 대신 검출/기준을 크게. */}
          {countMode && (
            <div className="flex flex-none items-end gap-4" data-testid="count-metrics">
              <Metric
                label="검출"
                value={cnt ? String(cnt.detected) : "—"}
                unit="개"
                warn={isNg}
                big
              />
              <div className="min-w-0 pb-1 text-hmi-sub font-bold text-gray-600">
                <div className="whitespace-nowrap tabular-nums">
                  기준 {cnt ? cnt.expected : "—"}개
                </div>
                <div className="whitespace-nowrap text-hmi-cap font-semibold text-gray-500">
                  {stageLabel(curStage)}
                </div>
              </div>
            </div>
          )}

          {/* 표면 모드: 항목별 점수와 기준. 길이 칸("편차 — mm")을 비워 두지 않는다. */}
          {surfaceMode && scores.length > 0 && (
            <div className="grid flex-none grid-cols-3 gap-2" data-testid="surface-metrics">
              {scores.map((sc) => (
                <ScoreCell key={sc.code} sc={sc} />
              ))}
            </div>
          )}

          {/* 길이 모드: 편차가 판단의 근거이므로 크게, 측정·기준은 보조로. */}
          {!countMode && !surfaceMode && (
            <>
              <div className="flex flex-none items-end gap-4" data-testid="length-metrics">
                <Metric
                  label="편차"
                  value={fmtDeviation(result.deviation_mm)}
                  unit="mm"
                  warn={result.length_verdict === Verdict.NG}
                  big
                />
                <div className="min-w-0 pb-1 text-hmi-sub font-bold text-gray-600">
                  <div className="whitespace-nowrap tabular-nums">
                    측정 {fmtMm(result.meas_length_mm)}
                  </div>
                  <div className="whitespace-nowrap tabular-nums">
                    기준 {fmtMm(result.ref_length_mm)}
                  </div>
                </div>
              </div>
              <ToleranceGauge
                deviationMm={result.deviation_mm}
                tolPlusMm={tolPlusMm}
                tolMinusMm={tolMinusMm}
              />
            </>
          )}

          {/* 재확인을 입력했으면 그 사실을 남긴다 — 저장됐는지 화면에서 알 수 있어야 한다. */}
          {reviewed && <ReviewedNote result={result} missCodes={missCodes} />}
        </div>

        {isNg && onReview && (
          <button
            type="button"
            onClick={() => onReview(result)}
            className={
              reviewed
                ? "min-h-tap w-full flex-none rounded-xl border-4 border-gray-500 bg-white text-hmi-body font-black text-gray-800 active:scale-95"
                : "min-h-tap w-full flex-none rounded-xl bg-ng text-hmi-num font-black text-white shadow active:scale-95"
            }
            data-testid="open-review"
            data-reviewed={reviewed ? "yes" : "no"}
          >
            {reviewed ? "재확인 다시 입력" : "재확인 입력"}
          </button>
        )}

        {/* 양품 판정: 실제로는 불량일 때 누르는 버튼(미검 입력). 양품 화면은 조용해야 하므로
            무채색 테두리 버튼으로 둔다 — 색은 이상 상태에만 쓴다. */}
        {!isNg && onReview && (
          <button
            type="button"
            onClick={() => onReview(result)}
            className="flex min-h-tap w-full flex-none items-center justify-center gap-3 rounded-xl border-4 border-gray-400 bg-white px-4 text-hmi-body font-black text-gray-800 active:scale-95"
            data-testid="open-miss"
            data-reviewed={reviewed ? "yes" : "no"}
          >
            <span className="text-gray-500">
              <CrossIcon />
            </span>
            {reviewed ? "재확인 다시 입력" : "실제로는 불량 — 미검 입력"}
          </button>
        )}
      </div>

      {/* 우: 판정 오버레이(측정선·끝단이 그려진 이미지). 눌러서 전체 화면으로. */}
      <button
        type="button"
        onClick={onZoomImage ? () => onZoomImage(result) : undefined}
        disabled={!onZoomImage}
        aria-label="판정 이미지 크게 보기"
        className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border-4 border-gray-300 bg-white text-left enabled:active:scale-[0.99]"
        data-testid="zoom-image"
      >
        <ImageView
          label="판정 이미지"
          inspectionId={result.id}
          kind="result"
          fill
        />
        {onZoomImage && <ZoomHint />}
      </button>
    </section>
  );
}

/** "누르면 커진다" 표지 — 사진이 버튼이라는 것을 알려 준다. */
export function ZoomHint() {
  return (
    <span
      className="pointer-events-none absolute bottom-2 right-2 flex items-center gap-2 rounded-lg bg-black/70 px-3 py-1.5 text-hmi-sub font-bold text-white"
      data-testid="zoom-hint"
    >
      <ZoomIcon />
      눌러서 크게 보기
    </span>
  );
}

function ScoreCell({ sc }: { sc: SurfaceScore }) {
  const pct = Math.max(0, Math.min(1, sc.score)) * 100;
  const thPct = sc.threshold === null ? null : Math.max(0, Math.min(1, sc.threshold)) * 100;
  return (
    <div
      className={`min-w-0 rounded-xl border-2 px-3 py-2 ${
        sc.over ? "border-ng bg-white" : "border-gray-200 bg-white/80"
      }`}
      data-testid={`surface-${sc.code}`}
      data-over={sc.over ? "yes" : "no"}
    >
      <div className="flex items-center gap-2 text-hmi-sub font-bold text-gray-600">
        {sc.over && (
          <span className="text-ng">
            <CrossIcon />
          </span>
        )}
        <span className="truncate">{sc.name}</span>
      </div>
      <div
        className={`whitespace-nowrap text-hmi-num font-black tabular-nums ${
          sc.over ? "text-ng-fg" : "text-gray-900"
        }`}
      >
        {sc.score.toFixed(2)}
      </div>
      {/* 점수 막대 + 기준선. 색은 벗어났을 때만. */}
      <div className="relative mt-1 h-3 rounded-full bg-gray-200">
        <div
          className={`absolute inset-y-0 left-0 rounded-full ${sc.over ? "bg-ng" : "bg-gray-500"}`}
          style={{ width: `${pct}%` }}
        />
        {thPct !== null && (
          <div
            className="absolute -inset-y-1 w-1 -translate-x-1/2 bg-gray-900"
            style={{ left: `${thPct}%` }}
          />
        )}
      </div>
      <div className="mt-1 whitespace-nowrap text-hmi-cap font-semibold tabular-nums text-gray-500">
        {sc.threshold === null ? "기준 —" : `기준 ${sc.threshold.toFixed(2)}`}
      </div>
    </div>
  );
}

function Metric({
  label,
  value,
  unit,
  warn,
  big,
}: {
  label: string;
  value: string;
  unit: string;
  warn?: boolean;
  /** 판단의 근거가 되는 값(편차·검출)은 크게 — 시선이 먼저 닿아야 한다. */
  big?: boolean;
}) {
  return (
    <div className="min-w-0 overflow-hidden rounded-xl bg-white/80 px-3 py-1">
      <div className="text-hmi-sub font-bold text-gray-600">{label}</div>
      <div
        className={`flex items-baseline gap-2 whitespace-nowrap font-black tabular-nums ${
          big ? "text-hmi-big" : "text-hmi-num"
        } ${warn ? "text-ng-fg" : "text-gray-900"}`}
      >
        {value}
        <span className="text-hmi-body font-bold text-gray-500">{unit}</span>
      </div>
    </div>
  );
}
