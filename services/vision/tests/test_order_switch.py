"""발주 기반 오더 전환 + 품목별 배치 방향(모양) — 워커 측 (M13 확장).

발주마다 품목(모양/외경/개수)·절단 길이가 다르다. 웹에서 PUT /master/active
로 오더를 설정하면 워커가 핫리로드 주기에 GET /master/active 를 폴링해
재시작 없이 품목/LOT/작업지시를 전환한다. 검증:
- active=null: 현행(env) 동작 그대로 — 회귀 없음.
- 오더 설정: 품목 전환 + 이후 적재 결과의 item_code/lot/work_order 반영.
- 품목 조회 실패: 전환 보류(원자성 — 옛 품목에 새 LOT 오염 금지), 루프 생존.
- capture_recipe.orientation → inspect_batch axis 전달(모양 대응).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

_SERVICES_DIR = Path(__file__).resolve().parents[2]
if str(_SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVICES_DIR))

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from test_worker import FakeBackend, _cfg, _client  # noqa: E402

from vision.worker.runner import Worker  # noqa: E402


def _item_json(code: str, *, scale: float = 0.25, expected: int = 1,
               recipe: dict | None = None) -> dict:
    return {
        "item_code": code,
        "item_name": f"Header Pipe {code}",
        "ref_length_mm": 125.0,
        "tol_plus_mm": 3.0,
        "tol_minus_mm": 3.0,
        "px_to_mm_scale": scale,
        "oil_threshold": 0.30,
        "discolor_threshold": 0.20,
        "scratch_threshold": 0.15,
        "capture_recipe": recipe,
        "expected_count": expected,
        "version": 1,
    }


class OrderBackend(FakeBackend):
    """FakeBackend + /master/active + 다품목 /master/items/{code}.

    active: None(미설정 → 200 "null") | dict. fail_item_codes 로 특정 품목의
    기준정보 조회를 503 으로 만들어 전환 보류(원자성)를 검증한다.
    """

    def __init__(self, items: dict[str, dict], **kw) -> None:
        super().__init__(**kw)
        self.items = items
        self.active: dict | None = None
        self.fail_item_codes: set[str] = set()
        #: /master/active 폴링마다 실린 ?cam_id= (2대 구성: 스테이션별 모드).
        self.active_cam_ids: list[str | None] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        auth = request.headers.get("Authorization", "")
        if path == "/master/active":
            self.active_cam_ids.append(request.url.params.get("cam_id"))
            if self.master_requires_auth and auth != "Bearer JWT-OP-TOKEN":
                return httpx.Response(401, json={"detail": "인증 토큰 없음"})
            if self.active is None:
                # 미설정: 200 + JSON null (백엔드 계약).
                return httpx.Response(
                    200, content=b"null",
                    headers={"Content-Type": "application/json"},
                )
            return httpx.Response(200, json=self.active)
        for code, payload in self.items.items():
            if path == f"/master/items/{code}":
                if self.master_requires_auth and auth != "Bearer JWT-OP-TOKEN":
                    return httpx.Response(401, json={"detail": "인증 토큰 없음"})
                if code in self.fail_item_codes:
                    return httpx.Response(503, json={"detail": "db down"})
                return httpx.Response(200, json=payload)
        return super().handler(request)


def _backend(**hp20_over) -> OrderBackend:
    return OrderBackend(
        items={
            "HP12": _item_json("HP12"),
            "HP20": _item_json("HP20", scale=0.50, **hp20_over),
        },
        master_requires_auth=True,
    )


def _open_reload_window(worker: Worker) -> None:
    """리로드 주기를 강제로 연다(마지막 리로드를 과거로)."""
    worker._last_item_reload = datetime(2000, 1, 1, tzinfo=timezone.utc)


def test_active_null_keeps_env_behavior(tmp_path):
    """오더 미설정(null): env 품목/LOT 그대로 — 하위 호환 회귀."""
    backend = _backend()
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert worker.item.item_code == "HP12"

    assert worker.run_once() is True
    posted = backend.posted[-1]
    assert posted["item_code"] == "HP12"
    assert posted["lot"] == "LOTTEST"  # _cfg 기본 lot(env 동작).
    assert posted.get("work_order") in (None, "")
    worker.shutdown()


def test_active_order_poll_names_this_station(tmp_path):
    """2대 구성: 워커는 자기 cam_id 로 오더를 묻는다 — 그래야 서버가 스테이션별
    모드(station_config)를 골라 준다. 빠지면 두 대가 같은 모드로 끌려간다."""
    backend = _backend()
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert backend.active_cam_ids, "오더 폴링이 없었다"
    assert set(backend.active_cam_ids) == {worker.cfg.cam_id}
    worker.shutdown()


def test_order_switch_applies_item_lot_work_order(tmp_path):
    """오더 설정 → 품목/LOT/작업지시가 결과·하트비트에 반영(재시작 없이)."""
    backend = _backend()
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    backend.active = {"item_code": "HP20", "lot": "LOT-X7", "work_order": "WO-9"}
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))

    assert worker.item.item_code == "HP20"
    assert float(worker.item.px_to_mm_scale) == 0.50  # 전환 품목의 기준정보.

    assert worker.run_once() is True
    posted = backend.posted[-1]
    assert posted["item_code"] == "HP20"
    assert posted["lot"] == "LOT-X7"
    assert posted["work_order"] == "WO-9"
    # 하트비트도 전환 품목을 알린다(현장 확인용).
    assert backend.statuses[-1]["item_code"] == "HP20"
    worker.shutdown()


def test_same_item_new_lot_updates_labels_only(tmp_path):
    """같은 품목의 새 LOT(연속 발주): 품목 유지 + 라벨만 갱신."""
    backend = _backend()
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    backend.active = {"item_code": "HP12", "lot": "LOT-NEW", "work_order": None}
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))

    assert worker.item.item_code == "HP12"
    worker.run_once()
    assert backend.posted[-1]["lot"] == "LOT-NEW"
    worker.shutdown()


def test_switch_atomic_on_item_fetch_failure(tmp_path):
    """전환 원자성: 품목 조회 실패 시 LOT 도 바꾸지 않는다(라벨 오염 방지).

    일시 장애로 새 품목 기준정보를 못 받으면, 옛 품목에 새 LOT 이 찍히는
    혼합 라벨이 생기면 안 된다 — 전환 전체를 보류하고 다음 주기 재시도.
    """
    backend = _backend()
    backend.fail_item_codes = {"HP20"}
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    backend.active = {"item_code": "HP20", "lot": "LOT-X7", "work_order": "WO-9"}
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))

    assert worker.item.item_code == "HP12"          # 전환 보류.
    assert worker.run_once() is True                # 루프 생존.
    posted = backend.posted[-1]
    assert posted["item_code"] == "HP12"
    assert posted["lot"] == "LOTTEST"               # 옛 LOT 유지(오염 없음).

    # 장애 해소 → 다음 주기에 전환 완료.
    backend.fail_item_codes = set()
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert worker.item.item_code == "HP20"
    worker.shutdown()


def test_orientation_passed_to_inspect_batch(tmp_path, monkeypatch):
    """capture_recipe.orientation=vertical → inspect_batch(axis=vertical)."""
    import vision.worker.runner as runner_mod

    backend = _backend(
        expected=3, recipe={"orientation": "vertical"},
    )
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    backend.active = {"item_code": "HP20", "lot": "L", "work_order": None}
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert worker.item.item_code == "HP20"

    seen: dict = {}
    orig = runner_mod.inspect_batch

    def spy(frame, item, **kw):
        seen.update(kw)
        return orig(frame, item, **kw)

    monkeypatch.setattr(runner_mod, "inspect_batch", spy)
    worker.run_once()
    assert seen.get("axis") == "vertical"
    worker.shutdown()


def test_orientation_invalid_falls_back_auto(tmp_path):
    """orientation 무효값은 경고 후 auto(기본값, 2026-10-21 — 영상에서 방향을 정한다)."""
    backend = _backend(recipe={"orientation": "diagonal"})
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True
    backend.active = {"item_code": "HP20", "lot": "L", "work_order": None}
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert worker._orientation() == "auto"
    worker.shutdown()


# --- 2026-12-11: 기동 직후·오더 해제·즉시 전환 (MES 연동 상용화 점검) -----------------------

def test_startup_reads_the_active_order_before_the_first_inspection(tmp_path):
    """워커가 다시 뜨면(업데이트·전원·오류 재시작) 첫 검사부터 걸려 있는 오더로 찍는다.

    종전: 첫 폴링(15초 뒤)까지 env 품목·env LOT 이었다 — 그사이 검사가 작업지시 없는 LOT 으로
    가고, 오더 품목이 env 품목과 다르면 기준길이까지 틀렸다.
    """
    backend = _backend()
    backend.active = {"item_code": "HP20", "lot": "L-20261211-01", "work_order": "WO-20261211-001"}
    worker = Worker(_cfg(tmp_path, item_reload_s=15.0), client=_client(backend))
    assert worker.startup() is True
    assert worker.item.item_code == "HP20"

    assert worker.run_once() is True
    posted = backend.posted[-1]
    assert (posted["item_code"], posted["lot"], posted["work_order"]) == (
        "HP20", "L-20261211-01", "WO-20261211-001")
    worker.shutdown()


def test_startup_survives_an_unreadable_order_and_retries_soon(tmp_path):
    """기동 때 오더 품목을 못 읽어도 워커는 뜨고, 15초가 아니라 곧 다시 읽는다."""
    backend = _backend()
    backend.active = {"item_code": "HP20", "lot": "L-1", "work_order": "WO-1"}
    backend.fail_item_codes = {"HP20"}
    worker = Worker(_cfg(tmp_path, item_reload_s=15.0), client=_client(backend))
    assert worker.startup() is True
    assert worker.item.item_code == "HP12" and worker._cur_work_order() is None

    backend.fail_item_codes = set()
    worker._last_item_reload = datetime.now(timezone.utc) - timedelta(seconds=3)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert worker.item.item_code == "HP20" and worker._cur_work_order() == "WO-1"
    worker.shutdown()


def test_cleared_order_stops_stamping_the_old_lot_and_work_order(tmp_path):
    """오더를 해제하면(200 + null) LOT·작업지시를 뗀다. 품목·모드는 그대로.

    종전: '오더 없음' 과 '요청 실패' 를 구분하지 못해 마지막 LOT·작업지시로 끝까지 찍었다 —
    해제한(끝난) 작업지시의 실적이 계속 늘었다.
    """
    backend = _backend()
    backend.active = {"item_code": "HP20", "lot": "L-1", "work_order": "WO-1",
                      "inspection_stage": "POST_WASH_SURFACE"}
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True
    worker.run_once()
    assert backend.posted[-1]["work_order"] == "WO-1"

    backend.active = None
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    worker.run_once()
    posted = backend.posted[-1]
    assert posted["lot"] == "LOTTEST" and posted.get("work_order") in (None, "")
    assert posted["item_code"] == "HP20", "품목은 그대로(검사 중인 제품의 기준을 바꾸지 않는다)"
    assert posted["inspection_stage"] == "POST_WASH_SURFACE", "모드도 그대로"
    worker.shutdown()


def test_unreachable_api_keeps_the_current_order(tmp_path):
    """요청 실패(모름)는 해제가 아니다 — 서버가 잠깐 안 보여도 LOT·작업지시를 떼지 않는다."""
    backend = _backend()
    backend.active = {"item_code": "HP12", "lot": "L-1", "work_order": "WO-1"}
    worker = Worker(_cfg(tmp_path, item_reload_s=1.0), client=_client(backend))
    assert worker.startup() is True

    real = backend.handler

    def flaky(request):
        if request.url.path == "/master/active":
            return httpx.Response(503, json={"detail": "db down"})
        return real(request)

    worker.client._http = httpx.Client(base_url="http://worker-test",
                                       transport=httpx.MockTransport(flaky))
    _open_reload_window(worker)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert (worker._cur_lot(), worker._cur_work_order()) == ("L-1", "WO-1")
    worker.shutdown()


def test_order_rev_in_heartbeat_triggers_an_immediate_reload(tmp_path):
    """작업지시를 고르면 15초 폴링을 기다리지 않고 다음 사이클에 새 LOT 으로 찍는다."""
    backend = _backend()
    backend.active = {"item_code": "HP12", "lot": "L-A", "work_order": "WO-A"}
    worker = Worker(_cfg(tmp_path, item_reload_s=15.0), client=_client(backend))
    assert worker.startup() is True

    # 처음 본 표식은 기억만 한다(기동 때 이미 읽었다).
    worker._handle_commands({"order_rev": "boot-1"})
    assert worker._order_reload_due is False

    # 작업자가 다른 작업지시를 골랐다 → 서버가 표식을 올렸다.
    backend.active = {"item_code": "HP12", "lot": "L-B", "work_order": "WO-B"}
    worker._handle_commands({"order_rev": "boot-2"})
    assert worker._order_reload_due is True

    # 마지막 확인이 3초 전이어도(15초 주기 안) 바로 다시 읽는다.
    worker._last_item_reload = datetime.now(timezone.utc) - timedelta(seconds=3)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert (worker._cur_lot(), worker._cur_work_order()) == ("L-B", "WO-B")
    assert worker._order_reload_due is False

    # 표식이 그대로면 주기 안에서는 다시 읽지 않는다.
    n = len(backend.active_cam_ids)
    worker._handle_commands({"order_rev": "boot-2"})
    worker._last_item_reload = datetime.now(timezone.utc) - timedelta(seconds=3)
    worker._maybe_reload_item(datetime.now(timezone.utc))
    assert len(backend.active_cam_ids) == n
    worker.shutdown()


def test_order_rev_reload_is_rate_limited_while_api_is_unreachable(tmp_path):
    """서버에 닿지 않는 동안은 매 사이클 두드리지 않는다(최소 간격)."""
    backend = _backend()
    worker = Worker(_cfg(tmp_path, item_reload_s=15.0), client=_client(backend))
    assert worker.startup() is True
    worker._handle_commands({"order_rev": "a"})
    worker._handle_commands({"order_rev": "b"})
    n = len(backend.active_cam_ids)
    now = datetime.now(timezone.utc)
    worker._last_item_reload = now - timedelta(seconds=0.5)
    worker._maybe_reload_item(now)
    assert len(backend.active_cam_ids) == n, "0.5초 전에 읽었으면 아직 안 읽는다"
    worker.shutdown()


def test_default_lot_follows_the_calendar_not_the_boot_day(tmp_path, monkeypatch):
    """AIVIS_LOT 도 오더도 없으면 LOT 은 '그날' 날짜다 — 워커가 뜬 날로 굳지 않는다."""
    from datetime import date

    from vision.worker import config as wcfg
    from vision.worker import runner as wrunner

    monkeypatch.delenv("AIVIS_LOT", raising=False)
    cfg = wcfg.WorkerConfig.from_env()
    assert cfg.lot_auto is True and cfg.lot == wcfg.default_lot()
    monkeypatch.setenv("AIVIS_LOT", "L-FIXED")
    assert wcfg.WorkerConfig.from_env().lot_auto is False

    backend = _backend()
    worker = Worker(_cfg(tmp_path, lot="LOT20261201", lot_auto=True), client=_client(backend))
    monkeypatch.setattr(wrunner, "default_lot", lambda: wcfg.default_lot(date(2026, 12, 11)))
    assert worker._cur_lot() == "LOT20261211"
    # env 로 준 LOT 은 그대로, 오더의 LOT 이 항상 우선.
    fixed = Worker(_cfg(tmp_path, lot="L-FIXED"), client=_client(backend))
    assert fixed._cur_lot() == "L-FIXED"
    worker._active_lot = "L-ORDER"
    assert worker._cur_lot() == "L-ORDER"
