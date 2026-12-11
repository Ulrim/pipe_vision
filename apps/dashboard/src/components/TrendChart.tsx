import ReactECharts from "echarts-for-react";
import { monthLabel, type MonthlyTrendPoint } from "@/lib/stats";

/** 월별 불량률 추이 (ECharts 고밀도 시계열, M11). */
export function TrendChart({ data }: { data: MonthlyTrendPoint[] }): JSX.Element {
  if (data.length === 0) {
    return (
      <div className="flex h-[280px] items-center justify-center text-sm text-slate-500">
        이 기간에는 검사 기록이 없습니다.
      </div>
    );
  }
  const option = {
    tooltip: {
      trigger: "axis",
      // 값에 단위를 붙인다("0.333" 만으로는 %인지 건수인지 모른다).
      valueFormatter: (v: number | string) => (typeof v === "number" ? v.toLocaleString() : String(v)),
    },
    legend: { data: ["불량률(%)", "검사 수(건)"], top: 0 },
    // containLabel: 축 숫자가 길어져도(2,500 → 25,000) 카드 밖으로 잘리지 않는다.
    grid: { left: 8, right: 8, top: 56, bottom: 8, containLabel: true },
    xAxis: {
      type: "category",
      data: data.map((d) => d.month),
      axisLabel: { formatter: (m: string) => monthLabel(m) },
    },
    yAxis: [
      { type: "value", name: "불량률(%)", min: 0, axisLabel: { formatter: "{value}%" } },
      // 오른쪽 축 눈금선은 끈다 — 두 축의 눈금선이 어긋나 줄이 두 배로 보였다.
      { type: "value", name: "검사 수(건)", min: 0, minInterval: 1, splitLine: { show: false } },
    ],
    series: [
      {
        name: "검사 수(건)",
        type: "bar",
        yAxisIndex: 1,
        barMaxWidth: 56,
        data: data.map((d) => d.total),
        itemStyle: { color: "#cbd5e1" },
      },
      {
        name: "불량률(%)",
        type: "line",
        // 달과 달 사이를 곡선으로 이으면 없는 값을 지어낸다 — 직선.
        smooth: false,
        yAxisIndex: 0,
        symbolSize: 8,
        label: { show: true, formatter: "{c}%", color: "#7f1d1d" },
        data: data.map((d) => Number(d.defectRatePct.toFixed(3))),
        itemStyle: { color: "#dc2626" },
        z: 3,
      },
    ],
  };
  return (
    <div data-testid="trend-chart">
      <ReactECharts option={option} style={{ height: 280 }} notMerge />
    </div>
  );
}
