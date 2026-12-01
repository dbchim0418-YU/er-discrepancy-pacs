"""소견 기록 문서 테스트. 기준: docs/state_rules.md 1절(기록은 지우지 않는다), 4절(권한), 5절(입력 규칙)"""
import datetime as dt

import pytest

from workflow.readings import (
    FINAL,
    PRELIM,
    build_reading_doc,
    previous_reading_of,
    reading_of,
    revise_reading_doc,
)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 11, 30, 17, 0, tzinfo=UTC)
T1 = T0 + dt.timedelta(hours=1)
T2 = T0 + dt.timedelta(hours=2)

ER = {"uid": "er-1", "role": "er"}
RAD = {"uid": "rad-1", "role": "radiologist"}
RAD2 = {"uid": "rad-2", "role": "radiologist"}
ADMIN = {"uid": "admin-1", "role": "admin"}

ABSENT = {"finding": "absent"}
LEFT_SMALL = {"finding": "present", "side": "left", "size": "small"}
LEFT_LARGE = {"finding": "present", "side": "left", "size": "large"}
RIGHT_SMALL = {"finding": "present", "side": "right", "size": "small"}


def final_doc():
    return build_reading_doc("C-0001", FINAL, LEFT_SMALL, RAD, T0, memo="좌측 첨부 작은 기흉")


# ----- 새 소견 -----

def test_prelim_doc_has_all_fields():
    doc = build_reading_doc(" C-0001 ", PRELIM, ABSENT, ER, T0, memo="  이상 없음  ")
    assert doc == {
        "case_id": "C-0001",
        "kind": "prelim",
        "finding": "absent",
        "side": "none",
        "size": None,
        "memo": "이상 없음",
        "author_uid": "er-1",
        "created_at": T0,
        "updated_by": "er-1",
        "updated_at": T0,
        "revisions": [],
    }


@pytest.mark.parametrize(
    "kind, user",
    [(PRELIM, RAD), (PRELIM, ADMIN), (FINAL, ER), (FINAL, ADMIN)],
)
def test_wrong_role_cannot_write(kind, user):
    # 예비 소견은 응급의만, 최종 판독은 판독의만
    with pytest.raises(PermissionError, match="권한이 없습니다"):
        build_reading_doc("C-0001", kind, LEFT_SMALL, user, T0)


def test_not_logged_in_cannot_write():
    with pytest.raises(PermissionError, match="로그인"):
        build_reading_doc("C-0001", PRELIM, ABSENT, None, T0)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"kind": "draft"}, "소견 종류"),
        ({"case_id": ""}, "케이스 ID"),
        ({"reading": {"finding": "present", "side": "left"}}, "크기를 선택해야"),
        ({"memo": "가" * 501}, "500자"),
        ({"memo": 3}, "글자로"),
        ({"now": dt.datetime(2026, 11, 30, 17, 0)}, "시간대"),
    ],
)
def test_bad_input_is_rejected(kwargs, message):
    args = {"case_id": "C-0001", "kind": PRELIM, "reading": LEFT_SMALL, "user": ER, "now": T0, **kwargs}
    with pytest.raises(ValueError, match=message):
        build_reading_doc(**args)


# ----- 수정 이력 -----

def test_revision_keeps_previous_version():
    doc = final_doc()
    revised = revise_reading_doc(doc, LEFT_LARGE, RAD, T1, memo="크기 재측정")

    assert reading_of(revised) == {"finding": "present", "side": "left", "size": "large"}
    assert revised["memo"] == "크기 재측정"
    assert (revised["updated_by"], revised["updated_at"]) == ("rad-1", T1)
    assert (revised["author_uid"], revised["created_at"]) == ("rad-1", T0)   # 처음 작성 정보는 그대로
    assert revised["revisions"] == [
        {"finding": "present", "side": "left", "size": "small", "memo": "좌측 첨부 작은 기흉", "by_uid": "rad-1", "at": T0}
    ]
    assert doc["revisions"] == [] and doc["size"] == "small"                # 원본은 그대로


def test_revisions_pile_up_in_order():
    doc = revise_reading_doc(final_doc(), LEFT_LARGE, RAD, T1)
    doc = revise_reading_doc(doc, RIGHT_SMALL, RAD2, T2)
    assert [r["size"] for r in doc["revisions"]] == ["small", "large"]
    assert [(r["by_uid"], r["at"]) for r in doc["revisions"]] == [("rad-1", T0), ("rad-1", T1)]
    assert (doc["updated_by"], doc["side"]) == ("rad-2", "right")


def test_memo_none_keeps_memo():
    revised = revise_reading_doc(final_doc(), LEFT_LARGE, RAD, T1)
    assert revised["memo"] == "좌측 첨부 작은 기흉"


def test_memo_only_change_is_a_revision():
    revised = revise_reading_doc(final_doc(), LEFT_SMALL, RAD, T1, memo="메모만 보완")
    assert revised["memo"] == "메모만 보완" and len(revised["revisions"]) == 1


def test_no_change_is_rejected():
    # 같은 요청이 두 번 들어와 이력이 중복으로 쌓이는 것을 막는다 (안내문 9쪽)
    with pytest.raises(ValueError, match="바뀐 내용이 없습니다"):
        revise_reading_doc(final_doc(), dict(LEFT_SMALL), RAD, T1)


def test_revision_checks_role_and_input():
    with pytest.raises(PermissionError):
        revise_reading_doc(final_doc(), LEFT_LARGE, ER, T1)
    with pytest.raises(ValueError, match="의심되는 쪽"):
        revise_reading_doc(final_doc(), {"finding": "suspected"}, RAD, T1)


def test_previous_reading_for_rejudge():
    doc = final_doc()
    assert previous_reading_of(doc) is None
    revised = revise_reading_doc(doc, RIGHT_SMALL, RAD, T1)
    # rejudged_state(..., previous_final=, new_final=)에 넘길 값
    assert previous_reading_of(revised) == LEFT_SMALL
    assert reading_of(revised) == RIGHT_SMALL
