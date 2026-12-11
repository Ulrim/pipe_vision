/**
 * 작업자 로그인 모달 (CLAUDE.md §5 M10, §7.4 POST /auth/login).
 *
 * 현장 단말: username/password 입력 → 토큰/역할 저장(한 번 로그인 후 유지).
 * 쓰기 액션(재확인)에서 미인증/401 시 자동으로 열린다.
 * 큰 폰트/버튼 — 현장 가독성·터치 최적화.
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { TokenResponse } from "@aivis/shared-types";
import { login, ApiError } from "@/api/client";
import { useAuthStore } from "@/store/authStore";

export interface LoginModalProps {
  /** 로그인 성공 후 콜백(예: 보류했던 액션 재시도). */
  onSuccess?: (token: TokenResponse) => void;
}

export function LoginModal({ onSuccess }: LoginModalProps) {
  const setSession = useAuthStore((s) => s.setSession);
  const closeLoginPrompt = useAuthStore((s) => s.closeLoginPrompt);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  const mutation = useMutation({
    mutationFn: () => login({ username, password }),
    onSuccess: (tok) => {
      setSession(tok);
      onSuccess?.(tok);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!username || !password || mutation.isPending) return;
    mutation.mutate();
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="작업자 로그인"
      data-testid="login-modal"
    >
      <form
        onSubmit={submit}
        className="w-full max-w-2xl rounded-3xl bg-white p-6 shadow-2xl"
      >
        <h2 className="text-hmi-num font-black">다시 로그인</h2>
        <p className="mt-1 text-hmi-sub font-bold text-gray-600">
          로그인이 만료되었습니다. 로그인하면 재확인이 이어서 저장됩니다.
        </p>

        <label className="mt-5 block text-hmi-sub font-bold text-gray-700">
          아이디
          <input
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            className="mt-2 min-h-touch w-full rounded-xl border-4 border-gray-400 px-4 text-hmi-body font-bold"
            data-testid="login-username"
          />
        </label>

        <label className="mt-4 block text-hmi-sub font-bold text-gray-700">
          비밀번호
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-2 min-h-touch w-full rounded-xl border-4 border-gray-400 px-4 text-hmi-body font-bold"
            data-testid="login-password"
          />
        </label>

        {mutation.isError && (
          <p
            className="mt-3 rounded-xl border-2 border-ng bg-ng-bg px-3 py-2 text-hmi-sub font-black text-ng-fg"
            role="alert"
          >
            로그인하지 못했습니다 —{" "}
            {(mutation.error as ApiError)?.message ?? "알 수 없는 오류"}
          </p>
        )}

        <div className="mt-6 flex justify-end gap-3">
          <button
            type="button"
            onClick={closeLoginPrompt}
            className="min-h-touch rounded-xl border-4 border-gray-400 px-10 text-hmi-body font-black text-gray-700 active:scale-95"
            data-testid="login-cancel"
          >
            취소
          </button>
          <button
            type="submit"
            disabled={!username || !password || mutation.isPending}
            className="min-h-touch rounded-xl border-4 border-gray-900 bg-gray-900 px-12 text-hmi-body font-black text-white active:scale-95 disabled:border-gray-300 disabled:bg-gray-200 disabled:text-gray-400"
            data-testid="login-submit"
          >
            {mutation.isPending ? "로그인 중…" : "로그인"}
          </button>
        </div>
      </form>
    </div>
  );
}
