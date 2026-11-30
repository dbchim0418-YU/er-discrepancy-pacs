"""pages/2_Imaging.py 화면이 오류 없이 그려지는지 (Streamlit AppTest).

AppTest는 파일 올리기를 흉내 낼 수 없어서, 영상이 없는 첫 화면과 로그인 검사만 확인한다.
영상을 올린 뒤의 처리·ROI 통계는 imaging/ 함수 테스트(test_algorithms.py, test_roi.py)와
화면 직접 실행으로 확인한다.
"""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.auth import SESSION_KEY

PAGE = str(Path(__file__).resolve().parents[1] / "pages" / "2_Imaging.py")


def test_page_asks_for_image_after_login():
    at = AppTest.from_file(PAGE, default_timeout=30)
    at.session_state[SESSION_KEY] = {"uid": "er1", "role": "er", "name": "응급의1", "email": "er1@test.com"}
    at.run()
    assert not at.exception
    assert at.title[0].value == "흉막선 강조 보기"
    assert "영상을 올리면" in at.info[0].value


def test_page_requires_login():
    at = AppTest.from_file(PAGE, default_timeout=30)
    at.run()
    assert not at.exception
    assert "로그인이 필요합니다" in at.warning[0].value
