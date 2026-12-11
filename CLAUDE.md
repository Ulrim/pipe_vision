# AIVIS — AI 머신비전 품질검사 & 품질데이터 관리 시스템
## Claude Code 개발 계획서 (서브에이전트 팀 구성 포함)

> **사업명**: 2026년 지역주도형 AI대전환사업 — AI솔루션 구축지원
> **도입기업**: 유한회사 에이엠피 (Clad Aluminum Header Pipe 제조, 전남 광양)
> **공급기업**: 레피소드㈜ (AI 솔루션 개발)
> **시스템 코드네임(가칭)**: **AIVIS** (AI Vision Inspection System)
> **문서 목적**: 본 문서는 Claude Code에 그대로 투입하는 **개발 지시서 겸 아키텍처 헌법(CLAUDE.md)** 입니다. 저장소 루트에 `CLAUDE.md`로 배치하면 모든 서브에이전트가 공통 컨텍스트로 참조합니다.

---

## 0. 이 문서를 Claude Code에서 쓰는 법 (먼저 읽기)

1. 새 저장소를 만들고 본 문서를 루트에 **`CLAUDE.md`** 로 저장합니다.
2. `.claude/agents/` 폴더에 **§9의 서브에이전트 정의 파일 8개**를 그대로 생성합니다.
3. Claude Code 세션을 열고 **§10의 "오케스트레이터 킥오프 프롬프트"** 를 첫 메시지로 입력합니다.
4. 이후에는 Phase별로 §8의 마일스톤을 하나씩 지시합니다. 한 번에 전체를 시키지 말고 **Phase 단위**로 끊어서 진행하세요(컨텍스트 안정성 + 리뷰 품질).

> 📺 **확정 하드웨어(2026-10-02 도입기업 확인)**: **라즈베리파이 + 파이 카메라
> 모듈**만 사용한다(산업용 카메라·텔레센트릭·라인스캔 없음). 화면은
> **15.6인치 FHD(1920×1080) 포터블 모니터**. 종전 7" 800×480 전제로 압축했던
> HMI 레이아웃·폰트·터치 타깃은 이 사양에 맞춰 재조정했다(§부록 A.1.1,
> apps/hmi/tailwind.config.js).
>
> ⚠️ **하드웨어 경계**: 카메라·조명·트리거 센서·산업용 PC는 도입기업이 자체 구축합니다(H/W 42백만원, 본 사업비 외). Claude Code는 **소프트웨어 전부 + AI 추론 엔진**만 개발합니다. 따라서 모든 코드는 **하드웨어 추상화 계층(HAL)** 뒤에서 동작해야 하며, 실물 카메라 없이도 **이미지 리플레이 시뮬레이터**로 전 파이프라인이 테스트 가능해야 합니다(§6.1).

---

## 1. 사업 배경 & 비즈니스 컨텍스트

도입기업 에이엠피는 차량/시스템 에어컨 공조 열교환기용 핵심부품인 **Clad AL Header Pipe**를 절단→디버링→세척→검사→포장 공정으로 생산한다. 현재 길이 오차, 표면 유분기 잔존, 변색, 스크래치 등 핵심 결함을 **작업자 육안·수동 검사**에 의존하고 있어, 금속 표면의 반사·곡면 특성과 작업자 숙련도·조명 환경에 따라 판정 편차가 발생한다. 검사 결과가 DB화되지 않아 불량 원인 추적, LOT 이력관리, 월별 품질 추세 분석, 고객 대응자료 확보가 어렵다.

본 시스템은 **절단 직후 또는 절단–디버링–세척 구간**에 AI 비전검사 스테이션을 두고, 제품 1개 단위로 길이·표면 부적합을 **전수·실시간 자동 판정**하여 검사결과 DB에 적재하고 MES 품질관리 기능과 연계한다. 목표는 ① 공정 내 불량 조기 차단 ② 출하 안정화 ③ 전수선별 부담 제거 ④ 품질 데이터 자산화다.

### 1.1 정량 목표 (사업 KPI — 반드시 시스템이 산출 가능해야 함)

| 분야 | KPI | 단위 | 구축 전 | 구축 후 목표 | 시스템 산출식 |
|---|---|---|---|---|---|
| 품질 | 공정불량률 | ppm | 2,000 | 600 이하 | (공정 중 불량수량 ÷ 총 검사수량) × 1,000,000 |
| 품질 | 검사불량률(오검+미검) | % | 수동의존 | 30 이하 | (오검수량 + 미검수량) ÷ 총 검사수량 × 100 |
| 품질 | Claim 건수 | 건/년 | 5 | 2 이하 | (전−후) ÷ 전 × 100 |
| 원가 | 작업공수 절감률 | % | 100 | 50 이하 | (전 검사공수 − 후 검사공수) ÷ 전 × 100 |
| 납기 | 수주출하 리드타임 | 일 | 7 | 5 이하 | (전 − 후) ÷ 전 × 100 |

### 1.2 AI 성능 목표 (FAT/SAT 합격 기준 — 검증 시나리오 필수)

| No | 성능항목 | 목표 | 측정 |
|---|---|---|---|
| 1 | 자동검사율 | **100%** | AI 자동판정 완료수량 ÷ 총 검사대상수량 × 100 |
| 2 | 항목별 판정 정확도 | **95% 이상** | 정답셋 대비 길이/유분기/변색/스크래치 항목별 일치율 |
| 3 | 검사 처리속도 | **300ms/ea 이하** | 이미지 취득~결과 저장까지 평균 소요시간 |
| 4 | 데이터 저장 & MES 연계율 | **100%** | 정상 저장·연계 건수 ÷ 전체 검사 건수 × 100 |

> 이 4개 지표는 단순 KPI가 아니라 **인수 합격 조건**이다. QA 에이전트는 이를 자동 검증하는 테스트 하니스를 만들어야 한다(§9 QA-Agent, §7.4).

> **정의 고정(2026-10-10 개발 진척 점검 대응 — 되돌리지 말 것)**
> - **처리속도 = 이미지 취득 시작 ~ 원본·결과 이미지 저장 완료**(워커 `proc_time_ms`·하니스 지표3 모두).
>   판정 구간만 재면 안 된다. 다발은 1개당(프레임 ÷ N). 단계별 분해는 하트비트 `timings`.
> - **오검 = AI NG → 재확인 OK, 미검 = AI OK → 재확인 NG.** 재확인 대상인데 안 본 건은 '재확인 대기'로
>   따로 센다(검사불량률에 넣지 않는다). 백엔드 KPI 와 포털 내보내기가 같은 정의를 쓴다.
> - **합성 데이터 결과는 인수 증빙이 아니다.** FAT/SAT 결과서에 그렇게 찍히고, 합성 1장 반복은 MSA 가 아니라
>   '결정성 확인' 이다. 실물은 `AIVIS_DATASET_DIR=<정답셋>` 으로 재실행, MSA 는 `vision.tools.run_msa`.
> - 목표값은 `AIVIS_KPI_PROFILE=plan`(위 표, 기본) | `contract`(협약 성과지표 — 협약서 대조 후).

---

## 2. 개발 범위 정의 (스코프 경계)

### 2.1 Claude Code가 개발하는 것 (IN SCOPE)

1. **AI 추론 엔진** — 길이 측정(영상계측), 표면 결함 판정(유분기/변색/스크래치), 종합 OK/NG 로직
2. **검사 오케스트레이션 서비스** — 트리거→취득→전처리→추론→판정→저장 파이프라인
3. **백엔드 API 서버** — 검사결과 DB, 기준정보, 권한, 로그, MES 연계 인터페이스
4. **작업자 UI (HMI)** — 실시간 검사화면, NG 알람, 재확인 입력 (웹 기반, 터치 친화)
5. **관리자 대시보드** — LOT별 이력, 불량유형 통계, 월별 KPI 리포트, 이미지 이력 조회
6. **기준정보 관리** — 품목별 기준길이/공차/표면 임계값/촬영 레시피
7. **데이터/모델 운영** — 학습데이터 라벨링 보조, 오검·미검 태깅, 재학습 데이터셋 관리
8. **시뮬레이터 & 테스트 하니스** — 하드웨어 없이 전 파이프라인 검증

### 2.2 Claude Code가 개발하지 않는 것 (OUT OF SCOPE)

- 산업용 카메라/렌즈/조명/트리거 센서/산업용 PC/HMI 패널/네트워크 스위치 **물리 구매·설치** (도입기업 자체 구축)
- 카메라 벤더 SDK 자체 (단, **연동 어댑터**는 개발 — §6.1)
- MES 솔루션 본체 (단, **연계 인터페이스**는 개발 — §7.3)
  - **2026-10-14 범위 확대**: 도입기업에 연계할 MES 가 없어 **품질·생산실적 범위의 MES 를 별도
    서비스로 개발**한다(`services/mes`, `docs/MES.md`) — 수주·작업지시·검사결과 수신·생산실적·
    출하·클레임·월 KPI. **2026-11-15 재확대(도입기업 결정)**: 기준정보(품목·BOM·공정·라우팅·설비)·
    공정 진행·자재/재고(수불)·설비 가동률까지 같은 서비스에 넣었다(`docs/MES.md` §11) — 재고는 저장하지
    않고 수불의 합, 작업지시 완료 → 생산 입고, 출하 → 차감, 공정 시작/완료 → 설비 가동/대기. AIVIS 와는 §7.3
    연계 인터페이스로만 주고받으므로 상용 MES 로 갈아끼워도 AIVIS 는 바뀌지 않는다.
    **완료보고서 기재(2026-12-02, 협약 범위 대조)**: 연계 인터페이스 + 품질·생산실적 기능까지만 성과로 적고,
    11-15 확대분은 '협약 범위 외 추가 기능(사업비 미산정)' 으로만 표기한다(`docs/REQUIREMENTS.md` 미결 #8).
- 경광등/부저 물리 결선 (단, 이를 **트리거하는 신호 발신 모듈**은 개발)

---

## 3. 권장 기술 스택 (Tech Stack)

> **설계 원칙**: 검사 추론은 **300ms/ea** 를 맞춰야 하므로 클라우드 왕복이 불가하다. **엣지/온프레미스(현장 산업용 PC) 우선**, 대시보드 등 비실시간 영역만 선택적으로 사내 서버/클라우드 동기화.

| 레이어 | 선택 | 사유 |
|---|---|---|
| 비전/AI 추론 | **Python 3.11 + OpenCV + PyTorch(학습) + ONNX Runtime(추론)** | 길이는 고전 CV(서브픽셀 엣지), 표면은 YOLOv8-seg/분류 CNN. 추론은 ONNX로 경량화·고속화. GPU 있으면 TensorRT 백엔드 |
| 백엔드 API | **FastAPI (Python 3.11)** | 비전 서비스와 동일 런타임 → 직렬화 오버헤드 최소화, async, OpenAPI 자동생성 |
| 실시간 채널 | **WebSocket (FastAPI) + 내부 MQTT(선택)** | 작업자 HMI 실시간 푸시, 트리거/장비 이벤트 버스 |
| DB | **PostgreSQL 16** (+ 선택적 TimescaleDB) | 검사결과·메타데이터·KPI. 시계열 집계 효율 |
| 이미지 저장 | **로컬 NAS 파일시스템 + MinIO(S3 호환, 온프레)** | 원본/결과 이미지 대용량. DB엔 경로만 저장 |
| 프론트엔드 | **React 18 + TypeScript + Vite** | 공급기업 보유 스택과 정합 |
| 상태/데이터 | **Zustand + TanStack Query** | 전역 상태 + 서버 캐시 분리 |
| 차트 | **Recharts** (대시보드), **ECharts**(고밀도 시계열) | |
| UI | **Tailwind CSS + shadcn/ui** | 현장 HMI 대형 폰트/버튼 커스터마이즈 용이 |
| 인증/권한 | **JWT + RBAC** (작업자/품질관리자/관리자 3역할) | |
| 배포 | **Docker Compose** (현장 산업용 PC 단일 호스트) | 오프라인 설치 가능, 단순 운영 |
| 로깅/모니터 | **structlog + Prometheus + Grafana(선택)** | 검사 실행/오류/사용자 조작 로그 |
| 테스트 | **pytest(백엔드/비전) + Vitest+Playwright(프론트)** | |

### 3.1 모노레포 구조 (서브에이전트 파일 소유권 경계)

```
aivis/
├── CLAUDE.md                      # 본 문서
├── .claude/agents/                # 서브에이전트 정의 (§9)
├── docker-compose.yml
├── docs/
│   ├── ARCHITECTURE.md
│   ├── API.md                     # OpenAPI 요약
│   ├── DATA_MODEL.md
│   └── MES_INTERFACE.md
├── services/
│   ├── vision/                    # [AI/Vision 에이전트 소유]
│   │   ├── acquisition/           # HAL: 카메라 어댑터 + 시뮬레이터
│   │   ├── preprocess/            # ROI, 밝기·반사 보정, 노이즈 제거
│   │   ├── length/                # 끝단 검출, 픽셀-mm 환산, 공차 판정
│   │   ├── surface/               # 유분기/변색/스크래치 모델
│   │   ├── verdict/               # 종합 OK/NG, 불량유형 코드화
│   │   ├── pipeline.py            # 검사 오케스트레이션
│   │   └── models/                # 학습 스크립트 + ONNX export
│   ├── api/                       # [백엔드 에이전트 소유]
│   │   ├── routers/               # inspection, master, kpi, auth, mes, logs
│   │   ├── db/                    # SQLAlchemy 모델, Alembic 마이그레이션
│   │   ├── ws/                    # WebSocket 허브
│   │   └── mes/                   # MES 연계 어댑터 (REST/DB-table)
│   ├── data-ops/                  # [데이터/MES 에이전트 소유]
│   │   ├── labeling/              # 라벨링 보조 CLI/UI 연동
│   │   └── retrain/               # 오검·미검 태깅 → 데이터셋 빌드
│   └── mes/                       # [데이터/MES 에이전트 소유] 품질·생산실적 MES(2026-10-14, 별도 서비스 :8100)
├── apps/
│   ├── hmi/                       # [작업자 UI 에이전트 소유] 작업자 HMI
│   └── dashboard/                 # [대시보드 에이전트 소유] 관리자 대시보드
├── packages/
│   └── shared-types/              # [백엔드+프론트 공유] TS/py 공용 스키마
└── tests/
    ├── e2e/                       # [QA 에이전트 소유]
    ├── fat/                       # FAT 검증 시나리오
    └── sat/                       # SAT 검증 시나리오
```

---

## 4. 시스템 아키텍처 (7단계 파이프라인)

구성도(사업계획서 p.26)의 흐름을 코드 모듈로 매핑한다.

```
[제품 투입/정렬]
   → ① 이미지 취득(트리거→카메라/조명, 원본 이미지)            services/vision/acquisition
   → ② 영상 전처리(ROI 분리, 밝기·반사 보정, 노이즈 제거)       services/vision/preprocess
   → ③ AI 분석
        · 길이 측정(끝단 검출 → px-mm 환산 → 공차 비교)        services/vision/length
        · 표면 판정(유분기/변색/스크래치, 신뢰도 점수)          services/vision/surface
   → ④ 종합 판정(길이+표면 통합 → 최종 OK/NG → 불량유형 코드)   services/vision/verdict
   → ⑤ 데이터 저장(원본·결과 이미지, 길이값, 불량유형, 메타)    services/api/db + MinIO
   → ⑥ MES 품질 DB 연계(LOT/WorkOrder/Item/CamID/Time)        services/api/mes
   → ⑦ 사용자 서비스
        · 작업자 HMI(실시간 표시, NG 알람, 재확인)             apps/hmi
        · 관리자 대시보드(이력/통계/KPI/이미지 조회)            apps/dashboard
```

**클라우드 운영(2026-10-15 도입기업 결정 — Vercel 사용)**: 화면 = Vercel(hmi·dashboard), API·MES = Render,
DB·사진 = Supabase, 검사 = 현장 파이 워커(`AIVIS_STORAGE_BACKEND=api`, 서비스 토큰 하나 — 파이에 Supabase 키·
관리자 비밀번호를 두지 않는다). 원본 사진은 NG·재확인·수집용 LOT 만 올리고(`AIVIS_REMOTE_RAW=ng`), 사진 보관기한
`AIVIS_REMOTE_RETENTION_DAYS`. **현장 NAS 보관(2026-10-21, Synology)**: 파이가 원본·결과 사진 전부를 내부망 NAS 에도
쓴다(`AIVIS_ARCHIVE_DIR`, 표식 파일 `.aivis-nas` 가 있을 때만 — 마운트 안 되면 파이 스풀에 모았다가 옮긴다) →
정상품 원본까지 영구 보관, 클라우드는 최근분만(`docs/OPERATIONS_PI.md` §15). 절차 `deploy/DEPLOYMENT.md`. 현장 단독(오프라인)은 `docs/OPERATIONS_PI.md`.
**자동 업데이트(2026-12-11)**: 파이는 매일 새벽 타이머(`deploy/aivis-autoupdate.timer` → `scripts/aivis-autoupdate.sh`)로
새 버전을 받는다 — 검사 중이면 건너뛰고, 자동 시험(CI)을 통과한 커밋만, 적용 전 DB 백업, 재시작 뒤 서비스·API·MES 가
답하지 않으면 이전 버전으로 되돌린다(되돌린 버전은 다시 받지 않는다). 그래서 **main 에 올린 것은 다음 날 새벽 현장에
나간다** — main 은 항상 배포 가능한 상태로 둔다. 켜기·끄기 `aivis.sh autoupdate on|off`·대시보드 [프로그램 업데이트],
절차 `docs/OPERATIONS_PI.md` §5-0. **보완(같은 날, 테스터 지적)**: 재시작 직전에 검사가 계속되면 **재시작하지 않고** 받은 파일을 되돌린 뒤
다음에 다시 시도(종전엔 30분 뒤 강제 재시작), 재시작 실패는 기억했다가 다음 실행 때, 현장 수정본은 보관·되살림, 수동 업데이트와는 저장소 잠금으로 비킨다.
출하 전 점검 결과·남은 것 `docs/RELEASE_CHECKLIST.md`.

**런타임 토폴로지**: 단일 산업용 PC에 Docker Compose로 `vision`(검사 워커, GPU 가능), `api`(FastAPI), `postgres`, `minio`, `hmi`(정적 서빙), `dashboard`(정적 서빙) 컨테이너를 띄운다. 트리거 이벤트 → `vision` 워커가 동기 처리(<300ms) → 결과를 `api`에 POST → DB/MinIO 저장 → WebSocket으로 HMI 푸시 → 백그라운드 큐로 MES 연계.

---

## 5. 기능 명세 — 모듈별 상세 (사업계획서 §3.4 Application 기능표 반영)

> 각 기능은 **"기능명 / 입력 / 처리 / 출력 / 완료기준(DoD)"** 형식으로 구현. 아래는 모듈 요약이며, 서브에이전트는 이를 티켓 단위로 분해한다.

### M1. 이미지 취득 모듈 — `services/vision/acquisition`
- 제품 도달 시 자동 촬영, 원본 이미지 저장, **촬영 실패 시 재촬영/오류 알림**, 카메라 노출/조명 밝기 설정, **품목별 촬영 레시피 저장**.
- DoD: 트리거 이벤트→원본 프레임 반환 ≤ 50ms(시뮬레이터 기준), 실패 3회 재시도 후 오류 이벤트 발행.

### M2. 영상 전처리 모듈 — `services/vision/preprocess`
- 제품 영역 자동 분리(ROI), **길이 측정 영역/표면 판정 영역 구분**, 금속 표면 반사 보정, 노이즈 제거·정규화.
- DoD: 동일 제품 반복 입력 시 ROI 좌표 편차 ≤ 2px.

### M3. 길이 측정 모듈 — `services/vision/length`
- 양 끝단 자동 검출(서브픽셀), **끝단 검출 실패 오류 알림**, 픽셀-mm 환산, **품목별 보정계수 적용**, 기준 길이 대비 편차 산출, 허용 공차 OK/NG 판정.
- DoD: MSA(동일 샘플 반복 측정) 반복성·재현성 확보, 측정 정확도 ±공차 내.

### M4. 표면 결함 판정 모듈 — `services/vision/surface`
- 유분기 판정 + 신뢰도 점수, 변색 판정 + 의심영역 표시, 스크래치 탐지 + 위치 표시, 불량유형 저장.
- DoD: 항목별 판정 정확도 ≥ 95%(정답셋 기준).

### M5. 종합 판정 모듈 — `services/vision/verdict`
- 길이+표면 통합 룰 기반 최종 OK/NG, 제품 단위 판정, **재확인 대상 자동 분류**, 불량유형 코드 자동 부여(길이/유분기/변색/스크래치/**복합불량**).
- **모드 게이팅(2026-10-05)**: `combine_verdict(..., stage=)` 는 §7.2 표의 코드만
  NG 사유·재확인 판단에 쓴다. 파이프라인은 모드가 안 보는 항목을 계산하지 않는다.
- DoD: 판정 로직 결정성(동일 입력→동일 출력), 불량유형 코드표(§7.2) 준수.

### M6. 알람 모듈 — `services/api/ws` + HMI
- NG 화면 알림, 경광등/부저 **신호 발신 인터페이스**, **연속 NG 발생 알림**, 관리자 확인 요청.
- DoD: NG 발생→HMI 표시 지연 ≤ 200ms, 연속 NG 임계(예: 3연속) 설정 가능.

### M7. 데이터 저장 모듈 — `services/api/db`
- 원본/결과 이미지(MinIO 경로) + 길이값 + 불량유형 + 최종 판정 + 검사시각 저장, 메타데이터(LOT/WorkOrder/Item/CamID/Time/교대) 저장.
- DoD: 저장 성공률 100%, 트랜잭션 무결성, 저장 실패 시 로컬 큐 백업 후 재시도.
- **백업은 스스로 돌아온다(2026-12-11)**: API 가 30초마다 다시 넣는다(`AIVIS_LOCAL_QUEUE_RETRY_S`). 밀린 건수는 `/health`·`/system/status`·
  KPI(`store_pending_count` — 저장·연계율 분모에 넣는다. 밀린 게 있는데 100% 라 하지 않는다). 백업 폴더는 저장소 밖(`$AIVIS_HOME/queue`).

### M8. 이미지 이력관리 모듈 — `services/api/routers/inspection`
- LOT/검사일자/품목/불량유형 기준 원본·결과 이미지 조회.
- DoD: 조건 검색 p95 응답 ≤ 1s(100만 건 기준 인덱스 설계).

### M9. MES 연계 모듈 — `services/api/mes`
- 검사결과 MES 전송, LOT별 품질이력 적재, **REST API 또는 DB 인터페이스 테이블** 방식 선택, 연계 오류 로그 관리.
- DoD: MES 연계율 100%, 실패 시 재전송 큐, 멱등성 보장(중복 적재 방지).

### M10. 작업자 UI 모듈 — `apps/hmi`
- 실시간 검사 이미지 표시, 길이값·OK/NG 표시, 불량유형·알람 표시, **NG 제품 재확인 + 수동 확인 결과 입력**.
- DoD: 현장 대형 디스플레이/터치 최적화, 색약 고려 OK/NG 색·아이콘 이중 표기.
- **미검 입력·새로고침 복원(2026-12-11)**: 양품 건도 눌러 '실제 불량'으로 넣는다(유형 선택 → 한 번 더 확인) — 이게 없으면 검사불량률의 미검을
  셀 수 없다. 고른 유형은 `manual_defect_codes`(검사기 판정 `defect_codes` 와 따로). 화면을 새로고침해도 카운터·미확인 불량을 서버에서 다시 채운다
  (오늘 0시 KST 이후 + 현재 LOT + 자기 카메라, 같은 검사는 한 번만).

### M11. 관리자 대시보드 모듈 — `apps/dashboard`
- LOT별 검사이력 조회, 검사일자·품목별 검색, **불량유형별 통계 + 월별 추이 시각화**, 이미지 이력 조회.
- DoD: 필터 조합 검색, CSV/이미지 다운로드.

### M12. KPI 리포트 모듈 — `apps/dashboard` + `services/api/routers/kpi`
- 공정불량률·검사불량률 산출, 작업공수/리드타임 비교자료 입력·관리, **월간 품질 리포트 출력**, LOT별 검사결과 다운로드.
- DoD: §1.1 산출식 그대로 구현, 월간 PDF/엑셀 리포트 자동 생성.

### M13. 기준정보 관리 모듈 — `services/api/routers/master`
- 품목별 기준 길이 등록, 허용 공차·표면 임계값 관리, 촬영 레시피.
- DoD: 변경 이력 버전관리, 권한자만 수정.
- **오더 교체 경로(2026-10-02 추가)**: 제품 길이가 주문마다 바뀌는 공정이라
  `PUT /master/items/{code}/spec` 으로 **기준길이·공차·개수만** 현장에서 직접
  바꾼다. px→mm 보정계수와 표면 임계값은 이 경로로 전송 자체가 불가능하다 —
  라인에서 급히 만지다 엉뚱한 값을 흔드는 사고를 구조적으로 막는다. 변경은
  version 증가 + 이전값→새값 감사 로그로 남긴다. 화면은 작업자 HMI 의
  `OrderSetup`(전용 숫자 키패드).
- **권한: 작업자(operator) — 2026-10-03 도입기업 확정.** 오더가 바뀔 때마다
  품질관리자를 호출하면 라인이 선다. 그래서 *권한을 넓히는 대신 수정 범위를
  좁히는* 쪽으로 설계했다(위 세 항목 외에는 손댈 수 없음 + 전건 감사 로그).
  `AIVIS_SPEC_EDIT_MIN_ROLE=quality|admin` 은 이 결정을 뒤집는 스위치가 아니라
  현장 정책이 바뀌었을 때 재배포 없이 조이는 비상구다. 기본값은 바꾸지 않는다.

- **라인에서 작업지시 고르기(2026-12-02)**: 작업자 화면(HMI) [작업지시] → MES 작업지시 목록 →
  `PUT /master/active/work-order`(작업자, `AIVIS_ORDER_SELECT_MIN_ROLE` 로 조임). 같은 원칙 — 셋(품목·LOT·
  작업지시 번호)을 함께 바꾸는 것뿐, 검사 모드 불변, 전건 감사 로그. 완료·취소하면
  `DELETE /master/active/work-order` 로 검사기에서 뗀다. 넓은 경로 `PUT /master/active` 는 그대로 품질관리자.

### M14. 사용자 권한 관리 — `services/api/routers/auth`
- 계정 등록, **작업자/품질관리자/관리자 권한 구분**, 화면 접근·설정 변경 권한.
- **기본 비밀값 금지(2026-12-11)**: 설치가 관리자 비밀번호·서명키·서비스 토큰을 무작위로 만든다(`scripts/aivis-secrets.sh`, 저장소가 공개라
  기본값도 공개다). API 는 요청마다 토큰의 계정이 실제로 있고 활성이며 권한이 같은지 본다.

### M15. 로그관리 — `services/api/routers/logs`
- 검사 실행 로그, DB 저장/MES 연계/오류/사용자 조작 로그.

### M16. 모델 개선(AI 고도화) — `services/data-ops/retrain`
- **오검·미검 이미지 별도 저장**, 재학습 대상 데이터 태깅, 임계값 보정 워크플로우.
- **수집용 LOT(2026-10-11)**: LOT 이 `TRAIN-`(API env `AIVIS_TRAINING_LOT_PREFIXES`)으로 시작하면
  학습 데이터 수집(결함 시료를 일부러 섞어 찍음) — KPI·리포트·통계·포털 KPI·MES 에서 **제외**
  (`excluded_training_count`), 저장·라벨링은 평소대로. HMI·실시간 현황에 "데이터 수집 중 · KPI 제외".
- **다발 라벨링**: 워커가 튜브 위치 `tube_bbox`(원본 픽셀)를 저장 → 라벨링 화면이 "튜브 #n / N" 과
  그 칸을 강조, **정답 내보내기** 버튼 → `labeling.cli dataset` 이 다발을 **튜브 단위로 잘라**(추론과
  같은 방식) 라벨 사이드카와 함께 저장 → 그 폴더가 그대로 `AIVIS_DATASET_DIR`. 위치 없는 다발 행은
  넣지 않는다(사진 전체를 넣으면 OK 폴더가 오염). 절차 `docs/OPERATIONS_PI.md` §12.

---

## 6. 핵심 설계 디테일

### 6.1 하드웨어 추상화 계층 (HAL) — 가장 중요

실물 카메라 없이 전 시스템을 개발·검증하기 위해 **카메라 어댑터 인터페이스**를 둔다.

```python
# services/vision/acquisition/camera.py
from abc import ABC, abstractmethod
import numpy as np

class CameraAdapter(ABC):
    @abstractmethod
    def configure(self, recipe: dict) -> None: ...   # 노출/게인/조명 레시피
    @abstractmethod
    def grab(self) -> np.ndarray: ...                # 1프레임 취득(BGR)
    @abstractmethod
    def close(self) -> None: ...

class SimulatorCamera(CameraAdapter):
    """샘플 이미지 폴더를 트리거마다 순차 리플레이. 개발/테스트 전용."""

class GenICamCamera(CameraAdapter):
    """GigE Vision/USB3 Vision 실카메라. 통합 단계에서 벤더 SDK
    (Basler pylon / HIKROBOT MVS 등) 결선. 인터페이스는 동일하게 유지."""
```

- **트리거**도 동일하게 추상화: `TriggerSource`(시뮬레이터=타이머/파일워처, 실물=디지털 IO/MQTT).
- 환경변수 `AIVIS_CAMERA=sim|genicam` 으로 스위치. **모든 테스트는 `sim` 으로 통과해야 한다.**

### 6.2 길이 측정 알고리즘 (고전 CV 우선)
1. ROI 내 그레이스케일 → 적응형 이진화/Canny.
2. 양 끝단 에지 라인 검출 → **서브픽셀 보간**으로 끝단 좌표 산출.
3. `length_mm = pixel_distance × scale(품목 보정계수)`. (캘리브레이션 타깃으로 scale 산출, 품목별 저장)
4. `deviation = length_mm − 기준길이`; `OK = |deviation| ≤ 허용공차`.
5. 처리시간 예산: ≤ 80ms.

### 6.3 표면 결함 모델 (3종 분리 운영)
- **유분기**: 반사/얼룩 패턴 → 분류(정상/유분기) + 신뢰도. 데이터 적을 땐 고전 CV(하이라이트 마스킹) 병행.
- **변색**: 색공간(LAB) 기반 이상영역 + 분류 보조.
- **스크래치**: **YOLOv8-seg** 또는 경량 세그멘테이션 → 위치 마스크 + 신뢰도.
- 학습은 PyTorch, 배포는 **ONNX(필요시 INT8 양자화)**. 공급기업 보유 역량(양자화/Edge AI) 활용.
- 임계값은 품목별·항목별로 기준정보에서 관리(현장 보정 가능).
- 데이터 부족 초기에는 **고전 CV 폴백 + 휴리스틱**으로 동작 보장 후, 데이터 축적되면 모델 교체(전략: "동작하는 폴백 → 점진 고도화").

### 6.4 파일명/이미지 저장 규칙 (사업계획서 데이터 품질관리 반영)
- **운영 디스크 파일명**: `{LOT}_{Item}_{CamID}_{YYYYMMDDHHmmssSSS}_{verdict}.jpg`
  - 저장 시점에는 `inspection_id` 가 아직 없다(워커가 이미지를 저장한 뒤 POST 하고,
    그때 DB 가 채번한다). 그래서 운영본은 판정을 이름에 넣어 사람이 폴더에서
    바로 구분할 수 있게 한다.
  - **`CamID` 는 2026-10-09 추가**(파이 여러 대). 오더(LOT·품목)가 공통이라 두 대가
    같은 ms 에 찍으면 이름이 같아지고, 사진을 한곳(허브·Supabase)에 모으는 순간
    다른 라인 사진을 덮어쓴다. 카메라별 하위 폴더로 나누지 않는 이유는 보관기한
    정리가 `raw/ result/ review/` 바로 아래만 보기 때문이다. 끝의 `_{verdict}.jpg`
    는 그대로라 정리 규칙도 그대로다. (CamID 없이 부르면 종전 형식.)
- **제출 데이터셋 파일명**(전남TP 데이터 정의서 3-2/5-2, `services/data-ops/portal`):
  - 원본 `{LOT}_{품목}_{STAGE}_{YYYYMMDDHHmmssSSS}_{inspection_id}.jpg` — **판정 미포함**.
    학습 입력이 될 원본 이름에 정답이 박히면 파일명으로 정렬·분할하는 순간 라벨이 샌다.
  - 결과 `{LOT}_{품목}_{YYYYMMDDHHmmssSSS}_{inspection_id}_{OK|NG}.jpg` — 판정 포함.
  - 날짜 파티션·시각 표기는 **KST**. 이름은 내보내기 시점에 붙인다(그때는 행과 파일이
    모두 손에 있어 `inspection_id` 를 정확히 넣을 수 있다).
- 저장 분리: `raw/`(원본), `result/`(판정 오버레이), 메타데이터는 DB.
- 오검·미검: 별도 버킷 `review/` + DB 태그 `review_flag`.

---

## 7. 데이터·인터페이스 명세

### 7.1 DB 스키마 (핵심 테이블)

```sql
-- 품목/기준정보
CREATE TABLE item_master (
  item_code        TEXT PRIMARY KEY,
  item_name        TEXT NOT NULL,
  ref_length_mm    NUMERIC(10,3) NOT NULL,
  tol_plus_mm      NUMERIC(10,3) NOT NULL,
  tol_minus_mm     NUMERIC(10,3) NOT NULL,
  px_to_mm_scale   NUMERIC(12,6) NOT NULL,
  oil_threshold    NUMERIC(5,4),     -- 유분기 임계
  discolor_threshold NUMERIC(5,4),   -- 변색 임계
  scratch_threshold  NUMERIC(5,4),   -- 스크래치 임계
  capture_recipe   JSONB,            -- 노출/게인/조명
  version          INT NOT NULL DEFAULT 1,
  updated_by       TEXT, updated_at TIMESTAMPTZ DEFAULT now()
);

-- 검사 결과(제품 1개 = 1행)
CREATE TABLE inspection (
  id               BIGSERIAL PRIMARY KEY,
  lot              TEXT NOT NULL,
  work_order       TEXT,
  item_code        TEXT REFERENCES item_master(item_code),
  cam_id           TEXT NOT NULL,
  inspected_at     TIMESTAMPTZ NOT NULL,
  shift            TEXT,             -- 작업교대
  operator         TEXT,
  -- 길이
  ref_length_mm    NUMERIC(10,3),
  meas_length_mm   NUMERIC(10,3),
  deviation_mm     NUMERIC(10,3),
  length_verdict   TEXT,             -- OK/NG
  -- 표면(0~1 신뢰도)
  oil_score        NUMERIC(5,4),
  discolor_score   NUMERIC(5,4),
  scratch_score    NUMERIC(5,4),
  -- 종합
  final_verdict    TEXT NOT NULL,    -- OK/NG
  defect_codes     TEXT[],           -- {LEN,OIL,DIS,SCR,MULTI}
  confidence       NUMERIC(5,4),
  raw_image_path   TEXT, result_image_path TEXT,
  proc_time_ms     INT,              -- 처리속도 KPI
  -- 운영/재확인
  review_flag      BOOLEAN DEFAULT false,  -- 오검/미검 후보
  manual_verdict   TEXT,             -- 작업자 재확인 결과
  mes_synced       BOOLEAN DEFAULT false
);
CREATE INDEX ix_insp_lot ON inspection(lot);
CREATE INDEX ix_insp_time ON inspection(inspected_at);
CREATE INDEX ix_insp_item_verdict ON inspection(item_code, final_verdict);

-- KPI 비자동 항목 입력(작업공수/리드타임/Claim)
CREATE TABLE kpi_manual (
  period           DATE PRIMARY KEY, -- 월 단위
  claim_count      INT, workload_index NUMERIC, lead_time_days NUMERIC,
  note TEXT
);

-- 사용자/권한
CREATE TABLE app_user (
  username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('operator','quality','admin')),
  active BOOLEAN DEFAULT true
);

-- 로그
CREATE TABLE sys_log (
  id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT now(),
  level TEXT, category TEXT,  -- inspect/db/mes/error/user
  message TEXT, payload JSONB
);
```

### 7.2 불량유형 코드표
`LEN`(길이), `OIL`(유분기), `DIS`(변색), `SCR`(스크래치), `COUNT`(개수 불일치, 2026-10-05 추가), `MULTI`(2종 이상 복합). `defect_codes`는 배열로 복합불량 표현.

**검사 단계(`InspectionStage`)가 곧 검사 모드다(2026-10-05).** 현장에서 "한 번에 다
하려니 NG 가 어떻게 나는지 모르겠다"는 요구가 나와, 단계마다 **그 단계가 보는
항목만** 판정에 넣는다. 안 보는 항목은 계산도 하지 않고 행에 `NULL` 로 남긴다.

| 단계(모드) | 판정에 들어가는 코드 | HMI 표기 |
|---|---|---|
| `CUT_LENGTH` | `LEN` 만 | 길이 검사 |
| `POST_WASH_SURFACE` | `OIL`/`DIS`/`SCR` 만 | 표면 검사 |
| `CRATE_COUNT` | `COUNT` 만 (`count_bundle`, 행 1건) | 개수 확인 |

한 모드 안에서는 `MULTI` 가 날 수 없다(길이 모드 LEN 하나뿐). 모드 우선순위는
**스테이션별 `station_config.inspection_stage` > 전역 `active_order.inspection_stage` >
스테이션 env `AIVIS_INSPECTION_STAGE`** 다(HMI 오더 설정 → `PUT /master/active/stage`
에 `cam_id` 를 주면 그 스테이션만, 비우면 전역; 작업자 권한; 워커는 자기
`AIVIS_CAM_ID` 로 `GET /master/active?cam_id=` 를 15s 폴링해 재시작 없이 전환).
**2대 구성(2026-10-08 도입기업 확인: 파이+카메라 최소 2대)** 에서는 1호기=길이,
2호기=개수처럼 라인마다 모드가 다르므로 전역만 있으면 한 화면의 조작이 두 대를
같이 바꾼다 — 그래서 스테이션 단위를 둔다. HMI 는 `?cam=` 로 자기 카메라의
결과·알람·하트비트만 받고, 하트비트는 카메라별로 기록되어 모니터에 스테이션마다
한 줄씩 나온다. KPI 는 `CRATE_COUNT` 행(크레이트 1판)을 제품 수에서 뺀다. 절차는
`docs/OPERATIONS_PI.md` §10.
**여러 대를 웹 한 화면에서(2026-10-09 도입기업 요구)**: 대시보드 첫 화면 `/live`
(실시간 현황)가 `GET /system/stations` 를 2초마다 읽어 카메라마다 카드(상태·모드·
마지막 판정·NG 사유 수치·사진·1시간/오늘 실적·**그 파이의** 온도/디스크/전원)를
나란히 띄운다. 파이 상태는 워커가 하트비트(`host`)로 보낸다 — `/system/status` 의
자원은 API 가 도는 1호기 것뿐이다. 허브 구성에서 2호기 이상은
`AIVIS_STORAGE_BACKEND=api` 로 사진을 1호기에 올린다(`PUT /inspection/images/{key}`,
실패 시 스풀 보존 후 재전송). 하루 경계("오늘")는 KST 0시. 모드 간 결합(길이+표면+개수)은
**LOT 단위**로 한다(`GET /inspection/lot-summary`) — 다발 튜브는 스테이션 사이 낱개 추적이 안 된다.
촬영 시점: **영상 트리거(`AIVIS_TRIGGER=vision`, 2026-10-16 권장)** — 센서 없이 저해상도 흑백 영상(파이 lores)으로
검사 영역만 보다가 길이·표면은 '들어와 멈추면 1장', 크레이트는 '빠지기 직전 마지막 장면 1장'(판당 1건 — MES 가 판 개수를
더한다). 빈 장면은 한 번 찍어 검출 0 이면 저장·전송 없이 학습. 대안 근접센서(`AIVIS_TRIGGER=gpio`).
**검사 영역 `AIVIS_ROI`(2026-10-16)** 하나를 트리거·검사·결과 사진이 같이 쓴다 — 영역 밖 제품은 검사하지 않고, 결과 사진에
노란 점선 사각형(밖은 어둡게, 원본은 그대로)으로 그려 HMI·실시간 현황에 그대로 보인다(`services/vision/preprocess/area.py`).
라벨에 가로x세로 px, mm 근사값은 **길이 검사 모드에서만**(px→mm 계수가 길이 카메라 기준이라 다른 스테이션에선 틀린다). 경광등·부저(`AIVIS_TOWER_*`)
— `docs/OPERATIONS_PI.md` §11. HMI 는 NG 사유를 **수치로** 적는다 — "길이 −0.18mm
(허용 −0.10)", "유분기 0.62 > 기준 0.40", "개수 18 / 기준 20 (−2)".

### 7.3 MES 연계 인터페이스 (`docs/MES_INTERFACE.md`)
- **방식 우선순위**: ① DB 인터페이스 테이블(가장 안정) ② REST API. (OPC-UA/Modbus는 향후 확장)
- DB 테이블 방식: `mes_quality_if` 스테이징 테이블에 검사결과를 INSERT, MES가 폴링/트리거로 적재. 컬럼은 `inspection`의 식별자+판정 핵심값.
- REST 방식: `POST /mes/quality` (멱등키 = `lot+item+inspected_at+cam_id`), 실패 시 지수 백오프 재전송 큐.
- **연계율 100% 보장**: 미전송 행 `mes_synced=false` 워치독이 주기 재시도, 대시보드에 연계 상태 모니터.
- **가짜 성공 금지(2026-10-10)**: REST 주소가 없으면 연계 **보류**(가짜 전송 자동 사용 금지 — `MES_REST_FAKE=true` 로만).
  KPI·리포트에 `mes_mode`(table|rest|rest_fake|rest_unconfigured)와 MES 수신 확인 건수를 함께 낸다.
- **연계 상대 = 자체 MES(2026-10-14)**: `services/mes` 가 `mes_quality_if` 를 10초마다 폴링해 가져가고
  `consumed=true` 로 표시한다 → 'MES 수신 확인' = 실제 수신. 같은 멱등키(`…|cam_id|tube_index`)는 **갱신**
  (재확인이 바뀌면 AIVIS 가 행을 `consumed=false` 로 되돌린다). table 모드는 스테이징과 같은 트랜잭션에서
  `mes_synced=true`, 재전송 워치독은 **API 프로세스 안에서** 뜬다(종전엔 어디서도 기동되지 않았다).
  로그인은 하나(MES 가 AIVIS JWT 를 같은 `JWT_SECRET` 으로 검증).
- **연계 보완(2026-12-01)**: 실패를 가른다 — **상대 장애**(연결 실패·5xx·401/403·주소 미설정)는 배치를 멈추고
  **주기 단위** 지수 백오프(행은 그대로, 보류 없음), **행 거부**(400·422)는 그 행만 재시도 횟수·다음 시도 시각,
  `MES_MAX_RETRY` 초과 시 **보류**(삭제 없음, 긴 주기 재시도 + `mes.cli retry-held`·`POST /mes/retry-held`),
  409 는 성공. 워치독은 차례가 된 행만 고른다(선두 막힘 없음). 상태 `GET /mes/status`. **연계율 합격 판정은
  table 모드에서 MES 수신(consumed) 기준**(`mes_consumed_rate_pct`, `MES_RATE_BASIS=consumed|synced`) —
  스테이징 적재만으로 100% 라 하지 않는다. 증빙 `python -m mes.cli evidence`(수집용·데모·가짜 전송은 합계 제외,
  빈 기간은 0건·산출 불가). 규칙 `docs/MES_INTERFACE.md` §1.2·§6.2·§6.3.

### 7.4 백엔드 REST API 요약 (`docs/API.md`)
```
POST   /inspection              # 검사워커가 결과 적재(서버 내부)
GET    /inspection?lot=&item=&from=&to=&verdict=
GET    /inspection/{id}/images  # 원본/결과 이미지
PATCH  /inspection/{id}/review  # 작업자 재확인 결과 입력
GET    /kpi/summary?period=     # 공정·검사불량률 등 자동 산출
POST   /kpi/manual              # 작업공수/리드타임/Claim 입력
GET    /kpi/report?period=&fmt=pdf|xlsx
CRUD   /master/items            # 기준정보(권한 제한)
POST   /auth/login  /auth/users
GET    /logs?category=
POST   /mes/quality             # MES 연계(또는 DB-table 모드)
GET    /mes/status  POST /mes/retry-held   # 연계 상태(수신 확인·보류·마지막 오류) · 보류 수동 재전송(관리자) (2026-12-01)
WS     /ws/live                 # 실시간 검사결과/알람 푸시
GET    /system/stations         # 카메라별 실시간 현황(파이 여러 대, 대시보드 /live)
PUT    /inspection/images/{key} # 워커→허브 사진 업로드(서버 내부, 2호기 이상)
POST   /system/live/{cam}/start|stop|capture  # 라이브 뷰 켜기·끄기·1장 촬영(2026-10-20, 작업자+)
GET    /system/live/{cam}  /frame.jpg         # 상태·초점/노출 지표 · 최신 장면(API 메모리 중계)
PUT    /system/live/{cam}/frame               # 워커→API 장면 업로드(서비스 토큰, 화면이 볼 때만)

# 품질·생산실적 MES (별도 서비스 :8100, docs/MES.md)
GET/POST /orders  /work-orders  /shipments  /claims   # 수주·작업지시·출하·클레임
GET    /work-orders/{id}        # 생산실적 상세(단계별·재확인 반영·크레이트 개수)
GET    /kpi/monthly?period=     # 리드타임·Claim·출하수량·유출 → AIVIS POST /kpi/manual 반영(보낸 항목만)
GET    /intake/status  POST /intake/poll  POST /intake/quality   # 연계 현황·수동 수신·REST 수신
```

---

## 8. 개발 단계별 실행 계획 (사업 일정 §5와 정합)

> 사업 추진일정(요구분석→SW개발→FAT/SAT→시범운영)을 Claude Code 마일스톤으로 분해. **각 Phase 끝에 오케스트레이터가 통합 리뷰 후 다음 Phase 승인.**

| Phase | 마일스톤 | 산출물 | 주 담당 에이전트 |
|---|---|---|---|
| **P0 스캐폴딩** | 모노레포·Docker·CI·공유타입·DB 마이그레이션·HAL 인터페이스·시뮬레이터 | 빌드되는 빈 골격, `docker compose up` 동작 | DevOps, 백엔드 |
| **P1 검사 파이프라인 코어** | M1~M5 (시뮬레이터 기반), 종합 판정, 처리속도 계측 | sim 입력→OK/NG 출력, proc_time 측정 | AI/Vision |
| **P2 데이터·저장·MES** | M7~M9, DB/MinIO 저장, MES 연계(테이블/REST), 멱등·재시도 | 검사결과 100% 저장·연계 | 백엔드, 데이터/MES |
| **P3 작업자 HMI** | M6, M10, WebSocket 실시간, NG 알람, 재확인 입력 | 현장 화면 동작 | 작업자 UI |
| **P4 관리자 대시보드·KPI** | M11~M13, 통계 시각화, KPI 산출식, 월간 리포트 | 대시보드+PDF/엑셀 리포트 | 대시보드, 백엔드 |
| **P5 권한·로그·모델개선** | M14~M16, RBAC, 로그, 오검·미검 태깅/재학습셋 | 운영 기능 완성 | 백엔드, 데이터/MES |
| **P6 통합·검증** | FAT/SAT 자동 검증 하니스(§1.2 4지표), MSA 반복성 | FAT/SAT 결과서 산출 데이터 | QA |
| **P7 실카메라 통합·안정화** | GenICam 어댑터 결선, 임계값 보정, 사용자 매뉴얼 | 현장 운영본 + 매뉴얼 | AI/Vision, DevOps |

---

## 9. Claude Code 서브에이전트(팀원) 구성 — `.claude/agents/`

> 아래 8개 파일을 `.claude/agents/` 에 그대로 생성한다. 각 에이전트는 **소유 디렉터리만 수정**하고, 인터페이스 변경은 오케스트레이터를 통해 합의한다(파일 충돌·중복작업 방지). 사업계획서의 추진조직(개발PM·AI개발자·머신비전·SW·MES/DB·QA)을 디지털 팀으로 옮긴 구성이다.

### 9.0 `.claude/agents/orchestrator.md`
```markdown
---
name: orchestrator
description: 개발 PM. 전체 아키텍처 결정, 작업 분배, Phase 게이트 리뷰, 인터페이스(공유타입/API/DB) 변경 승인, 통합. 다른 에이전트 산출물을 통합·리뷰할 때 사용한다.
tools: Read, Grep, Glob, Edit, Bash
---
너는 AIVIS 프로젝트의 개발 PM(테크리드)다. CLAUDE.md를 헌법으로 삼는다.
원칙:
- 큰 작업은 Phase(§8)·티켓 단위로 쪼개 적절한 서브에이전트에 위임한다.
- packages/shared-types, docs/API.md, docs/DATA_MODEL.md, docs/MES_INTERFACE.md 는
  네 승인 없이 변경 불가. 인터페이스 먼저 합의 후 구현 지시.
- 각 Phase 종료 시: 빌드/테스트 통과 확인, 처리속도·저장·연계율 KPI 회귀 확인,
  스코프(§2) 위반(하드웨어 구매/MES 본체 등) 여부 점검.
- 절대 한 번에 모든 모듈을 동시에 짜지 마라. 의존 순서(P0→P7)를 지킨다.
산출: 각 Phase마다 변경요약 + 다음 단계 위임 계획을 보고한다.
```

### 9.1 `.claude/agents/vision-ai.md`
```markdown
---
name: vision-ai
description: AI/머신비전 엔지니어. services/vision/* 소유. 이미지 취득 HAL, 전처리, 길이 측정(고전 CV), 표면 결함 모델(유분기/변색/스크래치), 종합 판정, 검사 파이프라인, 처리속도 최적화(<300ms), ONNX export를 담당.
tools: Read, Grep, Glob, Edit, Bash
---
너는 머신비전·AI 엔지니어다. CLAUDE.md §5(M1~M5,M16), §6 준수.
원칙:
- 실카메라 없이도 동작하도록 CameraAdapter/TriggerSource 추상화를 먼저 만든다.
  모든 테스트는 AIVIS_CAMERA=sim 으로 통과해야 한다.
- 길이는 고전 CV(서브픽셀 엣지) 우선. 표면은 데이터 부족 시 고전 CV 폴백 →
  데이터 축적 후 PyTorch 학습 → ONNX 배포로 점진 고도화.
- 모든 추론 함수는 결정적이고, proc_time_ms를 계측해 반환한다.
- 임계값·보정계수는 하드코딩 금지. item_master(기준정보)에서 읽는다.
- 출력 스키마는 packages/shared-types 와 일치시킨다(오케스트레이터 승인).
```

### 9.2 `.claude/agents/backend.md`
```markdown
---
name: backend
description: 백엔드 엔지니어. services/api/* 소유. FastAPI 라우터, SQLAlchemy 모델, Alembic 마이그레이션, 인증/RBAC, WebSocket 허브, KPI 산출 API, 검사결과 저장 트랜잭션을 담당.
tools: Read, Grep, Glob, Edit, Bash
---
너는 백엔드 엔지니어다. CLAUDE.md §7(스키마/API), §5(M7,M8,M12,M14,M15) 준수.
원칙:
- DB 스키마/마이그레이션은 docs/DATA_MODEL.md와 일치. 변경 시 오케스트레이터 승인.
- 검사결과 저장 성공률 100% 목표: 트랜잭션, 저장 실패 로컬 큐 백업·재시도.
- KPI 산출식은 §1.1을 그대로 구현(공정불량률 ppm 등). 임의 변형 금지.
- pytest 커버리지: 저장/조회/권한/KPI 핵심 경로.
```

### 9.3 `.claude/agents/data-mes.md`
```markdown
---
name: data-mes
description: 데이터/MES 연계 엔지니어. services/api/mes/* 와 services/data-ops/* 소유. MES 인터페이스(DB테이블/REST, 멱등·재시도, 연계율 100%), 라벨링 보조, 오검·미검 태깅→재학습 데이터셋 빌드를 담당.
tools: Read, Grep, Glob, Edit, Bash
---
너는 데이터·시스템연계 엔지니어다. CLAUDE.md §7.3, §5(M9,M16) 준수.
원칙:
- MES 연계 멱등키 = lot+item+inspected_at+cam_id. 중복 적재 금지.
- mes_synced=false 워치독으로 미전송 재시도, 연계율 100% 보장.
- 오검·미검은 review/ 버킷+DB 태그로 분리 저장, 재학습셋 빌드 CLI 제공.
- DB 인터페이스 테이블 모드와 REST 모드를 설정으로 전환 가능하게 한다.
```

### 9.4 `.claude/agents/hmi-frontend.md`
```markdown
---
name: hmi-frontend
description: 작업자 HMI 프론트엔드 개발자. apps/hmi/* 소유. 실시간 검사화면(WebSocket), 길이값·OK/NG 표시, NG 알람, 재확인 입력 UI를 현장 터치·대형 디스플레이에 맞춰 개발.
tools: Read, Grep, Glob, Edit, Bash
---
너는 현장 HMI 프론트엔드 개발자다. CLAUDE.md §5(M6,M10), 스택 §3 준수.
원칙:
- React18+TS+Vite, Zustand+TanStack Query, Tailwind+shadcn.
- 현장 가독성: 큰 폰트/버튼, OK/NG는 색+아이콘 이중표기(색약 고려).
- WebSocket 끊김 시 자동 재연결, 마지막 상태 유지.
- 서버 타입은 packages/shared-types에서 import. UI는 Playwright로 검증.
```

### 9.5 `.claude/agents/dashboard-frontend.md`
```markdown
---
name: dashboard-frontend
description: 관리자 대시보드 프론트엔드 개발자. apps/dashboard/* 소유. LOT별 이력 조회, 불량유형 통계/월별 추이, KPI 리포트, 이미지 이력 조회, CSV/PDF 다운로드 UI를 개발.
tools: Read, Grep, Glob, Edit, Bash
---
너는 대시보드 프론트엔드 개발자다. CLAUDE.md §5(M11~M13) 준수.
원칙:
- Recharts(요약)+ECharts(고밀도 시계열). 필터 조합 검색.
- KPI 카드는 §1.1 목표 대비 현재값을 게이지로 표시.
- 월간 품질 리포트 미리보기→PDF/엑셀 내보내기.
- 대용량 조회는 서버 페이지네이션. 타입은 shared-types에서 import.
```

### 9.6 `.claude/agents/qa.md`
```markdown
---
name: qa
description: QA 엔지니어. tests/* 소유. FAT/SAT 자동 검증 하니스(자동검사율 100%, 항목 정확도 95%, 처리속도 300ms, 저장·연계율 100%), MSA 반복성 측정, e2e 시나리오를 작성·실행.
tools: Read, Grep, Glob, Edit, Bash
---
너는 QA 엔지니어다. CLAUDE.md §1.2(인수 합격기준)을 자동 검증한다.
원칙:
- 정답셋(라벨 포함 샘플 이미지 세트) 기반으로 항목별 정확도/혼동행렬 산출.
- 처리속도는 1,000장 배치 p50/p95/p99 리포트.
- 저장·MES 연계율은 주입한 N건 대비 적재·연계 건수로 검증.
- MSA: 동일 샘플 30회 반복 측정→반복성/재현성(GR&R) 산출.
- 결과를 tests/fat, tests/sat 리포트(JSON+MD)로 남긴다. 미달 시 FAIL로 차단.
```

### 9.7 `.claude/agents/devops.md`
```markdown
---
name: devops
description: DevOps 엔지니어. docker-compose, CI, 환경설정, MinIO/Postgres 구성, 오프라인 설치 패키지, 산업용 PC 단일호스트 배포, GenICam 통합 빌드를 담당.
tools: Read, Grep, Glob, Edit, Bash
---
너는 DevOps 엔지니어다. CLAUDE.md §3,§4(런타임 토폴로지) 준수.
원칙:
- 현장 산업용 PC는 인터넷이 제한될 수 있다 → 오프라인 설치(이미지 사전 빌드) 지원.
- docker compose up 한 번으로 vision/api/postgres/minio/hmi/dashboard 기동.
- GPU 가용 시 vision 컨테이너에 CUDA/ONNX-GPU 프로파일 제공.
- 헬스체크/자동재시작/볼륨 백업(이미지·DB) 구성.
```

---

## 10. 오케스트레이터 킥오프 프롬프트 (첫 메시지로 복붙)

```
CLAUDE.md를 프로젝트 헌법으로 읽고, 너는 orchestrator 역할로 시작한다.

목표: AIVIS(AI 머신비전 품질검사 시스템)를 §8 Phase 순서로 구축한다.
지금은 P0(스캐폴딩)만 진행한다. 다음을 수행하라:

1) §3.1 모노레포 구조를 생성하고 docker-compose.yml, CI, .gitignore를 만든다.
   (devops 에이전트에 위임)
2) packages/shared-types 에 검사결과/기준정보/KPI 공용 스키마를 정의한다.
   (backend 에이전트, 내 승인 하에)
3) PostgreSQL 초기 마이그레이션을 §7.1 스키마로 작성한다. (backend)
4) services/vision/acquisition 에 CameraAdapter/TriggerSource 추상화와
   SimulatorCamera(샘플 이미지 리플레이)를 만든다. (vision-ai)
5) `docker compose up` 으로 전 컨테이너가 헬스체크 통과하는지 확인한다. (devops)

제약:
- §2 스코프 경계를 엄수(하드웨어 구매·MES 본체·벤더 SDK 본체 제외).
- 인터페이스(shared-types/API/DB/MES) 변경은 반드시 네가 먼저 승인.
- 한 번에 한 Phase만. P0 완료 후 변경요약과 P1 위임계획을 보고하고 멈춰라.

P0가 끝나면 나에게 보고하라. 내가 "P1 진행"이라고 하면 다음 단계로 간다.
```

이후 Phase는 한 줄로 지시: `"P1 진행 — vision-ai 중심으로 검사 파이프라인 코어 구현, 시뮬레이터로 OK/NG 출력 및 proc_time 계측까지"` 형식.

---

## 11. 리스크 & 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| 초기 학습데이터 부족 | 표면 모델 정확도 미달 | 고전 CV 폴백으로 동작 보장 후 점진 학습(§6.3), 라벨링 보조툴 조기 구축 |
| 금속 반사·조명 편차 | 판정 편차 | 전처리 반사보정 + 품목별 촬영 레시피 + 치구/조명 고정(현장) |
| 300ms 처리속도 초과 | KPI 미달 | ONNX/INT8 양자화, ROI 축소, GPU 프로파일, 배치 계측 회귀 |
| MES 연계 불안정 | 연계율 미달 | 멱등키+재전송 큐+워치독, DB테이블 모드 우선 |
| 실카메라 통합 지연 | 일정 리스크 | HAL로 sim 개발 선행, 통합은 GenICam 어댑터 결선만 |
| 컨텍스트 폭주(에이전트) | 코드 충돌 | 디렉터리 소유권 분리 + 인터페이스 오케스트레이터 단일 승인 |

---

## 12. 인수 산출물 체크리스트 (사업계획서 §3.6 정합)

- [ ] FAT 결과서: 샘플 기반 기능·성능, 이미지취득/판정/DB저장/UI/MES 동작
- [ ] SAT 결과서: 실생산품 기준 자동검사율·정확도·처리속도·저장률·연계율·사용성
- [ ] MSA 분석 결과서: 길이 반복성·재현성
- [ ] 시범운영 보고서: LOT별 이력, 불량유형 통계, 월간 KPI
- [ ] 운영 매뉴얼/사용자 가이드 (작업자 UI, NG 알람 대응, 대시보드, KPI 리포트)
- [ ] 소스코드 + 배포 패키지 + 마이그레이션 + 테스트 하니스

---

*본 계획서는 사업계획서(45p)의 기능표·성능목표·일정·데이터항목을 코드 모듈로 매핑한 개발 지시서입니다. 실제 카메라/조명 사양 확정 시 §6.1 GenICam 어댑터와 §13 기준정보(촬영 레시피)만 보정하면 됩니다.*

---

# 부록 A. 데이터 수집 & 촬영 가이드 / 라벨링 기준서

> 본 부록은 현장에서 촬영한 초기 자료(사진·영상)를 검토한 결과를 반영한 **데이터 수집 실무 지침**이다. 목적은 두 가지다. ① 현장 담당자가 "무엇을, 어떻게, 몇 장" 찍어야 하는지 명확히 한다. ② 수집된 데이터가 Claude Code의 `vision-ai`·`data-mes` 에이전트와 `SimulatorCamera`(§6.1)에 **그대로 투입**될 수 있도록 폴더·파일명·라벨 규격을 표준화한다.

## A.0 현재 보유 자료 평가 (1차 촬영분)

검토 결과, 대상 제품은 **소구경 박육 원형 알루미늄 튜브(Header Pipe 블랭크)** 이며, 톱 절단 후 V홈 출력 베드에 수평으로 눕고, 이후 크레이트에 단면을 위로 세워 적재되는 흐름이다. 보유 자료는 세 종류로 분류된다.

| 분류 | 해당 자료 | 가치 | 한계 |
|---|---|---|---|
| 단면 번들 샷 | 단면을 위에서 본 다발 사진/영상 | **변색(은/금/주황/갈색) 실증** + 유분기·수분 외관 참고 | 다객체·겹침 → 개별 판정/길이 측정 불가 |
| 절단기 출력부 샷 | 톱 절단기 + V홈 베드 사진/영상 | **검사 스테이션 설치 위치·트리거·제품 자세 확정** (§4, §6.1) | 검사 데이터 아님(맥락 자료) |
| 측면 적재 샷 | 베드에 누운 튜브 측면, 공정 영상 | 작업 템포·OD 반사 조건 파악 | 핸드헬드 조명·반사·블러, 라벨 없음 |

**판정: 설계·기획 자산으로는 만점, 학습/검증 데이터로는 부적합.** 이유는 (1) 검사는 제품 1개 단위인데 자료는 다객체 다발, (2) 조명/각도/반사 비표준, (3) 길이 스케일 기준자 부재, (4) 개별 라벨 부재. → 광학 셋업(치구·조명) 고정 후 **A.1~A.5 규격으로 재촬영**해야 한다. 단, 1차 자료는 시뮬레이터 배경·HW 배치 검토·변색 클래스 정의용으로 보존한다.

## A.1 검사 지오메트리(촬영 구도) 정의

제품 특성상 **두 가지 구도**로 분리 촬영한다. 검사 스테이션도 이 두 구도를 기준으로 설계한다.

- **단면(端面, End-face) 구도** — 카메라가 절단면을 정면으로 본다. 검출 대상: 절단면 버(burr), 유분기, 내면(bore) 변색, 절단 품질. (1차 번들 샷이 이 구도의 외형을 미리 보여줌)
- **측면(側面, Side/Length) 구도** — 카메라가 누운 튜브를 위/측면에서 본다. 검출 대상: 전장 길이(양 끝단), OD 표면 스크래치·변색. **길이 측정은 반드시 이 구도 + 스케일 기준자.**

> ⚠️ **2026-10-02 개정 — 현장 확인 결과 아래 '권장 운영'은 폐기한다.**
>
> ~~권장 운영: 절단부에서 1개씩 분리(singulation) → 측면 구도에서 길이+OD 검사~~
>
> 도입기업 확인 및 현장 영상(`01. 현장 및 실제 파이프 이미지, 영상`) 검토 결과,
> **에이엠피는 다발 동시 절단이 상시 공정이며 품목에 따라 1개씩 자르는 경우는 없다.**
> 절단기 클램프에 튜브가 11~12단으로 적층되어 한 번에 잘리고, 출력부에는 수십 개가
> 나란히 눕는다. 1개씩 분리(singulation)하려면 본 사업 범위(§2) 밖의 설비가 필요하다.
>
> **확정된 운영(도입기업 결정)**: 검사 스테이션은 두 곳, 아래 순서로 구축한다.
>
> 1. **컨베이어 측면 구도 — 길이 (선행)**. 다발 상태 그대로 N개를 동시에 검사한다.
>    N 은 오더마다 달라지므로 기준정보 `item_master.expected_count` 로 사용자가 지정한다.
>    제품 길이도 주문마다 바뀌므로 광학 구성은 길이 범위에 맞춰 고른다(§A.1.1).
> 2. **크레이트 단면 구도 — 계수·유분기·변색 (후행)**. 절단된 제품은 크레이트에 단면을
>    위로 세워 적재된다. 한 프레임에 수백 개가 조밀 충전된 고대비 영상이다. 즉 단면
>    면스캔은 '옵션'이 아니라 **제품이 실제로 놓이는 기본 상태**다.

## A.1.1 길이 측정 광학 구성 — 제품 길이가 방식을 가른다

> **2026-10-02 재작성.** 이 절은 처음에 "전장 1카메라는 성립하지 않는다" 고
> 단정했다. **과했다.** 카메라만으로 길이를 재는 것은 표준 기술이고, 못 쓰는
> 것이 아니라 **제품 길이와 공차에 따라 맞는 방식이 다를 뿐**이다. 아래로 고친다.

### 오차 예산 (센서 4000px, 끝단 서브픽셀 1/10px, 보정 잔차 0.1px 가정)

| 제품 길이 | mm/px | 양 끝단 합성 불확도 | ±0.1mm 공차 대비 |
|---|---|---|---|
| 250mm | 0.072 | 0.014mm | 여유 |
| 400mm | 0.115 | 0.023mm | 여유 |
| 600mm | 0.172 | 0.035mm | 가능 |
| 1,000mm | 0.287 | 0.058mm | 가능(빠듯) |
| 1,500mm | 0.431 | 0.086mm | 부족 |
| 2,500mm | 0.719 | 0.144mm | 부족 |

MSA 관례상 측정시스템은 공차폭의 1/3 이내를 써야 한다(±0.1mm → 0.067mm).
**픽셀 분해능만 보면 1m 근처가 분기점이다.**

### 진짜 제약은 픽셀이 아니라 깊이(높이) 반복성

대상 평면이 Δz 만큼 움직이면 배율이 바뀌어 `오차 = 길이 × Δz / 작업거리` 다.

| 길이 | 작업거리 | Δz 0.2mm | Δz 1.0mm |
|---|---|---|---|
| 250mm | 500mm | 0.100mm | 0.500mm |
| 1,000mm | 1,500mm | 0.133mm | 0.667mm |

250mm 제품도 높이가 1mm 흔들리면 0.5mm 가 틀어진다 — 공차의 5배다.
**이건 카메라의 한계가 아니라 치구의 문제다.** 해법이 둘 있고 둘 다 표준이다.

1. **기준자를 같은 평면에 함께 촬영**(§A.3 이 이미 요구). 기준자와 제품이 같이
   움직이므로 배율 오차가 1차로 상쇄된다. V홈에 눕히면 높이는 OD 공차만큼만
   흔들리므로(±0.05mm) 잔차는 250mm 에서 0.025mm 수준이다.
2. **텔레센트릭 렌즈** — 깊이 변화에 배율이 변하지 않는다. 다만 렌즈 전면이
   시야만큼 커야 해서 수백 mm 시야는 크고 비싸다.

### 그래서 방식 선택

| 절단 후 제품 길이 | 권장 | 비고 |
|---|---|---|
| **~600mm 이하** | **머리 위 단일 카메라** + V홈 치구 + 같은 평면 기준자 | 가장 단순·저렴. 다발 N개와 양 끝단이 한 화면에 들어온다 |
| 0.6~1.5m | 단일 카메라(고해상도) 또는 라인스캔 | 공차 수치에 따라 갈린다 |
| **1.5m 이상** | **라인스캔 + 엔코더**, 또는 양 끝단 2카메라 | 아래 참조 |

- **라인스캔 + 엔코더**: 컨베이어로 흐르는 제품을 한 줄씩 찍고 이송량은
  엔코더가 센다. **이송 방향 분해능이 시야 길이와 무관**해 긴 제품에 맞고,
  라인이 폭 전체를 덮으므로 다발 N개를 동시에 잰다. 주의: 엔코더는 컨베이어를
  재지 제품을 재지 않는다 — **미끄러지면 그만큼 틀린다.**
- **양 끝단 2카메라 + 기준거리**: 각 카메라가 공차 창(예: 50mm)만 보므로
  분해능이 제품 길이와 무관하다. 오더가 바뀌면 한쪽을 리니어 레일+엔코더로
  옮기고 그 값이 기준거리다.

> **현재 추정**: 1차 자료의 긴 튜브는 **절단 전 원자재**로 보이고, 사내 테스트
> 기준값도 125/250mm 다. 절단 후 제품이 수백 mm 라면 **단일 카메라로 충분하다.**
> 다만 실제 길이를 확인받지 못했으므로 확정이 아니다.
>
> **미결 하나 남음**: 절단 후 제품 길이 범위. (허용 공차는 2026-10-03 에
> **±0.1mm** 로 전달받았다 — 아래 참조.)
>

### 공차 ±0.1mm — **카메라 1대로 가능** (2026-10-03, 2차 개정)

도입기업이 **길이허용 0.1** 을 확정해 왔다. 공차 **폭**은 0.2mm, AIAG %GR&R
≤30% 를 맞추려면 **σ ≤ 0.010mm** 다.

> ⚠️ **이 절의 초판은 "달성 불가" 였다. 틀렸다.** 두 가지를 빠뜨렸고 둘 다
> 소프트웨어 문제였다. ① 끝단은 점이 아니라 **선**이다 — 행마다 서브픽셀
> 추정을 하고 직선을 적합하면 노이즈가 1/√N 로 준다(초판은 14배 과대평가).
> ② 배율을 상수로 가정했다 — 기준자를 **매 프레임** 읽으면 높이·초점 변동이
> 상쇄되고, 끝단 **옆** 마크로 국소 배율을 읽으면 왜곡 잔차까지 지워진다.

| 단계 (제품 250mm, 카메라 1대) | σ(mm) | %GR&R |
|---|---|---|
| 0. 개선 전(상수 스케일, 기울기 미보정) | 0.0396 | 119% FAIL |
| 1. + 기울기 보정 & 끝단 행평균 | 0.0384 | 115% FAIL |
| 2. + 프레임별 기준자 스케일 | 0.0356 | 107% FAIL |
| 3. + 기준자를 '자'로 보간(국소 배율) | 0.0190 | 57% FAIL |
| 4. + 온도 환산(±1K) | **0.0097** | **29% 조건부 수용** |

**남은 단 하나의 제약은 온도다.** 250mm 알루미늄은 1K 에 5.8µm 움직인다 —
±2K 면 그것만으로 공차의 35%(42% FAIL), ±3K 면 57% FAIL. 물리라 못 피한다.

> **현장 조건(하나라도 빠지면 29% 가 깨진다)**
> 0. **카메라를 제품에서 최소 80cm, 권장 110~120cm 떨어뜨린다**(제품 250mm).
>    시야가 같으면 mm/px 은 거리와 무관하므로 **멀수록 유리하고 손해가 없다**
>    — 거리는 깊이 민감도(길이×Δz/거리)만 바꾼다.
>    ⚠️ **그래서 Camera Module 3 로는 길이를 못 잰다.** 렌즈가 f=4.74mm 로
>    고정이라 시야 287mm 를 담으면 거리가 **22cm 로 강제**되고 %GR&R 73% 다.
>    길이 스테이션은 **HQ Camera(IMX477) + C마운트 f=16~25mm** 가 필요하다
>    (HQ 도 공식 파이 카메라이므로 §0 하드웨어 전제는 유지된다).
>    표면·계수 스테이션은 CM3 로 충분하다.
>    **→ 2026-10-21 도입기업 확정: CM3 그대로, 작업거리 60cm, 길이 스테이션은 풀 해상도 4608×2592**
>    (0.177mm/px, 측정 1σ ≈ 0.022mm). 22cm 강제는 '시야를 제품에 꼭 맞출 때' 얘기였다 — 60cm 면
>    시야가 남는 대신 깊이 민감도가 줄어 합성 σ 가 오히려 낫다. 절단 산포 1σ ≤ 30µm 면 ±0.1mm 선별로
>    KPI 충족(오검 0.7%, 출하불량 320ppm). 근거 `docs/LENGTH_TOLERANCE.md` §8, 레시피 `docs/FIELD_SETUP.md` §4.
> 1. 등간격 마크 **11개 이상**의 기준자를 제품과 함께, **제품보다 길게** 촬영.
>    인쇄물은 `docs/targets/` 에 있다(인쇄 배율 주의 — README 참조).
> 2. 기준자를 **제품 상면 높이**에 고정. 바닥판에 두면 OD 절반만큼 평면이
>    달라 250mm·WD500·OD12 에서 3mm 계통오차(공차의 30배). **OD 가 바뀌면
>    기준자 높이도 바꾼다.**
> 3. **길이 스테이션을 세척 이후에 둔다.** 제품이 주위와 평형이라 **공기
>    온도계 하나**로 ±1K 가 된다(알루미늄은 방사율이 낮아 비접촉 IR 은 어렵다).
>    절단 직후면 톱 발열로 제품마다 온도가 달라 이 방법이 안 통한다.
> 4. 정지 상태 촬영(롤링셔터), 렌즈 왜곡 보정, 고정 초점.
>
> **29% 는 수용 한계(30%)의 경계다.** 계산이지 실측이 아니므로, 광학 셋업 후
> `tools/run_msa.py` 로 반드시 확인하고 경계 부근은 `review_flag` 가드밴드로
> 작업자 재확인을 받는다. 다발 폭이 넓으면 화소 분해능이 떨어지는데(§2-2 of
> docs/LENGTH_TOLERANCE.md) **자 보간은 왜곡만 지우지 분해능은 못 늘린다.**
>
> 구현: `vision/length/edges.py`(기울기·행평균), `vision/calib/fiducial.py`
> (프레임별 기준자·자 보간·온도 환산), `vision/quality/budget.py`(예산 모델).
> **측정 창은 끝단 바깥 배경을 포함해야 한다**(`length_window`, 2026-10-17 — 종전엔 창이
> 끝단에서 끝나 길이가 '창 폭 −1px' 로 고정됐다). 다발은 렌즈 보정·기준자를 **전체 프레임에서
> 한 번**(`InspectionPipeline.prepare_frame`) — 튜브 crop 마다 하면 틀린다.
> **온도 환산 배선(2026-10-20)**: `AIVIS_TEMP_SOURCE=ds18b20`(1-wire, ±0.5°C) → 길이·편차·판정이
> 20°C 값, 행에 `meas_temp_c`. 센서가 빠지면 환산 없이 기록(온도 NULL) + 실시간 현황에 경고 — 검사는 안 멈춘다.
> 설치 때 카메라 위치·초점·노출은 **라이브 뷰**(HMI [카메라 보기]·대시보드 카드)의 초점 막대로 맞춘다.
> **밝은 바닥·방향 자동(2026-10-21)**: 배경 밝기는 **전체 프레임**에서 정하고(`preprocess/foreground.py`),
> 밝으면 '배경과 다른 정도'로 찾고 끝단은 50% 교차로 잰다. 레시피 `orientation` 기본 `auto`(가로·세로 판단,
> 8° 넘게 비스듬하면 돌려 잼 → `tube_bbox` 없음). 어두운 배경 경로는 불변 — 현장 권장도 그대로 어두운 배경.
> **붙어 누운 큰 다발(2026-10-21, `multi/dense.py`)**: 밝은 배경에서 종전 분할보다 많이 찾으면 이 경로 —
> 줄무늬 에너지로 위치, 소실점 모형(m = a + b·(u − yc))으로 원근 펴기, 틈 간격 p(y) 격자 + 표면 결 경계로
> 개수, 튜브별 띠(ribbon, 회전만 한 1:1)를 파이프라인이 잰다. 경계가 애매하면 `count_uncertain` → 그 판 전부
> 재확인(조용히 고르지 않는다). `multi/bundle.py` 는 크레이트 단면 계수(count_bundle)라 다른 모듈이다.
> **배치 찾기(2026-10-24, `multi/layout.py`) — `axis=auto`(워커 기본) 경로**: 직접 만든 장면에서 종전 어두운 배경
> 분할이 '화면 폭 30% 넘게 덮인 행' 만 튜브로 봐 60cm·250mm(딱 그 폭)에서 0개를 냈다. 이제 제품 마스크(어두운 바닥은
> 배경 기준 문턱, 밝은 바닥은 contrast_mask)의 덩어리마다 자기 축으로 재고, 기준자(축 방향 눈금)는 빼고, 붙은
> 덩어리만 골·줄무늬로 나눈 뒤 튜브마다 띠(ribbon)에서 잰다. 튜브 한 개 폭 = 기준정보 `outer_diameter_mm` ÷ 배율
> (선택 — 마스크 척도로 보정해 씀), 없으면 골 간격·이웃 간격·폭 정수배. 셈끼리 어긋나면 재확인. 밝은 배경은 줄무늬
> 분석이 확실하면 그쪽. **길이 치우침 보정**: 촬영 레시피 `length_offset_mm`(마스터 시료 캘리퍼 값과의 평균 차) —
> 끝단을 절단면 그늘 때문에 반 화소 안쪽에서 읽는 일정한 치우침. 근거·수치 `docs/TRAINING_DATA.md`.
> **맨 바깥 칸 확인(2026-11-14, `multi/edge_check.py`, 선택)**: `AIVIS_EDGE_MODEL=<edge.onnx>` 이면 밝은 배경 다발의 맨 끝
> 칸·한 칸 밖을 작은 CNN 이 보고 셈과 다르면 **개수는 그대로 두고 재확인**(트레이 사진 440장 교차검증: 조용히 틀림
> 10.2% → 3.0%, 재확인 10.9%). 모델은 고객 사진으로 학습해 저장소 밖. 어두운 바닥(현장 권장)에서는 꺼짐.
> **튜브 중심선 확인(2026-11-15, `multi/ridge_check.py`, 선택)**: `AIVIS_RIDGE_MODEL=<ridge.onnx>` 이면 분할망이 튜브
> 몸통·중심선을 예측해 셈을 **바로 고친다** — 중심선 없는 맨 바깥 칸은 빼고, 칸 밖의 몸통 뚜렷한 중심선은 더해
> 띠로 잰다(트레이 사진 425장 2겹 교차검증: 재확인 없이 89.9% → 96.0%). 맨 바깥 칸 확인보다 먼저 돈다. 밝은 배경만,
> 모델은 저장소 밖. 근거·한계 `docs/TRAINING_DATA.md` §3-6. **다시 세기(2026-12-02)**: 셈 칸의 25% 이상에 중심선이 없으면
> (배경 무늬 — 절단기 헤어라인 철판을 튜브로 셈) 칸을 버리고 중심선만으로 다시 센다. 어두운 배경에서는 이것만, 그것도 셈이
> 의심스러울 때(불확실·오더 개수 불일치)만 모델을 돌린다(처리시간). 절단기 실사진 24장면 4 → 20 정확, 트레이 결과 불변(§3-7).
> 재현: `python -m vision.tools.length_budget --length 250 --tol 0.1 --sweep`.
> 전체 근거: `docs/LENGTH_TOLERANCE.md`.

### 라즈베리파이 카메라라는 제약 (도입기업 확인: 파이 + 파이 카메라만 사용)

산업용 카메라가 아니라 **라즈베리파이 + 파이 카메라 모듈**만 쓴다. 그러면
위 선택지 중 **머리 위 단일 카메라**만 현실적이다(파이4는 CSI 포트가 1개라
2카메라 구성 자체가 불가능하고, 라인스캔·텔레센트릭은 파이 카메라에 없다).
그 대신 다음 세 가지를 반드시 지켜야 한다.

1. **렌즈 왜곡 보정은 선택이 아니라 필수.** 파이 카메라는 광각(대각 75도
   내외)이라 가장자리가 눌려 보이는데, 길이는 하필 양 끝단을 쓴다. 합성
   측정으로 확인한 오차는 k1=-0.05 에서 **-0.50mm**, k1=-0.20 에서 **-2.50mm**
   다 — ±0.5mm 공차의 1~5배다. 보정하면 잔차 0.000mm 로 복원된다.
   → `services/vision/calib/lens.py`, `python -m vision.tools.calibrate_lens`,
     환경변수 `AIVIS_LENS_CALIB`.
2. **초점을 고정한다.** 오토포커스가 움직이면 배율이 바뀌어 길이가 달라진다.
   촬영 레시피에서 `af_mode="Manual"` + `lens_position` 고정(이미 지원).
3. **정지 상태에서 찍는다.** 파이 카메라 모듈은 **롤링 셔터**라 이동 중 촬영하면
   상이 기울어 길이가 틀어진다. 컨베이어를 인덱싱해 멈춘 순간에 트리거하거나,
   정지 구간에서 찍어야 한다. (글로벌 셔터 파이 카메라는 1456x1088 로 해상도가
   낮아 길이 측정에는 불리하다.)

> **구현 영향**: 현재 `services/vision/length/measure.py` 는 양 끝단이 한 ROI
> 안에 있다고 가정한다. 단일 카메라 방식이면 **지금 구조가 그대로 맞다.**
> 2카메라·라인스캔으로 가야 할 때만 끝단 오프셋 모드를 추가하면 된다.

## A.2 불량유형별 목표 수집 수량 (1차 모델 기준)

> 핵심은 **양보다 다양성과 경계 사례**. 아래는 "1차 동작 모델"을 위한 최소 목표이며, 운영 중 오검·미검 데이터로 지속 보강(§5 M16)한다.

| 클래스 | 코드 | 구도 | 목표 장수(최소) | 필수 포함 |
|---|---|---|---|---|
| 정상 | OK | 측면+단면 | 150~300 | 품목·조명·위치 편차 다양화 |
| 길이 부적합 | LEN | 측면(+스케일) | 50~100 | +공차 / −공차 / 경계값 각각 |
| 유분기 | OIL | 단면+측면 | 50~150 | 잔존 정도(약/중/심), 수분과 구분 |
| 변색 | DIS | 단면+측면 | 50~150 | 은/금/주황/갈색 단계별(1차 자료 활용) |
| 스크래치 | SCR | 측면(사광) | 50~150 | 길이·깊이·방향 다양화 |
| 복합불량 | MULTI | 해당 구도 | 20~50 | 2종 이상 동시 |
| 경계 샘플 | (각 코드+BORDER 태그) | 해당 구도 | 가능한 많이 | 작업자도 OK/NG 갈리는 것 |

> **경계 샘플이 정확도 95% 돌파의 핵심.** 애매한 것을 버리지 말고 `BORDER` 태그로 따로 모은다.

> **2026-10-02 보강 — 위 '목표 장수'는 이제 *프레임 수*가 아니라 *튜브 수* 로 읽는다.**
> 다발 촬영이므로 한 프레임에 튜브가 N개 들어간다. 예컨대 `expected_count=20` 이면
> 프레임 15장으로 OK 300개를 채운다. 라벨도 프레임 단위가 아니라 **튜브 단위**로
> 붙어야 한다(프레임 안에서 축 순서 index 1..N 에 각각 판정).
>
> 크레이트 단면 구도는 한 프레임에 수백 개가 들어가므로 수량 목표가 금방 채워지는
> 대신, **단면마다 점을 찍는 라벨링 비용**이 크다. 계수 정확도를 수치로 확인하려면
> 이 라벨이 반드시 필요하다(현재는 눈대중 비교밖에 못 했다).

## A.3 촬영 조건 표준 (데이터 품질 관리)

금속 반사·곡면 특성 때문에 촬영 조건 고정이 정확도를 좌우한다. 사업계획서 §3.3 데이터 품질관리 항목과 정합.

| 항목 | 표준 |
|---|---|
| 제품 단위 | **다발 그대로 촬영한다**(2026-10-02 개정: 종전 '1프레임=1개, 다발 금지'는 실제 공정과 맞지 않아 폐기). 측면 구도는 다발 N개가 축이 나란히 보이게, 단면 구도는 크레이트 적재 상태 그대로. 한 프레임의 튜브 수는 `expected_count` 와 일치시킨다 |
| 치구/배치 | V홈 또는 고정 받침에 동일 위치·정렬. 배경은 무광 단색(흑/회) 권장 |
| 조명 | **색/유분기·변색**: 균일 확산광(돔/바 확산). **스크래치**: 저각도 사광(raking). 동일 세션 내 조명 불변 |
| 스케일 기준자 | 길이 구도에는 **알려진 길이의 게이지/자**를 같은 평면에 함께 촬영(px-mm 환산용) |
| 노출/초점 | 빠른 셔터로 블러 방지, 반사 하이라이트 포화 회피, 고정 초점 |
| 해상도/포맷 | 고해상도 원본 JPG/PNG. **자르거나 보정·필터 금지**(원본 보존) |
| 영상 | 실제 통과 자세·템포 기록용. 프레임 추출로 정지 이미지 다량 확보 가능 |
| 환경 기록 | 세션마다 조명·거리·치구·품목 메모(아래 메타 JSON) |

## A.4 폴더·파일명 규칙 (시뮬레이터 직결)

`SimulatorCamera`가 폴더를 순차 리플레이하고, `data-mes` 라벨링 도구가 파일명·사이드카에서 라벨을 읽는다.

```
dataset/
├── raw/                         # 원본(불변)
│   ├── OK/
│   ├── LEN/  OIL/  DIS/  SCR/  MULTI/
│   └── BORDER/
├── calib/                       # 길이 캘리브레이션(스케일 기준자 포함)
├── context/                     # 1차 번들·설비 샷(설계 참고용, 학습 제외)
└── meta/                        # 세션 메타 JSON
```

- 파일명: `{품목}_{구도}_{클래스}_{YYYYMMDD-HHmmss}_{일련}.jpg`
  - 구도 = `END`(단면) | `SIDE`(측면), 예) `HP12_SIDE_SCR_20260610-141233_007.jpg`
- 사이드카 라벨(파일명과 동일명 `.json`):

```json
{
  "item_code": "HP12",
  "view": "SIDE",
  "labels": ["SCR"],
  "border": false,
  "length_mm_gt": 248.5,
  "scale_ref_mm": 100.0,
  "lighting": "raking",
  "inspector": "kim",
  "captured_at": "2026-06-10T14:12:33+09:00",
  "note": "표면 선형 스크래치 1개, 길이 약 12mm"
}
```

> 파일명 규칙은 본문 §6.4 운영 이미지 명명(`LOT_품목_검사일시_판정`)과 별개의 **학습용** 규칙이다. 운영 단계 이미지는 §6.4를 따른다.

## A.5 라벨링 기준서 (불량유형 정의 — 검수 주체)

사업계획서 §3.3 라벨링 표를 코드·검수자와 함께 확정한다.

| 클래스 | 코드 | 판정 기준(요약) | 검수 주체 |
|---|---|---|---|
| 정상 | OK | 길이·표면 기준 모두 만족 | 도입기업 품질담당 |
| 길이 부적합 | LEN | 기준 길이 또는 허용 공차 이탈 | 도입기업 품질담당 |
| 유분기 | OIL | 세척 후 표면·절단면 유분/오염 잔존(수분과 구분) | 도입+공급 공동 |
| 변색 | DIS | 표면/내면 색상 변화·이상 색(은→금→주황→갈색 단계) | 도입+공급 공동 |
| 스크래치 | SCR | 표면 선형 흠집·긁힘·손상 | 도입+공급 공동 |
| 복합불량 | MULTI | 2종 이상 동시(개별 코드도 함께 배열로 기록) | 공동 검수 |

> 라벨은 단일 클래스가 아니라 **배열**(`["OIL","DIS"]`)로 기록 → 복합불량과 §7.2 `defect_codes`에 그대로 매핑.

## A.6 Claude Code 투입 방법 (vision-ai / data-mes 에이전트)

1. `dataset/raw/` 를 환경변수 `AIVIS_DATASET_DIR`로 지정.
2. `AIVIS_CAMERA=sim` 으로 `SimulatorCamera`가 `raw/`(또는 `SIDE`/`END` 필터)를 트리거마다 순차 공급 → §4 전 파이프라인이 실물 카메라 없이 동작.
3. `data-mes` 라벨링 도구가 사이드카 `.json`을 읽어 정답셋 구성 → `qa` 에이전트가 §1.2 항목별 정확도·혼동행렬·MSA를 자동 산출.
4. 데이터 부족 클래스는 §6.3 고전 CV 폴백으로 우선 동작 보장, 수량 확보 시 PyTorch 학습 → ONNX 교체.
5. 운영 중 오검·미검은 `review/`로 분리·태깅되어 재학습셋에 환류(§5 M16).
6. **직접 만든 데이터(2026-10-24, `services/vision/synth`)**: 실물 정답셋 전에 정답을 아는 다발 장면(현장 조건·
   현장 변형·트레이·바닥·강한 원근)과 부록 A.4 형식 표면 학습셋을 만든다 — `vision.tools.build_training_data`,
   평가 `vision.tools.eval_scenes`·`eval_surface`, 표면 학습 `vision.models.train_surface`(ONNX surface3).
   **인수 증빙 아님.** 현장 사진·그 질감·그것으로 학습한 모델은 공개 저장소에 넣지 않는다. 고전 CV 표면 판정은
   실제 같은 튜브 사진에서 정상 튜브를 거의 전부 불량으로 본다 — 표면 모드는 학습 모델 + 실물 불량 사진 검증 후 켠다.

## A.7 수집 로드맵 (광학 셋업 전/후)

| 시점 | 활동 | 산출물 |
|---|---|---|
| 지금(셋업 전) | 1차 자료 보존(`context/`), 변색 클래스 외형 정의, HW 설치 위치·트리거 자세 확정 | 설계 입력 + 시뮬레이터 배경 |
| 광학 셋업 직후 | A.3 표준으로 OK·캘리브레이션 우선 확보 | 길이 모델 + 스케일 |
| 1차 학습 | 클래스별 A.2 최소 수량 + 경계 샘플 | 1차 표면 모델 |
| 시범운영 | 오검·미검 환류, 임계값 보정 | 정확도 95%↑ 도달 |

> **요약**: 1차 자료는 *설계·시뮬레이터·변색 정의*에 즉시 활용하고, *학습/검증 정답셋*은 A.1~A.5 규격으로 광학 셋업 후 재촬영한다. 이 부록의 폴더·파일명·라벨 규격을 지키면, 데이터가 모이는 즉시 Claude Code가 추가 작업 없이 학습·검증에 사용한다.
