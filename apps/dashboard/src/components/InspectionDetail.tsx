import { useEffect, useRef } from "react";
import type { InspectionResult } from "@aivis/shared-types";
import type { InspectionImageKind } from "@/api/endpoints";
import { VerdictBadge } from "@/components/VerdictBadge";
import { useAuthedImage } from "@/hooks/useAuthedImage";
import { triggerBlobDownload } from "@/lib/download";
import { fmtDateTime, fmtFixed, fmtNum, fmtSigned } from "@/lib/format";
import { defectLabel } from "@/lib/mes";
import { stageLabel } from "@/lib/stage";

/** M8/M11 — 검사 단건 상세(이미지 경로 + 길이값 + 불량유형 + 처리속도). */
export function InspectionDetail({
  row,
  onClose,
}: {
  row: InspectionResult;
  onClose: () => void;
}): JSX.Element {
  const id = (row.id ?? null) as number | null;
  const closeRef = useRef<HTMLButtonElement>(null);

  // Esc 로 닫고, 열리면 [닫기] 에 초점을 둔다(키보드만으로 열고 닫을 수 있게).
  useEffect(() => {
    closeRef.current?.focus();
  }, []);
  useEffect(() => {
    function onKey(e: KeyboardEvent): void {
      if (e.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`검사 ${row.id ?? ""} 상세`}
      onClick={onClose}
      data-testid="insp-detail"
    >
      <div
        className="card max-h-[90vh] w-full max-w-3xl overflow-y-auto p-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between">
          <h2 className="flex min-w-0 flex-wrap items-center gap-2 text-lg font-bold">
            <VerdictBadge verdict={row.final_verdict} />
            <span>검사 #{row.id} · LOT {row.lot}</span>
          </h2>
          <button type="button" className="btn-ghost shrink-0" onClick={onClose} data-testid="detail-close" ref={closeRef}>
            닫기
          </button>
        </div>

        {/* 판정 오버레이(크게) + 원본(보조) — 인증 fetch→Blob→objectURL. */}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="md:col-span-2">
            <AuthedImagePane id={id} kind="result" label="판정 결과 사진" lot={row.lot} />
          </div>
          <div className="md:col-span-1">
            <AuthedImagePane id={id} kind="raw" label="원본 사진" lot={row.lot} />
          </div>
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-2 text-sm md:grid-cols-3">
          <Row k="품목" v={row.item_code} />
          <Row k="검사시각" v={fmtDateTime(row.inspected_at)} />
          <Row k="스테이션" v={row.cam_id} />
          <Row k="검사 모드" v={stageLabel(row.inspection_stage)} />
          <Row k="작업지시" v={row.work_order || "-"} />
          <Row k="기준길이(mm)" v={fmtFixed(row.ref_length_mm, 3)} />
          <Row k="측정길이(mm)" v={fmtFixed(row.meas_length_mm, 3)} />
          <Row
            k="편차(mm)"
            v={
              <span className={row.length_verdict === "NG" ? "font-bold text-ng-fg" : undefined}>
                {fmtSigned(row.deviation_mm, 3)}
              </span>
            }
          />
          {row.meas_temp_c != null && (
            <Row k="제품 온도" v={`${fmtNum(row.meas_temp_c, 1)}℃ (길이는 20℃ 환산)`} />
          )}
          {/* 표면 점수는 0~1(높을수록 결함에 가깝다). 그 모드가 보지 않은 항목은 "-". */}
          <Row k="유분기 점수" v={fmtNum(row.oil_score, 4)} />
          <Row k="변색 점수" v={fmtNum(row.discolor_score, 4)} />
          <Row k="스크래치 점수" v={fmtNum(row.scratch_score, 4)} />
          <Row k="판정 신뢰도" v={fmtNum(row.confidence, 4)} />
          <Row k="처리속도(ms)" v={fmtNum(row.proc_time_ms, 0)} />
          <Row k="MES 연계" v={row.mes_synced ? "완료" : "대기"} />
          {row.manual_verdict && <Row k="작업자 재확인" v={row.manual_verdict} />}
        </dl>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <span className="text-sm text-slate-500">불량유형</span>
          <span className="text-sm font-semibold" data-testid="detail-defects">
            {(row.defect_codes ?? []).map((c) => `${defectLabel(c)}(${c})`).join(", ") || "없음"}
          </span>
          {row.review_flag && (
            // 호박색 글자(#d97706)는 옅은 바탕에서 대비가 모자랐다 — 진한 글자로.
            <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-900">
              <span aria-hidden="true">⚠ </span>재확인 대상
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

function AuthedImagePane({
  id,
  kind,
  label,
  lot,
}: {
  id: number | null;
  kind: InspectionImageKind;
  label: string;
  lot: string;
}): JSX.Element {
  const { url, loading, status, error, blob } = useAuthedImage(id, kind);

  const onDownload = (): void => {
    if (!blob) return;
    triggerBlobDownload(blob, `${lot}_${id}_${kind}.jpg`);
  };

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs font-medium text-slate-500">{label}</span>
        {url && (
          <button
            type="button"
            className="text-xs text-brand hover:underline"
            onClick={onDownload}
            data-testid={`img-download-${kind}`}
          >
            내려받기
          </button>
        )}
      </div>
      <div
        className="flex aspect-video items-center justify-center overflow-hidden rounded border border-slate-200 bg-slate-50 text-xs text-slate-500"
        data-testid={`img-pane-${kind}`}
      >
        {loading ? (
          <span data-testid={`img-loading-${kind}`}>불러오는 중…</span>
        ) : url ? (
          <img
            src={url}
            alt={label}
            className="h-full w-full object-contain"
            data-testid={`img-${kind}`}
          />
        ) : (
          <span data-testid={`img-empty-${kind}`}>
            {error && status === 404
              ? "사진 없음(보관기간이 지났거나 저장하지 않은 검사)"
              : error
                ? "사진을 불러오지 못했습니다"
                : "사진 없음"}
          </span>
        )}
      </div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }): JSX.Element {
  return (
    <div>
      <dt className="text-xs text-slate-500">{k}</dt>
      <dd className="tabular-nums">{v}</dd>
    </div>
  );
}
