/**
 * AIVIS 작업자 HMI 메인 화면 (CLAUDE.md §5 M6/M10).
 *
 * **고정 화면 원칙**
 * 현장 작업자는 설비 앞에서 화면을 힐끗 볼 뿐, 스크롤하지 않는다(장갑도 낀다).
 * 그래서 화면은 `h-full overflow-hidden` 3단 고정 구조다 — 어떤 요소도 본문을
 * 밀어내지 못한다.
 *
 * 이 구조는 7" 800x480 에서 문서 높이가 1011px 이라 **531px 가 잘려** 판정조차
 * 스크롤해야 보이던 문제를 고치며 만들었다. **2026-10-02 화면이 15.6" FHD
 * (1920x1080)로 바뀌었다.** 높이가 2.25배가 되어 잘릴 걱정은 사라졌지만 고정
 * 구조는 그대로 둔다 — 스크롤하지 않는다는 전제가 화면 크기 때문이 아니라
 * **장갑 낀 손과 힐끗 보는 사용 방식** 때문이기 때문이다. 늘어난 높이는 본문
 * (판정·이미지)이 가져간다.
 *
 *   [상단바 ~100px]  모드·품목·LOT / 검출 / 상태 / 시각 / 메뉴
 *   [조작줄 ~92px ]  카메라 보기 | 작업지시 | 오더 설정
 *   [본문  flex-1 ]  판정(초대형) | 판정 이미지     ← 남는 높이를 전부 차지
 *   [하단바 ~100px]  검사·불량 카운터 + 최근 결과 타일
 *
 * (px 는 15.6" FHD 기준 — 늘 떠 있는 버튼을 장갑 하한 84px 로 맞춘 2026-12-11 값.
 *  높이가 낮은 화면에서는 `tap` 토큰이 비례해 줄어 본문을 지킨다.)
 *
 * 어떤 요소도 본문을 밀어내지 못하며(알람은 오버레이), 화면이 커지면 본문이
 * 늘어날 뿐 구조는 같다 — 파이 LCD 와 사무실 PC 가 같은 화면을 본다.
 * - WS /ws/live 구독(자동 재연결, ?token= 으로 JWT 인증).
 * - 화면이 뜰 때·다시 붙을 때 오늘·이 LOT 의 기록을 서버에서 다시 읽는다(useLiveRestore) —
 *   새로고침·재부팅해도 카운터·최근 결과·미확인 불량이 남는다.
 * - 미인증 시 LoginScreen 게이트.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { InspectionResult } from "@aivis/shared-types";
import { useLiveSocket } from "@/hooks/useLiveSocket";
import { useLiveRestore } from "@/hooks/useLiveRestore";
import { CAM_ID } from "@/lib/config";
import { useLiveStore } from "@/store/liveStore";
import { useItemMaster } from "@/hooks/useItemMaster";
import { useBatches } from "@/hooks/useBatches";
import { useAuthStore } from "@/store/authStore";
import { HmiHeader } from "@/components/HmiHeader";
import { AlarmBanner } from "@/components/AlarmBanner";
import { InspectionCard } from "@/components/InspectionCard";
import { BatchCard } from "@/components/BatchCard";
import { RecentFeed } from "@/components/RecentFeed";
import { ReviewDialog } from "@/components/ReviewDialog";
import { TubePicker } from "@/components/TubePicker";
import { LoginScreen } from "@/components/LoginScreen";
import { ImageZoom } from "@/components/ImageZoom";
import { OrderSetup } from "@/components/OrderSetup";
import { LiveView } from "@/components/LiveView";
import { WorkOrderPicker } from "@/components/WorkOrderPicker";
import { LinkBanner } from "@/components/LinkBanner";
import { CameraIcon } from "@/components/Icons";
import { useLiveHealth } from "@/hooks/useLiveHealth";
import { ITEM_MASTER_KEY } from "@/hooks/useItemMaster";
import {
  ACTIVE_ORDER_KEY,
  MES_WORK_ORDERS_KEY,
  progressText,
  useActiveOrderState,
  useWorkOrderProgress,
} from "@/hooks/useWorkOrder";

export default function App() {
  // 전체 로그인 게이트: 세션(토큰)이 없으면 본문 대신 로그인 화면만 렌더.
  const session = useAuthStore((s) => s.session);
  if (!session) {
    return <LoginScreen />;
  }
  return <AppShell />;
}

function AppShell() {
  useLiveSocket();
  const latest = useLiveStore((s) => s.latest);
  // feed 를 배치 키(lot+inspected_at)로 그룹핑. 최신 배치가 맨 앞.
  const batches = useBatches();
  const latestBatch = batches[0] ?? null;
  const status = useLiveStore((s) => s.status);
  const [reviewing, setReviewing] = useState<InspectionResult | null>(null);
  // 다발에서 다시 볼 튜브 고르기(양품 튜브의 미검 입력) — 판의 키만 들고, 내용은 늘 최신 것을 쓴다.
  const [pickingKey, setPickingKey] = useState<string | null>(null);
  const picking = pickingKey ? (batches.find((b) => b.key === pickingKey) ?? null) : null;
  // 재확인 중인 튜브가 다발의 하나면 그 판의 다른 튜브로 옮겨 갈 수 있게 한다.
  const reviewingBatch = reviewing
    ? (batches.find((b) => b.isBatch && b.tubes.some((t) => t.id === reviewing.id)) ?? null)
    : null;
  const [zoomed, setZoomed] = useState<InspectionResult | null>(null);
  // 오더 교체 — 제품 길이가 주문마다 바뀌므로 라인에서 직접 바꿔야 한다.
  const [setupOpen, setSetupOpen] = useState(false);
  // 라이브 뷰 — 설치·점검 때 카메라 위치·초점·노출·검사 영역 맞추기.
  const [liveOpen, setLiveOpen] = useState(false);
  const liveCam = CAM_ID ?? status?.cam_id ?? latest?.cam_id ?? null;
  // 작업지시 선택 — 라인에서 작업자가 MES 작업지시를 직접 고른다(2026-12-02).
  const [woOpen, setWoOpen] = useState(false);
  const queryClient = useQueryClient();
  const { order: activeOrder, settled: orderSettled } = useActiveOrderState(CAM_ID);
  // 새로고침·재연결 뒤 오늘·이 LOT 의 기록을 다시 읽는다. LOT 은 걸린 오더 → 검사기 하트비트 순.
  useLiveRestore({
    camId: CAM_ID,
    lot: activeOrder?.lot ?? status?.lot ?? null,
    ready: orderSettled,
  });
  const tally = useLiveStore((s) => s.tally);
  const pending = useLiveStore((s) => s.pending);
  const restore = useLiveStore((s) => s.restore);
  const restorePartial = useLiveStore((s) => s.restorePartial);
  const missCodes = useLiveStore((s) => s.missCodes);
  // 진척은 MES 에서 온다 — MES 가 꺼져 있으면 진척만 빠진다(오류를 띄우지 않는다).
  const woProgress = useWorkOrderProgress(activeOrder?.work_order);
  const refreshOrder = () => {
    void queryClient.invalidateQueries({ queryKey: [ACTIVE_ORDER_KEY] });
    void queryClient.invalidateQueries({ queryKey: [MES_WORK_ORDERS_KEY] });
  };
  // 공차 밴드를 그리려면 기준정보가 필요하다(검사결과에는 공차가 없다).
  // 품목은 마지막 결과 → 하트비트 → 걸린 오더 순으로 찾는다. 종전에는 결과만 봐서
  // **첫 제품이 지나가기 전에는 [오더 설정]이 잠겨** 길이·모드를 미리 맞출 수 없었다.
  const itemCode = latest?.item_code ?? status?.item_code ?? activeOrder?.item_code ?? null;
  const item = useItemMaster(itemCode);
  // 새 결과가 들어올 길이 막혔는가(연결 끊김·검사기 응답 없음·카메라 오류).
  const health = useLiveHealth();

  /** 조작줄 버튼 공통 모양 — 장갑 손가락 크기(FHD 84px), 낮은 화면은 비례 축소. */
  const BAR_BTN =
    "min-h-tap rounded-2xl border-4 border-gray-400 bg-white px-6 text-hmi-body font-black text-gray-800 active:scale-95 disabled:opacity-40";

  return (
    <div className="relative flex h-full flex-col overflow-hidden bg-gray-100">
      <HmiHeader />

      {/* 조작줄 — 상단바 아래 고정. 카메라 보기 / 작업지시 / 오더 설정. */}
      <div className="flex flex-none gap-2 px-2 pt-2">
        <button
          type="button"
          onClick={() => setLiveOpen(true)}
          disabled={!liveCam}
          data-testid="open-live-view"
          className={`${BAR_BTN} flex flex-none items-center gap-3 whitespace-nowrap`}
        >
          <CameraIcon />
          카메라 보기
        </button>
        <button
          type="button"
          onClick={() => setWoOpen(true)}
          data-testid="open-work-order"
          className={`${BAR_BTN} flex min-w-0 flex-1 flex-col items-start justify-center text-left`}
        >
          {/* 두 줄: 번호·LOT / 진척. 한 줄에 다 넣으면 옆 버튼이 눌려 줄바꿈되고 진척이 잘렸다(1920px 실측). */}
          <span className="w-full truncate leading-tight">
            작업지시
            <span className="ml-3 font-bold text-gray-600" data-testid="work-order-current">
              {activeOrder?.work_order
                ? `${activeOrder.work_order} · LOT ${activeOrder.lot ?? "—"}`
                : "선택 안 됨 — 눌러서 고르기"}
            </span>
          </span>
          {activeOrder?.work_order && woProgress && (
            <span
              className="w-full truncate text-hmi-sub font-bold tabular-nums leading-tight text-gray-600"
              data-testid="work-order-progress"
            >
              양품 {progressText(woProgress)}
            </span>
          )}
        </button>
        <button
          type="button"
          onClick={() => setSetupOpen(true)}
          disabled={!item}
          data-testid="open-order-setup"
          className={`${BAR_BTN} flex-none whitespace-nowrap`}
        >
          오더 설정
          {item && (
            <span className="ml-3 font-bold tabular-nums text-gray-600">
              {item.ref_length_mm}mm +{item.tol_plus_mm}/−{item.tol_minus_mm}
            </span>
          )}
        </button>
      </div>

      {/* 연결·검사기 이상 — 본문 위에 띠로. 평소에는 아무것도 렌더하지 않는다. */}
      <div className="flex-none px-2 pt-2 empty:hidden">
        <LinkBanner />
      </div>

      <main className="flex min-h-0 flex-1 flex-col p-2">
        {/* 최신 그룹이 다중 튜브 배치면 배치 화면, 아니면 단일(하위호환). */}
        {latestBatch?.isBatch ? (
          <BatchCard
            batch={latestBatch}
            onReview={setReviewing}
            onZoomImage={setZoomed}
            onPickTube={(b) => setPickingKey(b.key)}
            frozen={health.frozen}
          />
        ) : (
          <InspectionCard
            result={latest}
            onReview={setReviewing}
            onZoomImage={setZoomed}
            tolPlusMm={item?.tol_plus_mm}
            tolMinusMm={item?.tol_minus_mm}
            item={item}
            stage={status?.stage ?? null}
            missCodes={latest?.id != null ? missCodes[latest.id] : null}
            frozen={health.frozen}
          />
        )}
      </main>

      {/* 알람은 오버레이가 아니라 **흐름 안**에 둔다. 겹쳐 띄우면 판정과
          재확인 버튼을 가려버린다(7" 800x480 시절 실측 확인, 15.6" FHD 로 바뀐
          뒤에도 가림 자체는 같은 문제라 유지). 흐름에 두면 판정 영역이
          그만큼 줄 뿐 스크롤은 생기지 않는다. 평소에는 아무것도 렌더하지
          않으므로 화면을 차지하지도 않는다. */}
      <div className="flex-none px-2 pb-2 empty:hidden">
        <AlarmBanner onReview={setReviewing} />
      </div>

      <RecentFeed
        batches={batches}
        onSelect={setReviewing}
        onSelectBatch={(b) => setPickingKey(b.key)}
        tally={tally}
        pending={pending}
        restore={restore}
        partial={restorePartial}
        missCodes={missCodes}
      />

      {picking && !reviewing && (
        <TubePicker
          batch={picking}
          onPick={(tube) => {
            setPickingKey(null);
            setReviewing(tube);
          }}
          onClose={() => setPickingKey(null)}
        />
      )}

      {reviewing && (
        <ReviewDialog
          // 다른 튜브로 옮기면 고른 값이 남지 않게 새로 연다.
          key={reviewing.id ?? "review"}
          result={reviewing}
          stage={status?.stage ?? null}
          onClose={() => setReviewing(null)}
          onPickOther={
            reviewingBatch
              ? () => {
                  setPickingKey(reviewingBatch.key);
                  setReviewing(null);
                }
              : undefined
          }
        />
      )}

      {zoomed && <ImageZoom result={zoomed} onClose={() => setZoomed(null)} />}

      {liveOpen && liveCam && (
        <LiveView camId={liveCam} onClose={() => setLiveOpen(false)} />
      )}

      {woOpen && (
        <WorkOrderPicker
          active={activeOrder}
          onClose={() => setWoOpen(false)}
          onApplied={refreshOrder}
          onReleased={refreshOrder}
        />
      )}

      {setupOpen && item && (
        <OrderSetup
          item={item}
          onClose={() => setSetupOpen(false)}
          // 저장한 값을 바로 화면에 반영한다. 종전에는 기준정보를 5분간 캐시만 해서,
          // 공차를 바꾸고 다시 열면 **옛 값**이 보였고(저장이 안 된 줄 안다) 공차 밴드와
          // NG 사유의 "(허용 …)" 도 5분 동안 옛 공차로 그려졌다(2026-12-11 실측).
          onSaved={(next) =>
            queryClient.setQueryData([ITEM_MASTER_KEY, next.item_code], next)
          }
          currentStage={status?.stage ?? null}
          camId={CAM_ID}
        />
      )}
    </div>
  );
}
