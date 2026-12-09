"""판독·관리자 화면 시나리오 테스트 (Streamlit AppTest, 브라우저 없이 화면을 실행해 버튼을 누른다).

가짜 로그인(세션에 사용자 넣기) + 가짜 Firestore라서 비밀번호·실제 DB가 필요 없다.
안내문 9쪽 "화면과 권한에 대한 시나리오 검증"용.
"""
import datetime as dt

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

import core.db
from core import cases as C
from tests.dicom_helpers import dicom_bytes
from tests.fake_firestore import FakeFirestore
from workflow import ai_check as AIC
from workflow import state as S

READING = "../pages/3_Reading.py"
ADMIN_PAGE = "../pages/4_Admin.py"

ER = {"uid": "er1", "role": "er", "name": "응급의1", "email": "er@test"}
RAD = {"uid": "rad1", "role": "radiologist", "name": "판독의1", "email": "rad@test"}
ADMIN = {"uid": "adm1", "role": "admin", "name": "관리자", "email": "adm@test"}


@pytest.fixture
def db(monkeypatch, tmp_path):
    d = FakeFirestore()
    for u in (ER, RAD, ADMIN):
        d.put(f"users/{u['uid']}", {"name": u["name"], "role": u["role"]})
    case = C.create_case(d, ER, "MOCK-9001", C.now_utc() - dt.timedelta(hours=1), "흉통")
    C.add_image(d, ER, case["case_id"], dicom_bytes(np.full((16, 20), 90)), "chest.dcm", storage_root=tmp_path)
    monkeypatch.setattr(core.db, "get_db", lambda: d)
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: None)   # 실제 AI 모델은 돌리지 않음 (아래 AI 테스트에서 바꿈)
    d.storage_root = str(tmp_path)
    return d


def open_page(db, page: str, user: dict) -> AppTest:
    at = AppTest.from_file(page, default_timeout=30)
    at.secrets["app"] = {"auth_mode": "fake", "storage_root": db.storage_root}
    at.session_state["auth_user"] = user
    return at.run()


def state_of(db) -> str:
    return C.get_case(db, "C-0001")["state"]


def no_errors(at: AppTest) -> None:
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_full_flow_on_screens(db):
    # 1. 응급의: 처리할 업무에 접수 케이스가 보이고, 예비 소견 "없음"으로 완료
    at = open_page(db, READING, ER)
    no_errors(at)
    assert "C-0001" in at.selectbox(key="read_case").value
    at.radio(key="read_prelim_finding").set_value("absent")
    at.button(key="read_prelim_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.PRELIM_DONE
    assert any("예비 판독을 완료" in s.value for s in at.success)

    # 2. 관리자: 판독의 배정
    at = open_page(db, ADMIN_PAGE, ADMIN)
    no_errors(at)
    at.selectbox(key="admin_assign_case").set_value("C-0001")
    at.selectbox(key="admin_assign_rad").set_value("rad1")
    at.button(key="admin_assign_submit").click().run()
    no_errors(at)
    assert C.get_case(db, "C-0001")["assigned_radiologist_uid"] == "rad1"

    # 3. 판독의: 판독 시작 → 있음·좌·작음으로 최종 판독 → 중대 불일치(놓친 기흉)
    at = open_page(db, READING, RAD)
    at.button(key="read_final_start").click().run()
    no_errors(at)
    assert state_of(db) == S.FINAL_IN_PROGRESS
    at.radio(key="read_final_finding").set_value("present").run()
    at.radio(key="read_final_side").set_value("left")
    at.radio(key="read_final_size").set_value("small")
    at.button(key="read_final_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.NEEDS_CALLBACK
    assert any("판정: 중대 불일치 → 재연락 필요" in s.value for s in at.success)

    # 4. 응급의: 재연락 필요가 처리할 업무에 보이고, 부재 → 연락 완료
    at = open_page(db, READING, ER)
    assert at.selectbox(key="read_case").value == "C-0001"
    assert any("중대 불일치" in o for o in at.selectbox(key="read_case").options)
    at.radio(key="disc_callback_result").set_value("no_answer")
    at.button(key="disc_callback_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.NEEDS_CALLBACK
    at.radio(key="disc_callback_result").set_value("reached")
    at.button(key="disc_callback_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.CALLBACK_DONE

    # 5. 관리자: 종료 확인
    at = open_page(db, ADMIN_PAGE, ADMIN)
    at.selectbox(key="admin_close_case").set_value("C-0001")
    at.button(key="admin_close_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.CLOSED

    # 6. 판독 화면 아래에 케이스 요약 리포트가 보인다 (전체 흐름이 한 리포트에)
    at = open_page(db, READING, ER)
    at.radio(key="read_view").set_value("전체 케이스").run()
    no_errors(at)
    assert not any("케이스 요약 리포트: C-0001" in m.value for m in at.markdown)   # 버튼 전에는 안 만든다
    at.button(key="read_report_make_C-0001").click().run()
    no_errors(at)
    report = "\n".join(m.value for m in at.markdown)
    assert "케이스 요약 리포트: C-0001" in report
    assert "중대 불일치" in report and "연락 완료" in report and "종료" in report


def test_screens_follow_roles(db):
    # 판독의는 접수 케이스에서 예비 소견 입력칸이 없다
    at = open_page(db, READING, RAD)
    at.radio(key="read_view").set_value("전체 케이스").run()
    no_errors(at)
    assert not [r for r in at.radio if r.key == "read_prelim_finding"]

    # 응급의는 관리자 화면에 들어갈 수 없다
    at = open_page(db, ADMIN_PAGE, ER)
    assert any("권한이 없습니다" in e.value for e in at.error)


def test_unassigned_radiologist_sees_reason_not_button(db):
    at = open_page(db, READING, ER)
    at.button(key="read_prelim_submit").click().run()          # 기본값 "없음"으로 예비 판독 완료
    at = open_page(db, READING, RAD)
    at.radio(key="read_view").set_value("전체 케이스").run()
    assert not [b for b in at.button if b.key == "read_final_start"]
    assert any("배정되지 않았습니다" in c.value for c in at.caption)


def test_bad_input_shows_reason(db):
    # 영상이 없는 케이스에서 예비 판독 완료 → 이유 안내 (안내문 9쪽: 처리 실패에 이유가 안내됨)
    C.create_case(db, ER, "MOCK-9002", C.now_utc() - dt.timedelta(hours=1))
    at = open_page(db, READING, ER)
    at.selectbox(key="read_case").set_value("C-0002").run()
    at.button(key="read_prelim_submit").click().run()
    assert any("영상을 1장 이상" in e.value for e in at.error)
    assert C.get_case(db, "C-0002")["state"] == S.RECEIVED


# ----- 예비 소견 AI 경고 (workflow/ai_check.py, 주연 imaging/ai.py 연결) -----

def fake_ai(score):
    return lambda image: {"score": score, "flag": score >= 0.05, "threshold": 0.05, "model": "test-model", "version": "1"}


def prelim_ai(db) -> dict:
    return db.read("readings/C-0001_prelim").get("ai_check")


def test_ai_warning_when_absent_and_saved_with_prelim(db, monkeypatch):
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: fake_ai(0.31))
    at = open_page(db, READING, ER)
    no_errors(at)
    assert at.radio(key="read_prelim_finding").value == "absent"
    assert any("경고 기준을 넘었습니다" in w.value for w in at.warning)

    at.button(key="read_prelim_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.PRELIM_DONE                                  # 경고가 떠도 저장은 됨
    ai = prelim_ai(db)
    assert (ai["warned"], ai["flag"], ai["score"], ai["model"]) == (True, True, 0.31, "test-model")


def test_ai_warning_then_changed_to_present_is_recorded(db, monkeypatch):
    # 경고를 보고 소견을 "있음"으로 바꾼 경우 = AI가 잡은 사례. 경고 표시 기록이 남아야 한다
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: fake_ai(0.31))
    at = open_page(db, READING, ER)
    at.radio(key="read_prelim_finding").set_value("present").run()
    assert not any("경고 기준을 넘었습니다" in w.value for w in at.warning)   # "있음"에는 경고 없음
    at.button(key="read_prelim_submit").click().run()
    no_errors(at)
    ai = prelim_ai(db)
    assert db.read("readings/C-0001_prelim")["finding"] == "present" and ai["warned"] is True


def test_no_warning_when_ai_score_low(db, monkeypatch):
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: fake_ai(0.01))
    at = open_page(db, READING, ER)
    assert not at.warning and any("점수 0.010 < 기준 0.050" in c.value for c in at.caption)
    at.button(key="read_prelim_submit").click().run()
    assert prelim_ai(db)["warned"] is False


def test_ai_unavailable_does_not_block(db):
    at = open_page(db, READING, ER)                                       # fixture: AI 없음
    no_errors(at)
    assert any("AI 보조 확인 사용 불가" in c.value for c in at.caption)
    at.button(key="read_prelim_submit").click().run()
    no_errors(at)
    assert state_of(db) == S.PRELIM_DONE and prelim_ai(db)["available"] is False


def test_ai_error_does_not_break_page(db, monkeypatch):
    def broken(image):
        raise RuntimeError("가중치를 받지 못함")
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: broken)
    at = open_page(db, READING, ER)
    no_errors(at)
    assert any("가중치를 받지 못함" in c.value for c in at.caption)


def test_prelim_edit_does_not_run_ai_again(db, monkeypatch):
    # 예비 판독 완료 뒤 수정 칸(접혀 있어도 실행됨)에서는 AI를 다시 돌리지 않고 저장된 결과만 보여 준다
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: fake_ai(0.31))
    at = open_page(db, READING, ER)
    at.button(key="read_prelim_submit").click().run()
    calls = []
    monkeypatch.setattr(AIC, "default_predictor", lambda db=None: calls.append(1) or fake_ai(0.31))
    at = open_page(db, READING, ER)
    at.radio(key="read_view").set_value("전체 케이스").run()
    no_errors(at)
    assert at.button(key="read_prelim_edit_submit")                       # 수정 칸이 그려졌는데
    assert calls == []                                                    # AI는 다시 돌리지 않음
    assert any("경고 표시 (점수 0.310 ≥ 기준 0.050" in c.value for c in at.caption)


# ----- 검증 실험 후 개선 (12/4): 예비·최종 크게, 재연락 진행 문구 -----

def make_major_with_no_answer(db):
    from workflow import actions as A
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, {"finding": "absent"})
    C.assign_radiologist(db, ADMIN, "C-0001", "rad1")
    A.start_final(db, RAD, "C-0001")
    A.save_final(db, RAD, "C-0001", {"finding": "present", "side": "left", "size": "small"})
    A.save_callback(db, ER, "C-0001", "no_answer", note="받지 않음")


def test_reading_top_shows_prelim_final_and_not_reached(db):
    make_major_with_no_answer(db)
    at = open_page(db, READING, ADMIN)
    at.radio(key="read_view").set_value("전체 케이스").run()
    no_errors(at)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["예비 소견 (응급의)"] == "없음" and metrics["최종 판독 (판독의)"] == "있음 · 좌 · 작음"
    assert any("재연락: 부재 1회 · 아직 연락 안 됨" in w.value for w in at.warning)


def test_admin_board_shows_callback_progress(db):
    make_major_with_no_answer(db)
    at = open_page(db, ADMIN_PAGE, ADMIN)
    no_errors(at)
    board = at.dataframe[0].value
    assert list(board["연락 진행"]) == ["부재 1회 · 아직 연락 안 됨"]


def test_minor_says_not_callback_target(db):
    from workflow import actions as A
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, {"finding": "present", "side": "left", "size": "small"})
    C.assign_radiologist(db, ADMIN, "C-0001", "rad1")
    A.start_final(db, RAD, "C-0001")
    A.save_final(db, RAD, "C-0001", {"finding": "present", "side": "left", "size": "large"})
    at = open_page(db, READING, ER)
    no_errors(at)
    assert any("재연락 대상이 아닙니다" in c.value for c in at.caption)


def test_judgement_explains_direction(db):
    # "다른 항목: 좌우"가 아니라 방향까지 글로 보여 준다 (검증 실험 후 개선, PR #62 리뷰)
    make_major_with_no_answer(db)
    at = open_page(db, READING, ADMIN)
    at.radio(key="read_view").set_value("전체 케이스").run()
    no_errors(at)
    assert any("소견 유무: 기흉을 놓침 (중대)" in m.value for m in at.markdown)
