/**
 * 불량유형 뱃지 (CLAUDE.md §7.2: LEN/OIL/DIS/SCR/COUNT/MULTI).
 *
 * 작업자 화면에는 **한국어 이름**만 적는다(길이·유분기·변색·스크래치·개수·복합).
 * 코드(LEN 등)는 관리자 화면·CSV·MES 의 말이라 여기서는 data-defect·title 에만 남긴다.
 */
import type { DefectCode } from "@aivis/shared-types";
import { codeLabel } from "@/lib/stage";

export interface DefectBadgesProps {
  codes: DefectCode[] | null | undefined;
  size?: "sm" | "md";
}

export function DefectBadges({ codes, size = "md" }: DefectBadgesProps) {
  if (!codes || codes.length === 0) return null;
  const sz = size === "sm" ? "text-hmi-cap px-2 py-0.5" : "text-hmi-sub px-3 py-1";
  return (
    <div className="flex flex-wrap gap-2" data-testid="defect-badges">
      {codes.map((c) => (
        <span
          key={c}
          className={`inline-flex items-center whitespace-nowrap rounded-md bg-ng font-black text-white ${sz}`}
          data-defect={c}
          title={c}
        >
          {codeLabel(c)}
        </span>
      ))}
    </div>
  );
}
