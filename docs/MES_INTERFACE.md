# MES 연계 인터페이스 규격서

> AIVIS(AI 머신비전 품질검사 시스템) ↔ MES 품질관리 연계
> 대상 독자: **MES 측 담당자 / SI 업체**. 이 문서만으로 수신부를 구현할 수 있게 썼다.
> 근거: CLAUDE.md §5 M9, §7.3 · 구현: `services/api/mes/*`

---

## 0. 한 장 요약

- AIVIS 는 제품 1개를 검사할 때마다 **판정 결과 1건**을 MES 로 넘긴다.
- 연계 방식은 두 가지이고 **설정 한 줄로 전환**된다. 기본은 ①.
  - ① **DB 인터페이스 테이블** — AIVIS 가 `mes_quality_if` 에 INSERT, MES 가 폴링해 가져간다.
  - ② **REST** — AIVIS 가 MES 의 엔드포인트로 POST 한다.
- 중복 적재는 **멱등키**로 막는다: `lot | item_code | inspected_at | cam_id | tube_index`.
  같은 키가 다시 오면 **갱신**한다 — 재확인으로 값이 바뀐 행은 다시 나온다(§2.2).
- 실패한 건은 사라지지 않는다. `mes_synced=false` 로 남아 워치독이 다시 보낸다(연계율 100% 목표, §6).
  **상대가 죽은 것**(연결 실패·5xx)과 **그 행을 거부한 것**(400·422)을 갈라 다룬다(2026-12-01, §1.2):
  앞의 것은 그 주기의 배치를 멈추고 주기 단위로 물러서며 행은 건드리지 않는다. 뒤의 것은 그 행만
  재시도 횟수를 올리고, 상한(`MES_MAX_RETRY`)을 넘으면 **보류**한다(지우지 않는다).
- **연계 상대(2026-10-14)**: 도입기업에 MES 가 없어 **자체 품질·생산실적 MES**(`services/mes`,
  `docs/MES.md`)를 만들었다. 이 규격의 ① 테이블 방식으로 가져간다. 상용 MES 를 들이면 그쪽이
  같은 규격을 따르면 된다(AIVIS 는 바뀌지 않는다).

**MES 측이 결정해야 하는 것은 두 가지뿐이다**: (1) ① 또는 ② 중 무엇을 쓸지, (2) ①이면 접속 정보, ②면 엔드포인트 URL·인증 방식.

---

## 1. 어느 방식을 고를 것인가

| | ① DB 인터페이스 테이블 (기본·권장) | ② REST |
|---|---|---|
| 방향 | MES 가 가져간다(pull) | AIVIS 가 보낸다(push) |
| 네트워크 단절 시 | 테이블에 그대로 남음. 복구 후 MES 가 이어서 폴링 | 재시도 큐에 남음. 복구 후 자동 재전송 |
| MES 측 개발량 | 폴링 쿼리 + `consumed` 표시 | 수신 엔드포인트 1개 |
| AIVIS 장애 시 | 이미 적재된 건은 MES 가 그대로 처리 | 미전송분은 AIVIS 복구 후 전송 |
| 권장 상황 | **현장 표준.** 공장망이 불안정하거나 MES 가 배치 처리 | MES 가 실시간 수신 API 를 이미 갖춘 경우 |

§7.3 의 우선순위대로 **①을 기본값**으로 둔다. 설정값이 잘못되어도 ①로 폴백한다(연계가 조용히 멈추는 것보다 낫다).

OPC-UA / Modbus 는 이번 범위가 아니다(향후 확장).

### 1.2 실패했을 때 AIVIS 가 하는 일 (2026-12-01)

종전 문서는 "지수 백오프로 재시도" 라고 적었지만 `MES_MAX_RETRY`·백오프는 정의만 되고 쓰이지
않았다(워치독은 고정 10초 주기로 가장 오래된 N건만 집었다 — 계속 거부당하는 행이 배치를 채우면
뒤의 정상 행이 영영 나가지 못했다). 지금 동작은 아래와 같다(`services/api/mes/watchdog.py`·`adapter.py`).

**(가) 상대 장애 — 주기 단위로 물러선다**

연결 실패·타임아웃·`408`·`429`·`5xx`·`401`·`403`·주소 미설정. 어느 행을 보내도 같은 결과다.

- 그 주기의 배치를 **즉시 멈춘다**(남은 행에 같은 실패를 반복하지 않는다).
- 다음 주기까지의 대기를 연속 실패 주기 수에 따라 지수로 늘린다:
  `max(MES_WATCHDOG_INTERVAL_S, MES_BACKOFF_BASE_S × 2^n)`, 상한 `MES_BACKOFF_MAX_S`.
  기본값이면 10초 → 10 → … → 16 → 30초. 평소 주기보다 자주 두드리지는 않는다.
  한 번 응답이 오면 기본 주기로 돌아온다.
- **행의 재시도 횟수는 올리지 않는다.** 상대가 며칠 죽어 있어도 어떤 행도 보류되지 않고,
  복구되면 밀린 것이 오래된 순으로 전부 나간다(§8 시험 5).
- 로그는 주기마다 1건(`MES 상대 장애(n주기 연속)`), 복구되면 1건(`MES 연계 복구: 복구됨, 밀린 N건`).
  `401`·`403` 은 토큰·권한 확인 안내가 붙는다.

**(나) 행 거부 — 그 행만 물러선다**

그 밖의 `4xx`(`400`·`404`·`422` 등). 그 행의 내용이 문제다.

- 그 행의 재시도 횟수(`retry_count`)를 올리고, 마지막 오류(상태코드 + 응답 본문 앞 500자)와
  다음 시도 시각(`MES_BACKOFF_BASE_S × 2^횟수`, 상한 `MES_BACKOFF_MAX_S`)을 남긴다.
- 워치독은 **"다음 시도 시각이 지난, 보류가 아닌 행"** 만 고른다 → 거부당하는 행이 다른 행을
  막지 않는다.
- `MES_MAX_RETRY` 를 넘으면 **보류(held)**: `sys_log` category=`mes` level=ERROR 1건
  (`MES 연계 보류…`). 보류 행은 **지우지 않는다** — `mes_synced=false` 로 남는다.

**(다) 보류된 행**

- `MES_HELD_RETRY_INTERVAL_S`(기본 600초)마다 **한 번씩** 다시 보낸다. 받아 주면 보류가 풀린다.
  0 이하로 두면 자동 재시도 없이 수동만.
- 수동 재전송: `python -m mes.cli retry-held` 또는 `POST /mes/retry-held`(관리자). 원인(상대
  품목 미등록 등)을 고친 뒤에 누른다. 상대 장애를 만나면 거기서 멈춘다.
- 재확인으로 값이 바뀌면 재시도 횟수·보류가 **초기화**되어 다시 나간다.
- 보류 건수는 `GET /mes/status` 의 `held`, `GET /system/status` 의 `inspection.mes_held`.

**(라) `409` — 이미 받았다**

실패가 아니다. `mes_synced=true` 로 마감하고 INFO 로그 1건. 다시 보내지 않는다.

---

## 2. 방식 ① — DB 인터페이스 테이블

### 2.1 테이블 정의 `mes_quality_if`

AIVIS 가 검사결과를 저장하는 **같은 트랜잭션에서** 이 테이블에 INSERT 한다. 검사결과는 남았는데 연계 행만 빠지는 상태가 생기지 않는다.

| 컬럼 | 타입 | NULL | 설명 |
|---|---|---|---|
| `id` | BIGSERIAL PK | N | 스테이징 일련번호 |
| `inspection_id` | BIGINT | Y | AIVIS 검사결과 id(역추적용) |
| `lot` | TEXT | N | LOT 번호 |
| `item_code` | TEXT | Y | 품목코드 |
| `inspected_at` | TIMESTAMPTZ | N | 검사시각(UTC) |
| `cam_id` | TEXT | N | 카메라/스테이션 식별자 |
| `idem_key` | TEXT **UNIQUE** | N | 멱등키(§3) |
| `work_order` | TEXT | Y | 작업지시 번호 |
| `final_verdict` | TEXT | N | `OK` \| `NG` |
| `defect_codes` | TEXT[] | Y | 불량유형 배열(§4) |
| `meas_length_mm` | NUMERIC(10,3) | Y | 측정 길이(mm) |
| `deviation_mm` | NUMERIC(10,3) | Y | 기준 대비 편차(mm) |
| `inspection_stage` | TEXT | Y | 검사 모드 `CUT_LENGTH`\|`POST_WASH_SURFACE`\|`CRATE_COUNT` (2026-10-14) |
| `tube_index` | INT | Y | 다발 사진 안의 튜브 순번(0-base) (2026-10-14) |
| `manual_verdict` | TEXT | Y | 작업자 재확인 결과 `OK`\|`NG`. 바뀌면 행이 다시 나온다 (2026-10-14) |
| `count_detected` | INT | Y | 개수 확인(CRATE_COUNT) 실제 개수 — 포장 실적 (2026-10-14) |
| `count_expected` | INT | Y | 개수 확인 기준 개수 (2026-10-14) |
| `consumed` | BOOLEAN | N | **MES 가 가져갔음** 표시(기본 false) |
| `consumed_at` | TIMESTAMPTZ | Y | MES 가 가져간 시각(MES 가 기록, 2026-10-14) |
| `retry_count` | INT | N | 행 거부 재시도 횟수 — **AIVIS 내부용, MES 는 무시** |
| `created_at` | TIMESTAMPTZ | Y | 적재 시각 |
| `updated_at` | TIMESTAMPTZ | Y | AIVIS 가 행을 고친 시각(재확인). 처음 적재 때는 NULL (2026-10-14) |
| `next_attempt_at` | TIMESTAMPTZ | Y | 다음 전송 시도 시각 — **AIVIS 내부용, MES 는 무시** (2026-12-01) |
| `last_attempt_at` | TIMESTAMPTZ | Y | 마지막 전송 시도 시각 — AIVIS 내부용 |
| `last_status_code` | INT | Y | 마지막 거부의 HTTP 상태코드 — AIVIS 내부용 |
| `last_error` | TEXT | Y | 마지막 거부 사유(상태코드 + 응답 본문 앞 500자) — AIVIS 내부용 |
| `held` | BOOLEAN | Y | 보류(행 거부가 `MES_MAX_RETRY` 를 넘음) — AIVIS 내부용 |
| `held_at` | TIMESTAMPTZ | Y | 보류로 넘어간 시각 — AIVIS 내부용 |

> `retry_count` 와 아래 여섯 컬럼은 **rest 모드의 재시도 상태**다. MES 가 읽는 계약 컬럼이 아니며
> 폴링 쿼리(§2.2)에 넣을 필요가 없다. rest 모드에서 거부당한 행은 `consumed=false` 로 이 표에
> 남는다 — 테이블 폴링을 함께 켠 MES 가 그 행을 가져가도 멱등키로 한 번만 적재된다.

### 2.2 MES 측 처리 절차

```sql
-- 1) 미처리분 조회 (오래된 것부터, 한 번에 적당량)
SELECT * FROM mes_quality_if
 WHERE consumed = false
 ORDER BY id
 LIMIT 500;

-- 2) MES 품질이력에 적재 (MES 트랜잭션)

-- 3) 가져갔음을 표시  ※ 반드시 2)가 커밋된 뒤에, 읽은 뒤 바뀌지 않은 행만
UPDATE mes_quality_if SET consumed = true, consumed_at = now()
 WHERE id = :id AND consumed = false
   AND updated_at IS NOT DISTINCT FROM :updated_at_read;
```

**주의 네 가지**

1. `consumed=true` 표시는 **MES 적재가 확정된 뒤**에 한다. 먼저 표시하고 적재에 실패하면 그 건은 영영 사라진다.
2. 같은 `idem_key` 가 다시 보이면 **갱신**한다(2026-10-14 개정 — 종전 '무시'). 작업자가 재확인하면
   AIVIS 가 그 행의 `manual_verdict` 를 고치고 `consumed=false` 로 되돌린다. 무시하면 생산실적의
   양품 수량이 틀어진다.
3. 읽은 뒤 `updated_at` 이 바뀐 행은 **표시하지 않는다**(위 3)의 조건). 읽는 사이 재확인이 들어온 행을
   표시해 버리면 재확인 값이 MES 로 가지 않는다. 다음 폴링에 새 값으로 다시 읽힌다.
4. 폴링 주기는 MES 가 정한다. 검사 템포가 1.5초 내외이므로 **10~60초** 권장(자체 MES 기본 10초).

행 삭제는 MES 가 하지 않는다. 보관·정리는 AIVIS 측 정책이다.

---

## 3. 방식 ② — REST

### 3.1 요청

```
POST <MES_REST_URL>
Content-Type: application/json
X-Idempotency-Key: <멱등키>        ← 헤더명은 설정 가능(MES_IDEM_HEADER)
```

```json
{
  "inspection_id": 128374,
  "lot": "L20260908-03",
  "item_code": "HP12",
  "inspected_at": "2026-09-08T02:14:33.482000+00:00",
  "cam_id": "CAM1",
  "idem_key": "L20260908-03|HP12|2026-09-08T02:14:33.482000+00:00|CAM1|3",
  "work_order": "WO-2026-0912",
  "final_verdict": "NG",
  "defect_codes": ["SCR"],
  "meas_length_mm": 125.412,
  "deviation_mm": 0.412,
  "inspection_stage": "CUT_LENGTH",
  "tube_index": 3,
  "manual_verdict": null,
  "count_detected": null,
  "count_expected": null
}
```

`MES_REST_TOKEN` 을 설정하면 `Authorization: Bearer <토큰>` 헤더도 싣는다(2026-10-14).
재확인 결과가 바뀌면 같은 멱등키로 **다시 보낸다**(`manual_verdict` 가 채워진 채로).

멱등키는 **헤더와 본문 양쪽**에 실린다. MES 는 편한 쪽을 쓰면 된다.

### 3.2 응답 계약

| MES 응답 | 분류 | AIVIS 동작 (§1.2) |
|---|---|---|
| `2xx` / `3xx` | 성공 | `mes_synced=true` 로 표시하고 다시 보내지 않음 |
| `409` | 성공(중복) | 이미 받은 건으로 보고 `mes_synced=true` 로 마감(INFO 로그) |
| 연결 실패·타임아웃·`408`·`429`·`5xx` | **상대 장애** | 그 주기의 배치 중단 → 주기 단위 지수 백오프. 행의 재시도 횟수는 그대로 |
| `401`·`403` | **설정 오류** | 상대 장애와 같게 처리 + 로그에 토큰(`MES_REST_TOKEN`)·권한 확인 안내 |
| 그 밖의 `4xx`(`400`·`404`·`422` …) | **행 거부** | 그 행만 재시도 횟수 +1, 다음 시도 시각을 미룸. `MES_MAX_RETRY` 초과 시 보류 |

성공 응답의 본문 형식은 제약하지 않는다(JSON 이 아니어도 무방). 거부(`4xx`) 응답의 본문은 앞
500자를 사유로 남기므로, **무엇이 틀렸는지 적어 주면** 현장에서 원인을 바로 본다.

**MES 수신부가 지킬 것**: 받을 수 없는 **내용**이면 `400`·`422`, 자기 쪽 장애면 `5xx` 로 답한다.
내용 문제를 `5xx` 로 답하면 AIVIS 는 상대가 죽은 줄 알고 그 행에서 계속 멈춘다.

**중복 요청은 정상 동작이다.** 네트워크가 끊겼다가 복구되면 같은 `idem_key` 가 다시 올 수 있고, 재확인으로 값이 바뀌어 다시 올 수도 있다. MES 는 이미 받은 키면 새 행을 만들지 말고 **값을 갱신한 뒤** `200` 을 돌려주면 된다(`409` 로 답해도 AIVIS 는 받은 것으로 마감하지만, 그러면 재확인으로 바뀐 값이 반영됐는지 AIVIS 는 알 수 없다 — 갱신 후 `200` 을 권한다).

### 3.3 AIVIS 자체 수신 엔드포인트 (참고)

AIVIS 에도 같은 규격의 수신부가 있다 — `POST /mes/quality`. 통합 전 MES 없이 연계 흐름을 검증하거나, 다른 AIVIS 스테이션의 결과를 모을 때 쓴다. 중복 키는 `{"status": "duplicate"}` 로 응답한다. 적재하는 필드는 §2.1 의 계약 컬럼 전부다(2026-12-01 — 종전엔 단계·튜브 번호·재확인·크레이트 개수가 빠졌다. 필드 목록은 `mes.adapter.STAGING_FIELDS` 한 곳에서 관리한다).

---

## 4. 데이터 사전

### 4.1 판정 `final_verdict`

`OK` = 양품, `NG` = 불량. 그 외 값은 오지 않는다.

### 4.2 불량유형 `defect_codes` (배열, §7.2)

| 코드 | 뜻 |
|---|---|
| `LEN` | 길이 부적합(기준 길이·공차 이탈) |
| `OIL` | 유분기(세척 후 유분·오염 잔존) |
| `DIS` | 변색 |
| `SCR` | 스크래치 |
| `MULTI` | 2종 이상 복합 |

**배열인 이유**: 한 제품에 두 가지 결함이 동시에 있을 수 있다. 복합불량은 개별 코드가 모두 들어가고 `MULTI` 가 함께 붙는다 — 예: `["OIL","DIS","MULTI"]`. MES 가 단일 코드만 저장한다면 배열의 첫 값이 아니라 **`MULTI` 여부를 먼저 확인**하는 편이 안전하다.

`final_verdict="OK"` 이면 배열은 빈 배열이다.

### 4.3 시각

모든 시각은 **UTC, ISO 8601**(`2026-09-08T02:14:33.482000+00:00`). 한국시간 표기는 MES 측에서 +9h 변환한다.

---

## 5. 멱등성 — 중복 적재를 막는 방법

멱등키는 **다섯 값**을 `|` 로 이은 문자열이다.

```
{lot}|{item_code}|{inspected_at ISO}|{cam_id}|{tube_index}
```

다발 사진 한 장은 튜브 N개가 같은 스테이션·같은 순간을 공유하므로 튜브 순번(`tube_index`, 단일 제품은 0)까지 넣어야 제품 1개를 유일하게 가리킨다. 검사 id 를 쓰지 않는 이유는, AIVIS 를 재설치하면 id 가 다시 1부터 시작해 과거 데이터와 충돌할 수 있기 때문이다.

- ① 테이블 방식: `idem_key` 에 **UNIQUE 제약**이 걸려 있어 중복 INSERT 자체가 불가능하다.
- ② REST 방식: MES 가 키를 기억해 중복을 무시한다(§3.2).

---

## 6. 연계율 100% 를 보장하는 방법

인수 기준(§1.2)의 "데이터 저장 & MES 연계율 100%" 는 선언이 아니라 아래 장치로 지킨다.

1. **미전송 표시** — 연계되지 않은 검사행은 `inspection.mes_synced = false` 로 남는다. 성공해야만 true 가 된다.
2. **워치독** — 주기적으로 `mes_synced=false` 인 행을 모아 재전송한다. 기본 10초 주기, 100건 배치.
   **API 프로세스 안에서 함께 뜬다**(2026-10-14 — 종전엔 구현만 있고 어디서도 기동되지 않았다.
   별도 프로세스 `python -m mes.cli` 로 돌리려면 `MES_WATCHDOG_ENABLED=false`).
3. **상대 장애는 주기 단위로 물러선다** — 배치를 멈추고 다음 주기까지의 대기를 지수로 늘린다(§1.2 가).
   MES 가 멈춰 있는 동안 요청을 쏟아붓지 않고, 어떤 행도 보류로 넘기지 않는다.
4. **행 거부는 그 행만 물러선다** — 재시도 횟수와 다음 시도 시각을 행마다 두고, 워치독은 차례가 된
   행만 고른다(선두 막힘 없음). `MES_MAX_RETRY`(기본 8회)를 넘으면 **보류**하고 `sys_log`
   (category=`mes`, ERROR)에 남긴다. 보류 행은 지우지 않고 긴 주기로 다시 시도한다(§1.2 나·다).
5. **상태 노출** — `GET /mes/status`(로그인 사용자)가 전체·연계·**MES 수신 확인**·미전송·**보류**
   건수, 가장 오래된 미전송 건의 나이, 마지막 오류, 상대 장애 연속 주기 수를 낸다.
   `GET /system/status` 의 `mes_pending`·`mes_held` 는 대시보드 모니터 화면용이다.
6. **MES 폴러 정지 감지(table)** — 스테이징한 지 `MES_CONSUME_WARN_S`(기본 300초)가 지나도
   `consumed=false` 인 행이 있으면 주기마다 WARN 1건(`MES 미수신 경고`)을 남기고,
   `GET /mes/status` 의 `oldest_unconsumed_age_s` 로 드러낸다.

**MES 를 계획 정지할 때**도 그대로 두면 된다. 정지 중 검사분은 `mes_synced=false` 로 쌓였다가 MES 가 돌아오면 자동으로 따라붙는다.

---

### 6.1 '연계율' 을 무엇으로 셌는가 (2026-10-10 점검 보완)

점검 지적: "MES 주소가 없으면 가짜 전송이 자동으로 켜짐, '연계율 100%' 는 자기 테이블
적재율". 둘 다 맞았다. 고친 뒤의 규칙:

| 방식(`mes_mode`) | `mes_synced=true` 의 뜻 | MES 가 실제로 받았는지 |
|---|---|---|
| `table` | `mes_quality_if` 에 **적재됨**(검사 저장과 같은 트랜잭션에서 true, 2026-10-14) | MES 가 `consumed=true` 로 표시해야 '수신 확인'(`mes_consumed_count`) — 자체 MES 가 표시한다 |
| `rest` | 실제 MES 가 2xx 로 **응답함** | 응답 = 수신(`consumed=true` 도 함께 기록) |
| `rest_fake` | 가짜 전송(시험) | **아니다** — 연계율 판정 보류 |
| `rest_unconfigured` | (찍히지 않음) | 주소 미설정 — 연계 보류 |

KPI·월간 리포트에 `mes_mode` 와 `mes_consumed_count` 가 함께 나간다. 자체 MES(2026-10-14)가
`consumed` 를 갱신하므로 **수신 확인 건수 = 적재 건수**로 연계율을 보인다(재확인 직후 다음 폴링
전까지는 잠깐 미수신 1건으로 보일 수 있다).

### 6.2 연계율 산식과 합격 판정 기준 (2026-12-01)

종전에는 `mes_consumed_count` 를 함께 내기만 하고, **연계율 %와 합격 판정은 여전히 `mes_synced`
(table 모드에서는 스테이징 적재)** 기준이었다 — MES 폴러가 죽어도 100% 로 보였다. 이제 두 값을 다 낸다.

| KPI 필드 | 산식 | 뜻 |
|---|---|---|
| `storage_mes_rate_pct` | `mes_synced` 건수 ÷ 전체 검사 건수 × 100 | 스테이징·전송 기준 |
| `mes_consumed_rate_pct` | MES 수신 확인(`consumed=true`) 건수 ÷ 전체 검사 건수 × 100 | **MES 수신 기준** |
| `mes_rate_basis` | `consumed` \| `synced` | 합격 판정에 쓴 기준 |

합격 판정(월간 리포트의 "저장·MES 연계율 100%" 줄)은 방식에 따라 다르다.

| 방식 | 판정 기준 |
|---|---|
| `table` | **수신(consumed) 기준** — `MES_RATE_BASIS=consumed`(기본). `synced` 로 두면 종전(스테이징) 기준 |
| `rest` | 실제 응답(`mes_synced`) 기준 — 설정과 무관(응답 = 수신) |
| `rest_fake` | 판정 제외(가짜 전송 — 증빙 아님) |

리포트에는 두 기준의 연계율과 판정 기준이 **둘 다** 찍힌다. 수신 기준으로 100% 가 나오려면
자체 MES 의 폴러가 실제로 돌고 있어야 한다(`GET /mes/status` 의 `oldest_unconsumed_age_s`).

### 6.3 연계율 증빙 출력 (2026-12-01)

```bash
cd services/api
python -m mes.cli evidence --from 2026-11-01 --to 2026-11-30 --out out/mes_evidence --label "운영 DB"
#  → out/mes_evidence.md, out/mes_evidence.csv   (날짜는 KST, 양끝 포함)
```

기간 안의 전체 검사·스테이징·MES 수신·미연계·보류 건수, 두 기준의 연계율, 연계 방식, 상대 장애
구간(시작·종료·연속 실패 주기·복구 후 처리 건수)을 낸다. **DB 에 있는 값만** 센다.

- 수집용 LOT(`TRAIN-…`), 데모 건(`--demo-cam`/`--demo-lot` 접두어, 기본 `SIM`/`DEMO`), 가짜 전송
  건은 **따로 적고 합계·연계율에 넣지 않는다.** DB 에 데모 표식이 따로 없으므로 접두어로 가른다 —
  운영 데이터에 시험 카메라·LOT 을 섞어 썼다면 그 접두어를 지정한다.
- 기간에 검사 건이 없으면 **0건으로 내고 연계율은 '산출 불가'** 로 적는다(100% 로 내지 않는다).
- 접속 정보는 출력하지 않는다(DB 종류만).

샘플 출력(개발 DB 기준)은 `docs/samples/mes_evidence_sample.md`.

## 7. 설정 항목

AIVIS 측 환경변수. MES 담당자는 굵게 표시된 두 개만 정해 주면 된다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| **`MES_MODE`** | `table` | **`table`** 또는 **`rest`** |
| **`MES_REST_URL`** | (없음) | rest 모드의 MES 수신 URL. **없으면 연계 보류**(행은 미연계로 남고, 주소가 생기면 워치독이 밀린 것을 전부 보낸다) |
| `MES_REST_FAKE` | `false` | 시험·시연 전용 가짜 전송. 켜면 KPI·리포트에 '가짜 전송 — 증빙 아님' 으로 표시되고 연계율 판정에서 빠진다 |
| `MES_IDEM_HEADER` | `X-Idempotency-Key` | 멱등키 헤더명(MES 규약에 맞춰 변경) |
| `MES_REST_TOKEN` | (없음) | REST 수신 토큰 → `Authorization: Bearer`(자체 MES 의 `MES_INTAKE_TOKEN`) |
| `MES_WATCHDOG_ENABLED` | `true` | API 프로세스 안 워치독(재전송·보충). 별도 프로세스로 돌릴 때만 false |
| `MES_REST_TIMEOUT_S` | `5.0` | 요청 타임아웃(초) |
| `MES_WATCHDOG_INTERVAL_S` | `10.0` | 재전송 워치독 주기(초) |
| `MES_WATCHDOG_BATCH` | `100` | 1회 재시도 배치 크기 |
| `MES_MAX_RETRY` | `8` | 행 거부 재시도 상한. 넘으면 보류(§1.2). 상대 장애로는 세지 않는다 |
| `MES_BACKOFF_BASE_S` | `0.5` | 백오프 기준(초) — 행의 다음 시도 시각, 상대 장애 때 주기 대기 |
| `MES_BACKOFF_MAX_S` | `30.0` | 백오프 상한(초) |
| `MES_HELD_RETRY_INTERVAL_S` | `600` | 보류 행을 다시 시도하는 긴 주기(초). 0 이하 = 자동 재시도 없이 수동만 (2026-12-01) |
| `MES_CONSUME_WARN_S` | `300` | table: 스테이징 후 이 시간이 지나도 MES 가 안 가져가면 경고. 0 이하 = 끔 (2026-12-01) |
| `MES_RATE_BASIS` | `consumed` | 연계율 합격 판정 기준 `consumed`\|`synced`(§6.2). table 모드에만 영향 (2026-12-01) |

① 테이블 방식은 AIVIS 와 MES 가 **같은 PostgreSQL** 을 보거나, MES 가 AIVIS DB 에 읽기/부분쓰기 계정으로 접속하는 형태를 전제한다. 별도 DB 를 써야 한다면 스테이징 테이블 복제 방식을 별도 협의한다.

---

## 8. 통합 점검 순서 (연계 시험 시나리오)

MES 담당자와 함께 아래를 순서대로 확인하면 연계 시험이 끝난다.

| # | 확인 항목 | 기대 |
|---|---|---|
| 1 | 검사 1건 발생 | ① `mes_quality_if` 에 1행 / ② MES 가 1건 수신 |
| 2 | 판정값 일치 | `final_verdict`, `defect_codes`, `meas_length_mm` 가 AIVIS 화면과 동일 |
| 3 | 복합불량 | `["OIL","DIS","MULTI"]` 형태가 MES 에 손실 없이 저장 |
| 4 | **중복 방지** | 같은 건을 재전송해도 MES 품질이력이 늘지 않음 |
| 5 | **단절 복구** | MES/네트워크를 5분 정지 → 그동안 검사분이 복구 후 자동 연계 |
| 6 | 연계율 | `GET /kpi/summary` 의 저장·MES 연계율 100% |
| 7 | 실패 로그 | 의도적 실패(잘못된 URL) 시 `sys_log` category=`mes` 에 `MES 상대 장애` 가 주기마다 1건, 복구 후 `MES 연계 복구` 1건 |
| 8 | **행 거부 → 보류 → 다른 행은 계속 연계** (② REST) | MES 가 특정 건을 `422` 로 거부하게 한 채 검사를 계속 → 그 건만 재시도 횟수가 오르다 보류되고(`GET /mes/status` 의 `held`), **나머지 건은 정상 연계**. 원인을 고친 뒤 `POST /mes/retry-held` → 보류 0 |
| 9 | **MES 폴러 정지 감지** (① 테이블) | MES 를 멈추고 검사 → `storage_mes_rate_pct` 는 100 이지만 `mes_consumed_rate_pct` < 100, `oldest_unconsumed_age_s` 증가. MES 재기동 → 전 건 수신, 중복 0, 수신 기준 100 |

자동 시험: 5번 = `mes/tests/test_retry.py::test_outage_recovery_links_everything_and_holds_nothing`,
8번 = 같은 파일 `test_head_of_line_blocking_is_gone`·`test_exceeding_max_retry_holds_row_and_manual_retry_works`,
5·9번 종단 = `tests/e2e/test_mes_e2e.py::test_mes_down_then_restart_*`.

4·5번이 이 인터페이스의 핵심이다. 나머지는 통과하는데 그 둘이 안 되면 연계율 100% 는 달성되지 않는다.

---

## 9. 아직 정해지지 않은 것

- ~~연계 상대 MES 가 확정되지 않았다.~~ → 2026-10-14 **자체 품질·생산실적 MES**(`docs/MES.md`)로
  결정. ① 테이블 방식 종단 시험(`tests/e2e/test_mes_e2e.py`)과 실제 프로세스 두 개(AIVIS·MES) 연동을
  확인했다. 상용 MES 를 들이면 그쪽과 §8 시험을 다시 한다.
- ~~MES 가 요구하는 인증 방식은 미정이다.~~ → **Bearer 토큰으로 구현돼 있다**(2026-10-14, 문서 정리
  2026-12-01). `MES_REST_TOKEN` 을 설정하면 `Authorization: Bearer <토큰>` 을 싣고, 자체 MES 는
  `MES_INTAKE_TOKEN` 과 같은지 본다. 토큰이 틀리면 `401` → 상대 장애로 분류되어 행은 보류되지 않고,
  로그에 토큰 확인 안내가 남는다. API 키 헤더·mTLS 를 요구하는 상용 MES 는 그때 전송부
  (`HttpxMesTransport`)에 더한다.
- **연계율 판정 기준**(§6.2)은 발주 측 확답 전까지 `MES_RATE_BASIS` 로 전환할 수 있게 뒀다(기본 수신 기준).
- 보류 발생을 HMI 알람으로 올리는 것은 이번 범위가 아니다(로그 + 상태 API 까지).
- MES 측 **품질이력 테이블 컬럼 매핑**은 상대 스키마를 받아 확정한다. 위 §4 데이터 사전이 AIVIS 가 제공할 수 있는 전부다.

---

*구현: `services/api/mes/` (config / transport / adapter / watchdog), 스테이징 테이블 정의: `services/api/db/models.py` `MesQualityIf`.*
