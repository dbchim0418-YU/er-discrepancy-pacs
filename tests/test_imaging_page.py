"""pages/2_Imaging.py 화면이 오류 없이 그려지는지 (Streamlit AppTest).

AppTest는 파일 올리기를 흉내 낼 수 없고, 실제 Firestore에 붙으면 안 되므로
get_db()를 None(연결 없음) 또는 가짜 DB로 바꿔서 첫 화면만 확인한다.
영상을 고른 뒤의 처리·ROI 통계·이력 저장은 imaging/ 함수 테스트와 화면 직접 실행으로 확인한다.
"""
import datetime as dt
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import core.db
from core.auth import SESSION_KEY
from tests.fake_firestore import FakeFirestore

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "2_Imaging.py")
ER = {"uid": "er1", "role": "er", "name": "응급의1", "email": "er1@example.com"}


def _run(monkeypatch, db, user=ER):
    monkeypatch.setattr(core.db, "get_db", lambda: db)
    at = AppTest.from_file(PAGE, default_timeout=30)
    if user:
        at.session_state[SESSION_KEY] = user
    at.run()
    assert not at.exception
    return at


def test_without_db_only_file_upload(monkeypatch):
    at = _run(monkeypatch, None)
    assert at.title[0].value == "흉막선 강조 보기"
    assert "영상을 올리면" in at.info[0].value
    assert any("Firestore가 연결되지 않아" in c.value for c in at.caption)


def test_case_source_with_no_images(monkeypatch):
    db = FakeFirestore()
    now = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    db.put("cases/C-0001", {"case_id": "C-0001", "patient_id": "MOCK-9001", "state": "RECEIVED",
                            "image_count": 0, "created_at": now})
    at = _run(monkeypatch, db)
    assert "영상이 등록된 케이스가 없습니다" in at.info[0].value


def test_page_requires_login(monkeypatch):
    at = _run(monkeypatch, None, user=None)
    assert "로그인이 필요합니다" in at.warning[0].value
