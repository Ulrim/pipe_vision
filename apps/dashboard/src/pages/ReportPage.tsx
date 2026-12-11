import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  fetchKpiReport,
  fetchKpiReportPreview,
  fetchKpiTargets,
  type ReportFormat,
  type ReportTarget,
} from "@/api/endpoints";
import { buildKpiGauges } from "@/lib/kpi";
import { triggerBlobDownload } from "@/lib/download";
import { fmtNum, currentPeriod, prettyNumberText } from "@/lib/format";
import { ApiError } from "@/api/client";
import { DailyPpmTrend, DefectBar } from "@/components/ReportCharts";

// 흰 바탕 글자 대비 4.5:1 이상(종전 #0ca30c 는 3.3:1 이라 작은 글자로 읽기 어려웠다).
const STATUS_GOOD = "#15803d";
const STATUS_CRITICAL = "#b91c1c";

const PCT_LABEL: Record<"p50" | "p95" | "p99", string> = {
  p50: "절반 (중앙값)",
  p95: "95% (p95)",
  p99: "99% (p99)",
};
const INK = "#52514e";

/**
 * 달성 여부 표기. 색만으로 구분하면 적녹색약 사용자가 판별할 수 없으므로
 * **기호 + 문자 + 색** 3중으로 표기한다(PDF 리포트와 동일 규칙).
 */
function AchievedCell({ achieved }: { achieved: boolean | null }): JSX.Element {
  if (achieved === null) {
    return (
      <span style={{ color: INK }} title="실적을 낼 자료가 아직 없습니다(예: 출하수량 미입력)">
        - 판정보류
      </span>
    );
  }
  return (
    <span
      style={{ color: achieved ? STATUS_GOOD : STATUS_CRITICAL }}
      className="font-semibold"
    >
      {achieved ? "✓ 달성" : "✕ 미달"}
    </span>
  );
}

/** "2026-12" → "2026년 12월". 모르는 꼴은 그대로. */
export function periodLabel(period: string): string {
  const hit = /^(\d{4})-(\d{2})$/.exec(period);
  return hit ? `${hit[1]}년 ${Number(hit[2])}월` : period;
}

/** M12 — 월간 품질 리포트 미리보기 → PDF/엑셀 내보내기. */
export function ReportPage(): JSX.Element {
  const [period, setPeriod] = useState(currentPeriod());
  const [busy, setBusy] = useState<ReportFormat | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // 미리보기는 PDF/XLSX 와 같은 서버 집계를 그대로 받는다(숫자 불일치 방지).
  const { data: preview, isLoading, isError, error } = useQuery({
    queryKey: ["report-preview", period],
    queryFn: () => fetchKpiReportPreview(period),
  });

  // 게이지 목표치도 서버가 단일 출처(GET /kpi/targets) — 미리보기 표와
  // 게이지가 다른 기준을 쓰면 같은 화면 안에서 숫자가 어긋난다.
  const { data: targets } = useQuery({
    queryKey: ["kpi-targets"],
    queryFn: fetchKpiTargets,
    staleTime: 5 * 60_000,
  });

  const summary = preview?.summary;
  const gauges = buildKpiGauges(summary, targets);

  async function download(fmt: ReportFormat): Promise<void> {
    setBusy(fmt);
    setMsg(null);
    try {
      const { blob, filename } = await fetchKpiReport(period, fmt);
      const ext = fmt === "pdf" ? "pdf" : "xlsx";
      triggerBlobDownload(blob, filename ?? `AIVIS_품질리포트_${period}.${ext}`);
      setMsg({ ok: true, text: `${fmt === "pdf" ? "PDF" : "엑셀"} 리포트를 내려받았습니다.` });
    } catch (e) {
      const detail = e instanceof ApiError ? e.message : (e as Error).message;
      setMsg({ ok: false, text: `내려받지 못했습니다: ${detail}` });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">월간 품질 리포트</h1>

      <div className="card flex flex-wrap items-end gap-3 p-4">
        <label className="block">
          <span className="label">대상 월</span>
          <input type="month" className="input" value={period}
            onChange={(e) => setPeriod(e.target.value)} data-testid="report-period" />
        </label>
        <button type="button" className="btn-primary" disabled={busy !== null}
          onClick={() => download("pdf")} data-testid="download-pdf">
          {busy === "pdf" ? "생성 중…" : "PDF 내보내기"}
        </button>
        <button type="button" className="btn-ghost" disabled={busy !== null}
          onClick={() => download("xlsx")} data-testid="download-xlsx">
          {busy === "xlsx" ? "생성 중…" : "엑셀 내보내기"}
        </button>
        {/* 실패는 회색 글자로 지나가면 안 된다 — 색 + 기호로 구분하고 화면 낭독기에도 알린다. */}
        {msg && (
          <span
            className={`text-sm ${msg.ok ? "text-ok-fg" : "text-ng-fg"}`}
            role={msg.ok ? "status" : "alert"}
            data-testid="report-msg"
          >
            <span aria-hidden="true">{msg.ok ? "✓ " : "✕ "}</span>
            {msg.text}
          </span>
        )}
      </div>

      {/* 미리보기 — 내려받을 PDF 와 같은 구성/숫자를 화면에서 먼저 확인한다. */}
      <div className="card p-5" data-testid="report-preview">
        <div className="mb-4 border-b border-slate-200 pb-3">
          <div className="text-sm text-slate-500">AIVIS 월간 품질 리포트</div>
          <div className="text-2xl font-bold">{periodLabel(period)}</div>
        </div>

        {isError ? (
          // 실패했는데 "불러오는 중…" 만 계속 떠 있었다 — 이유를 적는다.
          <div className="rounded-md bg-ng-bg p-3 text-sm text-ng-fg" role="alert" data-testid="report-error">
            <span aria-hidden="true">✕ </span>
            미리보기를 불러오지 못했습니다: {(error as Error)?.message}
          </div>
        ) : isLoading || !preview || !summary ? (
          <div className="py-8 text-center text-sm text-slate-500">미리보기를 불러오는 중…</div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
              {gauges.map((g) => (
                <div key={g.key} className="rounded border border-slate-100 p-3">
                  <div className="text-xs text-slate-500">{g.label}</div>
                  <div className="text-xl font-bold tabular-nums"
                    style={{ color: g.status === "pass" ? "#15803d" : g.status === "warn" ? "#b45309" : "#b91c1c" }}>
                    {fmtNum(g.value, 2)}{g.unit}
                  </div>
                  <div className="text-xs text-slate-500">
                    목표 {g.direction === "lower" ? "≤" : "="} {fmtNum(g.target, 0)}{g.unit} · {g.status === "pass" ? "달성" : g.status === "warn" ? "근접" : "미달"}
                  </div>
                </div>
              ))}
            </div>

            <p className="mt-4 text-sm text-slate-500">
              총 검사 {fmtNum(summary.total_inspected, 0)}건 중 불량 {fmtNum(summary.defect_count, 0)}건,
              평균 처리속도 {fmtNum(summary.avg_proc_time_ms, 1)}ms.
            </p>

            {/* 처리속도 분포 — FAT 기준 300ms/ea 는 평균이 아니라 꼬리를 봐야 한다. */}
            <h2 className="mt-6 mb-1 text-base font-bold">처리속도 분포</h2>
            <p className="mb-2 text-xs text-slate-500">
              검사한 제품 가운데 이 비율이 이 시간 안에 끝났습니다(예: 95% 칸 = 100개 중 95개).
            </p>
            <div className="grid grid-cols-3 gap-3" data-testid="proc-percentiles">
              {(["p50", "p95", "p99"] as const).map((k) => (
                <div key={k} className="rounded border border-slate-100 p-3 text-center">
                  <div className="text-xs text-slate-500">{PCT_LABEL[k]}</div>
                  <div className="text-lg font-bold tabular-nums">
                    {preview.proc_time[k] === null ? "-" : fmtNum(preview.proc_time[k], 0)}
                    {preview.proc_time[k] !== null && (
                      <span className="ml-0.5 text-xs font-normal text-slate-500">ms</span>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {/* KPI 목표 대비 달성(인수 기준) — PDF 와 같은 판정 결과. */}
            <h2 className="mt-6 mb-2 text-base font-bold">KPI 목표 대비 달성 (인수 기준)</h2>
            {/* 좁은 화면에서는 표를 상자 안에서 가로로 민다(칸이 한 글자씩 꺾이지 않게). */}
            <div className="overflow-x-auto">
              <table className="w-full text-xs sm:text-sm" data-testid="target-table">
                <thead>
                  <tr className="bg-slate-50 text-left text-slate-500">
                    <th className="p-1.5 sm:p-2 font-medium">항목</th>
                    <th className="hidden p-1.5 sm:p-2 text-right font-medium sm:table-cell">구축 전</th>
                    <th className="p-1.5 sm:p-2 text-right font-medium">목표</th>
                    <th className="p-1.5 sm:p-2 text-right font-medium">실적</th>
                    <th className="p-1.5 sm:p-2 font-medium">달성 여부</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.targets.map((t: ReportTarget) => (
                    <tr key={t.key} className="border-t border-slate-100">
                      {/* 휴대폰: 항목 이름은 줄바꿈을 허용하고 '구축 전' 은 접는다 — 실적·달성이
                          한 화면에 들어와야 표를 밀지 않고 읽는다. */}
                      <td className="min-w-[6rem] whitespace-normal p-1.5 sm:p-2">{t.label}</td>
                      {/* 값은 서버가 글로 준 그대로 — 천 단위 구분과 뜻 없는 소수 0 만 다듬는다. */}
                      <td className="hidden p-1.5 sm:p-2 text-right tabular-nums text-slate-500 sm:table-cell">{prettyNumberText(t.baseline)}</td>
                      <td className="p-1.5 sm:p-2 text-right tabular-nums">{prettyNumberText(t.target)}</td>
                      <td className="min-w-[4rem] whitespace-normal p-1.5 text-right tabular-nums sm:p-2" title={t.actual}>{prettyNumberText(t.actual)}</td>
                      <td className="p-1.5 sm:p-2">
                        <AchievedCell achieved={t.achieved} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <h2 className="mt-6 mb-2 text-base font-bold">일자별 공정불량률 추세 (ppm)</h2>
            <DailyPpmTrend data={preview.daily} />

            <h2 className="mt-6 mb-2 text-base font-bold">불량유형별 건수</h2>
            <DefectBar data={preview.defects} />
          </>
        )}
      </div>
    </div>
  );
}
