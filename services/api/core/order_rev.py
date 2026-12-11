"""검사 오더 개정 표식 — 오더·모드가 바뀌면 워커가 15초를 기다리지 않고 바로 다시 읽게 한다 (2026-12-11).

워커는 `GET /master/active` 를 15초마다 읽는다. 작업지시를 고른 직후 최대 15초 동안 찍힌 검사는
**이전 LOT·이전 작업지시**로 저장됐다(다발 20개 × 10장면 = 200개가 앞 작업지시 실적으로 간다).
그래서 오더·모드를 바꾸는 엔드포인트가 이 표식을 올리고, 하트비트 응답(`POST /inspection/status`,
1.5초마다)에 실어 보낸다. 워커는 값이 바뀐 것을 보면 다음 사이클에 곧바로 오더를 다시 읽는다.

DB 에 두지 않는다 — 하트비트는 DB 를 건드리지 않는 고빈도 경로다(core/heartbeat.py 와 같은 이유).
프로세스가 다시 뜨면 값이 달라져 워커가 한 번 다시 읽는다(재기동 사이에 오더가 바뀌었을 수 있으므로
그것이 맞는 동작이다). 단일 API 프로세스를 전제한다(파이·compose·Render 모두 1개) — 여러 개를 띄우면
프로세스마다 값이 달라 워커가 더 자주 다시 읽을 뿐 틀린 값을 쓰지는 않는다(워커가 간격을 제한한다).
"""
from __future__ import annotations

import itertools
import time

_boot = f"{int(time.time() * 1000):x}"
_counter = itertools.count(1)
_current = f"{_boot}-0"


def current() -> str:
    """지금 표식. 값 자체에 뜻은 없다 — 바뀌었는지만 본다."""
    return _current


def bump() -> str:
    """오더·모드가 바뀌었다. 새 표식을 돌려준다."""
    global _current
    _current = f"{_boot}-{next(_counter)}"
    return _current
