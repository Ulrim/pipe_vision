import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { InspectionResult } from "@aivis/shared-types";
import { Verdict } from "@aivis/shared-types";
import { fetchInspections, type InspectionQuery } from "@/api/endpoints";
import { Pagination } from "@/components/Pagination";
import { VerdictBadge } from "@/components/VerdictBadge";
import { InspectionDetail } from "@/components/InspectionDetail";
import { LotSummaryCard } from "@/components/LotSummaryCard";
import { dayEndIso, dayStartIso, fmtFixed, fmtNum, fmtSigned, fmtTimeShort } from "@/lib/format";
import { defectLabel } from "@/lib/mes";
import { rowsToCsv, triggerBlobDownload } from "@/lib/download";
import { STAGE_OPTIONS, stageLabel } from "@/lib/stage";

const PAGE_SIZE = 25;

interface Filters {
  lot: string;
  item: string;
  from: string;
  to: string;
  verdict: string;
  /** 스테이션(카메라) — 2대 구성에서 라인별 조회. */
  cam: string;
  /** 검사 모드. */
  stage: string;
}
const EMPTY: Filters = { lot: "", item: "", from: "", to: "", verdict: "", cam: "", stage: "" };

const CSV_COLUMNS = [
  { key: "id", header: "id" },
  { key: "lot", header: "lot" },
  { key: "item_code", header: "item_code" },
  { key: "cam_id", header: "cam_id" },
  { key: "inspection_stage", header: "inspection_stage" },
  { key: "inspected_at", header: "inspected_at" },
  { key: "meas_length_mm", header: "meas_length_mm" },
  { key: "deviation_mm", header: "deviation_mm" },
  { key: "final_verdict", header: "final_verdict" },
  { key: "defect_codes", header: "defect_codes" },
  { key: "proc_time_ms", header: "proc_time_ms" },
];

/** M11 — LOT별 검사이력 조회(필터 조합 + 서버 페이지네이션). */
export function InspectionsPage(): JSX.Element {
  // 입력 중인 필터(폼)와 적용된 필터(조회)를 분리.
  const [form, setForm] = useState<Filters>(EMPTY);
  const [applied, setApplied] = useState<Filters>(EMPTY);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<InspectionResult | null>(null);

  const query: InspectionQuery = useMemo(
    () => ({
      lot: applied.lot,
      item: applied.item,
      // 날짜만 보내면 종료일 하루가 빠진다 — 그 날의 처음·끝 시각으로 바꿔 보낸다.
      from: dayStartIso(applied.from),
      to: dayEndIso(applied.to),
      verdict: applied.verdict,
      cam_id: applied.cam,
      stage: applied.stage,
      limit: PAGE_SIZE,
      offset,
    }),
    [applied, offset],
  );

  const { data, isFetching, isError, error } = useQuery({
    queryKey: ["inspections", query],
    queryFn: () => fetchInspections(query),
  });

  const rows = data ?? [];

  function applyFilters(): void {
    setOffset(0);
    setApplied(form);
  }
  function reset(): void {
    setForm(EMPTY);
    setApplied(EMPTY);
    setOffset(0);
  }
  function downloadCsv(): void {
    const csv = rowsToCsv(rows as unknown as Record<string, unknown>[], CSV_COLUMNS);
    triggerBlobDownload(
      new Blob([csv], { type: "text/csv;charset=utf-8" }),
      `inspections_${applied.lot || "all"}.csv`,
    );
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">검사이력 조회</h1>

      {/* 필터 조합 검색 */}
      {/* form: 칸에서 Enter 를 치면 바로 검색된다(버튼까지 마우스를 옮기지 않게). */}
      <form className="card grid grid-cols-2 gap-3 p-4 md:grid-cols-4 lg:grid-cols-8"
        onSubmit={(e) => { e.preventDefault(); applyFilters(); }}>
        <Field label="LOT">
          <input className="input w-full" value={form.lot} data-testid="filter-lot"
            placeholder="예: L261211-04"
            onChange={(e) => setForm({ ...form, lot: e.target.value })} />
        </Field>
        <Field label="품목">
          <input className="input w-full" value={form.item} data-testid="filter-item"
            placeholder="예: HP16"
            onChange={(e) => setForm({ ...form, item: e.target.value })} />
        </Field>
        <Field label="시작일">
          <input type="date" className="input w-full" value={form.from} data-testid="filter-from"
            onChange={(e) => setForm({ ...form, from: e.target.value })} />
        </Field>
        <Field label="종료일">
          <input type="date" className="input w-full" value={form.to} data-testid="filter-to"
            onChange={(e) => setForm({ ...form, to: e.target.value })} />
        </Field>
        <Field label="판정">
          <select className="input w-full" value={form.verdict} data-testid="filter-verdict"
            onChange={(e) => setForm({ ...form, verdict: e.target.value })}>
            <option value="">전체</option>
            <option value={Verdict.OK}>OK</option>
            <option value={Verdict.NG}>NG</option>
          </select>
        </Field>
        {/* 2대 구성: 라인(카메라)·모드로 나눠 본다. 개수 확인 행은 제품이 아니라
            크레이트 1판이므로 길이 행과 섞어 보면 헷갈린다. */}
        <Field label="스테이션">
          <input className="input w-full" value={form.cam} data-testid="filter-cam"
            placeholder="예: PI-CAM1"
            onChange={(e) => setForm({ ...form, cam: e.target.value })} />
        </Field>
        <Field label="검사 모드">
          <select className="input w-full" value={form.stage} data-testid="filter-stage"
            onChange={(e) => setForm({ ...form, stage: e.target.value })}>
            <option value="">전체</option>
            {STAGE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </Field>
        <div className="flex items-end gap-2">
          <button type="submit" className="btn-primary whitespace-nowrap" data-testid="apply-filters">
            검색
          </button>
          <button type="button" className="btn-ghost whitespace-nowrap" onClick={reset}>
            초기화
          </button>
        </div>
      </form>

      {/* LOT 으로 검색하면 그 LOT 의 종합 판정(길이·표면·개수 합친 결론)을 먼저 보여준다. */}
      {applied.lot && <LotSummaryCard lot={applied.lot} />}

      <div className="flex items-center justify-between gap-3">
        {/* 서버는 전체 건수를 주지 않는다(limit/offset). "25건" 만 적으면 전체가 25건인
            줄 안다 — 지금 보이는 쪽의 건수라고 적는다. 전체 건수는 불량통계 화면. */}
        <div className="text-sm text-slate-500" data-testid="insp-count" aria-live="polite">
          {isFetching ? "조회 중…" : `이 쪽 ${rows.length}건`}
          {!isFetching && rows.length > 0 && (
            <span className="hidden sm:inline"> · 줄을 누르면 사진과 상세가 열립니다</span>
          )}
        </div>
        <button type="button" className="btn-ghost" onClick={downloadCsv}
          disabled={rows.length === 0} data-testid="download-csv"
          title="지금 보이는 쪽의 줄만 CSV 로 내려받습니다">
          CSV 다운로드
        </button>
      </div>

      {isError && (
        <div className="card bg-ng-bg p-3 text-sm text-ng-fg">
          조회 실패: {(error as Error)?.message}
        </div>
      )}

      <div className="card overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-left text-slate-500">
            <tr>
              {/* 판정을 맨 앞에 둔다. NG 를 찾으려고 표를 가로지르게 하면 안 된다. */}
              <Th>판정</Th><Th>불량유형</Th><Th right>편차(mm)</Th>
              <Th>검사시각</Th><Th right>측정길이(mm)</Th><Th right>처리(ms)</Th>
              <Th>모드</Th><Th>스테이션</Th>
              <Th>LOT</Th><Th>품목</Th><Th right>번호</Th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && !isFetching && (
              <tr><td colSpan={11} className="p-6 text-center text-slate-500" data-testid="insp-empty">
                {offset > 0
                  ? "더 이상 결과가 없습니다 — [이전] 으로 돌아가세요."
                  : "조건에 맞는 검사 결과가 없습니다. 조건을 줄이거나 [초기화] 를 눌러 보세요."}
              </td></tr>
            )}
            {rows.map((r) => {
              const outOfTol = r.length_verdict === "NG";
              return (
              <tr key={r.id ?? `${r.lot}-${r.inspected_at}`}
                className="cursor-pointer border-t border-slate-100 odd:bg-white even:bg-slate-50/60 hover:bg-sky-50 focus-visible:bg-sky-50"
                // 마우스 없이도 열 수 있게(Tab 으로 줄 이동, Enter·Space 로 상세).
                tabIndex={0}
                aria-label={`검사 ${r.id ?? ""} ${r.final_verdict} 상세 보기`}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSelected(r);
                  }
                }}
                onClick={() => setSelected(r)} data-testid="insp-row">
                <Td><VerdictBadge verdict={r.final_verdict} /></Td>
                <Td>{(r.defect_codes ?? []).map((c) => `${defectLabel(c)}(${c})`).join(", ") || "-"}</Td>
                {/* 공차를 벗어난 편차는 눈에 띄어야 한다 — -0.25 와 19.75 가
                    숫자만으로는 비슷해 보인다. */}
                <Td right>
                  <span className={outOfTol ? "font-bold text-ng-fg" : undefined}>
                    {fmtSigned(r.deviation_mm, 3)}
                  </span>
                </Td>
                <Td>{fmtTimeShort(r.inspected_at)}</Td>
                <Td right>{fmtFixed(r.meas_length_mm, 3)}</Td>
                <Td right>{fmtNum(r.proc_time_ms, 0)}</Td>
                <Td>{stageLabel(r.inspection_stage)}</Td>
                <Td>{r.cam_id}</Td>
                <Td>{r.lot}</Td>
                <Td>{r.item_code}</Td>
                <Td right>{r.id}</Td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <Pagination offset={offset} limit={PAGE_SIZE} pageCount={rows.length}
        onChange={setOffset} />

      {selected && (
        <InspectionDetail row={selected} onClose={() => setSelected(null)} />
      )}
    </div>
  );
}

// label 이 입력을 감싼다 — 글자를 눌러도 칸이 잡히고, 화면 낭독기가 칸 이름을 읽는다.
function Field({ label, children }: { label: string; children: React.ReactNode }): JSX.Element {
  return (
    <label className="block min-w-0">
      <span className="label">{label}</span>
      {children}
    </label>
  );
}
// 숫자 열은 오른쪽 정렬 + 자리 고정(소수점이 한 줄에 서야 크기를 바로 읽는다).
function Th({ children, right }: { children: React.ReactNode; right?: boolean }): JSX.Element {
  return <th className={`px-3 py-2 font-medium ${right ? "text-right" : ""}`}>{children}</th>;
}
function Td({ children, right }: { children: React.ReactNode; right?: boolean }): JSX.Element {
  return <td className={`px-3 py-2 tabular-nums ${right ? "text-right" : ""}`}>{children}</td>;
}
