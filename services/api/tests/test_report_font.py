"""월간 리포트 PDF 의 한글 글꼴 (2026-12-11).

종전엔 reportlab 내장 CID 글꼴(HYSMyeongJo-Medium)을 썼다 — 글꼴이 PDF 에 **들어가지 않아** 한글 글꼴 팩이
없는 뷰어에서는 한글이 비어 보였다. 시스템에 한글 TTF 가 있으면 그것을 PDF 에 넣고, 없으면 종전 방식으로 간다.
"""
from __future__ import annotations

import pytest

from core import report


@pytest.fixture
def fresh_choice(monkeypatch):
    """글꼴 선택은 프로세스 동안 한 번만 한다 — 시험마다 다시 고르게."""
    monkeypatch.setattr(report, "_FONT_CHOICE", None)
    yield
    report._FONT_CHOICE = None


def _pdf(client, auth) -> bytes:
    r = client.get("/kpi/report", headers=auth("qa1"), params={"period": "2051-01", "fmt": "pdf"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    return r.content


def test_pdf_embeds_a_korean_font_when_the_system_has_one(client, auth, fresh_choice):
    info = report.korean_font_info()
    if info["kind"] != "embedded":
        pytest.skip("이 장비에는 PDF 에 넣을 한글 TTF 가 없다(예: fonts-nanum 미설치)")
    pdf = _pdf(client, auth)
    assert b"/FontFile2" in pdf, "한글 글꼴이 PDF 에 들어가지 않았다"
    assert b"HYSMyeongJo" not in pdf, "임베드 안 되는 CID 글꼴을 함께 썼다"


def test_pdf_falls_back_to_the_old_cid_font_when_no_korean_ttf_exists(client, auth, fresh_choice, monkeypatch):
    monkeypatch.delenv("AIVIS_PDF_FONT", raising=False)
    monkeypatch.setattr(report, "KOREAN_TTF_CANDIDATES", ())
    monkeypatch.setattr(report, "_fontconfig_korean_files", lambda: [])
    assert report.korean_font_info() == {"kind": "cid", "name": "HYSMyeongJo-Medium", "path": None}
    pdf = _pdf(client, auth)                       # 리포트는 여전히 만들어진다(종전 방식)
    assert b"HYSMyeongJo" in pdf and b"/FontFile2" not in pdf


def test_explicit_font_path_is_tried_first_and_a_bad_one_is_ignored(fresh_choice, monkeypatch, tmp_path):
    bad = tmp_path / "not-a-font.ttf"
    bad.write_bytes(b"this is not a font")
    monkeypatch.setenv("AIVIS_PDF_FONT", str(bad))
    monkeypatch.setattr(report, "KOREAN_TTF_CANDIDATES", ())
    monkeypatch.setattr(report, "_fontconfig_korean_files", lambda: [])
    assert report.korean_font_info()["kind"] == "cid"          # 깨진 파일은 건너뛰고 종전 방식

    report._FONT_CHOICE = None
    monkeypatch.undo()
    found = report.korean_font_info()
    if found["kind"] != "embedded":
        pytest.skip("이 장비에는 PDF 에 넣을 한글 TTF 가 없다")
    report._FONT_CHOICE = None
    monkeypatch.setenv("AIVIS_PDF_FONT", found["path"])
    monkeypatch.setattr(report, "KOREAN_TTF_CANDIDATES", ())
    monkeypatch.setattr(report, "_fontconfig_korean_files", lambda: [])
    assert report.korean_font_info() == {"kind": "embedded", "name": "AIVIS-KR", "path": found["path"]}


def test_a_font_without_hangul_is_not_taken_as_korean(fresh_choice):
    import os

    latin = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    if not os.path.exists(latin):
        pytest.skip("DejaVuSans 없음")
    assert report._try_embed_font(latin) is False
