"""판독 업무 동작: 소견 저장, 판정 반영, 재연락·확인 메모, 종료. 주인: 예찬 (#13 2단계)

화면(pages/3_Reading.py, pages/4_Admin.py)은 이 파일의 함수만 부른다.
- 규칙 검사: workflow/state.py (check_transition, check_final_edit, rejudged_state)
- 저장할 문서: workflow/readings.py, workflow/discrepancy.py (1단계 순수 함수)
- 상태 변경: core/cases.py의 update_case_state() (expected_state로 중복 클릭 방지, check 필수)

저장 위치 (docs/data_model.md 3절에 추가 예정)
- readings/{case_id}_prelim, readings/{case_id}_final  케이스마다 하나씩. ID가 정해져 있어 같은 요청을 다시 보내도 덮어쓴다
- discrepancies/{자동 ID}                                판정할 때마다 새 문서. 케이스의 latest_discrepancy_id가 최신 판정
  (where + order_by 복합 색인 없이 찾기 위해. PR #24 리뷰)

저장 순서와 실패 처리 (안내문 3쪽 "저장 실패 시 결과 파일과 기록이 어긋나는 상황")
1. 저장 전에 규칙을 먼저 검사한다 → 막히면 아무것도 쓰지 않는다
2. 소견·판정 문서를 쓴다 (ID가 정해져 있거나 최신 ID를 케이스에 연결하므로 다시 해도 안전)
3. 케이스 상태를 바꾼다 (update_case_state, 트랜잭션 안에서 규칙을 한 번 더 검사)
→ 3이 실패하면 상태는 그대로이고 소견은 "임시 저장"으로 남는다. 같은 버튼을 다시 누르면 이어서 진행된다.
→ 최종 판독 완료 뒤 판정 반영(시스템 전환)이 실패해 FINAL_DONE에 머물면 apply_pending_judgement()가 다시 반영한다.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from core import cases as C
from workflow.discrepancy import (
    build_discrepancy_doc,
    case_summary_fields,
    is_overdue,
    judgement_of,
    record_callback,
    record_review_memo,
)
from workflow.readings import (
    FINAL,
    PRELIM,
    build_reading_doc,
    previous_reading_of,
    reading_of,
    revise_reading_doc,
)
from workflow.state import (
    CALLBACK_DONE,
    CALLBACK_DONE_RESULTS,
    CLOSED,
    FINAL_DONE,
    FINAL_IN_PROGRESS,
    GRADE_MAJOR,
    NEEDS_CALLBACK,
    NEEDS_REVIEW,
    PRELIM_DONE,
    RECEIVED,
    STATE_LABELS,
    check_final_edit,
    check_transition,
    judged_state,
    rejudged_state,
)

READINGS = "readings"
DISCREPANCIES = "discrepancies"

_GRADE_TEXT = {None: "일치", "major": "중대 불일치", "minor": "경미 불일치"}


# ======================================================================
# 읽기
# ======================================================================

def reading_id(case_id: str, kind: str) -> str:
    return f"{case_id}_{kind}"


def get_reading(db, case_id: str, kind: str) -> Optional[dict]:
    """케이스의 예비(PRELIM) 또는 최종(FINAL) 소견 문서. 없으면 None."""
    snap = db.collection(READINGS).document(reading_id(case_id, kind)).get()
    return snap.to_dict() if snap.exists else None


def get_latest_discrepancy(db, case: dict) -> Optional[dict]:
    """케이스의 최신 판정 기록 문서(문서 ID 포함). 판정 전이거나 일치면 None."""
    doc_id = case.get("latest_discrepancy_id")
    if not doc_id:
        return None
    snap = db.collection(DISCREPANCIES).document(doc_id).get()
    if not snap.exists:
        return None
    return {**snap.to_dict(), "discrepancy_id": doc_id}


# ======================================================================
# 예비 소견 (응급의)
# ======================================================================

def save_prelim(db, user: dict, case_id: str, expected_state: str, reading: dict, memo: str = "",
                ai_check: Optional[dict] = None) -> dict:
    """예비 소견 저장. 바뀐(또는 그대로인) 케이스 문서를 돌려준다.

    ai_check  workflow.ai_check.ai_check_record()가 만든 AI 확인 기록. 있으면 예비 판독 기록에 함께 남긴다
              (가장 최근 저장 때의 확인 결과). AI는 참고용이라 저장 여부에는 영향이 없다.

    - 접수(RECEIVED): 새로 저장하고 예비 판독 완료(PRELIM_DONE)로 넘긴다.
    - 예비 판독 완료(PRELIM_DONE): 최종 판독 시작 전까지는 수정할 수 있다(이력 남음). 상태는 그대로.
    - 그 뒤 상태에서는 예비 소견이 잠긴다(docs/state_rules.md 1절).
    """
    case = C.get_case(db, case_id)
    C.check_expected_state(case_id, case.get("state"), expected_state)
    now = C.now_utc()
    existing = get_reading(db, case_id, PRELIM)

    if expected_state == RECEIVED:
        payload = {"prelim": reading}
        reason = check_transition(case, PRELIM_DONE, user, payload)
        if reason:
            raise C.TransitionError(reason)
        if existing is None:
            doc = build_reading_doc(case_id, PRELIM, reading, user, now, memo)
        else:  # 전에 상태 변경만 실패해 임시 저장된 소견이 있으면 이어서 수정
            doc = _revise_or_keep(existing, reading, user, now, memo)
        _put_reading(db, case_id, PRELIM, _with_ai_check(doc, ai_check))
        return C.update_case_state(
            db, case_id, RECEIVED, PRELIM_DONE, user["uid"], "예비 판독 완료",
            check=lambda c: check_transition(c, PRELIM_DONE, user, payload),
        )

    if expected_state == PRELIM_DONE:
        if existing is None:
            raise C.NotFoundError("예비 소견 기록이 없습니다. 관리자에게 알려주세요.")
        doc = revise_reading_doc(existing, reading, user, now, memo)   # 응급의만, 바뀐 내용이 없으면 거절
        _put_reading(db, case_id, PRELIM, _with_ai_check(doc, ai_check))
        return case

    raise C.TransitionError(
        f"'{STATE_LABELS.get(expected_state, expected_state)}' 상태에서는 예비 소견을 수정할 수 없습니다. "
        "최종 판독이 시작되면 예비 소견은 잠깁니다."
    )


# ======================================================================
# 최종 판독 (판독의)
# ======================================================================

def start_final(db, user: dict, case_id: str) -> dict:
    """판독 시작: 예비 판독 완료 → 최종 판독 중. 배정된 판독의만."""
    return C.update_case_state(
        db, case_id, PRELIM_DONE, FINAL_IN_PROGRESS, user["uid"], "최종 판독 시작",
        check=lambda c: check_transition(c, FINAL_IN_PROGRESS, user),
    )


def save_final(db, user: dict, case_id: str, reading: dict, memo: str = "") -> dict:
    """최종 판독 저장: 최종 판독 중 → 최종 판독 완료 → (시스템) 판정 결과 상태. 판정 후 케이스 문서를 돌려준다."""
    case = C.get_case(db, case_id)
    C.check_expected_state(case_id, case.get("state"), FINAL_IN_PROGRESS)
    payload = {"final": reading}
    reason = check_transition(case, FINAL_DONE, user, payload)
    if reason:
        raise C.TransitionError(reason)

    now = C.now_utc()
    existing = get_reading(db, case_id, FINAL)
    doc = build_reading_doc(case_id, FINAL, reading, user, now, memo) if existing is None \
        else _revise_or_keep(existing, reading, user, now, memo)
    _put_reading(db, case_id, FINAL, doc)

    C.update_case_state(
        db, case_id, FINAL_IN_PROGRESS, FINAL_DONE, user["uid"], "최종 판독 완료",
        check=lambda c: check_transition(c, FINAL_DONE, user, payload),
    )
    return apply_pending_judgement(db, case_id)


def apply_pending_judgement(db, case_id: str) -> dict:
    """최종 판독 완료(FINAL_DONE) 케이스에 판정 결과를 반영한다. (시스템 전환, by_uid=None)

    save_final()에서 바로 부르고, 중간에 실패해 FINAL_DONE에 머문 케이스는 화면에서 다시 부른다.
    소견은 DB에 저장된 값으로 다시 판정하므로 여러 번 불러도 결과가 같다.
    """
    case = C.get_case(db, case_id)
    if case.get("state") != FINAL_DONE:
        return case
    prelim, final = get_reading(db, case_id, PRELIM), get_reading(db, case_id, FINAL)
    if prelim is None or final is None:
        raise C.NotFoundError("예비 소견 또는 최종 판독 기록이 없어 판정할 수 없습니다. 관리자에게 알려주세요.")

    now = C.now_utc()
    disc = build_discrepancy_doc(case_id, reading_of(prelim), reading_of(final), now)
    disc_id = _put_discrepancy(db, disc)
    new_state = judged_state(disc["grade"] if disc else None)
    return C.update_case_state(
        db, case_id, FINAL_DONE, new_state, None, f"판정: {_GRADE_TEXT[disc['grade'] if disc else None]}",
        extra_fields={**case_summary_fields(disc), "latest_discrepancy_id": disc_id},
    )


def update_final(db, user: dict, case_id: str, expected_state: str, reading: dict, memo: Optional[str] = None) -> dict:
    """완료된 케이스의 최종 판독 수정 → 다시 판정. (docs/state_rules.md 2절, 11/30 확정 규칙)

    - 배정된 판독의 본인만 (check_final_edit)
    - 이전 버전은 revisions에 남는다
    - 다시 연지(새 불일치·수정 전후 최종 판독의 중대 차이), 유지할지는 rejudged_state()가 정한다
    """
    case = C.get_case(db, case_id)
    C.check_expected_state(case_id, case.get("state"), expected_state)
    reason = check_final_edit(case, user)
    if reason:
        raise C.TransitionError(reason)

    prelim, final = get_reading(db, case_id, PRELIM), get_reading(db, case_id, FINAL)
    if prelim is None or final is None:
        raise C.NotFoundError("예비 소견 또는 최종 판독 기록이 없습니다. 관리자에게 알려주세요.")

    now = C.now_utc()
    revised = revise_reading_doc(final, reading, user, now, memo)   # 바뀐 내용이 없으면 ValueError
    previous_doc = get_latest_discrepancy(db, case)
    new_disc = build_discrepancy_doc(case_id, reading_of(prelim), reading_of(revised), now)
    new_state = rejudged_state(
        expected_state, judgement_of(new_disc), judgement_of(previous_doc),
        previous_final=previous_reading_of(revised), new_final=reading_of(revised),
    )

    _put_reading(db, case_id, FINAL, revised)
    # 새 판정을 기록하는 경우: 상태가 새 판정을 따를 때(처리 중이거나 다시 열림), 또는 이제 일치가 됐을 때.
    # 이미 처리가 끝났고 새 불일치가 아니면(예: 크기만 수정) 이전 판정 기록(재연락 완료 등)을 그대로 둔다.
    follows = new_state != expected_state or expected_state not in (CALLBACK_DONE, CLOSED) or new_disc is None
    extra = {}
    if follows:
        disc_id = _put_discrepancy(db, new_disc)
        extra = {**case_summary_fields(new_disc), "latest_discrepancy_id": disc_id}
    text = _GRADE_TEXT[new_disc["grade"] if new_disc else None]
    why = "재판정" if follows else "판정 유지(새 불일치 아님)"
    return C.update_case_state(
        db, case_id, expected_state, new_state, user["uid"], f"최종 판독 수정 → {why}: {text}",
        check=lambda c: check_final_edit(c, user), extra_fields=extra or None,
    )


# ======================================================================
# 재연락·확인 메모 (응급의), 종료 확인 (관리자)
# ======================================================================

def save_callback(db, user: dict, case_id: str, result: str, note: str = "") -> dict:
    """재연락 기록. 부재(no_answer)는 시도만 남고, 연락 완료·재내원 예약이면 재연락 완료(CALLBACK_DONE)로 넘긴다."""
    case = C.get_case(db, case_id)
    C.check_expected_state(case_id, case.get("state"), NEEDS_CALLBACK)
    disc_id = case.get("latest_discrepancy_id")
    if not disc_id:
        raise C.NotFoundError("판정 기록이 없습니다. 관리자에게 알려주세요.")
    ref = db.collection(DISCREPANCIES).document(disc_id)

    def work(tx):
        # 트랜잭션 안에서 다시 읽고 붙인다 → 두 사람이 동시에 기록해도 한 명 기록이 사라지지 않음 (PR #24 리뷰)
        snap = ref.get(transaction=tx)
        if not snap.exists:
            raise C.NotFoundError("판정 기록이 없습니다. 관리자에게 알려주세요.")
        current = snap.to_dict()
        if current.get("callback_result") in CALLBACK_DONE_RESULTS:
            return current          # 이미 완료 기록됨(상태 변경만 실패했던 경우) → 상태만 이어서 반영
        updated = record_callback(current, result, user, C.now_utc(), note)
        tx.set(ref, updated)
        return updated

    updated = C.run_in_transaction(db, work)
    if updated.get("callback_result") not in CALLBACK_DONE_RESULTS:
        return case                 # 부재: 상태 그대로
    payload = {"callback_result": updated["callback_result"]}
    return C.update_case_state(
        db, case_id, NEEDS_CALLBACK, CALLBACK_DONE, user["uid"], f"재연락 완료({updated['callback_result']})",
        check=lambda c: check_transition(c, CALLBACK_DONE, user, payload),
    )


def save_review_memo(db, user: dict, case_id: str, memo: str) -> dict:
    """경미 불일치 확인 메모 → 종료(CLOSED)."""
    case = C.get_case(db, case_id)
    C.check_expected_state(case_id, case.get("state"), NEEDS_REVIEW)
    payload = {"memo": memo}
    reason = check_transition(case, CLOSED, user, payload)
    if reason:
        raise C.TransitionError(reason)
    disc_id = case.get("latest_discrepancy_id")
    if not disc_id:
        raise C.NotFoundError("판정 기록이 없습니다. 관리자에게 알려주세요.")
    ref = db.collection(DISCREPANCIES).document(disc_id)

    def work(tx):
        snap = ref.get(transaction=tx)
        if not snap.exists:
            raise C.NotFoundError("판정 기록이 없습니다. 관리자에게 알려주세요.")
        current = snap.to_dict()
        if current.get("resolved_at") is not None:
            return current
        updated = record_review_memo(current, memo, user, C.now_utc())
        tx.set(ref, updated)
        return updated

    C.run_in_transaction(db, work)
    return C.update_case_state(
        db, case_id, NEEDS_REVIEW, CLOSED, user["uid"], "경미 불일치 확인",
        check=lambda c: check_transition(c, CLOSED, user, payload),
    )


def close_case(db, user: dict, case_id: str) -> dict:
    """재연락 완료 케이스 종료 확인(관리자)."""
    return C.update_case_state(
        db, case_id, CALLBACK_DONE, CLOSED, user["uid"], "종료 확인",
        check=lambda c: check_transition(c, CLOSED, user),
    )


# ======================================================================
# 목록 (관리자 화면)
# ======================================================================

def callback_board(cases: list[dict], now: dt.datetime) -> list[dict]:
    """재연락 필요 케이스를 기한 순으로. 기한이 지난 케이스는 overdue=True."""
    rows = []
    for c in cases:
        if c.get("state") != NEEDS_CALLBACK:
            continue
        due = c.get("callback_due_at")
        rows.append({**c, "overdue": due is not None and due < now})
    return sorted(rows, key=lambda c: (c.get("callback_due_at") is None, c.get("callback_due_at") or now))


def discrepancy_counts(cases: list[dict], now: dt.datetime) -> dict:
    """관리자 현황 숫자."""
    board = callback_board(cases, now)
    return {
        "major": sum(1 for c in cases if c.get("discrepancy_grade") == GRADE_MAJOR),
        "minor": sum(1 for c in cases if c.get("discrepancy_grade") == "minor"),
        "needs_callback": len(board),
        "overdue": sum(1 for c in board if c["overdue"]),
        "needs_review": sum(1 for c in cases if c.get("state") == NEEDS_REVIEW),
        "callback_done": sum(1 for c in cases if c.get("state") == CALLBACK_DONE),
    }


# ----- 내부 -----

def _put_reading(db, case_id: str, kind: str, doc: dict) -> None:
    db.collection(READINGS).document(reading_id(case_id, kind)).set(doc)


def _put_discrepancy(db, doc: Optional[dict]) -> Optional[str]:
    if doc is None:
        return None
    ref = db.collection(DISCREPANCIES).document()
    ref.set(doc)
    return ref.id


def _with_ai_check(doc: dict, ai_check: Optional[dict]) -> dict:
    """AI 확인 기록이 있으면 붙인다. 없으면(AI를 돌리지 않음) 이전 기록을 그대로 둔다."""
    return doc if ai_check is None else {**doc, "ai_check": dict(ai_check)}


def _revise_or_keep(existing: dict, reading: dict, user: dict, now: dt.datetime, memo: str) -> dict:
    """임시 저장된 소견을 다시 보낼 때: 바뀌었으면 수정 이력을 남기고, 같으면 그대로 쓴다."""
    try:
        return revise_reading_doc(existing, reading, user, now, memo)
    except ValueError as exc:
        if "바뀐 내용이 없습니다" in str(exc):
            return existing
        raise


__all__ = [
    "apply_pending_judgement", "callback_board", "close_case", "discrepancy_counts", "get_latest_discrepancy",
    "get_reading", "is_overdue", "save_callback", "save_final", "save_prelim", "save_review_memo",
    "start_final", "update_final",
]
