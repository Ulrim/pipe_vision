import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchKpiSummary, fetchKpiTargets } from "@/api/endpoints";
import { KpiGauge } from "@/components/KpiGauge";
import { KpiManualForm } from "@/components/KpiManualForm";
import { buildKpiGauges, procTimeSpec } from "@/lib/kpi";
import { fmtNum, currentPeriod } from "@/lib/format";

/** M12 — KPI 카드(§1.1 목표 대비 현재값 게이지). */
export function KpiPage(): JSX.Element {
  const [period, setPeriod] = useState(currentPeriod());

  const { data, isFetching, isError, error } = useQuery({
    queryKey: ["kpi-summary", period],
    queryFn: () => fetchKpiSummary(period),
  });

  // 목표치는 서버가 단일 출처(GET /kpi/targets). 화면이 자체 상수를 들고 있으면
  // 리포트(PDF)와 다른 기준으로 합격을 찍게 된다.
  const { data: targets } = useQuery({
    queryKey: ["kpi-targets"],
    queryFn: fetchKpiTargets,
    staleTime: 5 * 60_000,
  });

  const gauges = buildKpiGauges(data, targets);
  const procSpec = procTimeSpec(data, targets);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <h1 className="text-xl font-bold">품질 KPI</h1>
        <input
          type="month"
          className="input"
          aria-label="대상 월"
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
          data-testid="kpi-period"
        />
        {isFetching && <span className="text-sm text-slate-500">불러오는 중…</span>}
      </div>

      {isError && (
        <div className="card bg-ng-bg p-3 text-sm text-ng-fg">
          KPI 조회 실패: {(error as Error)?.message}
        </div>
      )}

      {/* 4열 고정이면 지표 5개 중 마지막 하나가 다음 줄에 외톨이로 남는다.
          넓은 화면에서는 5개를 한 줄에 놓고, 좁아지면 3→2→1 로 접는다. */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {gauges.map((g) => (
          <KpiGauge key={g.key} spec={g} />
        ))}
        {procSpec && <KpiGauge spec={procSpec} />}
      </div>

      {data && (
        <div className="card p-4">
          <h2 className="mb-3 font-semibold">상세 집계 ({data.period})</h2>
          {/* 12개를 한 줄로 늘어놓으면 눈이 어디서 끊어야 할지 모른다. 성격이
              다른 묶음(물량 / 판정품질 / 연계·속도 / 수기)으로 나눈다. */}
          <StatGroup title="검사 물량">
            <Stat k="총 검사수" v={fmtNum(data.total_inspected, 0)} />
            <Stat k="불량수" v={fmtNum(data.defect_count, 0)} />
            <Stat k="자동검사 완료" v={fmtNum(data.auto_inspected, 0)} />
            {/* 수집용 LOT(TRAIN-…)은 결함 시료를 일부러 섞어 찍은 학습 데이터라
                전부 뺐다. 몇 건 뺐는지 보여야 "왜 검사수가 적지?" 를 설명할 수 있다. */}
            <Stat k="제외(수집용 LOT)" v={fmtNum(data.excluded_training_count ?? 0, 0)} />
          </StatGroup>
          {/* 오검 = AI NG 인데 사람이 OK, 미검 = AI OK 인데 사람이 NG(놓친 불량).
              재확인 대기는 판정 오류가 아니다 — 아직 사람이 안 본 것. 미검은 AI 가
              OK 라 한 것도 일부 다시 봐야(표본 감사) 알 수 있으므로 표본 수를 함께. */}
          <StatGroup title="판정 품질">
            <Stat k="오검 (AI NG→사람 OK)" v={`${fmtNum(data.misjudge_count, 0)} (${fmtNum(data.misjudge_rate_pct, 2)}%)`} />
            <Stat k="미검 (AI OK→사람 NG)" v={`${fmtNum(data.miss_count, 0)} (${fmtNum(data.miss_rate_pct, 2)}%)`} />
            <Stat k="재확인 대기" v={fmtNum(data.pending_review_count, 0)} />
            <Stat k="재확인 표본" v={fmtNum(data.audited_count, 0)} />
          </StatGroup>
          <StatGroup title="저장·연계·속도">
            <Stat k="저장건수" v={fmtNum(data.stored_count, 0)} />
            <Stat k="MES 연계" v={fmtNum(data.mes_synced_count, 0)} />
            <Stat k="MES 수신 확인" v={fmtNum(data.mes_consumed_count, 0)} />
            <Stat k="연계 방식" v={mesModeLabel(data.mes_mode)} />
            <Stat k="평균 처리속도(ms)" v={fmtNum(data.avg_proc_time_ms, 1)} />
          </StatGroup>
          <StatGroup title="수기 입력 항목">
            <Stat k="Claim 건수(이 달)" v={fmtNum(data.claim_count, 0)} />
            <Stat k="Claim 건수(연 누계)" v={fmtNum(data.claim_count_ytd, 0)} />
            <Stat k="검사 작업공수 지수(구축 전=100)" v={fmtNum(data.workload_index, 2)} />
            <Stat k="수주출하 리드타임(일)" v={fmtNum(data.lead_time_days, 1)} />
            <Stat k="총 출하수량" v={fmtNum(data.shipped_qty, 0)} />
            <Stat k="출하유출 부적합" v={fmtNum(data.leak_defect_qty, 0)} />
            <Stat k="출하유출불량률(ppm)" v={fmtNum(data.shipment_leak_ppm, 1)} />
          </StatGroup>
        </div>
      )}

      <KpiManualForm period={period} summary={data} />
    </div>
  );
}

function StatGroup({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}): JSX.Element {
  return (
    <section className="mb-4 last:mb-0">
      <h3 className="mb-1 border-b border-slate-100 pb-1 text-xs font-semibold tracking-wide text-slate-600">
        {title}
      </h3>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm md:grid-cols-4">
        {children}
      </dl>
    </section>
  );
}

function Stat({ k, v }: { k: string; v: React.ReactNode }): JSX.Element {
  return (
    <div>
      <dt className="text-xs text-slate-500">{k}</dt>
      <dd className="text-lg font-semibold tabular-nums">{v}</dd>
    </div>
  );
}

/** MES 연계를 무엇으로 셌는지 — 가짜 전송은 증빙이 아니라고 화면에 적는다. */
export function mesModeLabel(mode: string | null | undefined): string {
  switch (mode) {
    case "table":
      return "DB 테이블 적재";
    case "rest":
      return "REST(실제 MES)";
    case "rest_fake":
      return "가짜 전송 — 증빙 아님";
    case "rest_unconfigured":
      return "REST 주소 미설정 — 보류";
    default:
      return "-";
  }
}
