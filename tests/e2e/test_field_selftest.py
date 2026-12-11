"""현장 자체 점검(scripts/aivis-selftest.py)이 통과하는지 — 실제 프로세스로 한 바퀴.

다른 e2e 는 한 프로세스 안의 TestClient 로 돈다. 이것은 독립형 런처가 띄운 **실제 프로세스들**
(API · MES · 시뮬레이터 워커)을 HTTP 로 부른다 — 런처·환경변수·포트·워커 전환(15초 폴링)·MES 폴러처럼
TestClient 로는 안 보이는 것을 잡는다. 약 1분 걸리고 포트(18000/18100)를 쓰므로 기본은 건너뛴다.

    AIVIS_RUN_SELFTEST=1 pytest tests/e2e/test_field_selftest.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(os.environ.get("AIVIS_RUN_SELFTEST") != "1",
                    reason="AIVIS_RUN_SELFTEST=1 일 때만(실제 프로세스·포트 사용, 약 1분)")
def test_field_selftest_passes(tmp_path):
    out = tmp_path / "selftest.json"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DATABASE_URL", "MES_", "AIVIS_TEST_"))}
    env["AIVIS_API_VENV"] = env["AIVIS_WORKER_VENV"] = sys.executable
    proc = subprocess.run(
        [sys.executable, str(REPO / "scripts/aivis-selftest.py"), "--json", str(out)],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600,
    )
    tail = (proc.stdout or "")[-3000:] + (proc.stderr or "")[-1000:]
    assert out.exists(), tail
    result = json.loads(out.read_text(encoding="utf-8"))
    failed = [c for c in result["checks"] if c["result"] == "FAIL"]
    assert not failed, f"{failed}\n{tail}"
    assert proc.returncode == 0, tail
    assert result["pass"] >= 50, "점검 항목이 줄었다 — 시나리오가 중간에 끊겼는지 확인"
