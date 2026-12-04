"""판정 기록·재연락 테스트. 기준: docs/state_rules.md 6절(재연락), 2026-11-30 확정(기한 24시간)"""
import datetime as dt

import pytest

from workflow.discrepancy import (
    CALLBACK_FINISHED,
    CALLBACK_HOURS,
    CALLBACK_PENDING,
    build_discrepancy_doc,
    callback_due_at,
    callback_progress,
    case_summary_fields,
    is_overdue,
    judgement_of,
    record_callback,
    record_review_memo,
)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 11, 30, 17, 0, tzinfo=UTC)

ER = {"uid": "er-1", "role": "er"}
ER2 = {"uid": "er-2", "role": "er"}
RAD = {"uid": "rad-1", "role": "radiologist"}
ADMIN = {"uid": "admin-1", "role": "admin"}

ABSENT = {"finding": "absent"}
LEFT_SMALL = {"finding": "present", "side": "left", "size": "small"}
LEFT_LARGE = {"finding": "present", "side": "left", "size": "large"}


def major():
    return build_discrepancy_doc("C-0001", ABSENT, LEFT_SMALL, T0)


def minor():
    return build_discrepancy_doc("C-0001", LEFT_SMALL, LEFT_LARGE, T0)


# ----- 판정 기록 -----

def test_callback_deadline_is_24_hours():
    assert CALLBACK_HOURS == 24
    assert callback_due_at(T0) == dt.datetime(2026, 12, 1, 17, 0, tzinfo=UTC)


def test_major_doc_needs_callback():
    doc = major()
    assert doc == {
        "case_id": "C-0001",
        "grade": "major",
        "fields": ["finding"],
        "prelim": {"finding": "absent", "side": "none", "size": None},
        "final": {"finding": "present", "side": "left", "size": "small"},
        "callback_status": CALLBACK_PENDING,
        "callback_attempts": [],
        "callback_result": None,
        "due_at": T0 + dt.timedelta(hours=24),
        "review_memo": None,
        "resolved_by": None,
        "resolved_at": None,
        "created_at": T0,
    }


def test_minor_doc_has_no_callback():
    doc = minor()
    assert (doc["grade"], doc["fields"]) == ("minor", ["size"])
    assert doc["callback_status"] is None and doc["due_at"] is None


def test_match_has_no_doc():
    assert build_discrepancy_doc("C-0001", LEFT_SMALL, dict(LEFT_SMALL), T0) is None


def test_judgement_and_case_summary():
    doc = major()
    assert judgement_of(doc) == {"grade": "major", "fields": ["finding"]}
    assert judgement_of(None) is None
    assert case_summary_fields(doc) == {"discrepancy_grade": "major", "callback_due_at": T0 + dt.timedelta(hours=24)}
    assert case_summary_fields(minor()) == {"discrepancy_grade": "minor", "callback_due_at": None}
    assert case_summary_fields(None) == {"discrepancy_grade": None, "callback_due_at": None}


def test_bad_judgement_input_is_rejected():
    with pytest.raises(ValueError, match="크기를 선택해야"):
        build_discrepancy_doc("C-0001", ABSENT, {"finding": "present", "side": "left"}, T0)
    with pytest.raises(ValueError, match="시간대"):
        build_discrepancy_doc("C-0001", ABSENT, LEFT_SMALL, dt.datetime(2026, 11, 30))
    with pytest.raises(ValueError, match="케이스 ID"):
        build_discrepancy_doc("", ABSENT, LEFT_SMALL, T0)


# ----- 재연락 -----

def test_no_answer_only_adds_attempt():
    doc = record_callback(major(), "no_answer", ER, T0 + dt.timedelta(hours=1), note="2회 통화 안 됨")
    assert doc["callback_status"] == CALLBACK_PENDING and doc["callback_result"] is None
    assert doc["callback_attempts"] == [
        {"result": "no_answer", "note": "2회 통화 안 됨", "by_uid": "er-1", "at": T0 + dt.timedelta(hours=1)}
    ]
    assert doc["resolved_at"] is None


@pytest.mark.parametrize("result", ["reached", "revisit"])
def test_reached_or_revisit_finishes_callback(result):
    original = major()
    first = record_callback(original, "no_answer", ER, T0 + dt.timedelta(hours=1))
    done = record_callback(first, result, ER2, T0 + dt.timedelta(hours=3))
    assert done["callback_status"] == CALLBACK_FINISHED and done["callback_result"] == result
    assert (done["resolved_by"], done["resolved_at"]) == ("er-2", T0 + dt.timedelta(hours=3))
    assert [a["result"] for a in done["callback_attempts"]] == ["no_answer", result]
    assert original["callback_attempts"] == []          # 원본은 그대로


def test_callback_after_done_is_rejected():
    done = record_callback(major(), "reached", ER, T0)
    with pytest.raises(ValueError, match="이미 재연락이 완료"):
        record_callback(done, "reached", ER, T0)       # 두 번 누름


@pytest.mark.parametrize(
    "doc_maker, result, user, error, message",
    [
        (minor, "reached", ER, ValueError, "중대 불일치에서만"),
        (major, "called", ER, ValueError, "재연락 결과가 올바르지 않습니다"),
        (major, "reached", RAD, PermissionError, "권한이 없습니다"),
        (major, "reached", ADMIN, PermissionError, "권한이 없습니다"),
    ],
)
def test_bad_callback_is_rejected(doc_maker, result, user, error, message):
    with pytest.raises(error, match=message):
        record_callback(doc_maker(), result, user, T0)


# ----- 경미 불일치 확인 메모 -----

def test_review_memo_resolves_minor():
    doc = record_review_memo(minor(), "  크기 차이 확인, 추가 조치 불필요  ", ER, T0)
    assert doc["review_memo"] == "크기 차이 확인, 추가 조치 불필요"
    assert (doc["resolved_by"], doc["resolved_at"]) == ("er-1", T0)


@pytest.mark.parametrize(
    "doc_maker, memo, user, error, message",
    [
        (minor, "   ", ER, ValueError, "확인 메모를 작성해야"),
        (major, "확인", ER, ValueError, "경미 불일치에서만"),
        (minor, "확인", RAD, PermissionError, "권한이 없습니다"),
    ],
)
def test_bad_review_memo_is_rejected(doc_maker, memo, user, error, message):
    with pytest.raises(error, match=message):
        record_review_memo(doc_maker(), memo, user, T0)


def test_review_memo_twice_is_rejected():
    done = record_review_memo(minor(), "확인", ER, T0)
    with pytest.raises(ValueError, match="이미 확인이 끝난"):
        record_review_memo(done, "다시", ER, T0)


# ----- 기한 초과 -----

def test_overdue():
    doc = major()
    assert not is_overdue(doc, T0 + dt.timedelta(hours=23, minutes=59))
    assert is_overdue(doc, T0 + dt.timedelta(hours=24, minutes=1))
    done = record_callback(doc, "reached", ER, T0 + dt.timedelta(hours=1))
    assert not is_overdue(done, T0 + dt.timedelta(days=3))      # 완료됐으면 기한이 지나도 초과 아님
    assert not is_overdue(minor(), T0 + dt.timedelta(days=3))   # 경미는 기한 없음


# ----- 재연락 진행 문구 (검증 실험 12/4: 부재를 '연락함'으로 착각) -----

def test_callback_progress_text():
    later = T0 + dt.timedelta(hours=1)
    assert callback_progress(major()) == "연락 기록 없음 · 아직 연락 안 됨"
    once = record_callback(major(), "no_answer", ER, later)
    assert callback_progress(once) == "부재 1회 · 아직 연락 안 됨"
    twice = record_callback(once, "no_answer", ER, later)
    assert callback_progress(twice) == "부재 2회 · 아직 연락 안 됨"
    assert callback_progress(record_callback(twice, "revisit", ER, later)) == "재내원 예약"
    assert callback_progress(record_callback(major(), "reached", ER, later)) == "연락 완료"
    assert callback_progress(minor()) == "재연락 대상 아님 (경미)"
    assert callback_progress(None) == "-"
