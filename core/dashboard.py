"""홈 대시보드에 보여줄 값 계산. 화면(pages/0_Home.py)과 분리해 테스트한다.

디자인: 주연 시안 v5 (가장 최근 AI 경고 영상 · 이번 주 판독 대조 결과 · 불일치 확인 대기 목록)

- 계산 함수(weekly_counts, timeline_items, latest_ai_warning)는 DB 없이 dict 목록만 받는다.
- load_home_data()는 Firestore에서 문서를 ID로 바로 읽는다(복합 색인 필요 없음).
  케이스마다 readings/{case_id}_prelim, readings/{case_id}_final, discrepancies/{latest_discrepancy_id}.
"""
from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional

from core.cases import KST, to_kst
from workflow.discrepancy import explain_differences
from workflow.report import reading_text
from workflow.state import CLOSED, RECEIVED

WEEKDAYS = "월화수목금토일"
GRADE_KO = {"major": "중대", "minor": "경미", None: "일치"}
PRELIM_LOOKBACK = 30      # AI 경고를 찾을 때 읽는 최근 케이스 수 (예비 판독 문서 읽기 횟수 제한)
TIMELINE_LIMIT = 8        # 오른쪽 목록 최대 건수


def week_start(now: dt.datetime) -> dt.datetime:
    """now가 속한 주의 월요일 0시 (한국 시각, tz 포함)."""
    k = to_kst(now)
    monday = (k - dt.timedelta(days=k.weekday())).date()
    return dt.datetime.combine(monday, dt.time(0, 0), tzinfo=KST)


def weekly_counts(finals: Iterable[dict], grades: dict[str, Optional[str]], now: dt.datetime,
                  patients: Optional[dict[str, str]] = None) -> list[dict]:
    """이번 주(월~일) 요일별 최종 판독 결과 수.

    finals: 최종 판독 문서 목록 (case_id, created_at)
    grades: case_id → "major" / "minor" / None(일치)
    patients: case_id → 환자 ID (홈 그래프에 마우스를 올렸을 때 보여줄 이름표, 없으면 "-")
    반환: [{day: "월", match, minor, major, today: bool, cases: [{case_id, patient_id, grade}]}] 7개
    """
    patients = patients or {}
    start = week_start(now)
    today = (to_kst(now).date() - start.date()).days
    rows = [{"day": d, "match": 0, "minor": 0, "major": 0, "today": i == today, "cases": []}
            for i, d in enumerate(WEEKDAYS)]
    for f in finals:
        at = f.get("created_at")
        if at is None:
            continue
        i = (to_kst(at).date() - start.date()).days
        if not 0 <= i < 7:
            continue
        cid = f.get("case_id")
        grade = grades.get(cid)
        rows[i]["major" if grade == "major" else "minor" if grade == "minor" else "match"] += 1
        rows[i]["cases"].append({"case_id": cid, "patient_id": patients.get(cid, "-"), "grade": grade})
    return rows


def _when(at: dt.datetime, now: dt.datetime) -> str:
    """오늘이면 "15:20", 내일이면 "내일 15:20", 그 밖에는 "12/12 15:20"."""
    k, days = to_kst(at), (to_kst(at).date() - to_kst(now).date()).days
    return f"{k:%H:%M}" if days == 0 else f"내일 {k:%H:%M}" if days == 1 else f"{k:%m/%d %H:%M}"


def _day_bucket(at: dt.datetime, now: dt.datetime) -> str:
    days = (to_kst(now).date() - to_kst(at).date()).days
    return "오늘" if days == 0 else "어제" if days == 1 else "이전"


def timeline_items(discrepancies: Iterable[dict], cases_by_id: dict[str, dict], now: dt.datetime,
                   limit: int = TIMELINE_LIMIT) -> list[dict]:
    """오른쪽 '불일치 확인 대기' 목록. 아직 처리가 끝나지 않은(종료 전) 케이스의 최신 판정만, 최근 순.

    각 항목: case_id, patient_id, time("13:20"), bucket(오늘/어제/이전), grade, grade_ko,
             prelim_text·final_text("있음 · 좌 · 작음"), reasons(["소견 유무: 기흉을 놓침 (중대)"]), due_text, overdue
    """
    items = []
    for d in discrepancies:
        case = cases_by_id.get(d.get("case_id"))
        if case is None or case.get("state") == CLOSED or d.get("created_at") is None:
            continue
        try:
            reasons = explain_differences(d.get("prelim") or {}, d.get("final") or {})
        except Exception:   # 예전 형식 문서라도 목록은 보여준다
            reasons = []
        due_text, overdue = "", False
        due = d.get("due_at")
        if d.get("grade") == "major" and d.get("callback_status") == "pending" and due is not None:
            hours = (due - now).total_seconds() / 3600
            overdue = hours < 0
            due_text = f"기한 초과 {int(-hours) or 1}시간" if overdue else f"연락 기한 {_when(due, now)}까지"
        elif d.get("grade") == "major" and d.get("callback_status") == "done":
            due_text = "재연락 완료"
        items.append({
            "case_id": d.get("case_id"),
            "patient_id": case.get("patient_id", "-"),
            "at": d["created_at"],
            "time": f"{to_kst(d['created_at']):%H:%M}",
            "bucket": _day_bucket(d["created_at"], now),
            "grade": d.get("grade"),
            "grade_ko": GRADE_KO.get(d.get("grade"), "-"),
            "prelim_text": reading_text(d.get("prelim")),
            "final_text": reading_text(d.get("final")),
            "reasons": reasons,
            "due_text": due_text,
            "overdue": overdue,
        })
    items.sort(key=lambda x: x["at"], reverse=True)
    return items[:limit]


def latest_ai_warning(prelims: Iterable[dict]) -> Optional[dict]:
    """AI가 기준을 넘는 점수를 낸 가장 최근 예비 판독 (ai_check.flag가 True). 없으면 None.

    반환: case_id, score, threshold, image_id, checked_at
    """
    best = None
    for p in prelims:
        a = p.get("ai_check") or {}
        if not (a.get("available", True) and a.get("flag") and a.get("score") is not None):
            continue
        at = a.get("checked_at") or p.get("updated_at") or p.get("created_at")
        if at is None:
            continue
        if best is None or at > best["checked_at"]:
            best = {"case_id": p.get("case_id"), "score": float(a["score"]),
                    "threshold": float(a.get("threshold") or 0.05), "image_id": a.get("image_id"),
                    "checked_at": at}
    return best


# ======================================================================
# DB 읽기
# ======================================================================

def _get(db, collection: str, doc_id: Optional[str]) -> Optional[dict]:
    if not doc_id:
        return None
    snap = db.collection(collection).document(doc_id).get()
    return snap.to_dict() if snap.exists else None


def load_home_data(db, cases: list[dict], now: dt.datetime) -> dict:
    """홈 대시보드에 필요한 문서를 읽어 계산한다. cases는 list_cases() 결과(최근 순).

    반환: {weekly, timeline, ai, counts: {major, minor}}
    """
    by_id = {c["case_id"]: c for c in cases if c.get("case_id")}
    start = week_start(now) - dt.timedelta(days=1)   # 경계 여유

    # 이번 주 최종 판독: 이번 주에 등록됐거나 갱신된, 최종 판독 단계를 지난 케이스만 읽는다
    finals = []
    for c in cases:
        touched = c.get("updated_at") or c.get("created_at")
        if c.get("state") in (RECEIVED,) or touched is None or touched < start:
            continue
        f = _get(db, "readings", f"{c['case_id']}_final")
        if f:
            finals.append(f)

    discrepancies = []
    for c in cases:
        if c.get("latest_discrepancy_id") and c.get("state") != CLOSED:
            d = _get(db, "discrepancies", c["latest_discrepancy_id"])
            if d:
                discrepancies.append(d)

    prelims = []
    for c in [c for c in cases if c.get("state") != RECEIVED][:PRELIM_LOOKBACK]:
        p = _get(db, "readings", f"{c['case_id']}_prelim")
        if p:
            prelims.append(p)

    grades = {c["case_id"]: c.get("discrepancy_grade") for c in cases if c.get("case_id")}
    ai = latest_ai_warning(prelims)
    if ai is not None:
        case = by_id.get(ai["case_id"], {})
        ai["patient_id"] = case.get("patient_id", "-")
        ai["image"] = _get(db, "images", ai.get("image_id"))
    timeline = timeline_items(discrepancies, by_id, now)
    open_cases = [c for c in cases if c.get("state") != CLOSED]
    return {
        "weekly": weekly_counts(finals, grades, now, {cid: c.get("patient_id", "-") for cid, c in by_id.items()}),
        "timeline": timeline,
        "ai": ai,
        "counts": {
            "major": sum(1 for c in open_cases if c.get("discrepancy_grade") == "major"),
            "minor": sum(1 for c in open_cases if c.get("discrepancy_grade") == "minor"),
        },
    }
