"""홈 대시보드 계산(core/dashboard.py)과 홈 화면 실행 테스트."""
import datetime as dt

import pytest
from streamlit.testing.v1 import AppTest

import core.db
from core import cases as C
from core import dashboard as D
from tests.fake_firestore import FakeFirestore

UTC = dt.timezone.utc
# 2026-12-10(목) 16:00 KST = 07:00 UTC
NOW = dt.datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
ER = {"uid": "er1", "role": "er", "name": "응급의1", "email": "er@test"}


def kst(day, hour, minute=0):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=C.KST).astimezone(UTC)


# ----- weekly_counts -----

def test_week_starts_monday_kst():
    assert D.week_start(NOW).date() == dt.date(2026, 12, 7)
    # 일요일 밤 23시(KST)는 아직 그 주
    assert D.week_start(kst(13, 23)).date() == dt.date(2026, 12, 7)


def test_weekly_counts_buckets_by_kst_day_and_grade():
    finals = [
        {"case_id": "C-1", "created_at": kst(8, 10)},     # 화 일치
        {"case_id": "C-2", "created_at": kst(10, 9)},     # 목 경미
        {"case_id": "C-3", "created_at": kst(10, 0, 30)},  # 목 0시 30분(UTC로는 수요일) → 목 중대
        {"case_id": "C-4", "created_at": kst(6, 12)},     # 지난주 일요일 → 빠짐
        {"case_id": "C-5", "created_at": None},           # 시각 없음 → 빠짐
    ]
    grades = {"C-1": None, "C-2": "minor", "C-3": "major", "C-4": "major"}
    rows = D.weekly_counts(finals, grades, NOW)
    assert [r["day"] for r in rows] == list("월화수목금토일")
    counts = lambda r: {k: r[k] for k in ("day", "match", "minor", "major", "today")}  # noqa: E731
    assert counts(rows[1]) == {"day": "화", "match": 1, "minor": 0, "major": 0, "today": False}
    assert counts(rows[3]) == {"day": "목", "match": 0, "minor": 1, "major": 1, "today": True}
    # 홈 그래프 점에 마우스를 올리면 보여줄 케이스 목록
    assert [c["case_id"] for c in rows[3]["cases"]] == ["C-2", "C-3"]
    assert rows[3]["cases"][1]["grade"] == "major" and rows[1]["cases"][0]["patient_id"] == "-"
    assert sum(r["match"] + r["minor"] + r["major"] for r in rows) == 3


# ----- timeline_items -----

def disc(case_id, grade, at, **kw):
    prelim = kw.pop("prelim", {"finding": "absent", "side": "none", "size": None})
    final = kw.pop("final", {"finding": "present", "side": "left", "size": "small"})
    return {"case_id": case_id, "grade": grade, "prelim": prelim, "final": final, "created_at": at, **kw}


def test_timeline_newest_first_with_reasons_and_due():
    cases = {"C-1": {"patient_id": "MOCK-0001", "state": "NEEDS_CALLBACK"},
             "C-2": {"patient_id": "MOCK-0002", "state": "NEEDS_REVIEW"},
             "C-3": {"patient_id": "MOCK-0003", "state": "CLOSED"}}
    items = D.timeline_items([
        disc("C-1", "major", kst(10, 13, 20), callback_status="pending", due_at=kst(11, 13, 20)),
        disc("C-2", "minor", kst(9, 11, 5),
             prelim={"finding": "present", "side": "both", "size": "small"},
             final={"finding": "present", "side": "left", "size": "small"}),
        disc("C-3", "major", kst(10, 15), callback_status="done"),   # 종료된 케이스는 빠짐
        disc("C-9", "minor", kst(10, 15)),                           # 케이스 없음 → 빠짐
    ], cases, NOW)
    assert [x["case_id"] for x in items] == ["C-1", "C-2"]
    a, b = items
    assert (a["time"], a["bucket"], a["grade_ko"]) == ("13:20", "오늘", "중대")
    assert a["reasons"] == ["소견 유무: 기흉을 놓침 (중대)"]
    assert (a["prelim_text"], a["final_text"]) == ("없음", "있음 · 좌 · 작음")
    assert a["due_text"] == "연락 기한 내일 13:20까지" and not a["overdue"]
    assert (b["bucket"], b["grade_ko"], b["due_text"]) == ("어제", "경미", "")
    assert b["reasons"] == ["좌우: 예비가 더 넓게 봄 (경미)"]


def test_timeline_overdue_major():
    cases = {"C-1": {"patient_id": "MOCK-0001", "state": "NEEDS_CALLBACK"}}
    [x] = D.timeline_items([disc("C-1", "major", kst(8, 10), callback_status="pending", due_at=kst(10, 14))],
                           cases, NOW)
    assert x["overdue"] and x["due_text"] == "기한 초과 2시간"


# ----- latest_ai_warning -----

def test_latest_ai_warning_picks_newest_flagged():
    prelims = [
        {"case_id": "C-1", "ai_check": {"flag": True, "score": 0.3, "threshold": 0.05, "image_id": "i1",
                                        "checked_at": kst(10, 9)}},
        {"case_id": "C-2", "ai_check": {"flag": True, "score": 0.101, "image_id": "i2", "checked_at": kst(10, 12)}},
        {"case_id": "C-3", "ai_check": {"flag": False, "score": 0.01, "checked_at": kst(10, 15)}},
        {"case_id": "C-4", "ai_check": {"available": False, "flag": True, "score": 0.9, "checked_at": kst(10, 15)}},
        {"case_id": "C-5"},
    ]
    w = D.latest_ai_warning(prelims)
    assert (w["case_id"], w["score"], w["threshold"], w["image_id"]) == ("C-2", 0.101, 0.05, "i2")
    assert D.latest_ai_warning([]) is None


# ----- DB 읽기 + 화면 -----

@pytest.fixture
def db(monkeypatch):
    d = FakeFirestore()
    now = C.now_utc()
    a = C.create_case(d, ER, "MOCK-9001", now - dt.timedelta(hours=2), "흉통")["case_id"]
    b = C.create_case(d, ER, "MOCK-9002", now - dt.timedelta(hours=1), "흉통")["case_id"]
    d.put(f"readings/{a}_prelim", {"case_id": a, "kind": "prelim", "finding": "absent", "side": "none", "size": None,
                                   "ai_check": {"flag": True, "score": 0.2, "threshold": 0.05, "image_id": None,
                                                "checked_at": now}})
    d.put(f"readings/{a}_final", {"case_id": a, "kind": "final", "finding": "present", "side": "left",
                                  "size": "small", "created_at": now})
    d.put("discrepancies/d1", disc(a, "major", now, callback_status="pending", due_at=now + dt.timedelta(hours=24)))
    d.collection("cases").document(a).update({"state": "NEEDS_CALLBACK", "discrepancy_grade": "major",
                                               "latest_discrepancy_id": "d1",
                                               "callback_due_at": now + dt.timedelta(hours=24)})
    monkeypatch.setattr(core.db, "get_db", lambda: d)
    d.ids = (a, b)
    return d


def test_load_home_data(db):
    a, _ = db.ids
    data = D.load_home_data(db, C.list_cases(db), C.now_utc())
    assert data["ai"]["case_id"] == a and data["ai"]["patient_id"] == "MOCK-9001"
    assert [x["case_id"] for x in data["timeline"]] == [a]
    assert data["counts"] == {"major": 1, "minor": 0}
    assert sum(r["major"] for r in data["weekly"]) == 1


@pytest.mark.parametrize("role", ["er", "radiologist", "admin"])
def test_home_page_renders(db, role):
    at = AppTest.from_file("../pages/0_Home.py", default_timeout=30)
    at.session_state["auth_user"] = {**ER, "role": role, "uid": f"{role}1"}
    at.run()
    assert not at.exception
    bodies = [h.proto.body for h in at.get("html")]
    assert any("안녕하세요" in b for b in bodies)              # 인사말
    assert any("불일치 대조판" in b for b in bodies)
    # 판독의는 자기에게 배정된 케이스만 표에 나온다 (여기서는 배정 없음)
    assert len(at.dataframe) == (0 if role == "radiologist" else 1)
    assert at.expander[0].label.startswith("전체 처리할 케이스 표")
