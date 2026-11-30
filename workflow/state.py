"""케이스 상태와 전환 규칙. 주인: 예찬

규칙 문서: docs/state_rules.md (2절 상태 전이도, 3절 전환표, 4절 권한)
다른 사람은 이 파일의 상수를 가져다 쓴다. (문자열을 직접 입력하지 않는다)

구조 (PR #7 리뷰에서 합의)
- 사람이 하는 전환: check_transition() / can_transition()으로 검사한다. 화면용 change_state()가 쓴다.
- 시스템이 하는 전환(불일치 판정 결과): judged_state() / rejudged_state()로 다음 상태를 계산한다.
- 완료된 케이스의 최종 판독 수정: check_final_edit()로 수정할 수 있는 사람인지 먼저 검사한다.
  최종 판독 저장·수정 함수 안에서만 쓴다. 사람이 이 전환을 요청하면 check_transition()이 거절한다.
"""
from __future__ import annotations

from typing import Callable, Optional

from core.auth import ROLES, require_role

# ----- 케이스 상태 -----
RECEIVED = "RECEIVED"                    # 접수
PRELIM_DONE = "PRELIM_DONE"              # 예비 판독 완료
FINAL_IN_PROGRESS = "FINAL_IN_PROGRESS"  # 최종 판독 중
FINAL_DONE = "FINAL_DONE"                # 최종 판독 완료
NEEDS_REVIEW = "NEEDS_REVIEW"            # 확인 필요(경미 불일치)
NEEDS_CALLBACK = "NEEDS_CALLBACK"        # 재연락 필요(중대 불일치)
CALLBACK_DONE = "CALLBACK_DONE"          # 재연락 완료
CLOSED = "CLOSED"                        # 종료

STATE_LABELS = {
    RECEIVED: "접수",
    PRELIM_DONE: "예비 판독 완료",
    FINAL_IN_PROGRESS: "최종 판독 중",
    FINAL_DONE: "최종 판독 완료",
    NEEDS_REVIEW: "확인 필요",
    NEEDS_CALLBACK: "재연락 필요",
    CALLBACK_DONE: "재연락 완료",
    CLOSED: "종료",
}

# ----- 소견 값 -----
ABSENT, SUSPECTED, PRESENT = "absent", "suspected", "present"
SIDE_NONE = "none"
GRADE_MAJOR, GRADE_MINOR = "major", "minor"

FINDING = (PRESENT, ABSENT, SUSPECTED)
SIDE = ("left", "right", "both", SIDE_NONE)
SIZE = ("small", "large")
GRADE = (GRADE_MAJOR, GRADE_MINOR)
CALLBACK_RESULT = ("reached", "no_answer", "revisit")

# 재연락 결과 중 케이스를 "재연락 완료"로 넘기는 값. no_answer(부재)는 상태를 바꾸지 않는다.
CALLBACK_DONE_RESULTS = ("reached", "revisit")

# 최종 판독을 수정할 수 있는(= 다시 판정하는) 상태
REJUDGE_STATES = (FINAL_DONE, NEEDS_REVIEW, NEEDS_CALLBACK, CALLBACK_DONE, CLOSED)


# ----- 사람이 하는 전환 (docs/state_rules.md 3절 전환표) -----
# (현재 상태, 다음 상태) → (허용 역할, 케이스 조건 검사, 입력 검사)
# - 케이스 조건: (case, user)를 보고 판단. 담당 판독의, 영상 수처럼 "버튼을 보여 줄지"에도 쓰는 조건
# - 입력 검사: payload를 보고 판단. 소견, 확인 메모, 재연락 결과처럼 "버튼을 누른 뒤" 확인하는 값
# 검사 함수는 통과하면 None, 막으면 이유 문구를 돌려준다.

def _has_image(case: dict, user: dict) -> Optional[str]:
    if case.get("image_count", 0) < 1:
        return "영상을 1장 이상 등록해야 예비 판독을 완료할 수 있습니다."
    return None


def _is_assigned_radiologist(case: dict, user: dict) -> Optional[str]:
    assigned = case.get("assigned_radiologist_uid")
    if not assigned:
        return "아직 담당 판독의가 배정되지 않았습니다. 관리자에게 배정을 요청하세요."
    if assigned != user.get("uid"):
        return "이 케이스의 담당 판독의가 아닙니다."
    return None


def _prelim_input(payload: dict) -> Optional[str]:
    return _valid_reading(payload.get("prelim"), "예비 소견")


def _final_input(payload: dict) -> Optional[str]:
    return _valid_reading(payload.get("final"), "최종 판독")


def _memo_input(payload: dict) -> Optional[str]:
    memo = payload.get("memo")
    if not isinstance(memo, str) or not memo.strip():
        return "확인 메모를 작성해야 종료할 수 있습니다."
    return None


def _callback_input(payload: dict) -> Optional[str]:
    result = payload.get("callback_result")
    if result == "no_answer":
        return "부재는 재연락 완료가 아닙니다. 시도 기록만 남기고 다시 연락해야 합니다."
    if result not in CALLBACK_DONE_RESULTS:
        return "재연락 결과(연락 완료 또는 재내원 예약)를 기록해야 합니다."
    return None


_HUMAN_TRANSITIONS: dict[tuple[str, str], tuple[tuple[str, ...], Optional[Callable], Optional[Callable]]] = {
    (RECEIVED, PRELIM_DONE): (("er",), _has_image, _prelim_input),
    (PRELIM_DONE, FINAL_IN_PROGRESS): (("radiologist",), _is_assigned_radiologist, None),
    (FINAL_IN_PROGRESS, FINAL_DONE): (("radiologist",), _is_assigned_radiologist, _final_input),
    (NEEDS_REVIEW, CLOSED): (("er",), None, _memo_input),
    (NEEDS_CALLBACK, CALLBACK_DONE): (("er",), None, _callback_input),
    (CALLBACK_DONE, CLOSED): (("admin",), None, None),
}


def check_transition(
    case: dict,
    to_state: str,
    user: Optional[dict],
    payload: Optional[dict] = None,
    check_inputs: bool = True,
) -> Optional[str]:
    """사람이 요청한 상태 전환을 검사한다. 허용되면 None, 막히면 화면에 보여 줄 이유 문구.

    case          케이스 정보. 사용하는 키: state(필수), assigned_radiologist_uid, image_count
    to_state      바꾸려는 상태
    user          로그인한 사용자 {uid, role, ...}
    payload       전환에 필요한 입력. 예비 판독 완료 {"prelim": 소견}, 최종 판독 완료 {"final": 소견},
                  확인 필요 → 종료 {"memo": 확인 메모}, 재연락 {"callback_result": 결과}
    check_inputs  False면 입력(payload) 검사를 건너뛴다. 버튼을 보여 줄지 정할 때 쓴다.
                  (소견을 입력하기 전에도 "예비 판독 완료" 버튼은 보여야 하므로. PR #14 리뷰)

    상태 변경은 채민의 core.cases.update_case_state()가 expected_state로 중복 클릭을 한 번 더 막는다.
    """
    payload = payload or {}
    current = case.get("state")

    if current not in STATE_LABELS:
        return f"케이스 상태를 알 수 없습니다: {current!r}"
    if to_state not in STATE_LABELS:
        return f"알 수 없는 상태입니다: {to_state!r}"
    if current == to_state:
        return "이미 처리된 요청입니다."

    rule = _HUMAN_TRANSITIONS.get((current, to_state))
    if rule is None:
        return _rejection_reason(current, to_state)

    roles, case_check, input_check = rule
    try:
        require_role(*roles, user=user)
    except PermissionError as exc:
        return str(exc)

    if case_check is not None:
        reason = case_check(case, user)
        if reason:
            return reason
    if check_inputs and input_check is not None:
        return input_check(payload)
    return None


def can_transition(
    case: dict,
    to_state: str,
    user: Optional[dict],
    payload: Optional[dict] = None,
    check_inputs: bool = True,
) -> bool:
    """check_transition()의 결과를 참·거짓으로만 돌려준다.

    버튼을 보여 줄지 정할 때는 check_inputs=False로 부른다. 입력 검사는 버튼을 누른 뒤 check_transition()으로 한다.
    """
    return check_transition(case, to_state, user, payload, check_inputs) is None


# ----- 완료된 케이스의 최종 판독 수정 (PR #14 리뷰) -----

def check_final_edit(case: dict, user: Optional[dict]) -> Optional[str]:
    """최종 판독을 수정할 수 있는지 검사한다. 허용되면 None, 막히면 이유 문구.

    최종 판독이 끝난 상태(REJUDGE_STATES)에서, 배정된 판독의 본인만 수정할 수 있다. (docs/state_rules.md 4절)
    저장 함수(update_final)는 rejudged_state()를 부르기 전에 반드시 이 검사를 먼저 한다.
    """
    current = case.get("state")
    if current not in REJUDGE_STATES:
        label = STATE_LABELS.get(current, current)
        return f"'{label}' 상태에서는 최종 판독을 수정할 수 없습니다. 최종 판독을 완료한 뒤에만 수정할 수 있습니다."
    try:
        require_role("radiologist", user=user)
    except PermissionError as exc:
        return str(exc)
    return _is_assigned_radiologist(case, user)


# ----- 시스템이 하는 전환 (불일치 판정 결과) -----

_GRADE_RANK = {GRADE_MINOR: 1, GRADE_MAJOR: 2}


def judged_state(grade: Optional[str]) -> str:
    """판정 결과에 따른 다음 상태. 일치(None) → 종료, 경미 → 확인 필요, 중대 → 재연락 필요."""
    if grade is None:
        return CLOSED
    if grade == GRADE_MINOR:
        return NEEDS_REVIEW
    if grade == GRADE_MAJOR:
        return NEEDS_CALLBACK
    raise ValueError(f"알 수 없는 판정 등급입니다: {grade!r}")


def is_new_discrepancy(new_result: Optional[dict], previous_result: Optional[dict]) -> bool:
    """수정 후 판정(new)이 이전 판정(previous)에 없던 "새로운" 불일치인지.

    판정 결과는 compare_readings()의 반환값({"grade", "fields"} 또는 None)이다.
    - 이번에 일치 → 새 불일치 아님
    - 이전에 일치였는데 이번에 불일치 → 새 불일치
    - 등급이 올라감(경미 → 중대) → 새 불일치
    - 이전에 없던 항목이 달라짐(예: 이전엔 finding만, 이번엔 side도) → 새 불일치
    """
    if new_result is None:
        return False
    if previous_result is None:
        return True
    if _GRADE_RANK[new_result["grade"]] > _GRADE_RANK[previous_result["grade"]]:
        return True
    return bool(set(new_result["fields"]) - set(previous_result["fields"]))


def final_changed_majorly(previous_final: Optional[dict], new_final: Optional[dict]) -> bool:
    """수정 전·후 최종 판독끼리 비교해 중대 불일치인지. (안건 5, 2026-11-30 확정)

    환자에게 알린 내용(수정 전 최종 판독)이 크게 틀렸는지를 판정표 그대로 판단한다.
    예: 좌측 → 우측(반대쪽), 좌측 → 양쪽(한쪽 놓침)은 중대. 크기만 바뀐 것은 경미라서 해당 없음.
    """
    if previous_final is None or new_final is None:
        return False
    from workflow.discrepancy import compare_readings  # 서로 import하므로 함수 안에서 불러온다

    result = compare_readings(previous_final, new_final)
    return result is not None and result["grade"] == GRADE_MAJOR


def rejudged_state(
    current_state: str,
    new_result: Optional[dict],
    previous_result: Optional[dict],
    previous_final: Optional[dict] = None,
    new_final: Optional[dict] = None,
) -> str:
    """최종 판독을 수정한 뒤 다시 판정했을 때의 다음 상태. (docs/state_rules.md 2절, PR #14 리뷰)

    new_result, previous_result  수정 후·전 판정 결과 (예비 vs 최종, compare_readings()의 반환값)
    previous_final, new_final    수정 전·후 최종 판독 소견. 저장 함수가 수정 이력에서 넘겨준다.

    - 다시 비교해서 일치 → 종료
    - 아직 처리 중인 케이스(최종 판독 완료·확인 필요·재연락 필요) → 새 판정 그대로
    - 이미 처리가 끝난 케이스(재연락 완료·종료) → 아래 중 하나일 때만 다시 연다.
      ① 예비와 비교해 "새로" 생긴 불일치 (is_new_discrepancy)
      ② 수정 전·후 최종 판독끼리 비교해 중대 불일치 (final_changed_majorly)
         예: 예비 없음 → 최종 좌측으로 재연락했는데 우측으로 고침 → 환자에게 알린 내용이 틀렸으므로 다시 연락
      둘 다 아니면 상태를 유지한다.
      (예: 없음 → 있음·좌·작음으로 재연락까지 끝났는데 크기만 큼으로 고침 → 같은 내용으로 또 연락하지 않음)
    """
    if current_state not in REJUDGE_STATES:
        raise ValueError(f"'{STATE_LABELS.get(current_state, current_state)}' 상태에서는 최종 판독을 수정할 수 없습니다.")
    if new_result is None:
        return CLOSED
    if current_state in (CALLBACK_DONE, CLOSED):
        reopen = is_new_discrepancy(new_result, previous_result) or final_changed_majorly(previous_final, new_final)
        if not reopen:
            return current_state
    return judged_state(new_result["grade"])


def change_state(case_id: str, to_state: str, user: dict, payload: Optional[dict] = None) -> tuple[bool, str]:
    """TODO(예찬): 화면용 상태 변경. 사람 전환만 허용한다(PR #7 리뷰 합의).

    Firestore 트랜잭션 안에서 케이스를 다시 읽고 check_transition()으로 검사한 뒤 바꾸고,
    cases/{caseId}/history에 (이전 상태, 다음 상태, 실행자, 시각(UTC), 이유)를 남긴다.
    채민의 DB 함수가 나온 뒤 구현한다.
    """
    raise NotImplementedError


# ----- 내부 도우미 -----

def _valid_reading(reading, label: str) -> Optional[str]:
    from workflow.discrepancy import validate_reading  # 서로 import하므로 함수 안에서 불러온다

    if reading is None:
        return f"{label}을 입력해야 합니다."
    try:
        validate_reading(reading)
    except ValueError as exc:
        return f"{label}: {exc}"
    return None


def _rejection_reason(current: str, to_state: str) -> str:
    """전환표에 없는 전환을 막을 때의 이유 문구."""
    if current == RECEIVED and to_state in (FINAL_IN_PROGRESS, FINAL_DONE):
        return "예비 판독 없이 최종 판독을 진행할 수 없습니다."
    if current == FINAL_DONE or to_state in (NEEDS_REVIEW, NEEDS_CALLBACK):
        return "판정 결과에 따른 전환은 시스템만 수행합니다."
    if current == NEEDS_CALLBACK and to_state == CLOSED:
        return "재연락 결과를 기록해야 종료할 수 있습니다."
    return (
        f"'{STATE_LABELS[current]}'에서 '{STATE_LABELS[to_state]}'(으)로 바꿀 수 없습니다."
    )


# 역할 값이 core.auth와 어긋나지 않았는지 불러올 때 확인한다. (python -O에서도 빠지지 않도록 assert 대신 raise)
_unknown_roles = {r for roles, _, _ in _HUMAN_TRANSITIONS.values() for r in roles} - set(ROLES)
if _unknown_roles:
    raise RuntimeError(f"전환표에 core.auth.ROLES에 없는 역할이 있습니다: {_unknown_roles}")
