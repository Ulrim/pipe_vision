import { Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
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
    <div data-testid="defect-pie" style={{ width: "100%", height: 280 }}>
      <ResponsiveContainer>
        {/* 위·아래 여백: 바깥 라벨("길이 6건")이 카드 위에서 잘렸다. */}
        <PieChart margin={{ top: 24, right: 24, bottom: 8, left: 24 }}>
          <Pie
            data={rows}
            dataKey="count"
            nameKey="name"
            cx="50%"
            cy="50%"
            outerRadius={84}
            isAnimationActive={false}
            label={(d: { name: string; count: number }) =>
              `${d.name} ${d.count}건 (${total ? Math.round((d.count / total) * 100) : 0}%)`
            }
          >
            {rows.map((d) => (
              <Cell key={d.code} fill={COLORS[d.code] ?? "#64748b"} />
            ))}
          </Pie>
          <Tooltip formatter={(v: number, name: string) => [`${v.toLocaleString()}건`, name]} />
          <Legend />
        </PieChart>
      </ResponsiveContainer>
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
