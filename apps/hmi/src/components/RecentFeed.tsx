/**
 * 최근 검사 이력 — 하단 압축 스트립 (M10 보조).
 *
 * 설계 근거(파이 7" 800x480 실측 후 재설계):
 * - 이전에는 우측 세로 목록이라 판정 영역을 좁혔고, 480px 화면에서는 잘려서
 *   보이지도 않았다. 작업자에게 필요한 건 **흐름**("방금 몇 개나 나갔고 불량이
 *   몰리고 있나")이지 개별 행의 상세가 아니다. 상세는 관리자 웹의 일이다.
 * - 그래서 하단 한 줄(약 56px)로 압축한다:
 *      누적 카운터(검사 n · 불량 m)  +  최근 결과 타일(최신이 왼쪽)
 * - 타일은 색 단독이 아니라 ✓/✕ 기호를 함께 쓴다(색약 고려). NG 타일은
 *   눌러서 재확인할 수 있고 터치 타겟은 44px 이상.
 * - **색 규칙(고성능 HMI)**: 양품 타일은 무채색, NG 타일만 빨강. 그래야
 *   조용한 회색 줄에서 빨강이 튀어 불량이 몰리는 구간이 한눈에 보인다.
 *
 * **타일에 시각을 찍지 않는다.** 전에는 모든 타일이 `✕ 오전 12:40` 처럼 같은
 * 분을 반복해서, 12칸이 사실상 같은 글자였다 — 480px 화면의 귀한 한 줄을
 * 쓰면서 아무것도 알려주지 않았다. 작업자가 이 줄에서 읽어야 하는 것은
 * "불량이 몰리는가, 어떤 불량이 반복되는가" 다. 그래서 NG 타일에는 **불량유형**
 * (LEN/OIL/DIS/SCR)을 찍고 양품 타일은 기호만 남겨 좁힌다. 그러면
 * `✓ ✓ ✓ ✕LEN ✕LEN ✕LEN ✓` 처럼 **길이 쪽으로 쏠리기 시작했다**는 신호가
 * 한눈에 보인다. 정확한 시각은 읽을 수 있게 aria-label 에만 남긴다.
 *
 * **2026-12-11 (15.6" FHD 실제 화면을 보고 다듬음)**: 타일이 44px(7.8mm)이라 장갑
 * 손가락으로 누르기 어려웠다 → 84px(15mm, 낮은 화면은 비례 축소). 불량유형은 코드
 * (LEN/OIL)가 아니라 작업자의 말(길이/유분기)로 적는다 — 코드는 관리자 화면·CSV 의
 * 것이다. 재확인을 마친 불량은 흰 바탕으로 바뀌어 "아직 안 본 것" 만 빨강으로 남는다.
 *
 * **카운터는 '오늘 · 이 LOT' 을 센다(새로고침해도 남는다).** 종전에는 화면에 남은 타일을
 * 셌다 — 새로고침·재부팅하면 0 이 됐고, 목록이 가득 차면 더 늘지도 않았다. 지금은 스토어의
 * 집계(lib/tally)를 받는다. 무엇을 센 숫자인지 카운터 아래에 한 줄로 적는다 — 이전 기록을
 * 불러오지 못했을 때는 '화면을 켠 뒤부터' 라고 사실대로.
 * - **제품 수와 판 수를 섞지 않는다**: 개수 확인(크레이트 1판)은 '검사 n' 에 넣지 않고
 *   '개수 확인 n판' 으로 따로 적는다(§7.2).
 * - **검사기 판정 수는 재확인으로 바뀌지 않는다.** 재확인 결과(불량 아님·미검)가 있으면 옆에
 *   '재확인 반영 불량 n' 을 따로 적는다.
 * - **확인 안 한 불량 n** 버튼: 타일이 화면 밖으로 밀려났어도 남은 것을 연다.
 *
 * **양품 타일도 누른다(미검 입력).** 검사기가 양품으로 본 것을 작업자가 실제 불량으로
 * 입력하는 길이다. 단일은 그 건의 재확인 화면이, 다발은 튜브 번호 고르기가 열린다.
 * 미검으로 입력한 건은 타일에 '미검 입력됨' 으로 남는다.
 */
import type { InspectionResult } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import type { BatchGroup } from "@/lib/batching";
import { RECENT_BATCHES, type RestoreState } from "@/store/liveStore";
import { codeLabel, codesText, missCodesOf } from "@/lib/stage";
import { actualNg, isMiss, tallyRows, type Counts, type Tally } from "@/lib/tally";
import { CheckIcon, CrossIcon } from "./Icons";

/** 화면 폭에 들어가는 만큼만(넘치면 가로 스크롤 대신 잘라낸다).
 *  타일에서 시각을 빼 좁아진 만큼 더 많은 이력을 보여준다 — 패턴을 읽으려면
 *  최근 몇 개가 아니라 흐름이 보여야 한다.
 *
 *  liveStore 의 보존 건수가 이 값에 맞춰져 있다(RECENT_BATCHES × 배치 최대
 *  크기). 두 값이 어긋나면 타일 자리는 18칸인데 데이터가 2칸치만 남는 식이
 *  된다. 그래서 같은 상수를 쓴다. */
const MAX_TILES = RECENT_BATCHES;

/** NG 배치의 대표 불량유형. 여러 개면 가장 많이 나온 코드(반복되는 문제). */
export function dominantDefect(batch: BatchGroup): string | null {
  const counts = new Map<string, number>();
  for (const t of batch.tubes) {
    for (const c of t.defect_codes ?? []) {
      if (c === "MULTI") continue; // 복합 표식은 유형이 아니다
      counts.set(c, (counts.get(c) ?? 0) + 1);
    }
  }
  let best: string | null = null;
  let bestN = 0;
  for (const [code, n] of counts) {
    if (n > bestN) {
      best = code;
      bestN = n;
    }
  }
  return best;
}

export interface RecentFeedProps {
  batches: BatchGroup[];
  /** 한 건을 연다 — 불량이면 재확인, 양품이면 미검 입력. */
  onSelect?: (r: InspectionResult) => void;
  /** 다발 타일에서 다시 볼 튜브를 고르게 한다(미확인 불량이 없는 판). */
  onSelectBatch?: (batch: BatchGroup) => void;
  /** 오늘·이 LOT 집계(스토어). 없으면 넘겨받은 타일에서 센다. */
  tally?: Tally;
  /** 아직 재확인하지 않은 불량(최신이 앞). */
  pending?: InspectionResult[];
  /** 이전 기록 불러오기 상태 — 카운터가 무엇을 센 숫자인지 적는 데 쓴다. */
  restore?: RestoreState;
  /** 하루치를 다 읽지 못했다 — 숫자가 실제보다 적다. */
  partial?: boolean;
  /** 이 화면에서 입력한 미검의 불량 유형(검사 id → 유형). */
  missCodes?: Record<number, string[]>;
}

/** 카운터가 무엇을 센 숫자인지 한 줄로. */
function scopeNote(restore: RestoreState | undefined): string | null {
  if (restore === "ready") return "오늘 · 이 LOT";
  if (restore === "loading") return "이전 기록 불러오는 중…";
  if (restore === "failed") return "화면을 켠 뒤부터 — 이전 기록을 불러오지 못했습니다";
  return null;
}

function fmt(n: number): string {
  return n.toLocaleString("ko-KR");
}

/** 재확인 결과가 검사기 판정과 달랐던 건이 있을 때만: "재확인 반영 불량 4 (미검 +1 · 불량 아님 −0)". */
function ReviewedCounts({ c, unit, testid }: { c: Counts; unit: string; testid: string }) {
  if (c.falseAlarm === 0 && c.miss === 0) return null;
  const parts: string[] = [];
  if (c.miss > 0) parts.push(`미검 +${fmt(c.miss)}`);
  if (c.falseAlarm > 0) parts.push(`불량 아님 −${fmt(c.falseAlarm)}`);
  return (
    <div
      className="flex flex-none flex-col justify-center border-l-2 border-gray-300 pl-4"
      data-testid={testid}
      title="재확인(작업자 확인) 결과를 반영한 수"
    >
      <span className="text-hmi-cap font-bold leading-tight text-gray-600">재확인 반영</span>
      <span className="whitespace-nowrap text-hmi-sub font-black tabular-nums leading-tight text-gray-900">
        불량 <span data-testid={`${testid}-ng`}>{fmt(actualNg(c))}</span>
        {unit}
        <span className="ml-2 text-hmi-cap font-bold text-gray-600">{parts.join(" · ")}</span>
      </span>
    </div>
  );
}

export function RecentFeed({
  batches,
  onSelect,
  onSelectBatch,
  tally: given,
  pending = [],
  restore,
  partial = false,
  missCodes,
}: RecentFeedProps) {
  // 집계를 받지 못했으면(시험·단독 사용) 타일에서 센다 — 제품과 판을 가르는 규칙은 같다.
  const tally = given ?? tallyRows(batches.flatMap((b) => b.tubes));
  const { product, crate } = tally;
  // 개수 확인만 하는 스테이션에서는 '검사 0 · 불량 0' 을 띄우지 않는다.
  const showProduct = product.n > 0 || crate.n === 0;
  const note = scopeNote(restore);
  const plus = partial ? "+" : "";
  const nextPending = pending[0] ?? null;

  return (
    <footer
      className="flex flex-none items-center gap-4 border-t-2 border-gray-300 bg-white px-3 py-2"
      data-testid="recent-feed"
    >
      <div className="flex flex-none flex-col justify-center" data-restore={restore ?? ""}>
        <div
          className="flex items-baseline gap-2 leading-none"
          title={partial ? "기록이 많아 일부만 셌습니다 — 실제는 이보다 많습니다" : undefined}
        >
          {showProduct && (
            <>
              <span className="text-hmi-sub font-bold text-gray-600">검사</span>
              <span
                className="text-hmi-num font-black tabular-nums leading-none text-gray-900"
                data-testid="recent-total"
              >
                {fmt(product.n)}
                {plus}
              </span>
              <span className="ml-2 text-hmi-sub font-bold text-gray-600">불량</span>
              <span
                className={`text-hmi-num font-black tabular-nums leading-none ${
                  product.ng > 0 ? "text-ng-fg" : "text-gray-400"
                }`}
                data-testid="recent-ng-count"
              >
                {fmt(product.ng)}
                {plus}
              </span>
            </>
          )}
          {crate.n > 0 && (
            <>
              <span className={`text-hmi-sub font-bold text-gray-600 ${showProduct ? "ml-4" : ""}`}>
                개수 확인
              </span>
              <span
                className="text-hmi-num font-black tabular-nums leading-none text-gray-900"
                data-testid="recent-crate-total"
              >
                {fmt(crate.n)}
                {plus}
                <span className="text-hmi-sub font-bold text-gray-600">판</span>
              </span>
              <span className="ml-2 text-hmi-sub font-bold text-gray-600">불일치</span>
              <span
                className={`text-hmi-num font-black tabular-nums leading-none ${
                  crate.ng > 0 ? "text-ng-fg" : "text-gray-400"
                }`}
                data-testid="recent-crate-ng"
              >
                {fmt(crate.ng)}
                {plus}
              </span>
            </>
          )}
        </div>
        {note && (
          <span
            className="mt-1 whitespace-nowrap text-hmi-cap font-bold leading-tight text-gray-500"
            data-testid="recent-scope"
          >
            {note}
          </span>
        )}
      </div>

      {showProduct && <ReviewedCounts c={product} unit="" testid="recent-reviewed" />}
      {crate.n > 0 && <ReviewedCounts c={crate} unit="판" testid="recent-crate-reviewed" />}

      {/* 아직 재확인하지 않은 불량 — 타일이 밀려났어도, 새로고침한 뒤에도 여기 남는다.
          빨강으로 채우지 않는다: 바로 옆의 '아직 안 본 불량' 타일과 알람 줄이 이미 빨강이라
          이것까지 채우면 하단이 온통 빨강이 된다. 테두리·글자 + 건수만 채운 알약으로. */}
      {nextPending && (
        <button
          type="button"
          disabled={!onSelect}
          onClick={() => onSelect?.(nextPending)}
          className="flex h-tap flex-none items-center gap-2 rounded-xl border-4 border-ng bg-white px-4 text-hmi-sub font-black text-ng-fg active:scale-95"
          data-testid="pending-badge"
          data-count={pending.length}
          aria-label={`확인 안 한 불량 ${pending.length}건 — 눌러서 재확인 입력`}
        >
          <span className="text-ng">
            <CrossIcon />
          </span>
          <span className="whitespace-nowrap">확인 안 한 불량</span>
          <span
            className="rounded-lg bg-ng px-3 text-hmi-body tabular-nums text-white"
            data-testid="pending-count"
          >
            {fmt(pending.length)}
          </span>
        </button>
      )}

      {batches.length === 0 ? (
        <span className="flex h-tap items-center text-hmi-sub font-bold text-gray-500">
          {restore === "loading" ? "이전 기록을 불러오는 중입니다…" : "아직 검사한 제품이 없습니다"}
        </span>
      ) : (
        <ul className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden">
          {batches.slice(0, MAX_TILES).map((b, i) => (
            <BatchTile
              key={b.key ?? `b-${i}`}
              batch={b}
              onSelect={onSelect}
              onSelectBatch={onSelectBatch}
              missCodes={missCodes}
            />
          ))}
        </ul>
      )}
    </footer>
  );
}

function BatchTile({
  batch,
  onSelect,
  onSelectBatch,
  missCodes,
}: {
  batch: BatchGroup;
  onSelect?: (r: InspectionResult) => void;
  onSelectBatch?: (batch: BatchGroup) => void;
  missCodes?: Record<number, string[]>;
}) {
  const isNg = batch.verdict === Verdict.NG;
  const ngTubes = batch.tubes.filter((t) => t.final_verdict === Verdict.NG);
  // 아직 재확인하지 않은 불량이 남았는가. 다 봤으면 타일이 조용해진다.
  const pending = ngTubes.filter((t) => !t.manual_verdict);
  // 검사기는 양품으로 봤는데 작업자가 실제 불량으로 입력한 것(미검).
  const missTubes = batch.tubes.filter(isMiss);
  const hasMiss = missTubes.length > 0;
  const reviewed = isNg && pending.length === 0;

  // 누르면 무엇이 열리는가.
  //  1) 아직 안 본 불량이 있으면 그 첫 번째의 재확인(가장 급한 것).
  //  2) 다발이면 튜브 번호 고르기(양품 튜브의 미검 입력·재확인 고치기).
  //  3) 단일이면 그 건 — 불량은 재확인 다시 입력, 양품은 미검 입력.
  let open: (() => void) | null = null;
  if (pending[0] && onSelect) {
    const first = pending[0];
    open = () => onSelect(first);
  } else if (batch.isBatch && onSelectBatch) {
    open = () => onSelectBatch(batch);
  } else if (onSelect) {
    const one = batch.isBatch ? ngTubes[0] : batch.tubes[0];
    if (one) open = () => onSelect(one);
  }

  const time = new Date(batch.inspected_at).toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  const defect = isNg ? dominantDefect(batch) : null;
  // 단일 미검 건의 불량 유형(이 화면에서 고른 값 또는 모드에서 정해지는 값).
  const single = batch.isBatch ? null : batch.tubes[0];
  const missTypes =
    single && isMiss(single)
      ? codesText(missCodesOf(single, single.id != null ? missCodes?.[single.id] : null))
      : "";
  // 불량 = 빨강 채움(눌러야 할 것). 재확인을 마친 불량·미검으로 입력한 양품 = 흰 바탕 + 빨강 테두리.
  const tone = isNg
    ? reviewed
      ? "border-ng bg-white text-ng-fg"
      : "border-ng bg-ng text-white"
    : hasMiss
      ? "border-ng bg-white text-ng-fg"
      : "border-gray-300 bg-white text-gray-500";
  const missLabel = hasMiss
    ? batch.isBatch
      ? ` 미검 입력 ${missTubes.length}개`
      : ` 미검 입력됨${missTypes ? ` ${missTypes}` : ""}`
    : "";

  return (
    <li className="flex-none">
      <button
        type="button"
        disabled={!open}
        onClick={() => open?.()}
        data-testid={batch.isBatch ? "batch-feed-row" : "feed-row"}
        data-verdict={batch.verdict}
        data-reviewed={reviewed ? "yes" : "no"}
        data-miss={hasMiss ? "yes" : "no"}
        aria-label={`${time} ${
          isNg
            ? `불량 ${batch.ngCount}개${defect ? ` ${codeLabel(defect)}` : ""}${reviewed ? " 재확인 완료" : ""}`
            : "양품"
        }${missLabel}`}
        title={time}
        className={`flex h-tap items-center justify-center gap-1.5 rounded-xl border-4 text-hmi-sub font-black ${
          // 누를 수 있는 타일은 장갑 손가락 폭을 지킨다(양품 타일도 이제 누른다).
          isNg || open ? "min-w-tap px-3" : "px-2.5"
        } ${tone} ${open ? "active:scale-95" : "cursor-default"}`}
      >
        {/* 단일 미검 건은 실제로 불량이다 — 가위표로 바꾼다. 다발은 판의 판정 그대로. */}
        {isNg || (hasMiss && !batch.isBatch) ? <CrossIcon /> : <CheckIcon />}
        {batch.isBatch && (
          <span className="tabular-nums">
            {isNg ? batch.ngCount : batch.total}
          </span>
        )}
        {/* 불량유형만 적는다 — 반복되는 유형이 보여야 공정 쏠림을 읽는다. */}
        {defect && (
          <span data-testid="feed-defect" data-defect={defect}>
            {codeLabel(defect)}
          </span>
        )}
        {hasMiss && (
          <span className="whitespace-nowrap" data-testid="feed-miss">
            {batch.isBatch ? `미검 ${missTubes.length}` : "미검 입력됨"}
          </span>
        )}
      </button>
    </li>
  );
}
