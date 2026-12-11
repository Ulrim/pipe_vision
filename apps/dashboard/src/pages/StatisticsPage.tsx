import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchInspectionStats } from "@/api/endpoints";
import { DefectPie } from "@/components/DefectPie";
import { TrendChart } from "@/components/TrendChart";
import { distFromServer, trendFromServer } from "@/lib/stats";
import { dayEndIso, dayStartIso, fmtNum } from "@/lib/format";

/** M11 — 불량유형별 통계 + 월별 추이. 기간/품목 필터. */
export function StatisticsPage(): JSX.Element {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [item, setItem] = useState("");
  const [applied, setApplied] = useState({ from: "", to: "", item: "" });

  // 서버가 전 건을 센다(표본 아님). 종전에는 행 5,000건을 요청했는데 목록 API
  // 상한이 2,000건이라 요청이 실패했다(2026-10-10 점검 지적).
  const { data, isFetching, isError, error } = useQuery({
    queryKey: ["stats-server", applied],
    queryFn: () =>
      // 종료일은 그 날 끝까지 포함(날짜만 보내면 종료일 하루가 빠진다).
      fetchInspectionStats({
        from: dayStartIso(applied.from),
        to: dayEndIso(applied.to),
        item: applied.item,
      }),
  });

  const dist = useMemo(() => distFromServer(data), [data]);
  const trend = useMemo(() => trendFromServer(data), [data]);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">불량유형 통계 · 월별 추이</h1>

      <form className="card flex flex-wrap items-end gap-3 p-4"
        onSubmit={(e) => { e.preventDefault(); setApplied({ from, to, item }); }}>
        <label className="block">
          <span className="label">시작일</span>
          <input type="date" className="input" value={from} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className="block">
          <span className="label">종료일</span>
          <input type="date" className="input" value={to} onChange={(e) => setTo(e.target.value)} />
        </label>
        <label className="block">
          <span className="label">품목</span>
          <input className="input" value={item} placeholder="전체(예: HP16)"
            onChange={(e) => setItem(e.target.value)} />
        </label>
        <button type="submit" className="btn-primary" data-testid="stats-apply">
          적용
        </button>
        {isFetching && <span className="text-sm text-slate-500">집계 중…</span>}
      </form>

      {/* 숫자 요약 — 그림보다 먼저 읽힌다. 불량률은 서버가 센 전체 건수로 계산(표본 아님). */}
      {data && (
        <div className="grid grid-cols-3 gap-3" data-testid="stats-total">
          <Tile k="검사 수" v={`${fmtNum(data.total, 0)}건`} />
          <Tile k="불량(NG)" v={`${fmtNum(data.ng, 0)}건`} tone={data.ng > 0 ? "ng" : undefined} />
          {/* 공식 KPI(공정불량률 ppm)는 KPI 화면이 낸다 — 여기는 고른 기간·품목의 NG 비율. */}
          <Tile
            k="NG 비율"
            v={data.total > 0 ? `${fmtNum((data.ng / data.total) * 100, 3)}%` : "-"}
            sub="불량 ÷ 검사 수"
          />
        </div>
      )}

      {isError && (
        <div className="card bg-ng-bg p-3 text-sm text-ng-fg" data-testid="stats-error">
          통계 조회 실패: {(error as Error)?.message}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card p-4">
          <h2 className="mb-2 font-semibold">불량유형 분포</h2>
          <p className="-mt-1 mb-1 text-xs text-slate-500">
            한 제품에 불량이 둘 이상이면 유형마다 한 번씩 셉니다.
          </p>
          <DefectPie data={dist} />
        </div>
        <div className="card p-4">
          <h2 className="mb-2 font-semibold">월별 불량률 추이</h2>
          <TrendChart data={trend} />
        </div>
      </div>
    </div>
  );
}

function Tile({
  k,
  v,
  sub,
  tone,
}: {
  k: string;
  v: string;
  sub?: string;
  tone?: "ng";
}): JSX.Element {
  return (
    <div className="card p-3 sm:p-4">
      <div className="text-xs text-slate-500">{k}</div>
      <div className={`text-xl font-bold tabular-nums sm:text-2xl ${tone === "ng" ? "text-ng-fg" : ""}`}>{v}</div>
      {sub && <div className="text-xs tabular-nums text-slate-500">{sub}</div>}
    </div>
  );
}
