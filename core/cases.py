"""케이스·영상 DB 함수. 주인: 채민

설계: docs/data_model.md
- 케이스 번호는 counters/cases 카운터를 트랜잭션으로 올려 C-0001 형식으로 발급한다.
- 영상은 파일(서버 디스크) → images 기록 + cases.image_count +1 순서로 저장한다.
  DB 기록이 실패하면 core/storage.save_with_record()가 파일을 지운다.
- 상태 변경은 update_case_state() 하나로만 한다. 트랜잭션 안에서 케이스를 다시 읽고
  화면이 보던 상태(expected_state)와 다르면 거절해 중복 클릭·동시 처리를 막는다.
- 시간은 모두 UTC로 저장한다.

DB가 필요한 함수는 첫 인자로 db(Firestore 클라이언트, core.db.get_db())를 받는다.
테스트에서는 같은 모양의 가짜 DB를 넣는다(tests/fake_firestore.py).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Callable, Iterable, Optional

from core.auth import ROLES, require_role
from core.image_io import check_chest_xray, load_image
from core.storage import save_with_record
from workflow.state import (
    CLOSED,
    FINAL_IN_PROGRESS,
    GRADE,
    NEEDS_CALLBACK,
    PRELIM_DONE,
    RECEIVED,
    STATE_LABELS,
)

# ----- 이름 -----
CASES = "cases"
IMAGES = "images"
USERS = "users"
COUNTERS = "counters"
HISTORY = "history"
CASE_COUNTER_DOC = "cases"

PATIENT_ID_PATTERN = re.compile(r"^MOCK-\d{4,}$")
CHIEF_COMPLAINT_MAX = 100
SEARCH_LIMIT = 200          # 검색할 때 불러오는 최근 케이스 수 (data_model.md 4절 ③)

# 영상을 올릴 수 있는 상태: 예비 판독 전까지만. 판독이 시작된 뒤 영상이 바뀌면 판독 근거가 달라진다.
IMAGE_UPLOAD_STATES = (RECEIVED,)
# 판독의를 배정·변경할 수 있는 상태: 판독 시작 전까지만
ASSIGN_STATES = (RECEIVED, PRELIM_DONE)


class NotFoundError(LookupError):
    """케이스·사용자가 없음. 메시지를 화면에 그대로 보여준다."""


class ConflictError(RuntimeError):
    """화면이 보던 상태와 DB 상태가 달라 거절함. 새로고침하면 해결된다."""


class TransitionError(ValueError):
    """규칙(workflow.state)에 맞지 않아 상태 변경을 거절함."""


# ======================================================================
# 순수 함수 (DB 없이 테스트)
# ======================================================================

def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def format_case_id(number: int) -> str:
    """1 → C-0001. 9999를 넘으면 자리수가 늘어난다(C-10000)."""
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise ValueError(f"케이스 번호는 1 이상의 정수여야 합니다: {number!r}")
    return f"C-{number:04d}"


def validate_new_case(patient_id: str, visit_at: dt.datetime, chief_complaint: str = "") -> dict:
    """케이스 등록 입력을 검사하고 저장할 값으로 정리한다.

    - patient_id: 모의 환자 ID(MOCK-0001)만 허용. 실제 환자 정보 입력을 막는다.
    - visit_at: 시간대가 있는 datetime. UTC로 바꿔 저장한다. 미래 시각은 거절.
    - chief_complaint: 짧은 메모(최대 100자)
    """
    pid = (patient_id or "").strip().upper()
    if not PATIENT_ID_PATTERN.match(pid):
        raise ValueError("환자 ID는 모의 ID 형식(MOCK-0001)만 입력할 수 있습니다. 실제 환자 정보는 쓰지 마세요.")

    if not isinstance(visit_at, dt.datetime):
        raise ValueError("내원 일시를 입력해야 합니다.")
    if visit_at.tzinfo is None:
        raise ValueError("내원 일시에 시간대 정보가 없습니다. (코드 오류: to_utc()로 바꿔서 넘겨주세요)")
    visit_utc = visit_at.astimezone(dt.timezone.utc)
    if visit_utc > now_utc() + dt.timedelta(minutes=5):
        raise ValueError("내원 일시가 미래입니다.")

    complaint = (chief_complaint or "").strip()
    if len(complaint) > CHIEF_COMPLAINT_MAX:
        raise ValueError(f"주증상은 {CHIEF_COMPLAINT_MAX}자 이내로 입력하세요.")

    return {"patient_id": pid, "visit_at": visit_utc, "chief_complaint": complaint}


KST = dt.timezone(dt.timedelta(hours=9), name="KST")


def to_utc(date: dt.date, time: dt.time, tz: dt.tzinfo = KST) -> dt.datetime:
    """화면에서 입력한 한국 날짜·시각을 UTC로 바꾼다. (st.date_input, st.time_input 결과용)"""
    return dt.datetime.combine(date, time, tzinfo=tz).astimezone(dt.timezone.utc)


def to_kst(value: Optional[dt.datetime]) -> Optional[dt.datetime]:
    """저장된 UTC 시각을 화면 표시용 한국 시각으로 바꾼다."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(KST)


def build_case_doc(case_id: str, cleaned: dict, created_by: str, now: dt.datetime) -> dict:
    """새 케이스 문서. 필드 목록은 docs/data_model.md의 cases 표와 같다."""
    return {
        "case_id": case_id,
        "patient_id": cleaned["patient_id"],
        "visit_at": cleaned["visit_at"],
        "chief_complaint": cleaned["chief_complaint"],
        "state": RECEIVED,
        "image_count": 0,
        "assigned_radiologist_uid": None,
        "discrepancy_grade": None,
        "callback_due_at": None,
        "created_by": created_by,
        "created_at": now,
        "updated_at": now,
    }


def build_history_doc(from_state: Optional[str], to_state: str, by_uid: Optional[str],
                      at: dt.datetime, reason: str) -> dict:
    """cases/{case_id}/history 한 줄. by_uid=None이면 시스템 전환."""
    return {"from_state": from_state, "to_state": to_state, "by_uid": by_uid, "at": at, "reason": reason}


def check_expected_state(case_id: str, current: Optional[str], expected: str) -> None:
    """DB의 현재 상태가 화면이 보던 상태와 다르면 ConflictError."""
    if current != expected:
        now_label = STATE_LABELS.get(current, current)
        raise ConflictError(
            f"{case_id}는 이미 처리됐거나 다른 사용자가 상태를 바꿨습니다(현재: {now_label}). 새로고침해 주세요."
        )


def filter_cases(
    cases: Iterable[dict],
    patient_id: str = "",
    states: Optional[Iterable[str]] = None,
    grades: Optional[Iterable[Optional[str]]] = None,
    visit_from: Optional[dt.datetime] = None,
    visit_to: Optional[dt.datetime] = None,
) -> list[dict]:
    """검색 조건으로 거른다. 조건을 비워 두면 그 조건은 보지 않는다.

    patient_id  부분 일치, 대소문자 무시 ("0001"만 넣어도 MOCK-0001을 찾음)
    states      이 상태들 중 하나
    grades      불일치 등급들 중 하나. None을 넣으면 "불일치 없음/판정 전"도 포함
    visit_from, visit_to  내원 일시 범위(포함, 시간대 있는 datetime)
    """
    key = (patient_id or "").strip().upper()
    state_set = set(states) if states else None
    grade_set = set(grades) if grades else None

    result = []
    for c in cases:
        if key and key not in str(c.get("patient_id", "")).upper():
            continue
        if state_set is not None and c.get("state") not in state_set:
            continue
        if grade_set is not None and c.get("discrepancy_grade") not in grade_set:
            continue
        visit = c.get("visit_at")
        if visit_from is not None and (visit is None or visit < visit_from):
            continue
        if visit_to is not None and (visit is None or visit > visit_to):
            continue
        result.append(c)
    return result


HOME_TABLE_LIMIT = 20   # 홈 '처리할 케이스' 표에 보여줄 최대 건수


def callback_due_text(case: dict, now: dt.datetime) -> tuple[str, bool]:
    """재연락 기한 표시 문구와 기한 지남 여부. 재연락 필요 상태가 아니면 ("-", False).

    1시간 이상이면 시간 단위(내림), 1시간 미만이면 분 단위로 보여준다.
    예: 남은 시간 19시간 / 남은 시간 40분 / 2시간 초과 / 5분 초과
    """
    due = case.get("callback_due_at")
    if case.get("state") != NEEDS_CALLBACK or due is None:
        return "-", False
    overdue = due < now
    minutes = int(abs((due - now).total_seconds()) // 60)
    amount = f"{minutes // 60}시간" if minutes >= 60 else f"{max(minutes, 1)}분"
    return (f"{amount} 초과", True) if overdue else (f"남은 시간 {amount}", False)


def home_rows(cases: Iterable[dict], user: dict, now: Optional[dt.datetime] = None,
              limit: int = HOME_TABLE_LIMIT) -> list[dict]:
    """홈 '처리할 케이스' 표의 행. 종료된 케이스는 빼고 최근 순으로 limit건.

    판독의는 자기에게 배정된 케이스만, 응급의·관리자는 전체를 본다.
    각 행: case_id, patient_id, visit_at(UTC), state, grade, due_text, overdue
    """
    now = now or now_utc()
    rows = [c for c in newest_first(list(cases)) if c.get("state") != CLOSED]
    if user.get("role") == "radiologist":
        rows = [c for c in rows if c.get("assigned_radiologist_uid") == user.get("uid")]
    result = []
    for c in rows[:limit]:
        due_text, overdue = callback_due_text(c, now)
        result.append({
            "case_id": c.get("case_id"),
            "patient_id": c.get("patient_id"),
            "visit_at": c.get("visit_at"),
            "state": c.get("state"),
            "grade": c.get("discrepancy_grade"),
            "due_text": due_text,
            "overdue": overdue,
        })
    return result


def home_summary(cases: Iterable[dict], user: dict, now: Optional[dt.datetime] = None) -> list[dict]:
    """홈 화면 '오늘의 할 일' 숫자. 역할마다 3개. [{label, value, help, alert?}]

    alert=True면 화면에서 숫자를 빨갛게 하고 '확인 필요'를 붙인다.

    er           내가 등록하고 예비 판독 전 / 재연락 필요 / 재연락 기한 초과
    radiologist  나에게 배정된 최종 판독 대기 / 내가 판독 중 / 내 케이스 중대 불일치
    admin        담당 미배정 / 재연락 필요 / 재연락 기한 초과
    """
    now = now or now_utc()
    rows = list(cases)
    uid = user.get("uid")

    def count(pred) -> int:
        return sum(1 for c in rows if pred(c))

    def overdue(c) -> bool:
        due = c.get("callback_due_at")
        return c.get("state") == NEEDS_CALLBACK and due is not None and due < now

    callback = count(lambda c: c.get("state") == NEEDS_CALLBACK)
    late = count(overdue)

    if user.get("role") == "er":
        return [
            {"label": "예비 판독 대기", "value": count(lambda c: c.get("state") == RECEIVED and c.get("created_by") == uid),
             "help": "내가 등록했고 아직 예비 판독을 마치지 않은 케이스"},
            {"label": "재연락 필요", "value": callback, "help": "중대 불일치로 환자 재연락이 필요한 케이스"},
            {"label": "재연락 기한 지남", "value": late, "help": "재연락 기한(판정 후 24시간)이 지난 케이스",
             "alert": late > 0},
        ]
    if user.get("role") == "radiologist":
        mine = lambda c: c.get("assigned_radiologist_uid") == uid  # noqa: E731
        return [
            {"label": "최종 판독 대기", "value": count(lambda c: mine(c) and c.get("state") == PRELIM_DONE),
             "help": "나에게 배정됐고 예비 판독이 끝난 케이스"},
            {"label": "판독 중", "value": count(lambda c: mine(c) and c.get("state") == FINAL_IN_PROGRESS),
             "help": "내가 최종 판독을 시작한 케이스"},
            {"label": "중대 불일치", "value": count(lambda c: mine(c) and c.get("discrepancy_grade") == "major"),
             "help": "내 케이스 중 예비·최종 판독이 크게 다른 케이스"},
        ]
    return [
        {"label": "담당 미배정", "value": count(lambda c: c.get("state") in ASSIGN_STATES and not c.get("assigned_radiologist_uid")),
         "help": "판독 시작 전인데 담당 판독의가 없는 케이스"},
        {"label": "재연락 필요", "value": callback, "help": "중대 불일치로 환자 재연락이 필요한 케이스"},
        {"label": "재연락 기한 지남", "value": late, "help": "재연락 기한(판정 후 24시간)이 지난 케이스",
             "alert": late > 0},
    ]


# ======================================================================
# DB 함수
# ======================================================================

def run_in_transaction(db, fn: Callable):
    """fn(transaction)을 Firestore 트랜잭션으로 실행하고 fn의 반환값을 돌려준다.

    다른 모듈(예: workflow/actions.py의 재연락 저장)도 이 함수를 쓴다.
    - 충돌하면 Firestore가 fn을 처음부터 다시 실행한다. 그래서 fn 안에서는
      tx로 읽고(get(transaction=tx)) tx로 쓰기만 하고, 알림·파일 저장 같은 부작용은 넣지 않는다.
    - Firestore 규칙: 트랜잭션 안에서는 읽기를 모두 끝낸 뒤에 쓴다.
    - 가짜 DB(테스트)는 run_in_transaction()을 직접 제공한다.
    """
    runner = getattr(db, "run_in_transaction", None)
    if runner is not None:
        return runner(fn)
    from google.cloud import firestore

    return firestore.transactional(fn)(db.transaction())


# 예전 이름. PR #31(workflow/actions.py)이 이 이름으로 쓰고 있어 당분간 남겨 둔다.
_run_in_transaction = run_in_transaction


def _increment(n: int):
    from google.cloud import firestore

    return firestore.Increment(n)


def _case_ref(db, case_id: str):
    return db.collection(CASES).document(case_id)


def create_case(db, user: dict, patient_id: str, visit_at: dt.datetime, chief_complaint: str = "") -> dict:
    """케이스 등록(응급의). 새 케이스 문서를 돌려준다."""
    require_role("er", user=user)
    cleaned = validate_new_case(patient_id, visit_at, chief_complaint)
    counter_ref = db.collection(COUNTERS).document(CASE_COUNTER_DOC)

    def work(tx):
        snap = counter_ref.get(transaction=tx)
        last = (snap.to_dict() or {}).get("last_number", 0) if snap.exists else 0
        case_id = format_case_id(last + 1)
        now = now_utc()
        doc = build_case_doc(case_id, cleaned, user["uid"], now)
        case_ref = _case_ref(db, case_id)

        tx.set(counter_ref, {"last_number": last + 1})
        tx.set(case_ref, doc)
        tx.set(case_ref.collection(HISTORY).document(),
               build_history_doc(None, RECEIVED, user["uid"], now, "케이스 등록"))
        return doc

    return run_in_transaction(db, work)


def get_case(db, case_id: str) -> dict:
    snap = _case_ref(db, case_id).get()
    if not snap.exists:
        raise NotFoundError(f"케이스를 찾을 수 없습니다: {case_id}")
    return snap.to_dict()


def _case_number(case_id: str) -> int:
    """C-0042 → 42. 형식이 다르면 0."""
    try:
        return int(str(case_id).split("-", 1)[1])
    except (IndexError, ValueError):
        return 0


def newest_first(cases: Iterable[dict]) -> list[dict]:
    """최근 등록 순. 등록 시각이 같으면(동시 등록, 윈도우의 낮은 시계 정밀도) 케이스 번호가 큰 쪽이 최근이다."""
    return sorted(cases, key=lambda c: (c.get("created_at"), _case_number(c.get("case_id"))), reverse=True)


def list_cases(db, limit: int = SEARCH_LIMIT) -> list[dict]:
    """최근 등록 순으로 케이스 목록."""
    from google.cloud import firestore

    query = db.collection(CASES).order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit)
    return newest_first(snap.to_dict() for snap in query.stream())


def search_cases(db, limit: int = SEARCH_LIMIT, **filters) -> list[dict]:
    """최근 케이스를 불러와 filter_cases()로 거른다. (data_model.md 4절 ③)"""
    return filter_cases(list_cases(db, limit=limit), **filters)


def get_history(db, case_id: str) -> list[dict]:
    """상태 변경 이력, 오래된 순."""
    rows = [s.to_dict() for s in _case_ref(db, case_id).collection(HISTORY).stream()]
    return sorted(rows, key=lambda r: r["at"])


def list_images(db, case_id: str) -> list[dict]:
    rows = [s.to_dict() for s in db.collection(IMAGES).where("case_id", "==", case_id).stream()]
    return sorted(rows, key=lambda r: r["uploaded_at"])


def _check_image_upload(case: Optional[dict], case_id: str) -> None:
    """영상을 추가할 수 있는 케이스인지 확인한다. 안 되면 NotFoundError / TransitionError."""
    if case is None:
        raise NotFoundError(f"케이스를 찾을 수 없습니다: {case_id}")
    state = case.get("state")
    if state not in IMAGE_UPLOAD_STATES:
        raise TransitionError(
            f"'{STATE_LABELS.get(state, state)}' 상태에서는 영상을 추가할 수 없습니다. 예비 판독 전까지만 가능합니다."
        )


# images 문서에 저장하는 DICOM 메타데이터 (core.image_io.load_image()의 meta 키와 같은 이름)
DICOM_FIELDS = ("modality", "body_part", "view_position", "pixel_spacing", "photometric",
                "sop_instance_uid", "transfer_syntax", "bits_stored")


class DuplicateImageError(ValueError):
    """같은 DICOM 영상(SOPInstanceUID)이 이미 등록됨. 메시지를 화면에 그대로 보여준다."""


def _find_same_image(db, sop_instance_uid: Optional[str]) -> list[str]:
    """같은 영상(SOPInstanceUID)이 등록된 케이스 번호 목록. 고유번호가 없는 파일은 검사하지 않는다."""
    if not sop_instance_uid:
        return []
    snaps = db.collection(IMAGES).where("sop_instance_uid", "==", sop_instance_uid).stream()
    return sorted({s.to_dict().get("case_id", "?") for s in snaps})


def add_image(db, user: dict, case_id: str, data: bytes, filename: str,
              storage_root: Optional[str] = None) -> dict:
    """영상 업로드(응급의). 읽을 수 있는 흉부 X-ray DICOM인지 먼저 확인하고 저장한다. images 문서를 돌려준다.

    순서: 영상 검사(DICOM·흉부 X-ray·중복) → 케이스 확인 → 파일 저장
          → (트랜잭션) 케이스 재확인 + images 기록(DICOM 메타데이터 포함) + image_count +1
    같은 영상(SOPInstanceUID가 같음)이 이 케이스에 이미 있으면 DuplicateImageError.
    다른 케이스에 있으면 막지는 않고 돌려주는 dict에 "warning"을 붙인다(DB에는 저장 안 함).
    시연·실험에서 같은 샘플 영상을 여러 모의 케이스에 쓰기 때문이다. 화면은 이 경고를 보여준다.
    케이스가 없거나 예비 판독이 끝났으면 파일을 저장하기 전에 NotFoundError / TransitionError를 낸다.
    트랜잭션이 실패하면 save_with_record()가 파일을 지우고 StorageError를 낸다(원인은 __cause__).
    """
    require_role("er", user=user)
    _, meta = load_image(data, filename)   # DICOM이 아니거나 읽을 수 없으면 여기서 ImageFormatError
    check_chest_xray(meta)                 # 흉부 X-ray(CR·DX·RG, 흉부)가 아니면 ImageFormatError
    _check_image_upload(get_case(db, case_id), case_id)   # 파일 저장 전에 먼저 막는다 (PR #22 리뷰)
    same = _find_same_image(db, meta.get("sop_instance_uid"))
    if case_id in same:
        raise DuplicateImageError("이 케이스에 이미 올린 영상입니다. 같은 DICOM 파일을 두 번 올릴 수 없습니다.")

    image_ref = db.collection(IMAGES).document()
    image_id = image_ref.id
    path = f"originals/{case_id}/{image_id}.dcm"

    def write_record(saved_path: str) -> dict:
        case_ref = _case_ref(db, case_id)

        def work(tx):
            snap = case_ref.get(transaction=tx)
            # 저장 직전에 한 번 더 확인 (그 사이 예비 판독이 끝났을 수 있음)
            _check_image_upload(snap.to_dict() if snap.exists else None, case_id)
            now = now_utc()
            doc = {
                "image_id": image_id,
                "case_id": case_id,
                "path": saved_path,
                "filename": filename,
                "format": meta["format"],
                "width": meta["width"],
                "height": meta["height"],
                **{field: meta.get(field) for field in DICOM_FIELDS},
                "uploaded_by": user["uid"],
                "uploaded_at": now,
            }
            tx.set(image_ref, doc)
            tx.update(case_ref, {"image_count": _increment(1), "updated_at": now})
            return doc

        return run_in_transaction(db, work)

    doc = save_with_record(data, path, write_record, root=storage_root)
    if same:
        doc = {**doc, "warning": f"같은 영상이 다른 케이스({', '.join(same)})에도 있습니다. 환자가 맞는지 확인하세요."}
    return doc


# extra_fields로 바꾸면 안 되는 필드. 각각 전용 함수(add_image, assign_radiologist)나 생성 시에만 바뀐다.
PROTECTED_FIELDS = frozenset({
    "state", "case_id", "created_by", "created_at", "image_count", "assigned_radiologist_uid",
})


def update_case_state(
    db,
    case_id: str,
    expected_state: str,
    new_state: str,
    by_uid: Optional[str],
    reason: str,
    check: Optional[Callable[[dict], Optional[str]]] = None,
    extra_fields: Optional[dict] = None,
) -> dict:
    """상태를 바꾸고 history에 남긴다. 바뀐 케이스 문서를 돌려준다.

    expected_state  화면이 보고 있던 상태. DB 상태가 다르면 ConflictError (중복 클릭·동시 처리 방지)
    by_uid          실행한 사람 UID. 시스템 전환(불일치 판정 결과)이면 None
    check           트랜잭션 안에서 "방금 읽은" 케이스로 규칙을 검사하는 함수.
                    통과하면 None, 막으면 이유 문구 → TransitionError.
                    예: check=lambda case: check_transition(case, new_state, user, payload)
                    사람이 하는 변경(by_uid가 있음)은 반드시 넘겨야 한다. 빠뜨리면 ValueError.
                    주의: 충돌이 나면 Firestore가 트랜잭션을 다시 실행하므로 check가 여러 번
                    불릴 수 있다. DB 쓰기·알림 같은 부작용 없이 읽고 판단만 해야 한다.
    extra_fields    상태와 함께 바꿀 필드. 예: {"discrepancy_grade": "major", "callback_due_at": ...}
    """
    if new_state not in STATE_LABELS:
        raise ValueError(f"알 수 없는 상태입니다: {new_state!r}")
    if by_uid is not None and check is None:
        raise ValueError("사람이 하는 상태 변경은 check=로 규칙 검사 함수를 넘겨야 합니다.")
    blocked = PROTECTED_FIELDS & set(extra_fields or {})
    if blocked:
        raise ValueError(f"extra_fields로 바꿀 수 없는 필드입니다: {', '.join(sorted(blocked))}")

    case_ref = _case_ref(db, case_id)

    def work(tx):
        snap = case_ref.get(transaction=tx)
        if not snap.exists:
            raise NotFoundError(f"케이스를 찾을 수 없습니다: {case_id}")
        case = snap.to_dict()
        check_expected_state(case_id, case.get("state"), expected_state)
        if check is not None:
            message = check(case)
            if message:
                raise TransitionError(message)

        now = now_utc()
        changes = {**(extra_fields or {}), "state": new_state, "updated_at": now}
        tx.update(case_ref, changes)
        tx.set(case_ref.collection(HISTORY).document(),
               build_history_doc(expected_state, new_state, by_uid, now, reason))
        return {**case, **changes}

    return run_in_transaction(db, work)


def user_names(db) -> dict:
    """화면 표시용 {uid: 이름}. 이력의 실행자를 UID 대신 이름으로 보여줄 때 쓴다."""
    return {snap.id: (snap.to_dict() or {}).get("name", snap.id) for snap in db.collection(USERS).stream()}


def list_radiologists(db) -> list[dict]:
    """배정 화면용 판독의 목록 [{uid, name}]."""
    rows = []
    for snap in db.collection(USERS).where("role", "==", "radiologist").stream():
        rows.append({"uid": snap.id, "name": (snap.to_dict() or {}).get("name", snap.id)})
    return sorted(rows, key=lambda r: r["name"])


def assign_radiologist(db, admin: dict, case_id: str, radiologist_uid: str) -> dict:
    """판독의 배정·변경(관리자). 판독 시작 전까지만 가능. 바뀐 케이스 문서를 돌려준다."""
    require_role("admin", user=admin)
    user_snap = db.collection(USERS).document(radiologist_uid).get()
    if not user_snap.exists or (user_snap.to_dict() or {}).get("role") != "radiologist":
        raise NotFoundError("판독의 계정을 찾을 수 없습니다.")

    case_ref = _case_ref(db, case_id)

    def work(tx):
        snap = case_ref.get(transaction=tx)
        if not snap.exists:
            raise NotFoundError(f"케이스를 찾을 수 없습니다: {case_id}")
        case = snap.to_dict()
        if case.get("state") not in ASSIGN_STATES:
            label = STATE_LABELS.get(case.get("state"), case.get("state"))
            raise TransitionError(f"'{label}' 상태에서는 담당 판독의를 바꿀 수 없습니다. 판독 시작 전까지만 가능합니다.")
        changes = {"assigned_radiologist_uid": radiologist_uid, "updated_at": now_utc()}
        tx.update(case_ref, changes)
        return {**case, **changes}

    return run_in_transaction(db, work)


# 역할·등급 값이 다른 파일과 어긋나지 않았는지 불러올 때 확인
if "er" not in ROLES or "admin" not in ROLES or "radiologist" not in ROLES:
    raise RuntimeError("core.auth.ROLES에 er/radiologist/admin이 있어야 합니다.")
if set(GRADE) != {"major", "minor"}:
    raise RuntimeError("workflow.state.GRADE가 data_model.md와 다릅니다.")
