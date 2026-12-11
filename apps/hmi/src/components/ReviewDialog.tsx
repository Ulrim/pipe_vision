/**
 * 재확인 입력 다이얼로그 (CLAUDE.md §5 M10, §7.4 PATCH /inspection/{id}/review).
 * 작업자가 수동 확인 결과(manual_verdict)를 입력 → PATCH /inspection/{id}/review.
 * 성공 시 store 의 해당 행 갱신(applyReview).
 *
 * 인증: 재확인은 operator+ 권한(JWT Bearer) 필요(쓰기 액션).
 * - 미인증이면 제출 시 로그인 모달을 띄우고, 로그인 성공 후 자동 재시도.
 * - 토큰 만료(401)도 동일하게 로그인 유도 후 재시도.
 * - 실시간 표시(WS)는 미인증이어도 동작하므로 다이얼로그 열람 자체는 막지 않는다.
 *
 * **2026-12-11 (15.6" FHD 실제 화면을 보고 다듬음)**
 * - 1920px 화면 한가운데 576px 짜리 작은 상자였고 선택 버튼 글자가 24px 이었다 → 상자를
 *   넓히고 선택 버튼을 장갑 권장 크기(112px↑)·아이콘 병기로.
 * - **무엇을 다시 보는지**가 없었다(품목·LOT 뿐). 다발에서는 몇 번 튜브인지, 검사기가 왜
 *   불량으로 봤는지(수치)를 같이 보여 준다 — 그걸 보고 실물과 비교한다.
 * - 고른 쪽이 색으로만 구분됐다 → 테두리·"선택됨" 표시를 함께.
 * - 이미 재확인한 결과를 다시 열면 앞서 입력한 값을 알려 준다.
 *
 * **미검 입력(검사기가 양품으로 본 것을 실제 불량으로)**
 * 종전에는 불량 건만 이 화면을 열 수 있었다. 그러면 오검(검사기 불량 → 실제 양품)만
 * 입력되고 **미검(검사기 양품 → 실제 불량)은 넣을 길이 없어** 검사불량률(§1.1 = 오검+미검)을
 * 낼 수 없다. 이제 양품 건도 연다. 양품 건에서 [실제 불량]을 고르면
 *   1) 어떤 불량인지 고르고(그 검사 모드가 보는 유형만 — 길이 검사면 길이),
 *   2) **한 번 더 확인**받은 뒤 저장한다 — 양품을 불량으로 바꾸는 입력이라 잘못 누르면
 *      생산 실적·검사불량률이 틀어진다.
 * 요청 본문은 불량 건 재확인과 같다(manual_verdict). 불량 유형은 서버에 실을 자리가 없어
 * 이 화면에만 남는다(store missCodes).
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { DefectCode, InspectionResult, ReviewUpdate } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import { submitReview, ApiError } from "@/api/client";
import { useLiveStore } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { LoginModal } from "@/components/LoginModal";
import { useItemMaster } from "@/hooks/useItemMaster";
import { codeLabel, codesText, missCodesOf, missTypeOptions, ngReason } from "@/lib/stage";
import { CheckIcon, CrossIcon, WarnIcon } from "./Icons";

export interface ReviewDialogProps {
  result: InspectionResult;
  onClose: () => void;
  /** 지금 검사 모드 — 행에 모드가 없을 때(옛 행) 고를 수 있는 불량 유형을 정한다. */
  stage?: string | null;
  /** 같은 판의 다른 튜브를 고른다(다발일 때만 넘긴다 — 버튼이 나온다). */
  onPickOther?: () => void;
}

export function ReviewDialog({ result, onClose, stage, onPickOther }: ReviewDialogProps) {
  const [choice, setChoice] = useState<Verdict | null>(null);
  // 사유 문장에 기준값(공차·임계)을 붙이려면 기준정보가 필요하다(캐시된 것을 쓴다).
  const item = useItemMaster(result.item_code);
  const aiNg = result.final_verdict === Verdict.NG;
  const reason = ngReason(result, item);
  const tubeNo =
    typeof result.tube_index === "number" && (result.tube_index > 0 || result.tube_bbox)
      ? result.tube_index + 1
      : null;
  const applyReview = useLiveStore((s) => s.applyReview);
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const loginPromptOpen = useAuthStore((s) => s.loginPromptOpen);
  const openLoginPrompt = useAuthStore((s) => s.openLoginPrompt);

  // --- 미검 입력(양품 건을 실제 불량으로) ---
  const typeOptions = missTypeOptions(result.inspection_stage ?? stage ?? null);
  const savedMiss = useLiveStore((s) =>
    result.id != null ? s.missCodes[result.id] : undefined,
  );
  // 고를 것이 하나뿐이면(길이 검사 = 길이) 미리 골라 둔다.
  const [types, setTypes] = useState<string[]>(() =>
    typeOptions.length === 1 ? typeOptions : [],
  );
  const [confirming, setConfirming] = useState(false);
  /** 이번 입력이 미검인가 — 양품 건을 불량으로. */
  const enteringMiss = !aiNg && choice === Verdict.NG;
  const wasMiss = !aiNg && result.manual_verdict === Verdict.NG;

  const toggleType = (code: string) =>
    setTypes((cur) => (cur.includes(code) ? cur.filter((c) => c !== code) : [...cur, code]));

  const mutation = useMutation({
    mutationFn: (body: ReviewUpdate) => {
      if (result.id == null) {
        return Promise.reject(new ApiError(0, "검사 ID 없음 — 재확인 불가"));
      }
      return submitReview(result.id, body);
    },
    onSuccess: (updated) => {
      applyReview(updated, enteringMiss ? (types as DefectCode[]) : undefined);
      onClose();
    },
    onError: (err) => {
      // 토큰 만료/무효 → 401. 로그인 유도 후 재시도(onSuccess 콜백에서 mutate).
      if (err instanceof ApiError && err.status === 401) {
        openLoginPrompt();
      }
    },
  });

  const runMutation = () => {
    if (!choice) return;
    mutation.mutate({
      manual_verdict: choice,
      review_flag: false,
      operator: result.operator ?? undefined,
    });
  };

  const submit = () => {
    if (!choice) return;
    // 미인증이면 먼저 로그인 유도. 로그인 성공 시 onSuccess 에서 재시도.
    if (!isAuthenticated()) {
      openLoginPrompt();
      return;
    }
    runMutation();
  };

  const saveError = mutation.isError &&
    !(mutation.error instanceof ApiError && mutation.error.status === 401) && (
      <p
        className="rounded-xl border-4 border-ng bg-ng-bg px-4 py-2 text-hmi-body font-black text-ng-fg"
        role="alert"
        data-testid="review-error"
      >
        <WarnIcon className="mr-2" />
        저장하지 못했습니다 —{" "}
        {(mutation.error as ApiError)?.message ?? "알 수 없는 오류"}
      </p>
    );

  const target = (
    <p className="mt-1 text-hmi-sub font-bold text-gray-600" data-testid="review-target">
      품목 {result.item_code} · LOT {result.lot}
      {tubeNo !== null && (
        <span className="ml-2 rounded-lg bg-gray-900 px-3 py-0.5 text-white" data-testid="review-tube">
          {tubeNo}번 튜브
        </span>
      )}
    </p>
  );

  return (
    <>
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={aiNg ? "NG 제품 재확인" : "양품 판정 재확인(미검 입력)"}
      data-testid="review-dialog"
      data-mode={aiNg ? "review" : "miss"}
      data-step={confirming ? "confirm" : "input"}
    >
      {confirming ? (
        /* 미검 저장 전 확인 — 양품을 불량으로 바꾸는 입력이라 한 번 더 묻는다. */
        <div
          className="flex max-h-full w-full max-w-5xl flex-col gap-4 overflow-y-auto rounded-3xl bg-white p-6 shadow-2xl"
          data-testid="miss-confirm"
        >
          <div>
            <h2 className="text-hmi-num font-black text-gray-900">이대로 저장할까요?</h2>
            {target}
          </div>
          <div className="rounded-2xl border-4 border-ng bg-ng-bg px-5 py-4 text-ng-fg">
            <p className="flex items-center gap-3 text-hmi-num font-black">
              <span className="flex-none text-ng">
                <CrossIcon />
              </span>
              <span data-testid="miss-confirm-summary">
                실제 불량 — {codesText(types)}
              </span>
            </p>
            <p className="mt-2 text-hmi-body font-bold">
              검사기는 이 제품을 <b className="font-black">양품</b>으로 봤습니다. 저장하면{" "}
              <b className="font-black">미검(검사기가 놓친 불량)</b>으로 기록됩니다.
            </p>
          </div>
          {saveError}
          <div className="flex items-center justify-end gap-4">
            <button
              type="button"
              onClick={() => setConfirming(false)}
              disabled={mutation.isPending}
              className="min-h-touch-lg rounded-2xl border-4 border-gray-400 px-12 text-hmi-body font-black text-gray-700 active:scale-95"
              data-testid="miss-back"
            >
              돌아가기
            </button>
            <button
              type="button"
              onClick={submit}
              disabled={mutation.isPending}
              className="flex min-h-touch-lg min-w-[22rem] items-center justify-center gap-3 rounded-2xl border-4 border-ng bg-ng px-12 text-hmi-num font-black text-white active:scale-95 disabled:opacity-60"
              data-testid="miss-save"
            >
              <CrossIcon />
              {mutation.isPending ? "저장 중…" : "불량으로 저장"}
            </button>
          </div>
        </div>
      ) : (
      <div className="flex max-h-full w-full max-w-5xl flex-col gap-4 overflow-y-auto rounded-3xl bg-white p-6 shadow-2xl">
        <div className="flex items-start gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-hmi-num font-black text-gray-900" data-testid="review-title">
              {aiNg ? "재확인 입력" : "양품 판정 재확인"}
            </h2>
            {target}
          </div>
          {onPickOther && (
            <button
              type="button"
              onClick={onPickOther}
              className="min-h-touch flex-none rounded-2xl border-4 border-gray-400 px-6 text-hmi-body font-black text-gray-800 active:scale-95"
              data-testid="review-pick-other"
            >
              다른 튜브 고르기
            </button>
          )}
        </div>

        {/* 검사기가 왜 그렇게 봤는가 — 실물과 비교할 기준. */}
        <div
          className={`rounded-2xl border-4 px-4 py-3 text-hmi-body font-black tabular-nums ${
            aiNg ? "border-ng bg-ng-bg text-ng-fg" : "border-gray-300 bg-gray-50 text-gray-800"
          }`}
          data-testid="review-ai"
        >
          <span className="mr-2 text-hmi-sub font-bold text-gray-600">검사기 판정</span>
          {aiNg ? "불량" : "양품"}
          {reason && <span className="ml-3">{reason}</span>}
        </div>

        {result.manual_verdict && (
          <p className="text-hmi-sub font-bold text-gray-700" data-testid="review-previous">
            {wasMiss ? (
              <>
                앞서 미검으로 입력됨: 실제 불량
                {missCodesOf(result, savedMiss).length > 0 &&
                  `(${codesText(missCodesOf(result, savedMiss))})`}{" "}
                — 잘못 넣었으면 [실제 양품]으로 저장해 되돌립니다.
              </>
            ) : (
              <>
                앞서 입력한 재확인: 실제 {result.manual_verdict === Verdict.OK ? "양품" : "불량"} —
                다시 저장하면 바뀝니다.
              </>
            )}
          </p>
        )}

        <fieldset className="grid grid-cols-2 gap-4">
          <legend className="mb-2 text-hmi-body font-bold text-gray-700">
            제품을 직접 확인한 결과를 고르세요
          </legend>
          <ChoiceButton
            label="실제 양품"
            sub={aiNg ? "불량이 아니었음" : "검사기 판정이 맞음"}
            active={choice === Verdict.OK}
            tone="ok"
            onClick={() => setChoice(Verdict.OK)}
            testid="review-ok"
          />
          <ChoiceButton
            label="실제 불량"
            sub={aiNg ? "불량이 맞음" : "검사기가 놓친 불량(미검)"}
            active={choice === Verdict.NG}
            tone="ng"
            onClick={() => setChoice(Verdict.NG)}
            testid="review-ng"
          />
        </fieldset>

        {/* 미검: 어떤 불량인가 — 그 검사 모드가 보는 유형만. */}
        {enteringMiss && (
          <fieldset data-testid="miss-types">
            <legend className="mb-2 text-hmi-body font-bold text-gray-700">
              어떤 불량입니까?
              {typeOptions.length > 1 && (
                <span className="ml-2 text-hmi-sub text-gray-500">여러 개면 모두 고르세요</span>
              )}
            </legend>
            <div className="flex flex-wrap gap-3">
              {typeOptions.map((code) => {
                const on = types.includes(code);
                return (
                  <button
                    key={code}
                    type="button"
                    onClick={() => toggleType(code)}
                    aria-pressed={on}
                    data-testid={`miss-type-${code}`}
                    data-defect={code}
                    className={`flex min-h-touch min-w-[11rem] items-center justify-center gap-2 rounded-2xl border-4 px-6 text-hmi-body font-black active:scale-95 ${
                      on
                        ? "border-gray-900 bg-ng text-white ring-4 ring-gray-900"
                        : "border-ng bg-white text-ng-fg"
                    }`}
                  >
                    {/* 고른 것은 색 + 체크 표시 + 굵은 테두리로(색만으로 가르지 않는다). */}
                    {on && <CheckIcon />}
                    {codeLabel(code)}
                  </button>
                );
              })}
            </div>
            {/* 여러 유형 중 무엇을 골랐는지는 재확인 API 에 실을 자리가 없다. 서버에 남는 것처럼
                보이게 두지 않는다(하나뿐인 모드는 검사 모드가 곧 유형이라 해당 없음). */}
            {typeOptions.length > 1 && (
              <p className="mt-2 text-hmi-cap font-semibold text-gray-500" data-testid="miss-types-note">
                고른 유형은 이 화면에만 표시됩니다 — 기록에는 &lsquo;실제 불량&rsquo;으로 남습니다.
              </p>
            )}
          </fieldset>
        )}

        {saveError}

        <div className="flex items-center justify-end gap-4">
          {(!choice || (enteringMiss && types.length === 0)) && (
            <p
              className="mr-auto text-hmi-sub font-bold text-gray-600"
              data-testid="review-hint"
            >
              {!choice
                ? "위에서 하나를 고르면 [저장]이 켜집니다"
                : "불량 유형을 고르면 [다음]이 켜집니다"}
            </p>
          )}
          <button
            type="button"
            onClick={onClose}
            className="min-h-touch-lg rounded-2xl border-4 border-gray-400 px-12 text-hmi-body font-black text-gray-700 active:scale-95"
            data-testid="review-cancel"
          >
            취소
          </button>
          {enteringMiss ? (
            <button
              type="button"
              onClick={() => setConfirming(true)}
              disabled={types.length === 0}
              className="min-h-touch-lg min-w-[18rem] rounded-2xl border-4 border-gray-900 bg-gray-900 px-12 text-hmi-num font-black text-white active:scale-95 disabled:border-gray-300 disabled:bg-gray-200 disabled:text-gray-400"
              data-testid="review-next"
            >
              다음
            </button>
          ) : (
            <button
              type="button"
              onClick={submit}
              disabled={!choice || mutation.isPending}
              className="min-h-touch-lg min-w-[18rem] rounded-2xl border-4 border-gray-900 bg-gray-900 px-12 text-hmi-num font-black text-white active:scale-95 disabled:border-gray-300 disabled:bg-gray-200 disabled:text-gray-400"
              data-testid="review-submit"
            >
              {mutation.isPending ? "저장 중…" : "저장"}
            </button>
          )}
        </div>
      </div>
      )}
    </div>
      {loginPromptOpen && (
        <LoginModal
          onSuccess={() => {
            // 로그인 성공 → 보류했던 재확인 저장을 자동 재시도.
            runMutation();
          }}
        />
      )}
    </>
  );
}

function ChoiceButton({
  label,
  sub,
  active,
  tone,
  onClick,
  testid,
}: {
  label: string;
  sub: string;
  active: boolean;
  tone: "ok" | "ng";
  onClick: () => void;
  testid: string;
}) {
  // 고른 쪽: 색 채움 + 굵은 검정 테두리 + "선택됨". 안 고른 쪽: 연한 바탕.
  const base =
    tone === "ok"
      ? active
        ? "bg-ok text-white"
        : "bg-ok-bg text-ok-fg"
      : active
        ? "bg-ng text-white"
        : "bg-ng-bg text-ng-fg";
  const ring = active
    ? "border-gray-900 ring-4 ring-gray-900"
    : tone === "ok"
      ? "border-ok"
      : "border-ng";
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      data-testid={testid}
      className={`flex min-h-[9rem] items-center gap-4 rounded-2xl border-4 px-6 text-left active:scale-95 ${base} ${ring}`}
    >
      <span className="flex-none text-hmi-big">
        {tone === "ok" ? <CheckIcon /> : <CrossIcon />}
      </span>
      <span className="min-w-0">
        <span className="block text-hmi-num font-black leading-tight">{label}</span>
        <span className="block text-hmi-sub font-bold opacity-90">
          {active ? "● 선택됨" : sub}
        </span>
      </span>
    </button>
  );
}
