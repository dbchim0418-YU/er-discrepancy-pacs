"""상태 전환 테스트. 기준: docs/state_rules.md 3절 전환표, 4절 권한"""
import pytest

from workflow import state as S
from workflow.state import (
    can_transition,
    check_final_edit,
    check_transition,
    final_changed_majorly,
    is_new_discrepancy,
    judged_state,
    rejudged_state,
)

ER = {"uid": "er-1", "role": "er"}
RAD = {"uid": "rad-1", "role": "radiologist"}
OTHER_RAD = {"uid": "rad-2", "role": "radiologist"}
ADMIN = {"uid": "admin-1", "role": "admin"}

PRELIM = {"finding": "absent"}
FINAL = {"finding": "present", "side": "left", "size": "small"}


def case(state, **extra):
    return {"state": state, "image_count": 1, "assigned_radiologist_uid": "rad-1", **extra}


# ----- 허용되는 전환 (전환표 그대로) -----

@pytest.mark.parametrize(
    "current, to_state, user, payload",
    [
        (S.RECEIVED, S.PRELIM_DONE, ER, {"prelim": PRELIM}),
        (S.PRELIM_DONE, S.FINAL_IN_PROGRESS, RAD, None),
        (S.FINAL_IN_PROGRESS, S.FINAL_DONE, RAD, {"final": FINAL}),
        (S.NEEDS_REVIEW, S.CLOSED, ER, {"memo": "확인했습니다"}),
        (S.NEEDS_CALLBACK, S.CALLBACK_DONE, ER, {"callback_result": "reached"}),
        (S.NEEDS_CALLBACK, S.CALLBACK_DONE, ER, {"callback_result": "revisit"}),
        (S.CALLBACK_DONE, S.CLOSED, ADMIN, None),
    ],
)
def test_allowed_transitions(current, to_state, user, payload):
    assert check_transition(case(current), to_state, user, payload) is None
    assert can_transition(case(current), to_state, user, payload)


# ----- 허용되지 않은 전환 (3절 거절 예시) -----

@pytest.mark.parametrize(
    "current, to_state, user, payload, message",
    [
        # 예비 판독 없이 최종 판독 완료
        (S.RECEIVED, S.FINAL_DONE, RAD, {"final": FINAL}, "예비 판독 없이"),
        # 응급의가 최종 판독 저장
        (S.FINAL_IN_PROGRESS, S.FINAL_DONE, ER, {"final": FINAL}, "권한이 없습니다"),
        # 사람이 판정 결과 전환을 시도
        (S.FINAL_DONE, S.CLOSED, ADMIN, None, "시스템만"),
        (S.FINAL_DONE, S.NEEDS_CALLBACK, RAD, None, "시스템만"),
        # 재연락 기록 없이 종료
        (S.NEEDS_CALLBACK, S.CLOSED, ADMIN, None, "재연락 결과를 기록해야"),
        # 같은 전환 연속 실행
        (S.PRELIM_DONE, S.PRELIM_DONE, ER, {"prelim": PRELIM}, "이미 처리된 요청"),
        # 표에 없는 되돌리기
        (S.CLOSED, S.RECEIVED, ADMIN, None, "바꿀 수 없습니다"),
    ],
)
def test_rejected_transitions(current, to_state, user, payload, message):
    reason = check_transition(case(current), to_state, user, payload)
    assert reason is not None and message in reason
    assert not can_transition(case(current), to_state, user, payload)


# ----- 역할·담당자 -----

@pytest.mark.parametrize(
    "current, to_state, user, payload",
    [
        (S.RECEIVED, S.PRELIM_DONE, RAD, {"prelim": PRELIM}),          # 예비 소견은 응급의만
        (S.RECEIVED, S.PRELIM_DONE, ADMIN, {"prelim": PRELIM}),
        (S.PRELIM_DONE, S.FINAL_IN_PROGRESS, ER, None),                # 판독 시작은 판독의만
        (S.NEEDS_REVIEW, S.CLOSED, ADMIN, {"memo": "확인"}),           # 확인 메모는 응급의만
        (S.NEEDS_CALLBACK, S.CALLBACK_DONE, ADMIN, {"callback_result": "reached"}),
        (S.CALLBACK_DONE, S.CLOSED, ER, None),                         # 종료 확인은 관리자만
    ],
)
def test_wrong_role_is_rejected(current, to_state, user, payload):
    assert "권한이 없습니다" in check_transition(case(current), to_state, user, payload)


def test_not_logged_in_is_rejected():
    assert "로그인이 필요합니다" in check_transition(case(S.CALLBACK_DONE), S.CLOSED, None)


def test_only_assigned_radiologist_can_start_and_finish():
    assert "담당 판독의가 아닙니다" in check_transition(case(S.PRELIM_DONE), S.FINAL_IN_PROGRESS, OTHER_RAD)
    assert "담당 판독의가 아닙니다" in check_transition(
        case(S.FINAL_IN_PROGRESS), S.FINAL_DONE, OTHER_RAD, {"final": FINAL}
    )


def test_unassigned_case_cannot_start():
    c = case(S.PRELIM_DONE, assigned_radiologist_uid=None)
    assert "배정되지 않았습니다" in check_transition(c, S.FINAL_IN_PROGRESS, RAD)


# ----- 전환에 필요한 입력 -----

def test_prelim_needs_image():
    c = case(S.RECEIVED, image_count=0)
    assert "영상을 1장 이상" in check_transition(c, S.PRELIM_DONE, ER, {"prelim": PRELIM})


@pytest.mark.parametrize(
    "payload, message",
    [
        (None, "예비 소견을 입력해야"),
        ({"prelim": {"finding": "present", "side": "left"}}, "크기를 선택해야"),
    ],
)
def test_prelim_needs_valid_reading(payload, message):
    assert message in check_transition(case(S.RECEIVED), S.PRELIM_DONE, ER, payload)


def test_final_needs_valid_reading():
    reason = check_transition(case(S.FINAL_IN_PROGRESS), S.FINAL_DONE, RAD, {"final": {"finding": "suspected"}})
    assert "의심되는 쪽을 선택해야" in reason


@pytest.mark.parametrize("memo", [None, "", "   "])
def test_review_close_needs_memo(memo):
    assert "확인 메모" in check_transition(case(S.NEEDS_REVIEW), S.CLOSED, ER, {"memo": memo})


def test_no_answer_does_not_finish_callback():
    reason = check_transition(case(S.NEEDS_CALLBACK), S.CALLBACK_DONE, ER, {"callback_result": "no_answer"})
    assert "부재" in reason


def test_callback_needs_result():
    assert "재연락 결과" in check_transition(case(S.NEEDS_CALLBACK), S.CALLBACK_DONE, ER, {})


# ----- 잘못된 상태 값 -----

def test_unknown_states_are_rejected():
    assert "알 수 없는 상태" in check_transition(case(S.RECEIVED), "DONE", ER)
    assert "상태를 알 수 없습니다" in check_transition({"state": "??"}, S.PRELIM_DONE, ER)


# ----- 시스템 전환: 판정 결과 → 다음 상태 -----

@pytest.mark.parametrize(
    "grade, expected",
    [(None, S.CLOSED), ("minor", S.NEEDS_REVIEW), ("major", S.NEEDS_CALLBACK)],
)
def test_judged_state(grade, expected):
    assert judged_state(grade) == expected


def test_judged_state_rejects_unknown_grade():
    with pytest.raises(ValueError):
        judged_state("critical")


MAJOR_FINDING = {"grade": "major", "fields": ["finding"]}
MAJOR_FINDING_SIZE = {"grade": "major", "fields": ["finding", "size"]}
MAJOR_SIDE = {"grade": "major", "fields": ["side"]}
MINOR_SIZE = {"grade": "minor", "fields": ["size"]}


@pytest.mark.parametrize("current", [S.CALLBACK_DONE, S.CLOSED])
def test_same_discrepancy_does_not_reopen_finished_case(current):
    # PR #14 리뷰(주연): 없음 → 있음·좌·작음(중대)으로 재연락까지 끝났는데 크기만 큼으로 고침
    # → finding만 다른 같은 중대 불일치라서 다시 열지 않는다
    assert rejudged_state(current, MAJOR_FINDING, MAJOR_FINDING) == current


@pytest.mark.parametrize("current", [S.CALLBACK_DONE, S.CLOSED])
def test_new_discrepancy_reopens_finished_case(current):
    assert rejudged_state(current, MAJOR_SIDE, MINOR_SIZE) == S.NEEDS_CALLBACK       # 등급이 올라감
    assert rejudged_state(current, MAJOR_FINDING_SIZE, MAJOR_FINDING) == S.NEEDS_CALLBACK  # 새 항목
    assert rejudged_state(current, MINOR_SIZE, None) == S.NEEDS_REVIEW               # 일치였다가 불일치


@pytest.mark.parametrize("current", [S.FINAL_DONE, S.NEEDS_REVIEW, S.NEEDS_CALLBACK])
def test_open_case_follows_new_judgement(current):
    # 아직 처리 중인 케이스는 이전 판정과 상관없이 새 판정을 그대로 따른다
    assert rejudged_state(current, MAJOR_FINDING, MAJOR_FINDING) == S.NEEDS_CALLBACK
    assert rejudged_state(current, MINOR_SIZE, MAJOR_FINDING) == S.NEEDS_REVIEW


@pytest.mark.parametrize("current", [S.FINAL_DONE, S.NEEDS_CALLBACK, S.CALLBACK_DONE, S.CLOSED])
def test_rejudge_to_match_closes(current):
    assert rejudged_state(current, None, MAJOR_FINDING) == S.CLOSED


@pytest.mark.parametrize(
    "new, previous, expected",
    [
        (None, MAJOR_FINDING, False),
        (MINOR_SIZE, None, True),
        (MAJOR_SIDE, MINOR_SIZE, True),
        (MAJOR_FINDING_SIZE, MAJOR_FINDING, True),
        (MAJOR_FINDING, MAJOR_FINDING, False),
        (MAJOR_FINDING, MAJOR_FINDING_SIZE, False),   # 항목이 줄어든 건 새 불일치가 아님
        (MINOR_SIZE, MAJOR_FINDING, True),            # 등급은 내려갔지만 size가 새로 달라짐
    ],
)
def test_is_new_discrepancy(new, previous, expected):
    assert is_new_discrepancy(new, previous) is expected


# ----- 수정 전·후 최종 판독 비교 (안건 5, 2026-11-30 확정) -----

def f(side, size="small"):
    return {"finding": "present", "side": side, "size": size}


@pytest.mark.parametrize("current", [S.CALLBACK_DONE, S.CLOSED])
@pytest.mark.parametrize(
    "old_final, new_final",
    [(f("left"), f("right")), (f("left"), f("both"))],     # 반대쪽, 한쪽 놓침
)
def test_major_change_of_final_reopens_finished_case(current, old_final, new_final):
    # 예비 없음 → 최종 좌측으로 재연락 끝 → 우측(또는 양쪽)으로 수정
    # 예비와의 판정은 둘 다 {major, [finding]}로 같지만, 환자에게 알린 내용이 크게 틀렸으므로 다시 연다
    assert rejudged_state(current, MAJOR_FINDING, MAJOR_FINDING, old_final, new_final) == S.NEEDS_CALLBACK


@pytest.mark.parametrize("current", [S.CALLBACK_DONE, S.CLOSED])
def test_minor_change_of_final_keeps_finished_case(current):
    # 크기만 바뀐 것은 경미(안건 2)라서 다시 열지 않는다
    assert rejudged_state(current, MAJOR_FINDING, MAJOR_FINDING, f("left"), f("left", "large")) == current
    # 수정 전·후 최종 판독을 넘기지 않으면 예비와의 판정만으로 판단
    assert rejudged_state(current, MAJOR_FINDING, MAJOR_FINDING) == current


@pytest.mark.parametrize(
    "old_final, new_final, expected",
    [
        (f("left"), f("right"), True),
        (f("left"), f("both"), True),
        (f("both"), f("left"), False),                   # 과대 판정이었던 쪽을 줄임
        (f("left"), f("left", "large"), False),          # 크기만
        (f("left"), {"finding": "absent"}, False),       # 과대 판정 정정
        ({"finding": "absent"}, f("left"), True),        # 없음 → 있음
        (None, f("left"), False),                        # 이전 최종 판독 정보 없음
    ],
)
def test_final_changed_majorly(old_final, new_final, expected):
    assert final_changed_majorly(old_final, new_final) is expected


@pytest.mark.parametrize("current", [S.RECEIVED, S.PRELIM_DONE, S.FINAL_IN_PROGRESS])
def test_rejudge_only_after_final(current):
    with pytest.raises(ValueError, match="수정할 수 없습니다"):
        rejudged_state(current, MAJOR_FINDING, None)


# ----- 완료된 케이스의 최종 판독 수정 권한 (PR #14 리뷰, 채민) -----

@pytest.mark.parametrize("current", list(S.REJUDGE_STATES))
def test_assigned_radiologist_can_edit_final(current):
    assert check_final_edit(case(current), RAD) is None


@pytest.mark.parametrize(
    "user, message",
    [(OTHER_RAD, "담당 판독의가 아닙니다"), (ER, "권한이 없습니다"), (ADMIN, "권한이 없습니다"), (None, "로그인이 필요합니다")],
)
def test_others_cannot_edit_final(user, message):
    assert message in check_final_edit(case(S.CLOSED), user)


@pytest.mark.parametrize("current", [S.RECEIVED, S.PRELIM_DONE, S.FINAL_IN_PROGRESS])
def test_final_cannot_be_edited_before_done(current):
    assert "수정할 수 없습니다" in check_final_edit(case(current), RAD)


# ----- 버튼 표시용: 입력 검사 건너뛰기 (PR #14 리뷰, 주연) -----

@pytest.mark.parametrize(
    "current, to_state, user",
    [
        (S.RECEIVED, S.PRELIM_DONE, ER),
        (S.FINAL_IN_PROGRESS, S.FINAL_DONE, RAD),
        (S.NEEDS_REVIEW, S.CLOSED, ER),
        (S.NEEDS_CALLBACK, S.CALLBACK_DONE, ER),
    ],
)
def test_button_is_shown_before_inputs(current, to_state, user):
    # 소견·메모·재연락 결과를 넣기 전에도 버튼은 보이고, 누르면 입력 검사에서 막힌다
    assert can_transition(case(current), to_state, user, check_inputs=False)
    assert not can_transition(case(current), to_state, user)


def test_button_still_checks_role_and_case_conditions():
    # 입력 검사만 건너뛰고 역할·담당자·영상 수는 그대로 본다
    assert not can_transition(case(S.RECEIVED), S.PRELIM_DONE, RAD, check_inputs=False)
    assert not can_transition(case(S.RECEIVED, image_count=0), S.PRELIM_DONE, ER, check_inputs=False)
    assert not can_transition(case(S.FINAL_IN_PROGRESS), S.FINAL_DONE, OTHER_RAD, check_inputs=False)
