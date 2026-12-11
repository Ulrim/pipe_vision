/**
 * 연결·검사기 이상 경고 띠 (M6/M10 — "끊김 시 마지막 상태 유지").
 *
 * 마지막 상태를 **유지하되 지금 것처럼 보이면 안 된다.** 종전에는 서버가 끊겨도 화면
 * 구석의 20px 배지만 빨갛게 바뀌고 본문은 마지막 "양품" 을 128px 로 계속 띄웠다
 * (2026-12-11 실측). 2m 떨어진 작업자에게는 정상 화면과 구별되지 않는다 — 그 사이
 * 지나간 제품은 검사 결과가 화면에 오지 않았는데도 통과한 것처럼 보인다.
 *
 * 그래서 새 결과가 들어올 길이 막히면(연결 끊김·검사기 응답 없음·카메라 오류) 본문
 * 흐름 안에 띠를 띄운다. 알람 띠(AlarmBanner)와 같은 자리·같은 방식이라 판정을 가리지
 * 않는다. 판정 패널을 흐리게 하는 것은 App 이 `frozen` 으로 한다.
 */
import { useLiveStore } from "@/store/liveStore";
import { useLiveHealth } from "@/hooks/useLiveHealth";
import { WarnIcon } from "./Icons";

export function LinkBanner() {
  const health = useLiveHealth();
  const attempts = useLiveStore((s) => s.reconnectAttempts);
  const error = useLiveStore((s) => s.status?.error ?? null);
  const hasResult = useLiveStore((s) => s.latest !== null);
  if (!health.frozen) return null;

  let title: string;
  let detail: string;
  if (health.kind === "disconnected") {
    title = "검사 서버와 연결이 끊겼습니다";
    detail = `다시 연결하는 중…${attempts > 1 ? ` (${attempts}번째 시도)` : ""}`;
  } else if (health.kind === "stale") {
    title = "검사기에서 신호가 오지 않습니다";
    detail = "검사기(카메라 쪽 장치)의 전원과 연결을 확인하세요";
  } else {
    title = "카메라 오류 — 촬영하지 못했습니다";
    // 검사기가 보낸 원문은 개발자용이지만 숨기지 않는다(전화로 불러 줄 수 있게 작게).
    detail = error ? `검사기 보고: ${error}` : "카메라 연결을 확인하세요";
  }

  return (
    <div
      role="alert"
      data-testid="link-banner"
      data-kind={health.kind}
      className="flex items-center gap-3 rounded-xl border-4 border-amber-600 bg-amber-100 px-4 py-2 text-amber-950"
    >
      <span className="flex-none text-hmi-num text-amber-700">
        <WarnIcon />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-hmi-body font-black leading-tight">{title}</p>
        <p className="truncate text-hmi-sub font-bold leading-tight text-amber-900">
          {detail}
          {hasResult && " · 화면의 판정은 마지막으로 받은 결과입니다"}
        </p>
      </div>
    </div>
  );
}
