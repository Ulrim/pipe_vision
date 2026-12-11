/**
 * 현장 HMI 상단 바 (CLAUDE.md §5 M10).
 *
 * 파이 7인치 LCD(800x480)에서 화면 높이의 대부분은 **판정**이 써야 한다.
 * 이전 헤더는 로고·연결배지·계정·상태스트립·소리버튼이 세로로 쌓여 화면의
 * 48% 를 먹었고, 정작 작업자가 볼 OK/NG 는 접힘선 아래로 밀려 스크롤해야
 * 보였다. 그래서 상단 바를 **한 줄(약 52px)** 로 압축한다:
 *
 *   [ 모드 · 품목 · LOT ]      [ 검출 n/m ] [ 검사기/연결 상태 ] [ 시각 ] [ ≡ ]
 *
 * **2026-12-11 (15.6" FHD 실측 후)**: 오른쪽 묶음이 20px(3.5mm) 글자·30x37px 버튼이라
 * 2m 거리에서 "연결 끊김"·"검사기 응답 없음" 이 읽히지 않았고 메뉴는 장갑 손가락으로
 * 누를 수 없었다. 상태 글자를 28~36px 로, 메뉴 버튼을 84px(15mm)로 키웠다. 상단바는
 * 약 100px 이 되지만 1080px 화면에서는 본문이 충분히 남는다(낮은 화면은 비례 축소).
 *
 * 표기 원칙: 상태는 색 단독이 아니라 기호+한국어를 함께 쓴다(색약 고려).
 * 로그아웃 등 관리 동작은 평소 숨기고 ⋯ 버튼 뒤에 둔다 — 현장에서 실수로
 * 누르면 검사 화면이 사라지기 때문이다.
 */
import { useEffect, useState } from "react";
import { useLiveStore } from "@/store/liveStore";
import { useAuthStore } from "@/store/authStore";
import { stageLabel } from "@/lib/stage";
import { CAM_ID } from "@/lib/config";
import { useLiveHealth, type HealthMark } from "@/hooks/useLiveHealth";
import { CheckIcon, CrossIcon, MenuIcon, WarnIcon } from "./Icons";

function Mark({ mark }: { mark: HealthMark }) {
  if (mark === "check") return <CheckIcon />;
  if (mark === "cross") return <CrossIcon />;
  if (mark === "warn") return <WarnIcon />;
  return <span aria-hidden>•</span>;
}

// 고성능 HMI 규칙: 정상(검사 중)은 무채색 — 색은 이상 상태 전용.
const TONE = {
  ok: "bg-white text-gray-600 border-gray-300",
  warn: "bg-amber-100 text-amber-900 border-amber-500",
  bad: "bg-ng-bg text-ng-fg border-ng",
  idle: "bg-gray-100 text-gray-600 border-gray-300",
} as const;

export function HmiHeader() {
  const latest = useLiveStore((s) => s.latest);
  const status = useLiveStore((s) => s.status);
  const session = useAuthStore((s) => s.session);
  const logout = useAuthStore((s) => s.logout);
  const soundEnabled = useLiveStore((s) => s.soundEnabled);
  const toggleSound = useLiveStore((s) => s.toggleSound);
  const [menuOpen, setMenuOpen] = useState(false);
  const health = useLiveHealth();

  // 시계: 교대·이력 확인에 쓰이므로 분 단위면 충분(초는 시선을 뺏는다).
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 20_000);
    return () => clearInterval(id);
  }, []);

  // 품목/LOT: 최신 검사결과 우선, 없으면 워커 하트비트(오더 전환 즉시 반영).
  const itemCode = latest?.item_code ?? status?.item_code ?? null;
  const lot = status?.lot ?? latest?.lot;
  // 수집용 LOT: 하트비트가 최신, 없으면 마지막 결과(서버가 실어 준 플래그).
  const training =
    status?.training ?? (latest as { training?: boolean } | null)?.training ?? false;
  // 검사 모드: 하트비트가 가장 최신(모드 전환 직후, 첫 결과 전에도 보인다).
  const stage = status?.stage ?? latest?.inspection_stage ?? null;
  // 스테이션: 화면이 고정된 카메라(?cam=)가 있으면 그것, 아니면 지금 들어온 것.
  // 2대 구성에서 "이 화면이 어느 라인인가" 를 한 번에 알게 한다.
  const camId = CAM_ID ?? status?.cam_id ?? latest?.cam_id ?? null;

  // 검출 개수는 **지금 들어오는 신호**일 때만 믿는다. 연결이 끊겼거나 검사기가 멈추면
  // 마지막 숫자가 남아 "검출 18/20" 이 지금 상황처럼 보인다 — 그때는 감춘다.
  const showDetected = status && !health.frozen && !status.waiting;
  const mismatch = !!status && status.detected !== status.expected;

  return (
    <header
      // 폭이 모자라면(세로 태블릿) 오른쪽 묶음이 아랫줄로 내려간다 — 품목을 "S…" 로 자르지 않는다.
      className="relative flex flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b-2 border-gray-300 bg-white px-3 py-2"
      data-testid="hmi-header"
    >
      {/* 현재 무엇을 검사 중인가 — 작업자가 가장 먼저 확인하는 정보.
          모드를 품목보다 앞에 둔다: 같은 품목이라도 길이/표면/개수 중 무엇을
          보는지에 따라 NG 의 뜻이 다르다(현장 요구 2026-10-05). */}
      <div className="flex min-w-0 items-center gap-3">
        {/* 수집용 LOT 경고 — 학습 데이터 수집이 끝나고 LOT 을 되돌리지 않으면
            그 뒤 생산 실적이 KPI·MES 에서 통째로 빠진다. 잊지 않게 가장 앞에 크게. */}
        {training && (
          <span
            className="whitespace-nowrap rounded-lg border-2 border-sky-700 bg-sky-100 px-3 py-1 text-hmi-body font-black text-sky-900"
            role="status"
            data-testid="header-training"
            title="LOT 이 수집용(TRAIN-…)입니다. 생산을 시작하면 LOT 을 바꾸세요."
          >
            <span aria-hidden className="mr-1">◆</span>
            데이터 수집 중 · KPI 제외
          </span>
        )}
        <span
          className="whitespace-nowrap rounded-lg border-2 border-gray-800 bg-gray-800 px-3 py-1 text-hmi-body font-black text-white"
          data-testid="header-stage"
          data-stage={stage ?? ""}
        >
          {stageLabel(stage)}
        </span>
        <span
          className={`flex-none whitespace-nowrap text-hmi-num font-black ${itemCode ? "text-gray-900" : "text-gray-500"}`}
          data-testid="header-item"
        >
          {itemCode ?? "품목 확인 중"}
        </span>
        {lot && (
          <span
            className="truncate text-hmi-sub font-bold text-gray-600"
            data-testid="header-lot"
          >
            <span className="mr-1 text-hmi-cap font-semibold text-gray-500">LOT</span>
            {lot}
          </span>
        )}
        {camId && (
          <span
            className={`whitespace-nowrap rounded-md border-2 px-2 text-hmi-cap font-bold ${
              CAM_ID ? "border-gray-700 text-gray-700" : "border-gray-300 text-gray-500"
            }`}
            data-testid="header-cam"
            data-locked={CAM_ID ? "yes" : "no"}
            title={CAM_ID ? "이 화면은 이 카메라만 봅니다(?cam=)" : "마지막으로 들어온 검사기"}
          >
            {camId}
          </span>
        )}
      </div>

      <div className="ml-auto flex flex-none items-center gap-3">
        {/* 검출 개수(다중 튜브 오더에서 특히 중요). 기준과 다르면 경고색 + 기호. */}
        {showDetected && (
          <span
            className={`hidden whitespace-nowrap rounded-lg border-2 px-3 py-1 text-hmi-sub font-bold tabular-nums sm:inline ${
              mismatch
                ? "border-amber-500 bg-amber-100 text-amber-900"
                : "border-transparent bg-gray-100 text-gray-700"
            }`}
            data-testid="header-detected"
            data-mismatch={mismatch ? "yes" : "no"}
          >
            {mismatch && <WarnIcon className="mr-1 text-amber-600" />}
            검출 {status.detected}/{status.expected}
          </span>
        )}
        {/* 라이브 상태: 기호+문자+색 3중 표기. 이상일수록 크게. */}
        <span
          className={`whitespace-nowrap rounded-lg border-2 px-3 py-1 font-black ${
            health.tone === "bad" || health.tone === "warn" ? "text-hmi-body" : "text-hmi-sub"
          } ${TONE[health.tone]}`}
          role="status"
          data-testid="header-health"
          data-tone={health.tone}
          data-kind={health.kind}
        >
          <span className="mr-1.5">
            <Mark mark={health.mark} />
          </span>
          {health.text}
        </span>
        <span className="whitespace-nowrap text-hmi-sub font-bold tabular-nums text-gray-600">
          {now.toLocaleTimeString("ko-KR", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </span>
        {/* 관리 동작은 메뉴 뒤로 — 현장 오조작 방지. 버튼 자체는 장갑 손가락 크기. */}
        <button
          type="button"
          onClick={() => setMenuOpen((v) => !v)}
          aria-expanded={menuOpen}
          aria-label="설정 메뉴"
          className="flex h-tap w-tap flex-none items-center justify-center rounded-xl border-2 border-gray-300 text-hmi-body text-gray-700 active:scale-95"
          data-testid="header-menu"
        >
          <MenuIcon />
        </button>
      </div>

      {menuOpen && (
        <>
          {/* 바깥을 누르면 닫힌다 — 열어 둔 채 자리를 뜨면 다음 사람이 로그아웃을 누른다. */}
          <button
            type="button"
            aria-label="메뉴 닫기"
            className="fixed inset-0 z-20 cursor-default bg-black/20"
            onClick={() => setMenuOpen(false)}
            data-testid="header-menu-backdrop"
          />
          <div
            className="absolute right-2 top-full z-30 mt-1 flex w-[min(26rem,90vw)] flex-col gap-3 rounded-2xl border-2 border-gray-300 bg-white p-4 shadow-2xl"
            data-testid="header-menu-panel"
          >
            <button
              type="button"
              onClick={() => {
                toggleSound();
                setMenuOpen(false);
              }}
              className="min-h-touch rounded-xl border-2 border-gray-400 px-5 text-left text-hmi-body font-black text-gray-800 active:scale-95"
              data-testid="menu-sound"
            >
              NG 소리 {soundEnabled ? "끄기" : "켜기"}
              <span className="ml-3 text-hmi-cap font-bold text-gray-500">
                지금 {soundEnabled ? "켜짐" : "꺼짐"}
              </span>
            </button>
            <button
              type="button"
              onClick={() => {
                setMenuOpen(false);
                logout();
              }}
              className="min-h-touch rounded-xl border-2 border-gray-400 px-5 text-left text-hmi-body font-black text-gray-800 active:scale-95"
              data-testid="menu-logout"
            >
              로그아웃
              <span className="ml-3 text-hmi-cap font-bold text-gray-500">
                {session?.username}
              </span>
            </button>
          </div>
        </>
      )}
    </header>
  );
}
