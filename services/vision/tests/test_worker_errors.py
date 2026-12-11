"""하트비트 오류의 한국어 요약 (2026-12-11) — worker/errors.py."""
from __future__ import annotations

import re

from vision.worker.errors import DETAIL_MAX, error_fields, summarize_error

_HANGUL = re.compile("[가-힣]")


def test_no_error_stays_empty():
    assert summarize_error(None) is None and summarize_error("   ") is None
    assert error_fields(None) == {"error": None, "error_detail": None}


def test_known_camera_failures_say_what_to_check():
    raw = ("acquisition failed after 3 retries: camera grab watchdog timeout: PiCameraAdapter.grab() "
           "did not return within 5.00s (limit=5.00s) — possible driver/library stall")
    out = error_fields(raw)
    assert out["error_detail"] == raw                                  # 원문은 그대로
    assert out["error"].startswith("사진을 찍지 못했습니다(3번 시도)")
    assert "카메라 케이블·전원" in out["error"]
    assert "acquisition" not in out["error"] and "watchdog" not in out["error"]

    assert "카메라를 열지 못했습니다" in summarize_error(
        "acquisition failed after 3 retries: PiCameraAdapter: 디바이스 open 실패 (Device or resource busy)")
    assert "picamera2" in summarize_error("picamera2/libcamera 미설치 또는 미가용. 라즈베리파이 OS(64bit)에서 …")
    assert "사진을 주지 않았습니다" in summarize_error(
        "acquisition failed after 3 retries: PiCameraAdapter.grab: capture_array 실패 (boom)")
    assert "시뮬레이터" in summarize_error(
        "acquisition failed after 3 retries: SimulatorCamera: end of dataset (loop=False)")


def test_unknown_error_does_not_pretend_to_know():
    out = error_fields("ZeroDivisionError: division by zero")
    assert out["error"] == "검사기 오류 — 자세한 내용(원문)을 확인하세요"
    assert out["error_detail"] == "ZeroDivisionError: division by zero"
    out = error_fields("acquisition failed after 2 retries: something new")
    assert out["error"].startswith("사진을 찍지 못했습니다(2번 시도)") and "원인을 알 수 없습니다" in out["error"]


def test_summary_is_always_korean_and_detail_is_bounded():
    for raw in ("grab timeout", "weird", "acquisition failed after 3 retries: x", "Permission denied: /dev/video0"):
        assert _HANGUL.search(summarize_error(raw))
    assert len(error_fields("x" * 5000)["error_detail"]) == DETAIL_MAX
