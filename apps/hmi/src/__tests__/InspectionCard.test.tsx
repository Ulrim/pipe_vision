import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { InspectionCard } from "@/components/InspectionCard";
import { makeResult, makeNg } from "./factories";

describe("InspectionCard (M10 색+아이콘 이중표기)", () => {
  it("결과 없으면 대기 메시지를 보여준다", () => {
    render(<InspectionCard result={null} />);
    expect(screen.getByTestId("inspection-card-empty")).toBeInTheDocument();
  });

  it("OK 결과를 길이값과 함께 렌더하고 OK 아이콘(✓)을 표기한다", () => {
    render(<InspectionCard result={makeResult({ id: 1 })} />);
    const card = screen.getByTestId("inspection-card");
    expect(card).toHaveAttribute("data-verdict", "OK");
    // 색약 고려: 체크 아이콘 + 글자. 아이콘은 글꼴에 기대지 않는 SVG 다(✓ 글자가 아니다).
    expect(
      screen.getByTestId("verdict-icon").querySelector('svg[data-icon="check"]'),
    ).not.toBeNull();
    expect(screen.getByTestId("verdict-text")).toHaveTextContent("양품");
    // 측정값은 보조로 내렸다 — 작업자가 판단에 쓰는 값은 편차이기 때문이다.
    expect(screen.getByText(/측정\s*250\.10/)).toBeInTheDocument();
  });

  it("NG 결과에 X 아이콘 + 불량 사유 + 재확인 버튼을 보여준다", () => {
    render(<InspectionCard result={makeNg({ id: 2 })} onReview={() => {}} />);
    expect(
      screen.getByTestId("verdict-icon").querySelector('svg[data-icon="cross"]'),
    ).not.toBeNull();
    expect(screen.getByTestId("verdict-text")).toHaveTextContent("불량");
    // 불량유형은 사유 문장이 말한다(유형·수치). 같은 말을 하는 뱃지 줄은 뺐다.
    expect(screen.getByTestId("ng-reason")).toHaveTextContent("길이 −5.00mm");
    expect(screen.queryByTestId("defect-badges")).toBeNull();
    const btn = screen.getByTestId("open-review");
    expect(btn).toHaveTextContent("재확인 입력");
    expect(btn.className).toContain("min-h-tap");
  });

  it("재확인을 저장한 불량은 그 결과가 화면에 남는다(저장됐는지 알 수 있게)", () => {
    // 2026-12-11 실측: 불량을 '실제 양품' 으로 저장해도 카드에는 아무 흔적이 없었다.
    render(
      <InspectionCard
        result={makeNg({ id: 8, manual_verdict: "OK" as never })}
        onReview={() => {}}
      />,
    );
    const note = screen.getByTestId("reviewed-note");
    expect(note).toHaveTextContent("재확인 완료 · 실제 양품");
    expect(note).toHaveTextContent("검사기 판정과 다름");
    expect(screen.getByTestId("open-review")).toHaveTextContent("재확인 다시 입력");
    expect(screen.getByTestId("open-review")).toHaveAttribute("data-reviewed", "yes");
  });

  it("재확인 결과가 검사기 판정과 같으면 그렇게 적는다", () => {
    render(<InspectionCard result={makeNg({ id: 9, manual_verdict: "NG" as never })} />);
    expect(screen.getByTestId("reviewed-note")).toHaveTextContent("실제 불량");
    expect(screen.getByTestId("reviewed-note")).toHaveTextContent("검사기 판정과 같음");
  });

  it("길이 막혔으면(frozen) 마지막 판정에 '지금 판정이 아님' 표지를 붙인다", () => {
    const { rerender } = render(<InspectionCard result={makeResult({ id: 10 })} />);
    expect(screen.queryByTestId("frozen-tag")).toBeNull();
    rerender(<InspectionCard result={makeResult({ id: 10 })} frozen />);
    expect(screen.getByTestId("frozen-tag")).toBeInTheDocument();
    expect(screen.getByTestId("inspection-card")).toHaveAttribute("data-frozen", "yes");
    // 결과가 아직 없을 때는 "제품이 들어오면…" 이라고 하지 않는다.
    rerender(<InspectionCard result={null} frozen />);
    expect(screen.getByTestId("inspection-card-empty")).toHaveTextContent("멈춰 있습니다");
  });
});

describe("InspectionCard — 공차 밴드와 이미지 확대", () => {
  it("편차를 측정값보다 크게 보여준다(판단 근거가 주인공)", () => {
    render(
      <InspectionCard result={makeNg({ id: 3, deviation_mm: 1.5 })} />,
    );
    // 편차 타일은 큰 활자(text-hmi-big — FHD 72px), 측정·기준은 보조 크기.
    const dev = screen.getByText("+1.50").closest("div");
    expect(dev?.className).toContain("text-hmi-big");
    expect(screen.getByText(/측정\s*245\.00/).closest("div.text-hmi-sub")).not.toBeNull();
  });

  it("공차를 주면 밴드를 그리고, 벗어났는지 표시한다", () => {
    render(
      <InspectionCard
        result={makeNg({ id: 4, deviation_mm: 19.75 })}
        tolPlusMm={0.5}
        tolMinusMm={0.5}
      />,
    );
    const gauge = screen.getByTestId("tolerance-gauge");
    expect(gauge).toHaveAttribute("data-within", "no");
  });

  it("공차 안이면 밴드가 '안쪽'으로 표시된다", () => {
    render(
      <InspectionCard
        result={makeResult({ id: 5, deviation_mm: 0.1 })}
        tolPlusMm={0.5}
        tolMinusMm={0.5}
      />,
    );
    expect(screen.getByTestId("tolerance-gauge")).toHaveAttribute(
      "data-within",
      "yes",
    );
  });

  it("공차 정보가 없으면 밴드를 그리지 않는다(추정값으로 그리면 오독)", () => {
    render(<InspectionCard result={makeResult({ id: 6 })} />);
    expect(screen.queryByTestId("tolerance-gauge")).toBeNull();
  });

  it("판정 이미지를 눌러 크게 볼 수 있다(7인치에서는 작아서 안 보인다)", () => {
    const onZoom = vi.fn();
    render(
      <InspectionCard result={makeResult({ id: 7 })} onZoomImage={onZoom} />,
    );
    screen.getByTestId("zoom-image").click();
    expect(onZoom).toHaveBeenCalled();
  });
});
