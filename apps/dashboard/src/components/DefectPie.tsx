import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import type { DefectDist } from "@/lib/stats";
import { defectLabel } from "@/lib/mes";

const COLORS: Record<string, string> = {
  LEN: "#2563eb",
  OIL: "#d97706",
  DIS: "#9333ea",
  SCR: "#dc2626",
  COUNT: "#0891b2",
  MULTI: "#0f766e",
};

/** 불량유형 분포 파이 (Recharts 요약 차트, M11). */
export function DefectPie({ data }: { data: DefectDist[] }): JSX.Element {
  if (data.length === 0) {
    return <Empty label="이 기간에는 불량이 없습니다." />;
  }
  // 이름은 한국어로(코드는 표·내보내기에서만) — "LEN 6" 은 사무실 사람이 못 읽는다.
  const rows = data.map((d) => ({ ...d, name: defectLabel(d.code) }));
  const total = rows.reduce((n, d) => n + d.count, 0);
  return (
    <div data-testid="defect-pie">
      <div style={{ width: "100%", height: 240 }}>
        <ResponsiveContainer>
          {/* 위·아래 여백: 바깥 라벨이 카드 위에서 잘렸다. */}
          <PieChart margin={{ top: 24, right: 24, bottom: 24, left: 24 }}>
            <Pie
              data={rows}
              dataKey="count"
              nameKey="name"
              cx="50%"
              cy="50%"
              outerRadius={80}
              isAnimationActive={false}
              // 조각 옆에는 짧게 건수만 — 이름·비율까지 적으면 휴대폰 폭에서 양옆이 잘렸다.
              label={(d: { count: number }) => `${d.count}건`}
            >
              {rows.map((d) => (
                <Cell key={d.code} fill={COLORS[d.code] ?? "#64748b"} />
              ))}
            </Pie>
            <Tooltip formatter={(v: number, name: string) => [`${v.toLocaleString()}건`, name]} />
          </PieChart>
        </ResponsiveContainer>
      </div>
      {/* 범례는 그림 밖의 글 목록으로 — 좁은 화면에서 그림과 겹치지 않고, 색 없이도 읽힌다. */}
      <ul className="mt-1 flex flex-wrap justify-center gap-x-4 gap-y-1 text-sm" data-testid="defect-legend">
        {rows.map((d) => (
          <li key={d.code} className="flex items-center gap-1.5 whitespace-nowrap">
            <span
              aria-hidden="true"
              className="inline-block h-3 w-3 rounded-sm"
              style={{ backgroundColor: COLORS[d.code] ?? "#64748b" }}
            />
            <span className="font-medium text-slate-700">{d.name}</span>
            <span className="tabular-nums text-slate-600">
              {d.count.toLocaleString()}건 ({total ? Math.round((d.count / total) * 100) : 0}%)
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Empty({ label }: { label: string }): JSX.Element {
  return (
    <div className="flex h-[280px] items-center justify-center text-sm text-slate-500">
      {label}
    </div>
  );
}
