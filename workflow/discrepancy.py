"""불일치 탐지와 재연락 추적. 주인: 예찬

규칙 문서: docs/state_rules.md 5절(불일치 판정), 6절(재연락)

Firestore discrepancies 컬렉션 필드(개발 규칙 5번):
case_id, grade, fields, prelim, final, callback_status, callback_attempts, callback_result,
due_at, review_memo, resolved_by, resolved_at, created_at
판정할 때마다 문서를 새로 만든다(이전 판정은 지우지 않음). 케이스의 최신 판정은 created_at이 가장 늦은 문서다.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from core.auth import require_role
from workflow.state import (
    ABSENT,
    CALLBACK_DONE_RESULTS,
    CALLBACK_RESULT,
    FINDING,
    GRADE_MAJOR,
    GRADE_MINOR,
    PRESENT,
    SIDE,
    SIDE_NONE,
    SIZE,
    SUSPECTED,
)

# 재연락 기한: 중대 불일치 판정 후 24시간 (2026-11-30 확정, 보고서에 "교육용 가정"으로 명시)
CALLBACK_HOURS = 24

# callback_status 값
CALLBACK_PENDING = "pending"   # 재연락 필요 (중대)
CALLBACK_FINISHED = "done"     # 연락 완료 또는 재내원 예약
REVIEW_MEMO_MAX = 500

# 좌우 값을 "어느 쪽에 기흉이 있다고 봤는가"의 집합으로 바꾼다.
# 예: 좌 → 양쪽이면 {"left"} → {"left", "right"}, 최종에만 있는 "right"가 놓친 쪽이다.
_SIDE_SET = {
    "left": {"left"},
    "right": {"right"},
    "both": {"left", "right"},
}

# fields에 담는 순서
_FIELD_ORDER = ("finding", "side", "size")


def validate_reading(reading: dict) -> dict:
    """소견 입력을 검사하고 {"finding", "side", "size"}만 담은 dict로 돌려준다.

    소견별 입력 규칙(docs/state_rules.md 5절):
      없음(absent)      좌우 none만, 크기 입력하면 거절
      의심(suspected)   좌우 left/right/both 필수, 크기 입력하면 거절
      있음(present)     좌우 left/right/both 필수, 크기 small/large 필수

    memo 같은 다른 키는 검사하지 않고 결과에서 뺀다.
    잘못된 입력은 화면에 보여 줄 이유와 함께 ValueError로 거절한다.
    """
    if not isinstance(reading, dict):
        raise ValueError("소견은 {'finding', 'side', 'size'} 형태여야 합니다.")

    finding = reading.get("finding")
    if finding is None:
        raise ValueError("소견(있음/없음/의심)을 선택해야 합니다.")
    _check_value("finding", finding, FINDING)

    side = reading.get("side")
    size = reading.get("size")
    if side is not None:
        _check_value("side", side, SIDE)
    if size is not None:
        _check_value("size", size, SIZE)

    if finding == ABSENT:
        if side not in (None, SIDE_NONE):
            raise ValueError("기흉이 없으면 좌우를 선택할 수 없습니다.")
        if size is not None:
            raise ValueError("기흉이 없으면 크기를 선택할 수 없습니다.")
        return {"finding": ABSENT, "side": SIDE_NONE, "size": None}

    if finding == SUSPECTED:
        if side in (None, SIDE_NONE):
            raise ValueError("기흉이 의심되면 의심되는 쪽을 선택해야 합니다. '양쪽'은 양쪽 모두 의심될 때만 고르세요.")
        if size is not None:
            raise ValueError("의심 단계에서는 크기를 입력하지 않습니다.")
        return {"finding": SUSPECTED, "side": side, "size": None}

    # PRESENT
    if side in (None, SIDE_NONE):
        raise ValueError("기흉이 있으면 좌우를 선택해야 합니다.")
    if size is None:
        raise ValueError("기흉이 있으면 크기를 선택해야 합니다.")
    return {"finding": PRESENT, "side": side, "size": size}


def compare_readings(prelim: dict, final: dict) -> dict | None:
    """예비 소견과 최종 판독을 비교한다. (docs/state_rules.md 5절 판정표)

    일치하면 None, 다르면 {"grade": "major" | "minor", "fields": [다른 항목]}.

    한 줄 원칙: 기흉 자체를 놓쳤거나 다른 쪽을 봤으면 중대(major).
               이미 알아봤고 정도(확신·크기)만 다르거나, 더 심각하게 봤으면 경미(minor).
    여러 항목이 다르면 가장 높은 등급을 쓰고, 다른 항목은 모두 fields에 담는다.
    """
    p = validate_reading(prelim)
    f = validate_reading(final)

    grades: dict[str, str] = {}  # 다른 항목 → 그 항목의 등급

    # 1) 소견 유무 (판정표 1~4번)
    if p["finding"] != f["finding"]:
        if p["finding"] == ABSENT:
            grades["finding"] = GRADE_MAJOR      # 1번 없음→있음, 2번 없음→의심: 기흉을 놓침
        else:
            grades["finding"] = GRADE_MINOR      # 3번 의심→있음, 4번 과대 판정

    # 2) 좌우 (판정표 5~7번): 둘 다 기흉이 있거나 의심일 때만 비교한다.
    #    한쪽이 "없음"이면 좌우 차이는 이미 1)에서 판정됐다.
    if p["finding"] != ABSENT and f["finding"] != ABSENT and p["side"] != f["side"]:
        missed = _SIDE_SET[f["side"]] - _SIDE_SET[p["side"]]
        # 최종에만 있는 쪽이 있으면 그쪽을 놓친 것(5번 반대쪽, 6번 한쪽 놓침), 아니면 과대 판정(7번)
        grades["side"] = GRADE_MAJOR if missed else GRADE_MINOR

    # 3) 크기 (판정표 8번): 둘 다 "있음"일 때만 크기가 있다.
    if p["finding"] == PRESENT and f["finding"] == PRESENT and p["size"] != f["size"]:
        grades["size"] = GRADE_MINOR

    if not grades:
        return None                               # 9번 일치

    grade = GRADE_MAJOR if GRADE_MAJOR in grades.values() else GRADE_MINOR
    fields = [name for name in _FIELD_ORDER if name in grades]
    return {"grade": grade, "fields": fields}


def explain_differences(prelim: dict, final: dict) -> list[str]:
    """다른 항목마다 "왜 그 등급인지"를 한 줄로. compare_readings()와 같은 규칙으로 계산한다.

    검증 실험(12/4)에서 "다른 항목: 좌우"만 보고 '양쪽 → 좌'(넓게 봄, 경미)를 '다른 쪽을 봄'(중대)으로
    읽은 일이 있어서(PR #62 리뷰), 좌우·소견 차이의 방향을 글로 보여 준다.
    예: ["좌우: 예비가 더 넓게 봄 (경미)"], ["소견 유무: 기흉을 놓침 (중대)"]
    """
    p = validate_reading(prelim)
    f = validate_reading(final)
    out = []
    if p["finding"] != f["finding"]:
        if p["finding"] == ABSENT:
            out.append("소견 유무: 기흉을 놓침 (중대)")
        elif p["finding"] == SUSPECTED and f["finding"] == PRESENT:
            out.append("소견 유무: 의심했고 최종은 있음 (경미)")
        else:
            out.append("소견 유무: 예비가 더 심하게 봄 (경미)")
    if p["finding"] != ABSENT and f["finding"] != ABSENT and p["side"] != f["side"]:
        prelim_sides, final_sides = _SIDE_SET[p["side"]], _SIDE_SET[f["side"]]
        if not (prelim_sides & final_sides):
            out.append("좌우: 다른 쪽을 봄 (중대)")
        elif final_sides - prelim_sides:
            out.append("좌우: 한쪽을 놓침 (중대)")
        else:
            out.append("좌우: 예비가 더 넓게 봄 (경미)")
    if p["finding"] == PRESENT and f["finding"] == PRESENT and p["size"] != f["size"]:
        out.append("크기: 크기만 다름 (경미)")
    return out


def _check_value(name: str, value, allowed: tuple) -> None:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"허용되지 않은 값입니다: {name}={value!r} (가능한 값: {', '.join(allowed)})")


# ======================================================================
# 판정 기록과 재연락 (1단계: DB 없이 저장할 문서를 만드는 순수 함수)
# 2단계에서 core.cases.update_case_state()와 연결한다.
# ======================================================================

def callback_due_at(judged_at: dt.datetime) -> dt.datetime:
    """재연락 기한 = 중대 불일치 판정 시각 + CALLBACK_HOURS(24시간)."""
    _check_utc(judged_at)
    return judged_at + dt.timedelta(hours=CALLBACK_HOURS)


def build_discrepancy_doc(case_id: str, prelim: dict, final: dict, judged_at: dt.datetime) -> Optional[dict]:
    """예비·최종 소견을 비교해 판정 기록 문서를 만든다. 일치하면 None(저장할 불일치 없음).

    - 중대: 재연락 필요(callback_status="pending"), 기한 = 판정 + 24시간
    - 경미: 응급의 확인 메모가 필요(review_memo가 채워지면 해결)
    비교에 쓴 예비·최종 소견도 함께 남겨, 나중에 최종 판독이 수정돼도 이 판정의 근거를 다시 볼 수 있게 한다.
    """
    _check_utc(judged_at)
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("케이스 ID가 없습니다.")
    p, f = validate_reading(prelim), validate_reading(final)
    result = compare_readings(p, f)
    if result is None:
        return None

    major = result["grade"] == GRADE_MAJOR
    return {
        "case_id": case_id.strip(),
        "grade": result["grade"],
        "fields": result["fields"],
        "prelim": p,
        "final": f,
        "callback_status": CALLBACK_PENDING if major else None,
        "callback_attempts": [],
        "callback_result": None,
        "due_at": callback_due_at(judged_at) if major else None,
        "review_memo": None,
        "resolved_by": None,
        "resolved_at": None,
        "created_at": judged_at,
    }


def judgement_of(doc: Optional[dict]) -> Optional[dict]:
    """판정 기록 문서에서 판정 결과만 꺼낸다. {"grade", "fields"} 또는 None(일치·판정 전).

    최종 판독을 수정한 뒤 다시 판정할 때 rejudged_state(..., previous_result=이 값)으로 넘긴다.
    """
    if doc is None:
        return None
    return {"grade": doc["grade"], "fields": list(doc["fields"])}


def case_summary_fields(doc: Optional[dict]) -> dict:
    """케이스 문서에 요약 복사할 값 (docs/data_model.md 4절 ②).

    update_case_state(..., extra_fields=이 값)으로 상태 변경과 같은 트랜잭션에서 저장한다.
    """
    if doc is None:
        return {"discrepancy_grade": None, "callback_due_at": None}
    return {"discrepancy_grade": doc["grade"], "callback_due_at": doc.get("due_at")}


def record_callback(doc: dict, result: str, user: Optional[dict], now: dt.datetime, note: str = "") -> dict:
    """재연락 시도를 기록한 새 문서를 돌려준다. 원본 doc은 바꾸지 않는다. (docs/state_rules.md 6절)

    - 응급의만 기록한다.
    - 중대 불일치이고 아직 재연락 전(pending)일 때만 기록할 수 있다.
    - 모든 시도는 callback_attempts에 쌓인다 {result, note, by_uid, at}.
    - no_answer(부재): 시도만 쌓이고 상태는 그대로(pending). 다시 연락해야 한다.
    - reached(연락 완료)·revisit(재내원 예약): 재연락 완료(done). 케이스는 CALLBACK_DONE으로 넘긴다.
    """
    user = require_role("er", user=user)
    _check_utc(now)
    if doc.get("grade") != GRADE_MAJOR:
        raise ValueError("재연락은 중대 불일치에서만 기록합니다.")
    if doc.get("callback_status") != CALLBACK_PENDING:
        raise ValueError("이미 재연락이 완료된 판정입니다.")
    if result not in CALLBACK_RESULT:
        raise ValueError(f"재연락 결과가 올바르지 않습니다: {result!r} (가능한 값: {', '.join(CALLBACK_RESULT)})")
    note = _clean_text(note, "재연락 메모")

    attempt = {"result": result, "note": note, "by_uid": user["uid"], "at": now}
    new_doc = {**doc, "callback_attempts": [*doc.get("callback_attempts", []), attempt]}
    if result in CALLBACK_DONE_RESULTS:
        new_doc.update(
            callback_status=CALLBACK_FINISHED,
            callback_result=result,
            resolved_by=user["uid"],
            resolved_at=now,
        )
    return new_doc


CALLBACK_RESULT_LABELS = {"reached": "연락 완료", "no_answer": "부재", "revisit": "재내원 예약"}
NOT_REACHED = "아직 연락 안 됨"


def callback_progress(doc: Optional[dict]) -> str:
    """재연락 진행 상황 한 줄. 검증 실험(12/4)에서 '재연락 필요'인데 부재 기록이 있으면 '연락함'으로
    착각하는 일이 있어서(검토자 의견), 아직 연락이 안 됐다는 것을 문구로 분명히 보여 준다.

    예: "부재 2회 · 아직 연락 안 됨" / "연락 기록 없음 · 아직 연락 안 됨" / "연락 완료" / "재연락 대상 아님 (경미)"
    """
    if not doc:
        return "-"
    if doc.get("grade") != GRADE_MAJOR:
        return "재연락 대상 아님 (경미)"
    attempts = doc.get("callback_attempts") or []
    done = [a for a in attempts if a.get("result") in CALLBACK_DONE_RESULTS]
    if done:
        return CALLBACK_RESULT_LABELS.get(done[-1]["result"], done[-1]["result"])
    misses = sum(1 for a in attempts if a.get("result") == "no_answer")
    return f"부재 {misses}회 · {NOT_REACHED}" if misses else f"연락 기록 없음 · {NOT_REACHED}"


def record_review_memo(doc: dict, memo: str, user: Optional[dict], now: dt.datetime) -> dict:
    """경미 불일치에 응급의 확인 메모를 남긴 새 문서. 케이스는 NEEDS_REVIEW → CLOSED로 넘긴다."""
    user = require_role("er", user=user)
    _check_utc(now)
    if doc.get("grade") != GRADE_MINOR:
        raise ValueError("확인 메모는 경미 불일치에서만 남깁니다.")
    if doc.get("resolved_at") is not None:
        raise ValueError("이미 확인이 끝난 판정입니다.")
    memo = _clean_text(memo, "확인 메모")
    if not memo:
        raise ValueError("확인 메모를 작성해야 종료할 수 있습니다.")
    return {**doc, "review_memo": memo, "resolved_by": user["uid"], "resolved_at": now}


def is_overdue(doc: dict, now: dt.datetime) -> bool:
    """재연락 기한이 지났는데 아직 재연락 전인지. (관리자 화면의 기한 초과 목록용)"""
    _check_utc(now)
    due = doc.get("due_at")
    return doc.get("callback_status") == CALLBACK_PENDING and due is not None and due < now


def _clean_text(text, label: str) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        raise ValueError(f"{label}는 글자로 입력해야 합니다.")
    text = text.strip()
    if len(text) > REVIEW_MEMO_MAX:
        raise ValueError(f"{label}는 {REVIEW_MEMO_MAX}자 이내로 입력하세요.")
    return text


def _check_utc(value) -> None:
    if not isinstance(value, dt.datetime) or value.tzinfo is None:
        raise ValueError("시각은 시간대 정보가 있는 datetime(UTC)이어야 합니다.")
