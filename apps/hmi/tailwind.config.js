/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // 현장 가독성: OK/NG 고대비 색(색약 고려 — 색 단독 의존 금지, 아이콘 병기).
        ok: { DEFAULT: "#15803d", bg: "#dcfce7", fg: "#14532d" },
        ng: { DEFAULT: "#b91c1c", bg: "#fee2e2", fg: "#7f1d1d" },
      },
      fontSize: {
        // 대형 디스플레이용 큰 폰트 스케일.
        hmi: ["1.5rem", { lineHeight: "2rem" }],
        "hmi-lg": ["2.25rem", { lineHeight: "2.5rem" }],
        "hmi-xl": ["3.5rem", { lineHeight: "1" }],
        // --- 현장 고정화면 유동 스케일 ---
        //
        // **2026-10-02: 화면이 7" 800x480 → 15.6" 1920x1080 으로 바뀌었다.**
        // 15.6" FHD 는 약 141 PPI 라 1mm ≈ 5.6px 다. 작업자는 설비에서 1~2m
        // 떨어져 힐끗 본다. 글자 높이 기준은 통상 "보는 거리 / 200" 이 편안한
        // 하한이고 중요 정보는 그 두 배다 — 1.5m 면 7.5mm(≈42px), 중요한 것은
        // 15mm(≈83px).
        //
        // 종전 상한은 작은 화면 기준이라 1920px 에서 전부 상한에 걸려
        // num 36px(6.4mm), body 24px(4.3mm) 로 1.5m 거리에서 작았다. 상한을
        // 올린다. 하한(clamp 의 첫 값)은 그대로 둬 작은 창에서도 깨지지 않는다.
        //
        // 2026-12-11: 판정 글자는 폭뿐 아니라 **높이**에도 맞춘다(min(vw, vh)).
        // 1366x768 노트북에서 연속 NG 알람이 뜨면 본문이 낮아지는데 글자는 폭 기준으로만
        // 커서 "불량" 윗부분이 패널 밖으로 잘렸다(실측). 15.6" FHD 에서는 종전과 같은 128px.
        verdict: ["clamp(3rem, min(8.5vw, 14vh), 8rem)", { lineHeight: "1" }],
        // 판단의 근거가 되는 수치(편차·검출 개수). 판정 다음으로 크게 — FHD 에서 72px(13mm).
        // 종전에는 36px(6.4mm)이라 2m 거리에서 읽히지 않았고 패널의 절반이 비어 있었다.
        "hmi-big": ["clamp(1.75rem, min(4vw, 7vh), 4.5rem)", { lineHeight: "1.05" }],
        "hmi-num": ["clamp(1.35rem, 3.2vw, 3.5rem)", { lineHeight: "1.15" }],
        "hmi-body": ["clamp(1rem, 2.1vw, 2.25rem)", { lineHeight: "1.3" }],
        // body(36px) 와 cap(20px) 사이 — 상태·보조 수치처럼 "팔 길이보다 조금 멀리서도"
        // 읽혀야 하는 글자. FHD 에서 28px(5mm).
        "hmi-sub": ["clamp(0.875rem, 1.6vw, 1.75rem)", { lineHeight: "1.3" }],
        "hmi-cap": ["clamp(0.75rem, 1.5vw, 1.25rem)", { lineHeight: "1.25" }],
      },
      spacing: {
        // 터치 타깃(높이·폭 공용: h-tap, min-h-tap, min-w-tap).
        // 15.6" FHD(높이 1080px)에서 84px = 15mm(장갑 하한). 화면이 낮으면(노트북 768px,
        // 옛 7" 480px) 비례해 줄어 고정 화면 3단 구조가 본문을 밀어내지 않는다.
        // 상단바·조작줄·하단 이력처럼 **늘 떠 있는** 버튼에 쓴다. 대화상자의 큰 버튼은
        // 종전대로 min-h-touch(고정 84px).
        tap: "clamp(3.25rem, 7.8vh, 5.25rem)",
      },
      minHeight: {
        // 장갑 낀 손 터치 타깃.
        //
        // 업계 가이드는 장갑 착용 시 **최소 12~15mm, 권장 20mm** 로 본다
        // (절단방지 장갑이 손끝 지름을 3~5mm 키운다). 15.6" FHD 141 PPI 에서
        // 1mm ≈ 5.6px 이므로 15mm ≈ 84px, 20mm ≈ 112px.
        //
        // 종전 64px 은 11.5mm 로 **가이드 하한에도 못 미쳤다.** 7" 화면에서는
        // 더 키울 자리가 없었지만 1080px 화면에서는 여유가 있다.
        touch: "5.25rem",      // 84px ≈ 15mm (하한)
        "touch-lg": "7rem",    // 112px ≈ 20mm (권장)
      },
    },
  },
  plugins: [],
};
