"""하트비트에 싣는 오류를 현장 말로 (2026-12-11).

워커 하트비트의 `error` 는 예외 문자열 그대로였다("acquisition failed after 3 retries: PiCameraAdapter.grab:
capture_array 실패 (…)"). 작업자 화면·실시간 현황이 그 문자열을 그대로 띄웠다 — 작업자는 무엇을 해야
하는지 알 수 없다. 이제 `error` 에는 한국어 요약(무슨 일인지 + 무엇을 볼지)을, 원문은 `error_detail` 에 싣는다.

요약은 원문에서 **알아볼 수 있는 것만** 말한다. 모르는 오류는 모른다고 하고 원문을 보게 한다.
"""
from __future__ import annotations

import re
from typing import Optional

#: (원문에서 찾을 것(소문자 비교), 한국어 요약). 위에서부터 처음 맞는 것을 쓴다.
_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("picamera2/libcamera 미설치", "no module named 'picamera2'", "no module named picamera2"),
     "카메라 프로그램(picamera2)을 쓸 수 없습니다 — 설치 상태를 확인하세요"),
    (("디바이스 open 실패", "camera __init__ sequence did not complete", "no cameras available",
      "failed to acquire camera", "device or resource busy"),
     "카메라를 열지 못했습니다 — 카메라 케이블이 빠졌거나 다른 프로그램이 쓰고 있습니다"),
    (("타임아웃", "timeout", "timed out"),
     "카메라가 응답하지 않습니다 — 카메라 케이블·전원을 확인하세요"),
    (("capture_array 가 none", "capture_array 실패"),
     "카메라가 사진을 주지 않았습니다 — 카메라 케이블을 확인하세요"),
    (("예상치 못한 프레임 형상", "지원하지 않는 프레임 형상"),
     "카메라가 보낸 사진 형식이 맞지 않습니다 — 카메라 설정을 확인하세요"),
    (("end of dataset",), "시뮬레이터 사진을 끝까지 다 썼습니다(시험용 카메라)"),
    (("no images under",), "시뮬레이터 사진 폴더가 비어 있습니다(시험용 카메라)"),
    (("failed to decode",), "사진 파일을 읽을 수 없습니다(시험용 카메라)"),
    (("결선 필요", "sdkerror"), "이 카메라·센서 방식은 아직 연결되지 않았습니다 — 설정을 확인하세요"),
    (("no space left", "disk is full", "디스크"), "저장 공간이 부족합니다 — 디스크를 확인하세요"),
    (("permission denied",), "파일·장치 권한이 없습니다 — 설치 상태를 확인하세요"),
)

_RETRIES = re.compile(r"acquisition failed after (\d+) retries", re.IGNORECASE)
#: 원문은 화면·메모리에 그대로 실린다 — 너무 길면 자른다.
DETAIL_MAX = 500


def summarize_error(raw: Optional[str]) -> Optional[str]:
    """예외 문자열 → 한국어 한 줄. None·빈 문자열은 None."""
    if raw is None or not str(raw).strip():
        return None
    text = str(raw)
    low = text.lower()
    tries = _RETRIES.search(text)
    prefix = f"사진을 찍지 못했습니다({tries.group(1)}번 시도): " if tries else ""
    for needles, summary in _RULES:
        if any(n.lower() in low for n in needles):
            return prefix + summary
    if tries:
        return prefix + "원인을 알 수 없습니다 — 자세한 내용(원문)을 확인하세요"
    return "검사기 오류 — 자세한 내용(원문)을 확인하세요"


def error_fields(raw: Optional[str]) -> dict:
    """하트비트에 넣을 두 값: `error`(한국어 요약), `error_detail`(원문). 오류가 없으면 둘 다 None."""
    summary = summarize_error(raw)
    if summary is None:
        return {"error": None, "error_detail": None}
    return {"error": summary, "error_detail": str(raw)[:DETAIL_MAX]}
