/**
 * 작업지시 선택 — 라인에서 작업자가 MES 작업지시를 직접 고른다 (2026-12-02).
 *
 * 종전엔 사무실 PC 의 대시보드에서 품질관리자 계정으로 "검사기에 오더 내리기" 를 눌러야
 * 품목·LOT 이 바뀌었다. 현장 작업자는 이 화면만 보므로 여기서 고를 수 있어야 한다.
 *
 * - 목록: MES 의 진행 중·계획 작업지시(10초마다 갱신). 지금 검사기에 걸린 것이 맨 위.
 * - 행을 누르면 **확인 단계**를 거쳐 적용한다(장갑 낀 손의 오터치 한 번으로 LOT 이 바뀌면
 *   그 뒤 검사 결과가 전부 엉뚱한 LOT 에 쌓인다).
 * - 걸린 작업지시는 [작업 완료](MES 완료 → 검사기에서 떼기) 또는 [검사기에서 떼기].
 * - MES 가 꺼져 있어도 이 화면만 안내를 띄운다 — 검사 화면은 영향이 없다. MES 의 401 로
 *   로그아웃하지도 않는다(api/mes.ts).
 *
 * 검사 화면 위에 전체 화면으로 뜬다(OrderSetup·LiveView 와 같은 방식).
 */
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ApiError,
  releaseWorkOrder,
  selectWorkOrder,
  type ActiveOrderView,
} from "@/api/client";
import { completeWorkOrder, fetchOpenWorkOrders, type MesWorkOrder } from "@/api/mes";
import { MES_WORK_ORDERS_KEY, progressText } from "@/hooks/useWorkOrder";
import { WarnIcon } from "./Icons";

export interface WorkOrderPickerProps {
  /** 지금 검사기에 걸린 오더(없으면 null). */
  active: ActiveOrderView | null;
  onClose: () => void;
  /** 작업지시를 적용했다 — 상위가 현재 오더를 다시 읽는다. 이어서 onClose 가 불린다. */
  onApplied?: (order: ActiveOrderView) => void;
  /** 검사기에서 뗐다(완료 포함). 화면은 닫지 않는다 — 보통 바로 다음 작업지시를 고른다. */
  onReleased?: (order: ActiveOrderView | null) => void;
  /** 목록 갱신 주기(ms). */
  pollMs?: number;
}

/** 확인 단계. 목록 갱신으로 행이 사라져도 대상이 유지되게 행을 통째로 들고 있는다. */
type Step =
  | { kind: "list" }
  | { kind: "select"; wo: MesWorkOrder }
  | { kind: "complete"; wo: MesWorkOrder; mesDone: boolean }
  | { kind: "release"; woNo: string; lot: string | null };

/** 상태 배지 — 색만으로 구분하지 않는다(기호 병기). */
const STATUS_BADGE: Record<string, { mark: string; label: string; cls: string }> = {
  RUNNING: { mark: "▶", label: "진행 중", cls: "border-blue-700 bg-blue-50 text-blue-900" },
  PLANNED: { mark: "○", label: "계획", cls: "border-gray-400 bg-gray-50 text-gray-700" },
  DONE: { mark: "■", label: "완료", cls: "border-gray-400 bg-gray-200 text-gray-700" },
  CANCELLED: { mark: "×", label: "취소", cls: "border-gray-400 bg-gray-200 text-gray-700" },
};

/** 걸린 작업지시 맨 위 → 진행 중 → 계획. 같은 묶음 안에서는 서버 순서 그대로. */
export function sortWorkOrders(rows: MesWorkOrder[], activeWo: string | null): MesWorkOrder[] {
  const rank = (w: MesWorkOrder) =>
    activeWo && w.wo_no === activeWo ? 0 : w.status === "RUNNING" ? 1 : 2;
  return rows
    .map((w, i) => ({ w, i }))
    .sort((a, b) => rank(a.w) - rank(b.w) || a.i - b.i)
    .map((x) => x.w);
}

const message = (e: unknown, fallback: string) =>
  e instanceof Error && e.message ? e.message : fallback;

const BTN =
  "min-h-[96px] rounded-2xl border-4 px-8 text-hmi-body font-black active:scale-95 disabled:opacity-60";
const BTN_PLAIN = `${BTN} border-gray-400 bg-white text-gray-800`;
const BTN_BIG =
  "min-h-[clamp(4rem,10.4vh,7rem)] rounded-2xl border-4 text-hmi-num font-black active:scale-95 disabled:opacity-60";

export function WorkOrderPicker({
  active,
  onClose,
  onApplied,
  onReleased,
  pollMs = 10_000,
}: WorkOrderPickerProps) {
  const list = useQuery({
    queryKey: [MES_WORK_ORDERS_KEY],
    queryFn: fetchOpenWorkOrders,
    refetchInterval: pollMs,
    refetchOnMount: "always",
    retry: false,
  });

  // 떼기 직후에는 상위의 현재 오더가 다시 읽힐 때까지 서버 응답을 먼저 믿는다.
  const [override, setOverride] = useState<{ order: ActiveOrderView | null } | null>(null);
  useEffect(() => setOverride(null), [active]);
  const current = override ? override.order : active;
  const activeWo = current?.work_order || null;

  const [step, setStep] = useState<Step>({ kind: "list" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** 선택한 품목이 검사 기준정보에 없다(404) — 일반 오류보다 크게 안내한다. */
  const [missingItem, setMissingItem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const rows = useMemo(
    () => sortWorkOrders(list.data ?? [], activeWo),
    [list.data, activeWo],
  );
  // 걸려 있는데 MES 목록에는 없는 작업지시(이미 완료·취소됐거나 MES 가 꺼짐) — 떼기는 돼야 한다.
  const orphanWo =
    activeWo && !rows.some((w) => w.wo_no === activeWo) && !list.isPending ? activeWo : null;

  function go(next: Step) {
    setError(null);
    setMissingItem(null);
    setNotice(null);
    setStep(next);
  }

  async function apply(wo: MesWorkOrder) {
    setBusy(true);
    setError(null);
    setMissingItem(null);
    try {
      const order = await selectWorkOrder({
        item_code: wo.item_code,
        lot: wo.lot,
        work_order: wo.wo_no,
      });
      onApplied?.(order);
      onClose();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setMissingItem(wo.item_code);
      else setError(message(e, "작업지시 적용에 실패했습니다."));
    } finally {
      setBusy(false);
    }
  }

  /** 검사기에서 떼기. 성공하면 목록으로 돌아간다. */
  async function release(woNo: string, doneInMes: boolean) {
    setBusy(true);
    setError(null);
    try {
      const order = await releaseWorkOrder(woNo);
      setOverride({ order });
      onReleased?.(order);
      setStep({ kind: "list" });
      setNotice(
        doneInMes
          ? `✔ 작업지시 ${woNo} 완료 — 검사기에서 뗐습니다`
          : `✔ 작업지시 ${woNo} 를 검사기에서 뗐습니다`,
      );
      void list.refetch();
    } catch (e) {
      setError(message(e, "검사기에서 떼지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  /** 작업 완료 = MES 완료 → 검사기에서 떼기. MES 가 됐으면 다시 시도는 떼기만 한다. */
  async function complete(wo: MesWorkOrder, mesDone: boolean) {
    if (!mesDone) {
      setBusy(true);
      setError(null);
      try {
        await completeWorkOrder(wo.id);
      } catch (e) {
        setError(message(e, "MES 에 완료를 기록하지 못했습니다."));
        setBusy(false);
        return;
      }
      setStep({ kind: "complete", wo, mesDone: true });
    }
    await release(wo.wo_no, true);
  }

  return (
    <div
      className="fixed inset-0 z-40 flex flex-col bg-white p-4"
      role="dialog"
      aria-modal="true"
      aria-label="작업지시 선택"
      data-testid="work-order-picker"
    >
      <header className="flex flex-none items-center justify-between gap-4 pb-3">
        <div className="flex min-w-0 items-baseline gap-4">
          <h1 className="whitespace-nowrap text-hmi-num font-black text-gray-900">작업지시</h1>
          <span className="truncate text-hmi-body font-bold text-gray-600" data-testid="wo-current">
            {activeWo
              ? `검사 중: ${activeWo} · LOT ${current?.lot ?? "—"}`
              : "검사기에 걸린 작업지시 없음"}
          </span>
        </div>
        <button
          type="button"
          className="min-h-tap flex-none rounded-2xl border-4 border-gray-400 px-10 text-hmi-body font-black text-gray-700 active:scale-95"
          onClick={onClose}
          data-testid="work-order-close"
        >
          닫기
        </button>
      </header>

      {step.kind === "list" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          {notice && (
            <p
              className="flex-none rounded-2xl border-4 border-ok bg-ok-bg px-5 py-3 text-hmi-body font-bold text-ok-fg"
              role="status"
              data-testid="wo-notice"
            >
              {notice}
            </p>
          )}

          {list.isError && (
            <div
              className="flex flex-none items-center justify-between gap-4 rounded-2xl border-4 border-ng bg-ng-bg px-5 py-3"
              role="alert"
              data-testid="wo-mes-error"
            >
              <div className="min-w-0">
                <p className="text-hmi-num font-black text-ng-fg">
                  <WarnIcon className="mr-2" />
                  {message(list.error, "MES 서버에 연결할 수 없습니다")}
                </p>
                <p className="text-hmi-sub font-bold text-ng-fg">
                  검사는 계속됩니다 — 작업지시 목록만 받지 못했습니다.
                  {rows.length > 0 && " 아래는 마지막으로 받은 목록입니다."}
                </p>
              </div>
              <button
                type="button"
                onClick={() => void list.refetch()}
                disabled={list.isFetching}
                data-testid="wo-retry"
                className={`${BTN_PLAIN} flex-none`}
              >
                {list.isFetching ? "확인 중…" : "다시 시도"}
              </button>
            </div>
          )}

          {orphanWo && (
            <div
              className="flex flex-none items-center justify-between gap-4 rounded-2xl border-4 border-gray-900 bg-gray-100 px-5 py-3"
              data-testid="wo-orphan"
            >
              <div className="min-w-0">
                <p className="truncate text-hmi-num font-black text-gray-900">
                  <span className="mr-3 rounded-lg bg-gray-900 px-3 py-1 text-hmi-body text-white">
                    ● 검사 중
                  </span>
                  {orphanWo}
                </p>
                <p className="text-hmi-body font-bold text-gray-600">
                  품목 {current?.item_code} · LOT {current?.lot ?? "—"} — MES 의 진행 중·계획
                  목록에 없습니다
                </p>
              </div>
              <button
                type="button"
                onClick={() => go({ kind: "release", woNo: orphanWo, lot: current?.lot ?? null })}
                data-testid="wo-orphan-release"
                className={`${BTN_PLAIN} flex-none`}
              >
                검사기에서 떼기
              </button>
            </div>
          )}

          {list.isPending ? (
            <p className="m-auto text-hmi-lg font-bold text-gray-500" data-testid="wo-loading">
              작업지시를 불러오는 중…
            </p>
          ) : rows.length === 0 ? (
            !list.isError && (
              <p
                className="m-auto max-w-5xl text-center text-hmi-lg font-bold text-gray-600"
                data-testid="wo-empty"
              >
                진행 중인 작업지시가 없습니다 — 사무실에서 MES 작업지시를 등록하세요
              </p>
            )
          ) : (
            <ul
              className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto overscroll-contain pr-1"
              data-testid="wo-list"
            >
              {rows.map((wo) => (
                <WorkOrderRow
                  key={wo.id}
                  wo={wo}
                  isActive={wo.wo_no === activeWo}
                  onSelect={() => go({ kind: "select", wo })}
                  onComplete={() => go({ kind: "complete", wo, mesDone: false })}
                  onRelease={() => go({ kind: "release", woNo: wo.wo_no, lot: wo.lot })}
                />
              ))}
            </ul>
          )}
        </div>
      )}

      {step.kind === "select" && (
        <Confirm
          testid="wo-confirm-select"
          title="이 작업지시로 검사합니다"
          lines={[
            `작업지시 ${step.wo.wo_no}`,
            `품목 ${step.wo.item_code} · LOT ${step.wo.lot} · 지시 ${step.wo.plan_qty.toLocaleString()}개`,
          ]}
          hint={
            activeWo
              ? `지금 걸린 ${activeWo} 대신 이 작업지시로 바뀝니다. 검사 모드는 그대로입니다.`
              : "검사 모드는 그대로입니다."
          }
          error={error}
          bigError={
            missingItem
              ? `검사 기준정보에 품목 ${missingItem} 가 없습니다 — 품질관리자에게 등록을 요청하세요`
              : null
          }
        >
          <button
            type="button"
            // 기준정보에 없는 품목은 다시 눌러도 같은 답이다 — 등록될 때까지 막는다.
            disabled={busy || missingItem === step.wo.item_code}
            onClick={() => void apply(step.wo)}
            data-testid="wo-apply"
            className={`${BTN_BIG} flex-1 border-gray-900 bg-gray-900 text-white disabled:border-gray-300 disabled:bg-gray-200 disabled:text-gray-400 disabled:opacity-100`}
          >
            {busy ? "적용 중…" : "적용"}
          </button>
          <CancelButton disabled={busy} onClick={() => go({ kind: "list" })} />
        </Confirm>
      )}

      {step.kind === "complete" && (
        <Confirm
          testid="wo-confirm-complete"
          title={`작업 완료 — ${step.wo.wo_no}`}
          lines={[
            "완료하면 검사기에서 이 작업지시를 뗍니다.",
            `양품 ${step.wo.good_qty.toLocaleString()} / 지시 ${step.wo.plan_qty.toLocaleString()}`,
          ]}
          hint={`품목 ${step.wo.item_code} · LOT ${step.wo.lot}`}
          error={
            step.mesDone && error
              ? `MES 에는 완료로 기록했지만 검사기에서 떼지 못했습니다 — ${error}`
              : error
          }
          bigError={null}
        >
          <button
            type="button"
            disabled={busy}
            onClick={() => void complete(step.wo, step.mesDone)}
            data-testid={step.mesDone && error ? "wo-release-retry" : "wo-complete-confirm"}
            className={`${BTN_BIG} flex-1 border-gray-900 bg-gray-900 text-white`}
          >
            {busy
              ? "처리 중…"
              : step.mesDone && error
                ? "검사기에서 떼기 다시 시도"
                : "작업 완료"}
          </button>
          <CancelButton
            disabled={busy}
            label={step.mesDone ? "닫기" : "취소"}
            onClick={() => {
              // MES 는 이미 완료 — 목록을 다시 받아 그 행을 치운다.
              if (step.mesDone) void list.refetch();
              go({ kind: "list" });
            }}
          />
        </Confirm>
      )}

      {step.kind === "release" && (
        <Confirm
          testid="wo-confirm-release"
          title={`검사기에서 떼기 — ${step.woNo}`}
          lines={[
            "검사기에서 이 작업지시를 뗍니다.",
            "MES 의 작업지시는 완료 처리하지 않고 그대로 둡니다.",
          ]}
          hint={`LOT ${step.lot ?? "—"} · 떼고 나면 다음 작업지시를 고를 때까지 LOT 없이 검사됩니다.`}
          error={error}
          bigError={null}
        >
          <button
            type="button"
            disabled={busy}
            onClick={() => void release(step.woNo, false)}
            data-testid="wo-release-confirm"
            className={`${BTN_BIG} flex-1 border-gray-900 bg-gray-900 text-white`}
          >
            {busy ? "처리 중…" : error ? "다시 시도" : "검사기에서 떼기"}
          </button>
          <CancelButton disabled={busy} onClick={() => go({ kind: "list" })} />
        </Confirm>
      )}
    </div>
  );
}

function CancelButton({
  onClick,
  disabled,
  label = "취소",
}: {
  onClick: () => void;
  disabled?: boolean;
  label?: string;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      data-testid="wo-cancel"
      className={`${BTN_BIG} w-[320px] flex-none border-gray-400 bg-white text-gray-700`}
    >
      {label}
    </button>
  );
}

/** 확인 단계 공통 틀 — 무엇이 바뀌는지 크게, 버튼은 아래에 크게. */
function Confirm({
  testid,
  title,
  lines,
  hint,
  error,
  bigError,
  children,
}: {
  testid: string;
  title: string;
  lines: string[];
  hint?: string;
  error: string | null;
  bigError: string | null;
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid={testid}>
      <div className="flex min-h-0 flex-1 flex-col justify-center gap-4 overflow-y-auto rounded-2xl border-4 border-gray-900 bg-gray-50 p-8">
        <h2 className="text-hmi-big font-black text-gray-900">{title}</h2>
        {lines.map((l) => (
          <p key={l} className="text-hmi-num font-black tabular-nums text-gray-900">
            {l}
          </p>
        ))}
        {hint && <p className="text-hmi-body font-bold text-gray-600">{hint}</p>}
        {bigError && (
          <p
            className="rounded-2xl border-4 border-ng bg-ng-bg p-5 text-hmi-body font-black text-ng-fg"
            role="alert"
            data-testid="wo-item-missing"
          >
            <WarnIcon className="mr-2" />
            {bigError}
          </p>
        )}
        {error && (
          <p
            className="rounded-2xl border-4 border-ng bg-ng-bg p-4 text-hmi-body font-black text-ng-fg"
            role="alert"
            data-testid="wo-error"
          >
            <WarnIcon className="mr-2" />
            {error}
          </p>
        )}
      </div>
      <footer className="flex flex-none items-center gap-4 pt-3">{children}</footer>
    </div>
  );
}

function WorkOrderRow({
  wo,
  isActive,
  onSelect,
  onComplete,
  onRelease,
}: {
  wo: MesWorkOrder;
  isActive: boolean;
  onSelect: () => void;
  onComplete: () => void;
  onRelease: () => void;
}) {
  const badge = STATUS_BADGE[wo.status] ?? {
    mark: "·",
    label: wo.status,
    cls: "border-gray-400 bg-gray-50 text-gray-700",
  };
  const statusBadge = (
    <span className={`flex-none whitespace-nowrap rounded-lg border-2 px-3 py-1 text-hmi-sub font-black ${badge.cls}`}>
      {badge.mark} {badge.label}
    </span>
  );
  const body = (
    <>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-3">
          {isActive && (
            <span
              className="flex-none rounded-lg bg-gray-900 px-3 py-1 text-hmi-body font-black text-white"
              data-testid="wo-active-badge"
            >
              ● 검사 중
            </span>
          )}
          {!isActive && statusBadge}
          {/* 번호는 자르지 않는다 — 끝자리만 다른 번호가 여러 줄이라 잘리면 고를 수 없다. */}
          <span className="min-w-0 break-all text-hmi-num font-black text-gray-900">{wo.wo_no}</span>
        </div>
        <div className="mt-1 flex min-w-0 items-center gap-3 text-hmi-body font-bold text-gray-600">
          {/* 걸린 행은 버튼 두 개가 자리를 쓴다 — 번호가 한 줄에 들어가게 상태 배지를 아래로. */}
          {isActive && statusBadge}
          <span className="min-w-0 truncate">
            품목 {wo.item_code} · LOT {wo.lot}
            {wo.customer ? ` · ${wo.customer}` : ""}
          </span>
        </div>
      </div>
      <div className="flex-none text-right">
        <div className="text-hmi-body font-bold text-gray-600">
          지시 <span className="font-black tabular-nums text-gray-900">{wo.plan_qty.toLocaleString()}</span>개
        </div>
        <div className="text-hmi-body font-black tabular-nums text-gray-900" data-testid="wo-progress">
          <span className="font-bold text-gray-600">양품 </span>
          {progressText(wo)}
        </div>
      </div>
    </>
  );

  if (isActive) {
    return (
      <li
        className="flex min-h-[128px] flex-none items-center gap-4 rounded-2xl border-4 border-gray-900 bg-gray-100 px-5 py-2"
        data-testid={`wo-row-${wo.wo_no}`}
        data-active="yes"
      >
        {body}
        <button
          type="button"
          onClick={onComplete}
          data-testid="wo-complete"
          className={`${BTN} flex-none !px-5 border-gray-900 bg-gray-900 text-white`}
        >
          작업 완료
        </button>
        <button type="button" onClick={onRelease} data-testid="wo-release" className={`${BTN_PLAIN} flex-none !px-5`}>
          검사기에서 떼기
        </button>
      </li>
    );
  }
  return (
    <li className="flex-none">
      <button
        type="button"
        onClick={onSelect}
        data-testid={`wo-row-${wo.wo_no}`}
        data-active="no"
        className="flex min-h-[128px] w-full items-center gap-4 rounded-2xl border-4 border-gray-300 bg-white px-5 py-2 text-left active:scale-[0.99] active:bg-gray-100"
      >
        {body}
      </button>
    </li>
  );
}
