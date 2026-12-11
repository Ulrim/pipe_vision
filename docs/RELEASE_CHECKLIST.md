# 출하 전 점검표 (RELEASE CHECKLIST)

> **무엇을 적은 문서인가** — "지금 main 이 현장에 나가도 되는가"를 추측이 아니라 **실제로 돌려 본 결과**로 적는다.
> 릴리스 때마다 이 표의 '방법'·'증거 명령'을 다시 돌리고 '오늘 결과' 칸을 새로 채운다.
>
> - 점검일: **2026-12-11** · 기준 커밋: `9bbbf24` (자동 업데이트 추가 직후의 main)
> - 점검 환경: 리눅스 개발 PC(파이 아님), Python 3.13, Node 22, git 2.43, **카메라 없음(시뮬레이터)**
> - 여기 나오는 정확도·속도 숫자는 전부 **합성 영상** 기준이다 → **인수 증빙이 아니다**(CLAUDE.md §1.2).
>   실물 숫자는 §4 '현장 확인 필요' 를 마친 뒤에만 나온다.

---

## 1. 한 줄 결론

**점검에서 찾은 결함 18건(높음 3 · 중간 6 · 낮음 9)을 같은 날 모두 고쳤고(아래 1-1 — S-04 의 MES 쪽 틈만 1-3 에 남는다), 고친 뒤 자동 시험·자체 점검·장애 주입 시험이 전부 통과한다.
남은 것은 실물(카메라·조명·MSA·실제 파이)로만 확인되는 항목(§4)과 아래 '남은 것' 이다.**

| 구분 | 점검 때(기준 커밋 `9bbbf24`) | 고친 뒤 |
|---|---|---|
| 자동 시험(파이썬·화면·자체 점검) | 전부 통과 | 전부 통과(시험 수는 §2-1 보다 늘었다 — 1-2) |
| 검사 중 API 재시작, MES 꺼졌다 켜짐, 중복 전송 | 유실 0 · 중복 0 | 같음 |
| DB 디스크 가득 | 사람이 명령을 쳐야 DB 로 돌아옴(S-01) | **30초마다 스스로 다시 넣고**, 밀린 건수를 `/health`·`/system/status`·KPI 에 드러낸다 |
| API 가 죽었을 때 | 아무도 다시 띄우지 않음(S-02) | **런처가 API 만 몇 초 뒤 다시 띄운다** |
| 기본 설치의 로그인 보안 | 공개된 기본 비밀값(S-04) | 설치 때 무작위 값 생성 + 기본값이면 런처가 바꿈 + 없는·중지된 계정의 토큰 거부 |
| 자동 업데이트 | 옆길 결함 13건 | 12건 수정(D-01·03~14), D-02 는 원래 결함 아님 |
| 실물(카메라·조명·MSA·실제 파이) | 확인 못 함 | **여전히 확인 못 함** — §4 |

### 1-1. 결함별 조치 (§3 의 번호. §3 본문은 점검 당시 기록 그대로 둔다)

| 번호 | 조치 | 확인한 시험 |
|---|---|---|
| S-01 | API 안에서 30초마다 저장 실패 백업을 다시 넣는다(`AIVIS_LOCAL_QUEUE_RETRY_S`). 밀린 건수는 `/health.store_pending`·`/system/status.inspection.store_pending`·KPI `store_pending_count`(저장·연계율 분모에 포함) | `test_field_faults.py -k full_db_disk` |
| S-02 | 런처가 API 를 지켜보다 죽으면 API 만 다시 띄운다(빠르게 8번 연속 실패하면 런처가 끝나 systemd 가 전체를 다시 띄움) | `test_field_faults.py -k api_crash` |
| S-03 | 런처가 백업 폴더를 `$AIVIS_HOME/queue` 로 지정하고, 저장소 안에 쌓여 있던 것은 옮긴다 | `test_api_backup_queue_is_safe_from_updates` |
| S-04 | `scripts/aivis-secrets.sh` 가 관리자 비밀번호·서명키·서비스 토큰을 무작위로 만들어 600 파일에 둔다. 런처는 공개 기본 서명키면 새로 만든다. API 는 요청마다 계정 실재·활성·권한 일치를 확인 | `services/api/tests/test_account_check.py` |
| S-05 | `/health` 에 `db_write`·`store_pending`·`degraded`(+이유) 추가. `status` 는 그대로(자동 업데이트의 정상 확인이 흔들리지 않게) | 같은 파일 |
| D-01 | 빨리감기가 안 되면 이 파이의 상태를 `aivis-local-날짜` 브랜치로 남기고 원격 버전으로 맞춘다 | `-k rewritten_remote_history` |
| D-03 | 현장 수정본을 보관한 사실을 상태 메시지에 적고, 되돌리면 되살린다 | `-k "reported_in_status or rollback_restores_local"` |
| D-04 | 받을 것이 없으면 되돌릴 지점을 건드리지 않는다 | `-k second_manual_update` |
| D-05 | 되돌림 기록을 절대 경로로 | `-k home_is_not_writable` |
| D-06 | 재시작 실패를 기억했다가 다음 실행 때 재시작부터 | `-k failed_restart` |
| D-07 | 검사 시각 해석을 ISO 형식 전반으로 | `-k offset_without_fraction` |
| D-08 | 원격 주소 끝의 `/` 제거 후 판단 | `-k github_url_forms` |
| D-09 | `autoupdate status` 종료 코드 0 | `bash scripts/aivis.sh autoupdate status; echo $?` |
| D-10 | 화면 빌드를 건너뛰면 상태 메시지에 "화면은 이전 버전 그대로" | `-k missing_npm` |
| D-11 | '수동 업데이트 진행 중' 판단을 저장소별 잠금 파일로(`.git/aivis-update.lock`) | `test_manual_update_lock_is_per_repository` |
| D-12 | 잠금 줄의 오류 출력 버림을 그 줄에만 한정 | `-k reach_the_journal` |
| D-13 | 공백 든 경로는 서비스 등록 전에 이유와 함께 거부(스크립트 자체는 공백 경로에서 돈다) | 손으로 확인(§5-3) |
| D-14 | '새 버전 확인' 기본 브랜치 `main` | `services/api/tests/test_update.py` |
| (추가) | 자동 업데이트가 30분 기다린 뒤 검사 중에도 재시작하던 것 → **재시작하지 않고** 받은 파일을 되돌린 뒤 다음에 다시 시도 | `test_never_restarts_while_inspection_continues` |

고친 결함의 `xfail` 표식은 모두 지웠다 — 지금은 다시 깨지면 CI 가 빨갛게 된다.

### 1-2. 고친 뒤 다시 돌린 결과 (2026-12-11, 같은 개발 PC)

| 대상 | 결과 |
|---|---|
| `services/vision` pytest | 723 통과 |
| `services/api` pytest | 전부 통과(실패 0) |
| `services/mes` pytest | 56 통과 |
| `services/data-ops` pytest | 61 통과 |
| `tests` pytest (`AIVIS_RUN_SELFTEST=1 AIVIS_RUN_FAULTS=1`) | 85 통과 · 실패 0 · xfail 0 (자체 점검 58개 항목 포함) |
| 화면 시험(vitest) | 작업자 화면 254 · 대시보드 356 통과, tsc·eslint·build 통과 |
| ruff | 통과 |

### 1-3. 남은 것 (출하 전에 알고 있어야 할 것)

- **실물 확인 전부**(§4) — 정확도 95%·파이에서의 300ms·MSA·카메라·트리거·경광등·NAS·2대 구성·정전. 여기 숫자는 합성 영상 기준이라 인수 증빙이 아니다.
- **실제 파이·systemd 에서의 자동 업데이트** — 타이머·`systemctl restart`·재시작 횟수 확인 경로는 시험용 명령으로만 확인했다. 첫 현장에서
  `sudo bash scripts/aivis-install-service.sh` → `bash scripts/aivis.sh autoupdate check` → 하루 뒤 `autoupdate status` 로 확인한다.
- **이미 설치된 파이는 한 번 손봐야 한다**: `sudo bash scripts/aivis-install-service.sh` → `bash scripts/aivis.sh restart` →
  `bash scripts/aivis.sh password reset`(새 비밀값·백업 타이머·자동 업데이트 타이머가 이때 들어간다. 로그인은 한 번 다시 해야 한다).
- **MES(:8100)의 토큰 확인**은 서명·만료만 본다(계정 표가 없다) — 서명키가 새면 MES 에는 없는 계정의 토큰이 통한다. 서명키는 이제 설치마다 무작위다.
- **결과 사진 위 글자는 영어다**("VERDICT: NG", "COUNT MISMATCH"). 한글 글꼴 그리기가 검사 시간(300ms)에 얹혀 이번에 넣지 않았다. 불량 사유는
  작업자 화면에 한글·수치로 나온다.
- **저장 실패 백업 중 '그 건만의 문제'로 못 넣는 것**(예: 기준정보에 없는 품목)은 밀린 건수로 계속 보인다 — 숨기지 않으려는 것이고 사람이 봐야 한다.
- **운영 패키지 취약점 알림**(npm audit: react-router 높음 1, 중간 2)은 올리지 않았다 — 내부망 화면이지만 다음 릴리스에서 올린다.
- O-1(사진 디스크 가득 때 작업자 화면 경고)·`sys_log` 보관기한·연계 표 정리 기본값(`MES_IF_RETENTION_DAYS=0`=끔)은 결정이 필요하다.

---

## 2. 출하 전 점검표

결과 표기: **통과** / **결함**(§3 번호) / **현장 확인 필요**(§4) / **확인 못 함**(§6).
명령은 저장소 루트에서 실행한다. `PY` 는 API·MES·비전 의존이 깔린 파이썬.

### 2-1. 자동 시험

| # | 항목 | 방법 | 오늘 결과 | 증거 명령 |
|---|---|---|---|---|
| A1 | 비전(검사 엔진) | pytest | **통과** 712 / 실패 0 | `$PY -m pytest services/vision -q` |
| A2 | API | pytest | **통과** 338 / 실패 0 | `$PY -m pytest services/api -q` |
| A3 | MES | pytest | **통과** 50 / 실패 0 | `$PY -m pytest services/mes -q` |
| A4 | 데이터 도구 | pytest | **통과** 61 / 실패 0 | `$PY -m pytest services/data-ops -q` |
| A5 | QA 하니스(FAT·SAT·e2e) | pytest | **통과** 65 / 실패 0 · 건너뜀 7(실제 프로세스 시험) · 결함 표시(xfail) 11 | `$PY -m pytest tests` |
| A6 | 위 + 실제 프로세스 시험 2종 | pytest(환경변수) | **통과** 70 / 실패 0 · 결함 표시(xfail) 13 (약 4분 30초) | `AIVIS_RUN_SELFTEST=1 AIVIS_RUN_FAULTS=1 $PY -m pytest tests` |
| A7 | 작업자 화면(HMI) | vitest | **통과** 18파일 161건 / 실패 0 | `npm run test --workspace @aivis/hmi` |
| A8 | 관리자 대시보드 | vitest | **통과** 36파일 316건 / 실패 0 | `npm run test --workspace @aivis/dashboard` |
| A9 | 타입 검사 | tsc | **통과** (공용 타입 `tsc --noEmit`, 두 화면 `tsc -b`) | `npm run typecheck && npm run build` |
| A10 | 화면 코드 규칙 | eslint(경고 0 허용) | **통과** 경고 0 | `npm run lint` |
| A11 | 화면 빌드 | vite build | **통과** (대시보드 묶음 1개가 700kB 넘는다는 안내만) | `npm run build` |
| A12 | 파이썬 코드 규칙 | ruff 0.15.8 | **통과** (CI 범위 + tests). CI 범위 밖 `scripts/gen_plan_pdf.py:7` 안 쓰는 import 1건 | `$PY -m ruff check services packages/shared-types/python tests` |
| A13 | 현장 자체 점검(실제 프로세스) | 런처로 API·MES·워커를 띄워 수주→검사→MES→출하 | **통과** 58 / 실패 0 / 건너뜀 0 (38초) | `AIVIS_API_VENV=$PY AIVIS_WORKER_VENV=$PY $PY scripts/aivis-selftest.py` |
| A14 | 셸 스크립트 문법 | `bash -n` 11개, shellcheck 0.11.0 | **통과** 오류 0 (11개 파일 합계 경고 2 · 참고 11. 오늘 바뀐 스크립트에서는 경고 1: `aivis.sh:114` 안 쓰는 변수) | `for f in scripts/*.sh; do bash -n $f; done; shellcheck scripts/*.sh` |
| A15 | 화면 패키지 보안 권고 | npm audit | 운영 패키지 3건(높음 1 `react-router`, 중간 2 `react-router-dom`·`echarts<6.1.0`). 개발 도구 포함 31건 | `npm audit --omit=dev` |
| A16 | Postgres 에서 같은 시험 | CI 의 python-postgres 작업 | **확인 못 함**(이 PC 에 Postgres 없음) — GitHub Actions 결과를 본다 | `gh api repos/<소유자>/<저장소>/commits/<커밋>/check-runs` |

참고 — A5 가 만드는 FAT/SAT 결과서(합성, **인수 증빙 아님**): 자동검사율 100%, 항목 정확도 최저 100%,
처리속도 p95 22.7ms(목표 300ms), 저장·연계 100%. 길이 '결정성 확인' %GR&R 0%(같은 그림 반복이라 당연한 값, MSA 아님).

### 2-2. 자동 업데이트 (2026-12-11 추가분)

시험 파일: `tests/e2e/test_autoupdate.py`(기존 6건) + `tests/e2e/test_autoupdate_faults.py`(오늘 추가 52건).
임시 git 저장소에 **실제 스크립트**를 복사해 돌린다. 증거 명령은 모두
`$PY -m pytest tests/e2e/test_autoupdate.py tests/e2e/test_autoupdate_faults.py -v`.

| # | 항목 | 오늘 결과 |
|---|---|---|
| U1 | 새 버전 적용 → 재시작 → 정상 확인 | **통과** |
| U2 | 새 버전이 비정상 → 이전 버전으로 되돌림 → 같은 버전 다시 안 받음 → 고친 버전은 받음 | **통과** |
| U3 | 설치(패키지) 단계 실패 → 코드·패키지 이전 버전으로, 재시작 안 함, 그 버전 건너뜀 | **통과** |
| U4 | 새 버전의 업데이트 스크립트 자체가 깨져 있어도 되돌림 | **통과** |
| U5 | 떴다 꺼졌다 하는 버전은 정상으로 치지 않음(연속 4번 확인) | **통과** |
| U6 | 새 버전도 이전 버전도 안 뜸 → '점검 필요' 로 기록, 코드는 이전 버전 | **통과** |
| U7 | 검사 중이면 건너뜀(DB 시각 4가지 형식, 워커 전용 파이는 마지막 사진 시각) | **통과** / 형식 1가지 **결함 D-07** |
| U8 | 실제 스택(KST)의 DB 로 '검사 중' 판단, 실제 `/health` 로 정상 확인, MES 가 죽어 있으면 되돌림 | **통과** (수동 확인 — §5-3) |
| U9 | 인터넷 없음 → 조용히 건너뜀(실패 아님), 돌아오면 적용 | **통과** |
| U10 | 원격 브랜치 없음 → 실패로 기록, 코드 그대로 | **통과** |
| U11 | 원격이 예전 커밋으로 돌아감 → 내리지 않음, 실패 아님 | **통과** |
| U12 | 원격 기록이 다시 쓰임(force push 로 갈라짐) | **결함 D-01** (코드가 반쯤 바뀌지는 않음 — 통과) |
| U13 | 동시에 두 번 실행 → 한 번만 적용·재시작, 잠금은 끝나면 풀림 | **통과** |
| U14 | `--force`: 검사 중·끄기 표식·되돌린 표식을 넘어 적용, 그래도 비정상이면 되돌림, `AIVIS_AUTO_UPDATE=off` 는 못 넘음 | **통과** |
| U15 | 로컬 수정본(고친 파일·새 파일)이 있어도 적용되고 내용은 stash 에 남음. git 사용자 정보가 없어도 됨 | **통과** / 알림·복원은 **결함 D-03** |
| U16 | 자동이 되돌린 뒤 수동 업데이트 → 최신으로 올라가고 main 브랜치에 붙음. 수동 되돌리기는 패키지도 다시 설치 | **통과** |
| U17 | 수동 업데이트를 두 번 누른 뒤 되돌리기 | **결함 D-04** |
| U18 | 상태 파일(auto.json): 항목 8개, 한글 그대로, 커밋 제목의 따옴표·`$()` 가 실행되지 않음, '마지막 적용' 유지, 깨진 파일에서 회복, `--check`·`--status` 는 안 건드림, API 가 같은 항목 이름으로 읽음 | **통과** |
| U19 | 공백·한글이 든 경로(저장소·데이터 폴더)에서 적용·되돌림·수동 업데이트 | **통과** (스크립트). 서비스 등록은 **결함 D-13** |
| U20 | 타이머(root)가 돈 뒤 저장소·상태 폴더에 root 소유 파일이 안 남음, 서비스 계정으로 수동 업데이트 됨 | **통과** |
| U21 | 자동 시험(CI) 확인: 통과만 적용. 진행 중·기록 없음·다른 앱만·일부 취소·한도 초과·없는 저장소·서버 불통 → 건너뜀 | **통과** / 주소가 `/` 로 끝나면 **결함 D-08** |
| U22 | 재시작 명령 실패 | **결함 D-06** |
| U23 | 화면 빌드 도구(npm)를 못 찾음 | **결함 D-10** |
| U24 | `aivis.sh autoupdate on/off/status/check/now`, 모르는 하위 명령은 종료 코드 2 | **통과** / `status` 종료 코드 **결함 D-09** |
| U25 | 부팅 등록(`aivis-install-service.sh`)·타이머 실제 동작 | **현장 확인 필요**(systemd 가 도는 실제 파이) |

### 2-3. 현장 장애 주입 (실제 프로세스)

시험 파일: `tests/e2e/test_field_faults.py`(오늘 추가). 런처가 띄운 API·MES·시뮬레이터 워커를 실제로 죽였다 살린다.
증거 명령: `AIVIS_RUN_FAULTS=1 $PY -m pytest tests/e2e/test_field_faults.py -v` (약 100초, 포트 19000/19100, 5번은 root).

| # | 항목 | 방법 | 오늘 결과 |
|---|---|---|---|
| F1 | 검사 중 API 가 죽었다 다시 뜸 | API 를 `kill -9`, 27초 뒤 다시 띄움 | **통과** — 워커 검사 140건 = DB 140건, 스풀 40건 전부 재전송(4초), 중복 0, 검사 시각 빈틈 없음(최대 0.71초) |
| F2 | API 가 죽으면 누가 다시 띄우나 | 죽인 뒤 15초 관찰 | **결함 S-02** — 런처가 다시 띄우지 않고 끝나지도 않는다 |
| F3 | MES 꺼졌다 켜짐 | MES 를 `kill -9`, 29초 뒤 다시 띄움 | **통과** — 그동안 검사·저장 정상, 연계 표에 25건 밀림(연계율 85.5% 로 정직하게 표시), 켠 뒤 전부 수신, MES 중복 0 |
| F4 | 같은 검사 중복 전송 | 저장된 검사 재전송 2회 + 새 검사 동시 10회 | **통과** — 행 1개, 연계 표 1개, 같은 id 로 응답 |
| F5 | DB 디스크 가득 → 풀림 | DB 폴더(tmpfs 24MB)를 21초 가득 채움 | **결함 S-01** — 31건이 백업 파일로만 남고 45초 뒤에도 DB 에 없음. 수동 `POST /inspection/retry-queue` 후에는 빈틈 없이 복구(통과) |
| F6 | 사진 디스크 가득 → 풀림 | 사진 폴더(tmpfs)를 가득 채움 | 검사·판정·DB 저장은 계속(**통과**). 그동안 30건은 **사진 없이** 행만 저장(불량 사진 포함) — §3 관찰 O-1 |
| F7 | 사진 디스크 여유 부족 자동 정리 | 여유 2GB 미만에서 API 기동 | **통과** — 오래된 사진부터 지움(DB 행은 유지) |
| F8 | 시각대(KST)에서 검사 시각 | 스택을 `TZ=Asia/Seoul` 로 실행 | **통과** — DB 는 UTC 로 저장, 9시간 어긋남 없음 |
| F9 | 기본 설치의 로그인 | 기본 `JWT_SECRET` 으로 만든 가짜 관리자 토큰 | **결함 S-04** — 받아들인다 |

### 2-4. 운영 중 볼 것 (S-01·S-02 는 고쳤다 — 이제는 확인용)

```bash
curl -s http://127.0.0.1:8000/health            # 답이 없으면 API 가 죽은 것 → sudo systemctl restart aivis-standalone
ls /var/lib/aivis/spool/pending | wc -l          # 계속 늘면 API 가 죽었거나 저장이 안 되는 것
ls <저장 실패 백업 폴더> | wc -l                  # 0 이 아니면: POST /inspection/retry-queue (품질관리자 이상)
bash scripts/aivis.sh autoupdate status          # 마지막 자동 업데이트 결과
```

---

## 3. 발견한 결함

심각도: **높음** = 검사결과가 빠지거나 무인 운영이 멈추거나 보안 사고로 이어진다 · **중간** = 사람이 알아채기 어렵게 틀어진다 ·
**낮음** = 드문 조건이거나 불편 수준. 아래는 **점검 당시(커밋 `9bbbf24`)의 기록**이다 — 줄 번호·'고칠 방향'도 그때 것이다.
그 뒤의 조치는 §1-1 에 있고, 고친 결함의 `xfail` 표식은 지웠다.

### 높음

**S-01. DB 저장 실패 때 백업한 검사결과가 저절로 돌아오지 않는다 — 그런데 화면은 100% 라고 한다**
- 어디: `services/api/routers/inspection.py:186-193`(저장 실패 → `201 {"status":"queued"}`), `:288-303`(재처리는 수동 엔드포인트뿐),
  `services/api/core/local_queue.py`. 문서(`docs/DATA_MODEL.md:89`)는 "워치독이 재처리"라고 하지만 `local_queue.drain` 을 부르는 곳은 그 엔드포인트 하나다.
- 무슨 일: DB 에 못 쓰면(디스크 가득·DB 잠김) API 가 파일로 백업하고 워커에게 "저장됨(201)"이라고 답한다. 워커는 성공으로 알고
  자기 스풀에 넣지 않는다. 백업 파일은 누가 `POST /inspection/retry-queue` 를 부를 때까지 그대로다. 화면에도 표시가 없다
  (`/system/status` 의 `recent_errors` 가 비어 있다 — 오류 로그도 같은 DB 에 쓰려다 실패하기 때문).
  그동안 KPI 는 DB 행만 세므로 **빠진 검사를 분모에서도 빼고** 자동검사율·저장률 100% 로 나온다(§1.2 지표 1·4 가 틀린 값).
- 재현: `AIVIS_RUN_FAULTS=1 $PY -m pytest tests/e2e/test_field_faults.py -k full_db_disk -v`
  (오늘 수동 측정: 디스크를 21초 채운 동안의 31건이 백업 파일로만 남음. 푼 지 45초 뒤 워커가 검사한 약 348건 중 DB 에는 317건, 그런데 KPI 는 `auto_inspection_rate_pct=100.0`, `storage_mes_rate_pct=100.0`. `/health` 는 내내 `ok`).
- 고칠 방향: API 안의 주기 작업으로 백업을 다시 넣고, 대기 건수를 `/system/status`·대시보드에 보인다. 또는 저장 실패 때 5xx 로 답해
  워커 스풀(이미 잘 동작 — F1)이 맡게 한다.

**S-02. API·MES 가 죽어도 아무도 다시 띄우지 않는다**
- 어디: `scripts/aivis-standalone.sh:252` (`wait "$WORKER_PID"` — 워커만 지켜본다).
- 무슨 일: API 가 죽으면(메모리 부족·예외) 런처는 그대로 돌고, systemd 는 런처가 살아 있으니 모른다. 워커는 계속 찍어 스풀에 쌓지만
  작업자 화면·대시보드·MES 연계는 재부팅하거나 누가 재시작할 때까지 멈춘다. 스풀 한도(기본 512MB)를 넘으면 오래된 검사부터 버린다.
- 재현: `AIVIS_RUN_FAULTS=1 $PY -m pytest tests/e2e/test_field_faults.py -k "api_crash" -v`
  또는 스택을 띄우고 `kill -9 <uvicorn main:app pid>` 후 15초 뒤 `curl 127.0.0.1:<API_PORT>/health`.
- 고칠 방향: 자식 중 하나라도 끝나면 런처가 끝나게(`wait -n`) → systemd `Restart=always` 가 10초 뒤 전체를 다시 띄운다.

**S-04. 기본 설치는 공개된 비밀값으로 관리자 토큰을 만들 수 있다**
- 어디: `scripts/aivis-standalone.sh:35`(`JWT_SECRET` 기본 `aivis-standalone-secret-change-me`), `:34`(관리자 비밀번호 기본 `aivis1234`),
  `scripts/aivis-install.sh`(두 값을 만들어 주지 않는다), `services/api/core/security.py:46-66`(토큰의 사용자가 실제로 있는지·활성인지 보지 않는다),
  API 는 `0.0.0.0` 으로 듣는다(`aivis-standalone.sh:165`).
- 무슨 일: 저장소가 공개라 기본 비밀값도 공개다. 같은 망의 누구나 `{"sub":"아무개","role":"admin"}` 토큰을 만들어 관리자 API(계정·기준정보·
  **프로그램 업데이트 실행**·자동 업데이트 켜기/끄기)를 부를 수 있다. 서비스 토큰도 기본은 없어서 `POST /inspection` 은 로그인 없이 받는다.
- 재현(스택을 기본값으로 띄운 뒤):
  ```bash
  T=$($PY -c "from jose import jwt;import time;print(jwt.encode({'sub':'x','role':'admin','exp':int(time.time())+600},'aivis-standalone-secret-change-me',algorithm='HS256'))")
  curl -s -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:8000/logs?limit=1" -H "Authorization: Bearer $T"   # 200 (토큰 없으면 401)
  ```
- 고칠 방향: 설치 스크립트가 `/etc/aivis/standalone.env` 에 무작위 `JWT_SECRET`·`AIVIS_SERVICE_TOKEN` 을 만들어 넣고, 기본값이면 런처가
  크게 경고(또는 거부). 토큰 검증 때 계정이 있고 활성인지 확인.

### 중간

**S-03. 저장 실패 백업 폴더가 저장소 안에 있어 업데이트가 치워 버린다**
- 어디: `services/api/core/config.py:43-46`(기본 `services/api/local_queue`), `.gitignore` 에 없음, 런처가 `AIVIS_LOCAL_QUEUE_DIR` 을 정하지 않음.
- 무슨 일: S-01 의 백업 파일이 git 에게는 '새로 생긴 파일'이다. 업데이트(자동·수동)는 로컬 변경을 `git stash -u` 로 치우므로
  **아직 DB 에 안 들어간 검사결과가 stash 속으로 사라진다**(지워지진 않지만 아무도 거기서 찾지 않는다).
- 재현: `$PY -m pytest tests/e2e/test_autoupdate_faults.py -k "backup_queue or stashed_not_lost" -v` · `git check-ignore services/api/local_queue/x.json`(아무것도 안 찍힘).

**D-01. 원격 main 이 다시 쓰이면(force push) 그 파이는 영영 업데이트를 못 받는다**
- 어디: `scripts/aivis-update.sh:212-214`(같은 브랜치면 `merge --ff-only`), `scripts/aivis-autoupdate.sh:304-307`.
- 무슨 일: 빨리감기가 안 돼 매일 "설치에 실패"(종료 코드 1)로 끝난다. 코드가 안 바뀌었으므로 '되돌린 버전' 표식도 안 남아 매일 반복한다.
  되돌린 직후(분리된 HEAD)에는 `checkout -B` 길로 가서 문제없다 — 평소 상태에서만 난다.
- 재현: `-k rewritten_remote_history`.

**D-03. 자동 업데이트가 현장 수정본을 치운 사실을 알리지 않고, 되돌려도 돌려놓지 않는다**
- 어디: `scripts/aivis-update.sh:163-172`(stash), `scripts/aivis-autoupdate.sh:298-303`(되돌리기), 상태 문구 `:324`·`:329`.
- 무슨 일: 저장소 폴더에 둔 파일(보정 파일·메모·현장에서 고친 스크립트)이 밤사이 stash 로 들어간다. 로그(auto.log)에만 남고
  대시보드가 읽는 auto.json 에는 "새 버전으로 바꿨습니다"뿐이다. 새 버전이 비정상이라 되돌려도 그 파일들은 돌아오지 않는다
  ("이전 버전으로 되돌렸습니다" 라고 하지만 업데이트 전과 같은 상태가 아니다).
- 재현: `-k "reported_in_status or rollback_restores_local"`.

**D-04. 수동 업데이트를 두 번 누르면 되돌릴 곳을 잃는다**
- 어디: `scripts/aivis-update.sh:219`(받을 것이 없을 때도 '이전 커밋' 기록을 현재 커밋으로 덮어쓴다).
- 무슨 일: 업데이트 → (확인차) 한 번 더 → 문제 발견 → `--rollback` 이 아무것도 되돌리지 않고 "되돌리기 완료" 라고 한다.
- 재현: `-k second_manual_update`.

**D-06. 재시작에 실패하면 새 파일만 받아 둔 채 다시 시도하지 않는다**
- 어디: `scripts/aivis-autoupdate.sh:317-319`.
- 무슨 일: 다음 날은 "이미 최신 버전입니다"로 끝난다. 돌고 있는 프로그램은 이전 버전(파이썬)인데 화면 파일은 새 버전이고, 대시보드는 최신이라고 한다.
- 재현: `-k failed_restart`.

**D-10. 화면 빌드 도구(npm)를 못 찾으면 화면 빌드를 건너뛰고도 "새 버전으로 바꿨습니다"**
- 어디: `scripts/aivis-update.sh:313-316`(경고만), 자동 업데이트는 그 경고를 상태에 싣지 않는다.
- 무슨 일: 타이머(root)의 PATH 에 npm 이 없으면(예: nvm 으로 사용자 홈에 설치) 새 API + 옛 화면이 섞여 돈다. API 응답 모양이 바뀐 버전이면 화면이 깨진다.
- 재현: `-k missing_npm`. 현장 확인: `sudo -i which npm`.

### 낮음

| 번호 | 어디 | 무슨 일 | 재현 |
|---|---|---|---|
| D-05 | `scripts/aivis-update.sh:103` | 데이터 폴더에 쓸 수 없을 때 되돌림 기록 위치가 `.git/…`(실행한 폴더 기준 상대 경로) — 저장소 밖에서 실행하면 기록이 안 남아 `--rollback` 이 "기록이 없습니다" | `-k home_is_not_writable` |
| D-07 | `scripts/aivis-autoupdate.sh:139-141` | 검사 시각이 소수점 없이 `+00:00` 으로 끝나면 해석 실패 → '검사 안 함'으로 본다. 지금 sqlite 운영 형식에서는 안 난다(형식이 바뀌면 검사 중 재시작) | `-k offset_without_fraction` |
| D-08 | `scripts/aivis-autoupdate.sh:244` | 원격 주소가 `/` 로 끝나면 GitHub 로 못 알아봐 자동 시험 확인을 건너뛰고 실패한 버전도 적용 | `-k github_url_forms` |
| D-09 | `scripts/aivis.sh:212-213` | `autoupdate status` 가 systemd 가 안 도는 곳(컨테이너)에서 종료 코드 1(`pipefail` + `systemctl list-timers` 실패). 출력은 정상 | `bash scripts/aivis.sh autoupdate status; echo $?` |
| D-11 | `scripts/aivis-autoupdate.sh:219` | '수동 업데이트 진행 중' 판단이 `pgrep -f` 로 **PC 전체 명령줄**을 본다 — 경로 문자열만 들어 있으면 무관한 프로세스(편집기, 다른 폴더, 멈춘 채 남은 수동 업데이트)도 걸려 매일 조용히 건너뛴다 | 아무 프로세스나 인자에 `…/scripts/aivis-update.sh` 를 넣어 띄운 뒤 자동 업데이트 실행 → "수동 업데이트가 진행 중이라 건너뜁니다"(오늘 확인) |
| D-12 | `scripts/aivis-autoupdate.sh:218` | 잠금 줄 `exec 9>… 2>/dev/null` 이 스크립트 나머지의 오류 출력 전체를 버린다 → journalctl 에 원인이 안 남는다 | `-k reach_the_journal` |
| D-13 | `scripts/aivis-install-service.sh:70,128-129` | 저장소 경로에 공백이 있으면 유닛의 `ExecStart=/bin/bash /경로 공백/…` 이 중간에서 잘려 서비스·타이머가 안 뜬다(스크립트 자체는 공백 경로에서 잘 돈다 — U19) | `REPO="/home/pi/a b"; sed -e "s\|^ExecStart=.*\|ExecStart=/bin/bash $REPO/scripts/aivis-autoupdate.sh\|" deploy/aivis-autoupdate.service \| grep ExecStart` (실제 설치는 안 해 봄) |
| D-14 | `services/api/core/updater.py:161` | 대시보드 '새 버전 확인'의 기본 브랜치가 `claude/eloquent-gauss-O6wDP`(개발 브랜치 이름)인데 업데이트 스크립트는 `main`. 지금은 두 브랜치가 같은 커밋이라 안 보이지만 그 브랜치가 지워지면 "저장소 접근 실패"로 뜬다 | `grep -n eloquent services/api/core/updater.py` |
| S-05 | `services/api/main.py:215-229` | `/health` 가 `SELECT 1` 만 본다 — DB 에 쓸 수 없는 동안(S-01)에도 `ok` · `db: up` | F5 도중 `curl …/health` |

(번호 D-02 는 비워 둔다 — 'git 사용자 정보가 없으면 stash 실패'를 의심했으나 git 2.43 에서 재현되지 않았다. 통과 시험으로 남겼다.)

### 관찰(결함으로 올리지는 않음 — 결정이 필요한 것)

- **O-1. 사진 디스크가 가득 차면 불량 사진도 없이 행만 남는다**(F6). 검사를 멈추지 않는 것은 의도된 동작이고 `/system/stations` 의
  `disk_percent` 는 100 으로 보인다. 다만 작업자 화면에 "사진 저장 안 됨" 경고가 따로 뜨는지는 확인하지 못했다.
- **O-2. 설치 단계가 한 번 실패한 버전은 '되돌린 버전'으로 찍혀 다음 버전이 나올 때까지 다시 받지 않는다.** npm 저장소가 잠깐 안 된 것 같은
  일시 장애에도 그렇다. 의도(같은 실패 반복 방지)와 맞지만, 급한 수정본을 그 버전으로 내보냈다면 `--force` 가 필요하다.
- **O-3. `--check` 도 `git fetch` 는 한다**("아무것도 바꾸지 않는다"는 작업 폴더 기준).
- **O-4. 자동 시험 간섭**: D-11 때문에 같은 PC 에서 업데이트 시험을 두 사람이 동시에 돌리면 서로 건너뛴다(오늘 실제로 겪음).
  추가한 시험은 그 문구가 보이면 기다렸다 다시 하지만, 기존 `test_autoupdate.py` 는 그대로 실패할 수 있다.

---

## 4. 현장 확인 필요 (실물이 있어야만 확인되는 것)

아래는 이 점검으로 **확인하지 못했고 확인할 수도 없다**. 실제 파이·카메라·제품으로 확인해 결과를 이 표에 적는다.

| # | 항목 | 왜 여기서 못 보나 | 현장에서 보는 법 | 합격 기준 |
|---|---|---|---|---|
| H1 | 카메라 취득·초점·노출 | 시뮬레이터만 썼다 | 작업자 화면 [카메라 보기] 초점 막대, `docs/FIELD_SETUP.md` §4 | 초점 고정, 포화 없음, 정지 상태 촬영 |
| H2 | 조명·반사·배경 | 합성 영상에는 금속 반사가 없다 | 어두운 무광 배경에서 실제 다발 촬영 | 끝단이 또렷, 다발 개수 = 오더 개수 |
| H3 | 렌즈 왜곡 보정 | 실제 렌즈가 필요 | `python -m vision.tools.calibrate_lens` → `AIVIS_LENS_CALIB` | 보정 뒤 기준자 눈금 직선 |
| H4 | 길이 MSA(반복성·재현성) | 같은 합성 그림 반복은 MSA 가 아니다 | 실제 부품 10개 × 3회 × 3명 → `python -m vision.tools.run_msa` | %GR&R ≤ 30%(±0.1mm) |
| H5 | 온도 환산 | 센서(DS18B20) 필요 | `AIVIS_TEMP_SOURCE=ds18b20`, 검사 행의 `meas_temp_c` | 값이 들어오고 빠지면 경고 |
| H6 | 항목별 정확도 95% | 실물 정답셋이 없다 | `AIVIS_DATASET_DIR=<정답셋> pytest tests/fat tests/sat` | 길이·유분기·변색·스크래치 각 ≥ 95% |
| H7 | 처리속도 300ms/ea | 개발 PC 는 파이보다 훨씬 빠르다(오늘 p95 22.7ms 는 참고값) | 실제 파이에서 위 명령, 실시간 현황의 처리시간 | 취득~저장 ≤ 300ms/ea |
| H8 | 표면 판정(유분기·변색·스크래치) | 고전 CV 는 실제 튜브에서 정상품을 불량으로 본다(CLAUDE.md A.6) | 학습 모델 + 실물 불량 사진 검증 뒤에만 켠다 | 정확도 ≥ 95% |
| H9 | 트리거(영상·근접센서)·경광등·부저 | GPIO·실제 흐름 필요 | `docs/OPERATIONS_PI.md` §11 | 제품당 1장, NG 에 적색 |
| H10 | 부팅 자동시작·자동 업데이트 타이머 | systemd 가 도는 실제 파이 필요 | `sudo bash scripts/aivis-install-service.sh` → 재부팅 → `systemctl list-timers aivis-autoupdate.timer` → `sudo bash scripts/aivis-autoupdate.sh --check` | 재부팅 뒤 저절로 뜸, 타이머 예약 보임 |
| H11 | 자동 업데이트 실제 재시작·정상 확인·되돌림 | `systemctl restart`·`NRestarts` 경로는 시험용 명령으로 바꿔 끼웠다 | 시험용 브랜치로 `AIVIS_BRANCH` 를 돌려 일부러 안 뜨는 버전을 올려 본다 | 되돌린 뒤 검사 계속 |
| H12 | 파이에서 화면 빌드 시간·메모리 | 파이 4 의 메모리·SD 카드 속도 | 자동 업데이트 1회 소요 시간(`auto.log`) | `TimeoutStartSec=3600` 안에 끝남 |
| H13 | 실제 전원 차단 | 파일 시스템 수준 | 검사 중 전원을 뽑았다 켠다 | 스풀·DB 가 깨지지 않고 이어짐 |
| H14 | 2대 이상 구성(허브 + 워커 전용) | 1대 구성만 띄웠다 | `docs/OPERATIONS_PI.md` §10 | 카메라별 카드, 사진 업로드 |
| H15 | NAS 보관 | NAS 필요 | `.aivis-nas` 표식, 마운트 끊고 다시 붙이기 | 스풀에 모았다가 옮김 |
| H16 | 클라우드 구성(Vercel·Render·Supabase) | 외부 서비스 | `deploy/DEPLOYMENT.md` 점검표 | — |

---

## 5. 다시 돌리는 법

### 5-1. 전부 한 번에

```bash
PY=<API·MES·비전 의존이 깔린 파이썬>
for d in services/vision services/api services/mes services/data-ops; do $PY -m pytest $d -q; done
AIVIS_RUN_SELFTEST=1 AIVIS_RUN_FAULTS=1 $PY -m pytest tests          # 약 5분, 포트 18000/18100/19000/19100
git checkout -- tests/fat/report tests/sat/report                    # 합성 결과서가 덮어써지면 되돌린다
npm install && npm run ci                                            # 타입·규칙·시험·빌드
$PY -m ruff check services packages/shared-types/python tests
AIVIS_API_VENV=$PY AIVIS_WORKER_VENV=$PY $PY scripts/aivis-selftest.py
```

### 5-2. 오늘 추가한 시험

| 파일 | 내용 | 건수(오늘) |
|---|---|---|
| `tests/e2e/test_autoupdate_faults.py` | 자동 업데이트를 깨뜨려 보는 시험(항상 돈다, 약 90초) | 52건 = 통과 41 · 결함 표시(xfail) 11 |
| `tests/e2e/test_field_faults.py` | 실제 프로세스 장애 주입(`AIVIS_RUN_FAULTS=1` 일 때만, 약 100초) | 6건 = 통과 4 · 결함 표시(xfail) 2 |

주의: 명령줄에 `scripts/aivis-update.sh` 라는 글자가 들어간 프로세스가 PC 에 떠 있으면(편집기 포함) 자동 업데이트 시험이
"수동 업데이트 진행 중"으로 건너뛰며 느려진다(D-11).

### 5-3. 시험으로 만들지 않고 손으로 확인한 것

- **실제 스택 + 자동 업데이트**(U8): 스택을 `TZ=Asia/Seoul`, 포트 19000/19100 으로 띄우고, 임시 설치본의 `aivis-autoupdate.sh` 를
  `AIVIS_HOME=<그 스택의 데이터 폴더> API_PORT=19000 MES_PORT=19100` 로 실행. `--check` → "검사 중입니다(마지막 검사 0분 전)",
  `--force` → 실제 `/health` 두 곳을 연속 4번 확인하고 "새 버전으로 바꿨습니다", MES 를 죽인 뒤 `--force` → 되돌림 → 이전 버전도
  MES 가 없어 "점검이 필요합니다".
- **사진 디스크 가득**(F6)·**기본 비밀값 토큰**(F9)·**D-11**·**D-13**: §3 의 재현 칸 그대로.

---

## 6. 확인하지 못한 것과 이유

| 무엇 | 이유 |
|---|---|
| §4 전부(카메라·조명·MSA·실제 파이·systemd 타이머·전원 차단) | 실물·systemd 가 없다 |
| Postgres 에서의 API·MES 시험, 마이그레이션(A16) | 이 PC 에 Postgres 가 없다 — CI 결과로 본다 |
| Docker Compose 기동 | 도커를 쓰지 않았다 |
| 화면을 브라우저로 여는 시험(Playwright) | 오늘 범위(시험 실행·자동 업데이트·장애 주입)에 넣지 않았다. vitest·빌드만 봤다 |
| `aivis-install-service.sh` 실제 실행 | `/etc/systemd/system` 에 쓰고 서비스를 켠다 — 점검 PC 를 바꾸지 않으려고 실행하지 않았다(D-13 은 치환 결과만 확인) |
| MES 가 수신 도중(가져온 뒤 수신 표시 전)에 죽는 순간 | 시점을 맞춰 죽이기 어렵다. 죽였다 살린 뒤 중복 0 은 확인(F3) |
| 워커가 죽는 경우·카메라가 빠지는 경우 | 시뮬레이터에는 그 경로가 없다(H1·H9 와 함께 현장에서) |
| 스풀 한도(512MB) 초과 시 오래된 검사 버림 | 시간이 오래 걸려 돌리지 않았다(코드와 기존 단위 시험만) |
| 대시보드 버튼 업데이트와 자동 업데이트가 동시에 도는 경우 | 자동 → 수동 방향은 pgrep 으로 비킨다(D-11 의 방식). 수동이 자동의 잠금을 보는지는 시험하지 않았다(코드상 보지 않는다 — `services/api/core/updater.py:211-255`) |
