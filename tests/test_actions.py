"""판독 업무 동작(DB 연결) 테스트. 가짜 Firestore로 실제 업무 흐름을 끝까지 돌린다.

기준: docs/state_rules.md, 안내문 9쪽(정상 흐름, 권한, 상태·중복, 저장·재현)
"""
import datetime as dt
import io

import numpy as np
import pytest
from PIL import Image

from core import cases as C
from tests.fake_firestore import FakeFirestore
from workflow import actions as A
from workflow import state as S
from workflow.readings import FINAL, PRELIM

ER = {"uid": "er1", "role": "er", "name": "응급의1"}
ER2 = {"uid": "er2", "role": "er", "name": "응급의2"}
RAD = {"uid": "rad1", "role": "radiologist", "name": "판독의1"}
RAD2 = {"uid": "rad2", "role": "radiologist", "name": "판독의2"}
ADMIN = {"uid": "adm1", "role": "admin", "name": "관리자"}

ABSENT = {"finding": "absent"}
LEFT_SMALL = {"finding": "present", "side": "left", "size": "small"}
LEFT_LARGE = {"finding": "present", "side": "left", "size": "large"}
RIGHT_SMALL = {"finding": "present", "side": "right", "size": "small"}


def png_bytes():
    buf = io.BytesIO()
    Image.fromarray(np.zeros((8, 10), dtype=np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def db():
    d = FakeFirestore()
    for u in (ER, ER2, RAD, RAD2, ADMIN):
        d.put(f"users/{u['uid']}", {"name": u["name"], "role": u["role"]})
    return d


@pytest.fixture
def case_id(db, tmp_path):
    """영상 1장이 있는 접수 상태 케이스 (모의 ID는 테스트용 9로 시작)"""
    case = C.create_case(db, ER, "MOCK-9001", C.now_utc() - dt.timedelta(hours=1))
    C.add_image(db, ER, case["case_id"], png_bytes(), "chest.png", storage_root=tmp_path)
    return case["case_id"]


def to_final_in_progress(db, cid, prelim=ABSENT):
    A.save_prelim(db, ER, cid, S.RECEIVED, prelim)
    C.assign_radiologist(db, ADMIN, cid, "rad1")
    A.start_final(db, RAD, cid)


def history(db, cid):
    return [(h["from_state"], h["to_state"], h["by_uid"]) for h in C.get_history(db, cid)]


# ----- 정상 흐름 (안내문 9쪽: 케이스 등록 → 판독 → 판정 → 완료·재조회) -----

def test_major_flow_end_to_end(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    case = A.save_final(db, RAD, case_id, LEFT_SMALL, memo="좌측 작은 기흉")

    assert case["state"] == S.NEEDS_CALLBACK
    assert case["discrepancy_grade"] == "major"
    assert case["callback_due_at"] is not None
    disc = A.get_latest_discrepancy(db, case)
    assert (disc["grade"], disc["fields"], disc["callback_status"]) == ("major", ["finding"], "pending")

    A.save_callback(db, ER, case_id, "no_answer", note="부재")
    assert C.get_case(db, case_id)["state"] == S.NEEDS_CALLBACK        # 부재는 상태 그대로
    case = A.save_callback(db, ER2, case_id, "revisit", note="내일 재내원")
    assert case["state"] == S.CALLBACK_DONE
    case = A.close_case(db, ADMIN, case_id)
    assert case["state"] == S.CLOSED

    disc = A.get_latest_discrepancy(db, case)
    assert [a["result"] for a in disc["callback_attempts"]] == ["no_answer", "revisit"]
    assert history(db, case_id) == [
        (None, S.RECEIVED, "er1"),
        (S.RECEIVED, S.PRELIM_DONE, "er1"),
        (S.PRELIM_DONE, S.FINAL_IN_PROGRESS, "rad1"),
        (S.FINAL_IN_PROGRESS, S.FINAL_DONE, "rad1"),
        (S.FINAL_DONE, S.NEEDS_CALLBACK, None),          # 시스템 전환
        (S.NEEDS_CALLBACK, S.CALLBACK_DONE, "er2"),
        (S.CALLBACK_DONE, S.CLOSED, "adm1"),
    ]


def test_minor_flow(db, case_id):
    to_final_in_progress(db, case_id, LEFT_SMALL)
    case = A.save_final(db, RAD, case_id, LEFT_LARGE)
    assert (case["state"], case["discrepancy_grade"]) == (S.NEEDS_REVIEW, "minor")
    assert case["callback_due_at"] is None
    case = A.save_review_memo(db, ER, case_id, "크기 차이 확인")
    assert case["state"] == S.CLOSED
    assert A.get_latest_discrepancy(db, case)["review_memo"] == "크기 차이 확인"


def test_match_closes_without_discrepancy(db, case_id):
    to_final_in_progress(db, case_id, LEFT_SMALL)
    case = A.save_final(db, RAD, case_id, dict(LEFT_SMALL))
    assert case["state"] == S.CLOSED
    assert case["discrepancy_grade"] is None and case["latest_discrepancy_id"] is None


def test_readings_are_saved_and_reloaded(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    A.save_final(db, RAD, case_id, LEFT_SMALL, memo="메모")
    prelim, final = A.get_reading(db, case_id, PRELIM), A.get_reading(db, case_id, FINAL)
    assert (prelim["finding"], prelim["author_uid"]) == ("absent", "er1")
    assert (final["side"], final["memo"], final["author_uid"]) == ("left", "메모", "rad1")


# ----- 예비 소견 수정과 잠금 -----

def test_prelim_can_be_edited_before_final_starts(db, case_id):
    A.save_prelim(db, ER, case_id, S.RECEIVED, ABSENT)
    A.save_prelim(db, ER, case_id, S.PRELIM_DONE, LEFT_SMALL, memo="다시 보니 좌측")
    doc = A.get_reading(db, case_id, PRELIM)
    assert doc["finding"] == "present" and len(doc["revisions"]) == 1
    assert C.get_case(db, case_id)["state"] == S.PRELIM_DONE


def test_prelim_is_locked_after_final_starts(db, case_id):
    to_final_in_progress(db, case_id)
    with pytest.raises(C.TransitionError, match="잠깁니다"):
        A.save_prelim(db, ER, case_id, S.FINAL_IN_PROGRESS, LEFT_SMALL)


# ----- 권한·상태·중복 (안내문 9쪽) -----

def test_prelim_needs_image(db):
    case = C.create_case(db, ER, "MOCK-9002", C.now_utc() - dt.timedelta(hours=1))
    with pytest.raises(C.TransitionError, match="영상을 1장 이상"):
        A.save_prelim(db, ER, case["case_id"], S.RECEIVED, ABSENT)
    assert A.get_reading(db, case["case_id"], PRELIM) is None        # 막히면 아무것도 쓰지 않음


def test_wrong_roles_are_rejected(db, case_id):
    with pytest.raises(C.TransitionError, match="권한이 없습니다"):
        A.save_prelim(db, RAD, case_id, S.RECEIVED, ABSENT)
    A.save_prelim(db, ER, case_id, S.RECEIVED, ABSENT)
    C.assign_radiologist(db, ADMIN, case_id, "rad1")
    with pytest.raises(C.TransitionError, match="담당 판독의가 아닙니다"):
        A.start_final(db, RAD2, case_id)
    A.start_final(db, RAD, case_id)
    with pytest.raises(C.TransitionError, match="권한이 없습니다"):
        A.save_final(db, ER, case_id, LEFT_SMALL)


def test_double_click_does_not_duplicate(db, case_id):
    A.save_prelim(db, ER, case_id, S.RECEIVED, ABSENT)
    with pytest.raises(C.ConflictError, match="새로고침"):
        A.save_prelim(db, ER, case_id, S.RECEIVED, ABSENT)            # 화면은 아직 '접수'를 보고 있음
    assert len(history(db, case_id)) == 2


def test_final_double_submit_is_rejected(db, case_id):
    to_final_in_progress(db, case_id)
    A.save_final(db, RAD, case_id, LEFT_SMALL)
    with pytest.raises(C.ConflictError):
        A.save_final(db, RAD, case_id, LEFT_SMALL)
    assert sum(1 for h in history(db, case_id) if h[1] == S.NEEDS_CALLBACK) == 1


def test_bad_reading_is_rejected_before_saving(db, case_id):
    with pytest.raises(C.TransitionError, match="의심되는 쪽"):
        A.save_prelim(db, ER, case_id, S.RECEIVED, {"finding": "suspected"})
    assert A.get_reading(db, case_id, PRELIM) is None


def test_callback_rules(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    A.save_final(db, RAD, case_id, LEFT_SMALL)
    with pytest.raises(PermissionError):
        A.save_callback(db, ADMIN, case_id, "reached")
    with pytest.raises(ValueError, match="재연락 결과가 올바르지 않습니다"):
        A.save_callback(db, ER, case_id, "called")
    with pytest.raises(C.ConflictError, match="재연락 필요"):
        A.close_case(db, ADMIN, case_id)                             # 아직 재연락 전 → 상태가 달라 거절
    # 종료 확인은 관리자만
    A.save_callback(db, ER, case_id, "reached")
    with pytest.raises(C.TransitionError, match="권한이 없습니다"):
        A.close_case(db, ER, case_id)


# ----- 실패 후 이어서 진행 (저장 실패 시 기록 어긋남 처리) -----

def test_pending_judgement_is_applied_again(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    # 최종 판독 완료까지 됐는데 판정 반영 전에 멈춘 상황을 만든다
    A._put_reading(db, case_id, FINAL, A.build_reading_doc(case_id, FINAL, LEFT_SMALL, RAD, C.now_utc()))
    C.update_case_state(db, case_id, S.FINAL_IN_PROGRESS, S.FINAL_DONE, "rad1", "최종 판독 완료",
                        check=lambda c: None)
    case = A.apply_pending_judgement(db, case_id)
    assert case["state"] == S.NEEDS_CALLBACK
    assert A.apply_pending_judgement(db, case_id)["state"] == S.NEEDS_CALLBACK   # 다시 불러도 그대로


def test_callback_done_but_state_failed_is_resumed(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    case = A.save_final(db, RAD, case_id, LEFT_SMALL)
    # 판정 문서에는 완료가 기록됐지만 상태 변경은 실패한 상황
    disc = A.get_latest_discrepancy(db, case)
    done = A.record_callback({k: v for k, v in disc.items() if k != "discrepancy_id"}, "reached", ER, C.now_utc())
    db.put(f"discrepancies/{disc['discrepancy_id']}", done)
    case = A.save_callback(db, ER, case_id, "reached")
    assert case["state"] == S.CALLBACK_DONE
    assert len(A.get_latest_discrepancy(db, case)["callback_attempts"]) == 1      # 시도가 두 번 쌓이지 않음


# ----- 최종 판독 수정과 재판정 (11/30 확정 규칙) -----

def closed_major_case(db, cid):
    to_final_in_progress(db, cid, ABSENT)
    A.save_final(db, RAD, cid, LEFT_SMALL)
    A.save_callback(db, ER, cid, "reached")
    A.close_case(db, ADMIN, cid)


def test_size_only_edit_keeps_closed_case(db, case_id):
    closed_major_case(db, case_id)
    before = C.get_case(db, case_id)["latest_discrepancy_id"]
    case = A.update_final(db, RAD, case_id, S.CLOSED, LEFT_LARGE)
    assert case["state"] == S.CLOSED
    assert case["latest_discrepancy_id"] == before              # 재연락 완료 기록 유지
    assert history(db, case_id)[-1] == (S.CLOSED, S.CLOSED, "rad1")
    assert len(A.get_reading(db, case_id, FINAL)["revisions"]) == 1


def test_side_change_reopens_closed_case(db, case_id):
    closed_major_case(db, case_id)
    case = A.update_final(db, RAD, case_id, S.CLOSED, RIGHT_SMALL)
    assert case["state"] == S.NEEDS_CALLBACK                    # 환자에게 알린 쪽이 틀렸으므로 다시 연락
    disc = A.get_latest_discrepancy(db, case)
    assert disc["callback_status"] == "pending" and disc["callback_attempts"] == []


def test_edit_to_match_closes(db, case_id):
    to_final_in_progress(db, case_id, ABSENT)
    A.save_final(db, RAD, case_id, LEFT_SMALL)
    case = A.update_final(db, RAD, case_id, S.NEEDS_CALLBACK, ABSENT)
    assert case["state"] == S.CLOSED and case["discrepancy_grade"] is None


def test_only_assigned_radiologist_can_edit_final(db, case_id):
    closed_major_case(db, case_id)
    with pytest.raises(C.TransitionError, match="담당 판독의가 아닙니다"):
        A.update_final(db, RAD2, case_id, S.CLOSED, RIGHT_SMALL)
    with pytest.raises(C.TransitionError, match="권한이 없습니다"):
        A.update_final(db, ER, case_id, S.CLOSED, RIGHT_SMALL)
    with pytest.raises(ValueError, match="바뀐 내용이 없습니다"):
        A.update_final(db, RAD, case_id, S.CLOSED, LEFT_SMALL)


# ----- 관리자 현황 -----

def test_callback_board_and_counts():
    now = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)
    cases = [
        {"case_id": "C-1", "state": S.NEEDS_CALLBACK, "discrepancy_grade": "major", "callback_due_at": now - dt.timedelta(hours=1)},
        {"case_id": "C-2", "state": S.NEEDS_CALLBACK, "discrepancy_grade": "major", "callback_due_at": now + dt.timedelta(hours=5)},
        {"case_id": "C-3", "state": S.NEEDS_REVIEW, "discrepancy_grade": "minor"},
        {"case_id": "C-4", "state": S.CALLBACK_DONE, "discrepancy_grade": "major"},
        {"case_id": "C-5", "state": S.CLOSED, "discrepancy_grade": None},
    ]
    board = A.callback_board(cases, now)
    assert [(c["case_id"], c["overdue"]) for c in board] == [("C-1", True), ("C-2", False)]
    assert A.discrepancy_counts(cases, now) == {
        "major": 3, "minor": 1, "needs_callback": 2, "overdue": 1, "needs_review": 1, "callback_done": 1,
    }
