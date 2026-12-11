/** 표시 포맷 유틸. */
export function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "-";
  return Number.isInteger(v)
    ? v.toLocaleString()
    : v.toLocaleString(undefined, { maximumFractionDigits: digits });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  // 브라우저 로케일을 그대로 쓰면 한국 현장 화면에 `10/1/2026, 12:41:14 AM`
  // 같은 미국식 12시간제가 찍힌다(실제로 그렇게 나왔다). HMI 는 한국식인데
  // 대시보드만 미국식이라 같은 제품 안에서 표기가 달랐다. 24시간제로 고정한다.
  return d.toLocaleString("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/** 같은 날 안에서 비교할 때 쓰는 짧은 표기 — `10-01 00:41:14`. */
export function fmtTimeShort(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(
    d.getMinutes(),
  )}:${p(d.getSeconds())}`;
}

let defaultPeriod: string | null = null;

/**
 * 화면이 처음 여는 달을 고정한다(null = 이번 달). 예시 데이터만 있는 화면에서 기록이 끝난
 * 뒤의 달에 열었을 때 빈 달 대신 자료가 있는 마지막 달을 먼저 보여 주려고 둔다.
 */
export function setDefaultPeriod(period: string | null): void {
  defaultPeriod = period;
}

/** 현재 월 YYYY-MM(setDefaultPeriod 로 고정했으면 그 달). */
export function currentPeriod(): string {
  if (defaultPeriod) return defaultPeriod;
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

/**
 * 소수 자리를 고정한 표기 — 표의 숫자 열을 오른쪽 정렬했을 때 소수점이 한 줄에 선다.
 * (`380`, `379.96`, `380.055` 가 섞이면 자릿수를 눈으로 맞춰 읽어야 한다.)
 */
export function fmtFixed(v: number | null | undefined, digits: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "-";
  return v.toLocaleString("ko-KR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** 편차처럼 부호가 뜻인 값 — `+0.055` / `−0.093` / `0.000`(자리 고정, 진짜 빼기 기호). */
export function fmtSigned(v: number | null | undefined, digits: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "-";
  const abs = fmtFixed(Math.abs(v), digits);
  if (Number(abs.replace(/,/g, "")) === 0) return abs;
  return `${v > 0 ? "+" : "−"}${abs}`;
}

/**
 * 서버가 글로 준 수치(리포트 표의 "3125.000", "100.000 (… 100.000)")를 읽기 좋게.
 * 값은 바꾸지 않는다 — 천 단위 구분을 넣고, 뜻 없는 소수 끝자리 0 만 뗀다
 * ("4.600" → "4.6", "3125.000" → "3,125", "0.042" 는 그대로).
 */
export function prettyNumberText(text: string | null | undefined): string {
  if (text === null || text === undefined) return "-";
  return text.replace(/-?\d+(?:\.\d+)?/g, (m) => {
    const n = Number(m);
    if (!Number.isFinite(n)) return m;
    const frac = m.includes(".") ? m.split(".")[1].replace(/0+$/, "") : "";
    return n.toLocaleString("ko-KR", {
      minimumFractionDigits: frac.length,
      maximumFractionDigits: Math.max(frac.length, 0),
    });
  });
}

/**
 * 날짜 칸(YYYY-MM-DD) → 서버에 보낼 시각. 시작일은 그 날 0시, 종료일은 그 날 끝(현지 시각).
 *
 * 날짜만 보내면 서버는 0시(UTC)로 읽어 `inspected_at <= 종료일 0시` 가 된다 — 종료일
 * 하루가 통째로 빠지고(시작일 = 종료일이면 0건), 한국 시각과 9시간 어긋났다.
 * 이미 시각이 붙은 값·모르는 꼴은 그대로 둔다.
 */
export function dayStartIso(date: string | undefined | null): string {
  return dayBound(date, false);
}
export function dayEndIso(date: string | undefined | null): string {
  return dayBound(date, true);
}
function dayBound(date: string | undefined | null, end: boolean): string {
  if (!date) return "";
  const hit = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!hit) return date;
  const [y, m, d] = [Number(hit[1]), Number(hit[2]), Number(hit[3])];
  const t = end ? new Date(y, m - 1, d, 23, 59, 59, 999) : new Date(y, m - 1, d, 0, 0, 0, 0);
  return Number.isNaN(t.getTime()) ? date : t.toISOString();
}
