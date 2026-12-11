/**
 * NG 제품 재확인 입력 다이얼로그 (CLAUDE.md §5 M10, §7.4 PATCH /inspection/{id}/review).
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
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { InspectionResult, ReviewUpdate } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import { submitReview, ApiError } from "@/api/client";
import { useLiveStore } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { LoginModal } from "@/components/LoginModal";
import { useItemMaster } from "@/hooks/useItemMaster";
import { ngReason } from "@/lib/stage";
import { CheckIcon, CrossIcon, WarnIcon } from "./Icons";

export interface ReviewDialogProps {
  result: InspectionResult;
  onClose: () => void;
}

export function ReviewDialog({ result, onClose }: ReviewDialogProps) {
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

  const mutation = useMutation({
    mutationFn: (body: ReviewUpdate) => {
      if (result.id == null) {
        return Promise.reject(new ApiError(0, "검사 ID 없음 — 재확인 불가"));
      }
      return submitReview(result.id, body);
    },
    onSuccess: (updated) => {
      applyReview(updated);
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

  return (
    <>
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="NG 제품 재확인"
      data-testid="review-dialog"
    >
      <div className="flex max-h-full w-full max-w-5xl flex-col gap-4 overflow-y-auto rounded-3xl bg-white p-6 shadow-2xl">
        <div>
          <h2 className="text-hmi-num font-black text-gray-900">재확인 입력</h2>
          <p className="mt-1 text-hmi-sub font-bold text-gray-600" data-testid="review-target">
            품목 {result.item_code} · LOT {result.lot}
            {tubeNo !== null && (
              <span className="ml-2 rounded-lg bg-gray-900 px-3 py-0.5 text-white" data-testid="review-tube">
                {tubeNo}번 튜브
              </span>
            )}
          </p>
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
            앞서 입력한 재확인: 실제 {result.manual_verdict === Verdict.OK ? "양품" : "불량"} — 다시
            저장하면 바뀝니다.
          </p>
        )}

        <fieldset className="grid grid-cols-2 gap-4">
          <legend className="mb-2 text-hmi-body font-bold text-gray-700">
            제품을 직접 확인한 결과를 고르세요
          </legend>
          <ChoiceButton
            label="실제 양품"
            sub="불량이 아니었음"
            active={choice === Verdict.OK}
            tone="ok"
            onClick={() => setChoice(Verdict.OK)}
            testid="review-ok"
          />
          <ChoiceButton
            label="실제 불량"
            sub="불량이 맞음"
            active={choice === Verdict.NG}
            tone="ng"
            onClick={() => setChoice(Verdict.NG)}
            testid="review-ng"
          />
        </fieldset>

        {mutation.isError &&
          !(
            mutation.error instanceof ApiError &&
            mutation.error.status === 401
          ) && (
            <p
              className="rounded-xl border-4 border-ng bg-ng-bg px-4 py-2 text-hmi-body font-black text-ng-fg"
              role="alert"
              data-testid="review-error"
            >
              <WarnIcon className="mr-2" />
              저장하지 못했습니다 —{" "}
              {(mutation.error as ApiError)?.message ?? "알 수 없는 오류"}
            </p>
          )}

        <div className="flex items-center justify-end gap-4">
          {!choice && (
            <p
              className="mr-auto text-hmi-sub font-bold text-gray-600"
              data-testid="review-hint"
            >
              위에서 하나를 고르면 [저장]이 켜집니다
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
          <button
            type="button"
            onClick={submit}
            disabled={!choice || mutation.isPending}
            className="min-h-touch-lg min-w-[18rem] rounded-2xl border-4 border-gray-900 bg-gray-900 px-12 text-hmi-num font-black text-white active:scale-95 disabled:border-gray-300 disabled:bg-gray-200 disabled:text-gray-400"
            data-testid="review-submit"
          >
            {mutation.isPending ? "저장 중…" : "저장"}
          </button>
        </div>
      </div>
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
