import { Fragment, useEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";

export interface NavItem {
  to: string;
  label: string;
  /** 메뉴 묶음(검사·품질 / MES / 장비). 묶음이 바뀌는 자리에 제목 줄을 넣는다. */
  group: "검사·품질" | "MES" | "장비";
}

/**
 * 대시보드 화면 목록(M11~M13 + MES + 현장 장비 모니터링/업데이트). App.tsx 라우트와 1:1 대응.
 * MES 항목은 별도 서버(services/mes) 화면이라 라벨 앞에 "MES" 를 붙여 구분한다 —
 * MES 가 꺼져 있을 때 "왜 이 화면만 안 되지?" 를 메뉴에서부터 짐작할 수 있게.
 */
export const NAV: NavItem[] = [
  { to: "/live", label: "실시간 현황", group: "검사·품질" },
  { to: "/kpi", label: "KPI", group: "검사·품질" },
  { to: "/inspections", label: "검사이력", group: "검사·품질" },
  { to: "/statistics", label: "불량통계", group: "검사·품질" },
  { to: "/report", label: "월간리포트", group: "검사·품질" },
  { to: "/labeling", label: "정답 라벨링", group: "검사·품질" },
  { to: "/master", label: "기준정보", group: "검사·품질" },
  { to: "/mes/orders", label: "MES 작업지시", group: "MES" },
  { to: "/mes/production", label: "MES 생산실적", group: "MES" },
  { to: "/mes/shipping", label: "MES 출하·클레임", group: "MES" },
  { to: "/mes/link", label: "MES 연계현황", group: "MES" },
  { to: "/mes/master", label: "MES 기준정보", group: "MES" },
  { to: "/mes/operations", label: "MES 공정진행", group: "MES" },
  { to: "/mes/stock", label: "MES 자재·재고", group: "MES" },
  { to: "/mes/equipment", label: "MES 설비가동", group: "MES" },
  { to: "/monitor", label: "시스템 모니터링", group: "장비" },
  { to: "/update", label: "프로그램 업데이트", group: "장비" },
];

/** 현재 경로에 대응하는 NAV 라벨(헤더에 "지금 어디 있는지" 표시용). 매칭 없으면 빈 문자열. */
export function useCurrentNavLabel(): string {
  const { pathname } = useLocation();
  const match = NAV.find((n) => pathname === n.to || pathname.startsWith(`${n.to}/`));
  return match?.label ?? "";
}

/**
 * 대시보드 심플 네비게이션(사용자 요청: "평소엔 심플, 필요할 때만 메뉴").
 * 평소엔 "메뉴" 버튼만 노출되고, 클릭 시 전체 화면이 세로 드롭다운으로 펼쳐진다.
 * 바깥 클릭/Esc로 닫히고, 항목 선택 시 이동과 동시에 자동으로 닫힌다.
 */
export function NavMenu(): JSX.Element {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const { pathname } = useLocation();

  // 경로가 바뀌면(항목 클릭으로 이동 등) 메뉴를 닫는다.
  useEffect(() => {
    setOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!open) return;
    function onDocMouseDown(e: MouseEvent): void {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    function onKeyDown(e: KeyboardEvent): void {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDocMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className="relative" ref={containerRef}>
      <button
        type="button"
        className="btn-ghost"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls="dashboard-nav-menu"
        data-testid="nav-menu-button"
        onClick={() => setOpen((v) => !v)}
      >
        <span aria-hidden="true">&#9776;</span> 메뉴
      </button>
      {open && (
        <nav
          id="dashboard-nav-menu"
          role="menu"
          aria-label="대시보드 메뉴"
          data-testid="nav-menu"
          // 화면이 낮으면(가로로 든 휴대폰) 17개가 다 안 들어간다 — 메뉴 안에서 민다.
          className="absolute left-0 top-full z-20 mt-1 max-h-[calc(100vh-5rem)] w-52 overflow-y-auto rounded-md border border-slate-200 bg-white py-1 shadow-lg"
        >
          {NAV.map((n, i) => (
            <Fragment key={n.to}>
              {(i === 0 || NAV[i - 1].group !== n.group) && (
                <div
                  role="presentation"
                  className={`px-3 pb-1 pt-2 text-xs font-semibold text-slate-500 ${i === 0 ? "" : "mt-1 border-t border-slate-100"}`}
                >
                  {n.group}
                </div>
              )}
              <NavLink
                to={n.to}
                role="menuitem"
                className={({ isActive }) =>
                  `block whitespace-nowrap px-3 py-2 text-sm font-medium ${
                    isActive ? "bg-brand text-white" : "text-slate-700 hover:bg-slate-100"
                  }`
                }
                onClick={() => setOpen(false)}
              >
                {n.label}
              </NavLink>
            </Fragment>
          ))}
        </nav>
      )}
    </div>
  );
}
