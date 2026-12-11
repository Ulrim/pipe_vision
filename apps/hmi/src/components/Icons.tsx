/**
 * 판정·상태 아이콘 (M10 — 색 + 아이콘 이중 표기).
 *
 * **왜 글자(✓ ✕ ⚠)가 아니라 SVG 인가.** 종전에는 유니코드 기호를 그대로 썼다. 기호가
 * 어떤 모양으로 나오는지는 그 기기에 깔린 글꼴이 정한다 — 한글 글꼴에 없으면 다른
 * 글꼴에서 빌려 오고, 그것도 없으면 빈 네모가 된다. 실제로 128px 판정 옆의 ✕ 가
 * 계단진 비트맵으로 나왔다(2026-12-11 실측). 색약 작업자에게 아이콘은 **판정 그 자체**라
 * 글꼴 운에 맡길 수 없다. SVG 는 어느 기기에서나 같은 모양이다.
 *
 * 크기는 1em — 옆 글자의 font-size 를 따라간다. 색은 currentColor.
 */
import type { SVGProps } from "react";

type IconProps = Omit<SVGProps<SVGSVGElement>, "children"> & { title?: string };

function Svg({ title, children, className = "", ...rest }: IconProps & { children: React.ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1em"
      height="1em"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
      className={`inline-block flex-none align-[-0.125em] ${className}`}
      {...rest}
    >
      {title && <title>{title}</title>}
      {children}
    </svg>
  );
}

/** 양품·완료 — 체크. */
export function CheckIcon(props: IconProps) {
  return (
    <Svg data-icon="check" strokeWidth={4} {...props}>
      <path d="M4 12.5l5.5 5.5L20 6.5" />
    </Svg>
  );
}

/** 불량 — 가위표. */
export function CrossIcon(props: IconProps) {
  return (
    <Svg data-icon="cross" strokeWidth={4} {...props}>
      <path d="M5.5 5.5l13 13M18.5 5.5l-13 13" />
    </Svg>
  );
}

/**
 * 경고 — 느낌표 삼각형. 삼각형은 글자색(currentColor), 느낌표는 `markColor`(기본 흰색).
 * 흰 삼각형을 색 바탕에 올릴 때는 markColor 를 바탕색으로 준다 — 안 주면 느낌표가
 * 삼각형에 묻혀 그냥 흰 세모로 보인다(연속 NG 알람에서 실측).
 */
export function WarnIcon({ markColor = "#fff", ...props }: IconProps & { markColor?: string }) {
  return (
    <Svg data-icon="warn" strokeWidth={2.4} {...props}>
      <path d="M12 3.5L2.5 20h19L12 3.5z" fill="currentColor" stroke="currentColor" />
      <path d="M12 10v4.5" stroke={markColor} strokeWidth={2.6} />
      <circle cx="12" cy="17.3" r="0.4" stroke={markColor} strokeWidth={2.2} />
    </Svg>
  );
}

/** 카메라. */
export function CameraIcon(props: IconProps) {
  return (
    <Svg data-icon="camera" strokeWidth={2.2} {...props}>
      <path d="M3 8.5a2 2 0 012-2h2.2l1.3-2h7l1.3 2H19a2 2 0 012 2V18a2 2 0 01-2 2H5a2 2 0 01-2-2V8.5z" />
      <circle cx="12" cy="13" r="3.6" />
    </Svg>
  );
}

/** 돋보기(크게 보기). */
export function ZoomIcon(props: IconProps) {
  return (
    <Svg data-icon="zoom" strokeWidth={2.6} {...props}>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="M15.5 15.5L21 21M10.5 7.8v5.4M7.8 10.5h5.4" />
    </Svg>
  );
}

/** 메뉴(가로줄 셋). */
export function MenuIcon(props: IconProps) {
  return (
    <Svg data-icon="menu" strokeWidth={3} {...props}>
      <path d="M4 6.5h16M4 12h16M4 17.5h16" />
    </Svg>
  );
}
