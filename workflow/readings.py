"""예비·최종 판독 기록. 주인: 예찬

Firestore readings 컬렉션 필드(개발 규칙 5번, docs/data_model.md 공통 규칙):
case_id, kind(prelim/final), finding, side, size, memo,
author_uid, created_at, updated_by, updated_at, revisions
권한: 예비 소견은 er, 최종 판독은 radiologist (core.auth.require_role 사용)

이 파일의 1단계(이번)는 DB 없이 저장할 문서를 만드는 순수 함수다.
2단계에서 core.cases.update_case_state()와 연결해 save_prelim(), save_final(), update_final()을 만든다.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from core.auth import require_role
from workflow.discrepancy import validate_reading

PRELIM = "prelim"   # 예비 소견 (응급의)
FINAL = "final"     # 최종 판독 (판독의)
KINDS = (PRELIM, FINAL)

_KIND_ROLE = {PRELIM: "er", FINAL: "radiologist"}
_KIND_LABEL = {PRELIM: "예비 소견", FINAL: "최종 판독"}

MEMO_MAX = 500


def build_reading_doc(
    case_id: str,
    kind: str,
    reading: dict,
    user: Optional[dict],
    now: dt.datetime,
    memo: str = "",
) -> dict:
    """새 소견 문서를 만든다. 권한·입력을 검사하고 저장할 값으로 정리한다.

    kind    PRELIM(응급의만) 또는 FINAL(판독의만)
    reading {"finding", "side", "size"} (docs/state_rules.md 5절 입력 규칙으로 검사)
    now     UTC 시각 (시간대 정보 필수)
    """
    kind = _check_kind(kind)
    user = require_role(_KIND_ROLE[kind], user=user)
    _check_utc(now)
    cleaned = validate_reading(reading)
    return {
        "case_id": _check_case_id(case_id),
        "kind": kind,
        **cleaned,
        "memo": _clean_memo(memo),
        "author_uid": user["uid"],
        "created_at": now,
        "updated_by": user["uid"],
        "updated_at": now,
        "revisions": [],
    }


def revise_reading_doc(
    doc: dict,
    new_reading: dict,
    user: Optional[dict],
    now: dt.datetime,
    memo: Optional[str] = None,
) -> dict:
    """소견을 수정한 새 문서를 돌려준다. 이전 값은 지우지 않고 revisions에 남긴다. (docs/state_rules.md 1절)

    revisions의 한 줄 = 바뀌기 전 버전 그대로: {finding, side, size, memo, by_uid, at}
    (by_uid·at은 그 버전을 쓴 사람과 시각)

    - 원래 작성한 역할만 수정할 수 있다 (예비 → 응급의, 최종 → 판독의).
      누가·어느 상태에서 수정할 수 있는지(배정된 판독의, 판독 시작 전 등)는 상태 규칙에서 따로 검사한다.
    - memo=None이면 메모는 그대로 둔다.
    - 소견과 메모가 모두 같으면 거절한다. (같은 요청이 두 번 들어와 이력이 중복되는 것을 막는다)
    원본 doc은 바꾸지 않는다.
    """
    kind = _check_kind(doc.get("kind"))
    user = require_role(_KIND_ROLE[kind], user=user)
    _check_utc(now)
    cleaned = validate_reading(new_reading)
    new_memo = doc.get("memo", "") if memo is None else _clean_memo(memo)

    if reading_of(doc) == cleaned and doc.get("memo", "") == new_memo:
        raise ValueError(f"{_KIND_LABEL[kind]}에 바뀐 내용이 없습니다.")

    previous_version = {
        **reading_of(doc),
        "memo": doc.get("memo", ""),
        "by_uid": doc.get("updated_by", doc.get("author_uid")),
        "at": doc.get("updated_at", doc.get("created_at")),
    }
    return {
        **doc,
        **cleaned,
        "memo": new_memo,
        "updated_by": user["uid"],
        "updated_at": now,
        "revisions": [*doc.get("revisions", []), previous_version],
    }


def reading_of(doc: dict) -> dict:
    """문서에서 판정에 쓰는 소견 값만 꺼낸다. {"finding", "side", "size"}"""
    return {"finding": doc.get("finding"), "side": doc.get("side"), "size": doc.get("size")}


def previous_reading_of(doc: dict) -> Optional[dict]:
    """바로 이전 버전의 소견 값. 수정한 적이 없으면 None.

    최종 판독을 수정한 뒤 다시 판정할 때 rejudged_state(..., previous_final=이 값)으로 넘긴다.
    """
    revisions = doc.get("revisions") or []
    if not revisions:
        return None
    return reading_of(revisions[-1])


# ----- 검사 -----

def _check_kind(kind) -> str:
    if kind not in KINDS:
        raise ValueError(f"소견 종류가 올바르지 않습니다: {kind!r} (가능한 값: {', '.join(KINDS)})")
    return kind


def _check_case_id(case_id) -> str:
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("케이스 ID가 없습니다.")
    return case_id.strip()


def _clean_memo(memo) -> str:
    if memo is None:
        return ""
    if not isinstance(memo, str):
        raise ValueError("메모는 글자로 입력해야 합니다.")
    memo = memo.strip()
    if len(memo) > MEMO_MAX:
        raise ValueError(f"메모는 {MEMO_MAX}자 이내로 입력하세요.")
    return memo


def _check_utc(now) -> None:
    if not isinstance(now, dt.datetime) or now.tzinfo is None:
        raise ValueError("시각은 시간대 정보가 있는 datetime(UTC)이어야 합니다.")
