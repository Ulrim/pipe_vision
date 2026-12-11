# AIVIS 데이터 모델 (DATA_MODEL.md)

> 본 문서는 DB 스키마의 단일 진실원이다. CLAUDE.md §7.1 스키마를 그대로 구현하며,
> 변경 시 오케스트레이터 승인이 필요하다(`.claude/agents/backend.md`).
> 구현 위치: `services/api/db/models.py` (SQLAlchemy 2.0), `services/api/alembic/versions/`.

## 환경 / 방언

- 운영: **PostgreSQL 16** (`DATABASE_URL=postgresql+psycopg://...`).
- 개발/테스트: **SQLite** (DATABASE_URL 미설정 시 `sqlite:///./aivis_dev.db`).
- 포터블 타입(`db/types.py`):
  - `defect_codes` → Postgres `TEXT[]`, SQLite `JSON`.
  - `capture_recipe`, `sys_log.payload` → Postgres `JSONB`, SQLite `JSON`.
- 마이그레이션: Postgres 는 `alembic upgrade head`. SQLite 개발 시 `init_db()` 가 자동 생성.

## 테이블

### item_master — 품목/기준정보 (§5 M13)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| item_code | TEXT PK | 품목 코드 |
| item_name | TEXT NOT NULL | 품목명 |
| ref_length_mm | NUMERIC(10,3) NOT NULL | 기준 길이 |
| tol_plus_mm | NUMERIC(10,3) NOT NULL | 허용 공차 + |
| tol_minus_mm | NUMERIC(10,3) NOT NULL | 허용 공차 − |
| px_to_mm_scale | NUMERIC(12,6) NOT NULL | 픽셀-mm 환산 보정계수 |
| oil_threshold | NUMERIC(5,4) | 유분기 임계 0~1 |
| discolor_threshold | NUMERIC(5,4) | 변색 임계 0~1 |
| scratch_threshold | NUMERIC(5,4) | 스크래치 임계 0~1 |
| capture_recipe | JSONB | 촬영 레시피(노출/게인/조명) |
| expected_count | INT NOT NULL DEFAULT 1 | 한 프레임(오더)당 튜브 개수(다중=N) |
| outer_diameter_mm | NUMERIC(10,3) | 튜브 외경(mm), 단면/직경 검증 힌트 |
| version | INT NOT NULL DEFAULT 1 | 변경 시 +1 (이력) |
| updated_by | TEXT | 최종 수정자 |
| updated_at | TIMESTAMPTZ | 최종 수정 시각 |

### inspection — 검사결과 (제품 1개 = 1행) (§5 M7,M8)
식별/메타: `id`(BIGSERIAL PK), `lot`(NOT NULL), `work_order`, `item_code`(FK→item_master),
`cam_id`(NOT NULL), `inspected_at`(TIMESTAMPTZ NOT NULL), `tube_index`(INT NOT NULL d.0 — 배치 내 튜브 순번 0..N-1, 단일 튜브=0), `tube_bbox`(JSONB, 2026-10-11 마이그레이션 0011 — 그 튜브의 원본 프레임 픽셀 박스 `[x0,y0,x1,y1]`. 라벨링 화면이 어느 튜브인지 강조하고 `labeling.cli dataset` 이 그 튜브만 잘라 학습셋에 넣는다. 단일 사진·이전 적재분은 NULL), `count_detected`/`count_expected`(INT, 2026-10-14 마이그레이션 0012 — 개수 확인(CRATE_COUNT) 실제/기준 개수. MES 포장 실적의 근거. 다른 모드는 NULL), `shift`, `operator`.
길이: `ref_length_mm`, `meas_length_mm`, `deviation_mm`, `length_verdict`(OK/NG),
`meas_temp_c`(NUMERIC(5,2), 2026-10-20 — 측정 시 제품 온도. 값이 있으면 길이·편차는 20°C 환산값,
NULL 이면 환산 안 함. 마이그레이션 0013).
표면(0~1): `oil_score`, `discolor_score`, `scratch_score` (NUMERIC(5,4)).
종합: `final_verdict`(NOT NULL OK/NG), `defect_codes`(TEXT[] {LEN,OIL,DIS,SCR,MULTI}),
`confidence`, `raw_image_path`, `result_image_path`, `proc_time_ms`(처리속도 KPI).
운영/재확인: `review_flag`(BOOL d.false), `manual_verdict`(OK/NG), `manual_defect_codes`(TEXT[], 2026-12-11 마이그레이션 0016 — 미검 입력 때 작업자가 고른 불량유형. 검사기 판정 `defect_codes` 와 따로 둔다), `mes_synced`(BOOL d.false),
`mes_consumed_at`(TIMESTAMPTZ, 2026-12-11 마이그레이션 0015 — 연계 행을 보관기한으로 정리할 때 MES 가
가져간 시각을 옮겨 적는 사본. 연계 행이 살아 있는 동안은 NULL 이고 `mes_quality_if.consumed` 가 진실이다.
재확인으로 연계 행을 다시 만들면 NULL 로 되돌린다. `docs/MES_INTERFACE.md` §6.4).

인덱스(§7.1):
- `ix_insp_lot` (lot)
- `ix_insp_time` (inspected_at)
- `ix_insp_item_verdict` (item_code, final_verdict)
- `ix_insp_mes_pending` (mes_synced, inspected_at) — 워치독의 미전송 조회(2026-12-11, 0015)
- `ux_insp_natkey` (cam_id, inspected_at, lot, item_code, tube_index) **UNIQUE** — POST /inspection 자연키 멱등(엣지 스풀 재전송 중복 생성 방지, MES idem_key 와 동일 구성). tube_index 포함으로 한 배치의 튜브 N개를 별도 행 저장(0002 생성 → 0004 재정의)

### kpi_manual — 비자동 KPI (§5 M12, §1.1)
`period`(DATE PK, 월 1일), `claim_count`(INT), `workload_index`(NUMERIC),
`lead_time_days`(NUMERIC), `note`(TEXT).

### app_user — 사용자/권한 (§5 M14)
`username`(TEXT PK), `pw_hash`(TEXT NOT NULL, bcrypt), `role`(TEXT NOT NULL
CHECK in operator/quality/admin), `active`(BOOL d.true).

### sys_log — 로그 (§5 M15)
`id`(BIGSERIAL PK), `ts`(TIMESTAMPTZ d.now()), `level`, `category`
(inspect/db/mes/error/user), `message`, `payload`(JSONB).

### station_config — 스테이션(카메라)별 설정 (2026-10-08, 마이그레이션 0010)
`cam_id`(TEXT PK), `inspection_stage`(TEXT, CUT_LENGTH|POST_WASH_SURFACE|CRATE_COUNT),
`updated_by`, `updated_at`(TIMESTAMPTZ). 파이가 여러 대면 라인마다 모드가 다르다 —
모드 우선순위는 `station_config` > `active_order.inspection_stage` > 워커 env.
행이 없으면 그 카메라는 전역을 따른다(`DELETE /master/stations/{cam_id}` 로 해제).

**스테이션별 오더(2026-12-11, 마이그레이션 0015)**: `item_code`, `lot`, `work_order`, `order_updated_by`,
`order_updated_at`(모두 NULL 허용). `item_code` 가 NULL 이면 그 스테이션은 전역 오더(`active_order`)를 따른다.
값이 있으면 **그 스테이션만** 그 품목·LOT·작업지시로 검사한다 — 2대 이상에서 라인마다 다른 LOT 을 볼 때
(절단 = 다음 LOT, 크레이트 = 앞 LOT) 전역 한 줄로는 한쪽이 틀린 LOT 으로 찍혔다. 오더 우선순위는 모드와 같다:
`station_config` > `active_order`. `PUT /master/active/work-order` 에 `cam_id` 를 주면 여기에 쓰고,
`DELETE /master/stations/{cam_id}/order` 로 전역을 다시 따르게 한다. 모드만 해제(`DELETE /master/stations/{cam_id}`)해도
오더가 있으면 행은 남는다.

> 카메라별 실시간 상태(마지막 하트비트·그 파이의 온도/디스크)는 **DB 에 두지 않는다**
> — 1.5초마다 오는 신호라 테이블을 오염시킨다. API 프로세스 메모리에만 있다
> (`core/heartbeat.py`). 재기동 직후엔 비어 있으므로 `/system/stations` 는 최근 24시간
> 결과의 `cam_id` 를 합쳐 죽은 파이도 목록에 남긴다.

### mes_quality_if — MES 연계 스테이징 (§7.3)
DB 인터페이스 테이블 방식. 검사결과의 식별자+판정 핵심값을 적재하면 MES 가 폴링/트리거로 소비.
`id`(BIGSERIAL PK), `inspection_id`(FK→inspection), `lot`, `item_code`, `inspected_at`,
`cam_id`, `idem_key`(TEXT UNIQUE = `lot|item_code|inspected_at|cam_id|tube_index`), `work_order`, (2026-10-14 0012: `inspection_stage`, `tube_index`, `manual_verdict`, `count_detected`, `count_expected`, `consumed_at`, `updated_at` 추가 — 재확인이 바뀌면 `manual_verdict`·`updated_at` 을 고치고 `consumed=false` 로 되돌린다. MES 테이블(`mes_sales_order` 등)은 별도 서비스 DB — `docs/MES.md` §3)
`final_verdict`, `defect_codes`(TEXT[]), `meas_length_mm`, `deviation_mm`,
`consumed`(BOOL d.false), `retry_count`(INT d.0), `created_at`(TIMESTAMPTZ).
인덱스 `ix_mesif_consumed`(consumed), `ix_mesif_inspection`(inspection_id — 재확인·수신 건수 집계가 검사 행에서
연계 행을 찾는 길, 2026-12-11 0015). rest 모드 재시도 상태 컬럼(0014)은 `docs/MES_INTERFACE.md` §2.1.
보관·정리: 기본은 지우지 않는다. `MES_IF_RETENTION_DAYS` 를 주면 MES 가 가져간 지 그만큼 지난 행을 지우고
수신 시각을 `inspection.mes_consumed_at` 에 남긴다(§6.4).

> **sqlite(파이) 색인**: `create_all` 은 이미 있는 표에 색인을 더하지 않는다. API 가 뜰 때
> `db.base.ensure_sqlite_indexes()` 가 모델에 있는데 DB 에 없는 색인을 만든다 — 표가 20만 행을 넘으면
> 기동이 늦어지므로 건너뛰고 경고만 남긴다(`python -m mes.cli ensure-indexes` 로 검사 없는 시간에).

## 저장 무결성 / 100% 저장 전략 (§5 M7 DoD)
- `core/inspection_service.save_inspection()` 가 한 트랜잭션에서
  `inspection` INSERT + (table 모드) `mes_quality_if` 멱등 INSERT 를 함께 커밋.
- 저장 실패 시 라우터가 롤백 후 `core/local_queue` 로 검사결과 JSON 을 파일 백업(원자적 write),
  `POST /inspection` 은 `status=queued` 응답. **API 안의 주기 재처리**(`AIVIS_LOCAL_QUEUE_RETRY_S`, 기본 30초,
  2026-12-11 — 종전엔 수동뿐이었다)와 `POST /inspection/retry-queue` 가 다시 넣는다. 밀린 건수는
  `/health`·`/system/status`·KPI `store_pending_count` 에 나온다(`docs/API.md` 2026-12-11 절).
- MES 멱등키 중복은 스테이징을 건너뛰어 중복 적재를 방지.
