"""케이스 요약 리포트 테스트. 기준: 안내문 2쪽(메모·리포트·이력), 9쪽(저장·재현)"""
import datetime as dt
import io

import numpy as np
import pytest
from PIL import Image

from core import cases as C
from tests.fake_firestore import FakeFirestore
from workflow import actions as A
from workflow import report as R
from workflow import state as S

ER = {"uid": "er1", "role": "er", "name": "응급의1"}
RAD = {"uid": "rad1", "role": "radiologist", "name": "판독의1"}
ADMIN = {"uid": "adm1", "role": "admin", "name": "관리자"}
NO_PROCESSING = lambda db, case, images: []          # noqa: E731  처리 이력 없음


def png_bytes():
    buf = io.BytesIO()
    Image.fromarray(np.zeros((8, 10), dtype=np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def db(tmp_path):
    d = FakeFirestore()
    for u in (ER, RAD, ADMIN):
        d.put(f"users/{u['uid']}", {"name": u["name"], "role": u["role"]})
    case = C.create_case(d, ER, "MOCK-9001", C.now_utc() - dt.timedelta(hours=1), "흉통")
    C.add_image(d, ER, case["case_id"], png_bytes(), "chest.png", storage_root=tmp_path)
    return d


def run_major_case(db, cid="C-0001"):
    A.save_prelim(db, ER, cid, S.RECEIVED, {"finding": "absent"}, memo="이상 없어 보임")
    C.assign_radiologist(db, ADMIN, cid, "rad1")
    A.start_final(db, RAD, cid)
    A.save_final(db, RAD, cid, {"finding": "present", "side": "left", "size": "small"}, memo="좌측 첨부 작은 기흉")
    A.save_callback(db, ER, cid, "no_answer", note="부재")
    A.save_callback(db, ER, cid, "reached", note="내일 재내원 안내")


def test_report_collects_whole_story(db):
    run_major_case(db)
    r = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING)

    assert (r["case_id"], r["patient_id"], r["state"], r["radiologist"]) == ("C-0001", "MOCK-9001", "재연락 완료", "판독의1")
    assert r["images"][0]["filename"] == "chest.png" and r["images"][0]["size"] == "10×8"
    assert (r["prelim"]["text"], r["prelim"]["memo"], r["prelim"]["author"]) == ("없음", "이상 없어 보임", "응급의1")
    assert (r["final"]["text"], r["final"]["author"]) == ("있음 · 좌 · 작음", "판독의1")
    j = r["judgement"]
    assert (j["label"], j["fields"]) == ("중대 불일치", ["소견 유무"])
    f = j["follow_up"]
    assert (f["status"], f["result"]) == ("완료", "연락 완료")
    assert [(a["result"], a["by"]) for a in f["attempts"]] == [("부재", "응급의1"), ("연락 완료", "응급의1")]
    assert r["history"][-1]["to"] == "재연락 완료"
    assert any(h["by"] == "시스템" for h in r["history"])             # 판정은 시스템 전환
    assert r["processing"] == []


def test_markdown_has_all_sections(db):
    run_major_case(db)
    md = R.report_markdown(R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING))
    for text in ["# 케이스 요약 리포트: C-0001", "교육용", "## 영상", "## 예비 소견", "## 최종 판독",
                 "**중대 불일치**", "### 재연락", "| 부재 |", "## 영상처리 이력", "## 상태 변경 이력", "시스템"]:
        assert text in md, text


def test_report_before_final_has_no_judgement(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, {"finding": "suspected", "side": "right"})
    r = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING)
    assert r["judgement"] is None and r["final"] is None
    assert "아직 판정하지 않음" in R.report_markdown(r)


def test_report_for_match_and_minor(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, {"finding": "present", "side": "left", "size": "small"})
    C.assign_radiologist(db, ADMIN, "C-0001", "rad1")
    A.start_final(db, RAD, "C-0001")
    A.save_final(db, RAD, "C-0001", {"finding": "present", "side": "left", "size": "large"})
    A.save_review_memo(db, ER, "C-0001", "크기 차이 확인")
    r = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING)
    assert r["judgement"]["label"] == "경미 불일치"
    assert r["judgement"]["follow_up"] == {"kind": "review", "memo": "크기 차이 확인", "by": "응급의1",
                                           "at": r["judgement"]["follow_up"]["at"]}

    A.update_final(db, RAD, "C-0001", S.CLOSED, {"finding": "present", "side": "left", "size": "small"}, "재측정")
    r = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING)
    assert r["judgement"]["label"] == "일치(불일치 없음)"
    assert len(r["final"]["revisions"]) == 1 and r["final"]["revisions"][0]["text"] == "있음 · 좌 · 큼"


def test_report_is_same_after_reload(db):
    # 저장·재현 (안내문 9쪽): 리포트는 DB 기록으로 만들기 때문에 다시 불러도 같다
    run_major_case(db)
    now = C.now_utc()
    a = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING, now=now)
    b = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING, now=now)
    assert R.report_markdown(a) == R.report_markdown(b)


def test_overdue_callback_is_marked(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, {"finding": "absent"})
    C.assign_radiologist(db, ADMIN, "C-0001", "rad1")
    A.start_final(db, RAD, "C-0001")
    A.save_final(db, RAD, "C-0001", {"finding": "present", "side": "left", "size": "small"})
    later = C.now_utc() + dt.timedelta(hours=25)
    r = R.load_case_report(db, "C-0001", processing_loader=NO_PROCESSING, now=later)
    assert r["judgement"]["follow_up"]["overdue"] is True
    assert "기한 지남" in R.report_markdown(r)


# ----- 처리 이력 (주연 imaging/history.py 연결) -----

def test_processing_not_ready_is_shown_as_pending(db):
    # get_processing_history가 아직 NotImplementedError → "준비 중" (완성되면 이 파일 수정 없이 채워짐)
    r = R.load_case_report(db, "C-0001")
    assert r["processing"] is None
    assert "준비 중" in R.report_markdown(r)


def test_processing_rows_with_change_rates(db):
    now = C.now_utc()
    record = {
        "steps": [{"algorithm": "clahe", "clip_limit": 2.0, "tile_size": 8, "version": "1"},
                  {"algorithm": "gaussian", "ksize": 5, "sigma": 0.0, "version": "1"}],
        "roi": {"x": 1, "y": 2, "w": 3, "h": 4},
        "stats": {"before": {"mean": 100.0, "std": 10.0}, "after": {"mean": 110.0, "std": 15.0}},
        "created_by": "rad1",
        "created_at": now,
    }
    r = R.load_case_report(db, "C-0001", processing_loader=lambda db, case, images: [record])
    p = r["processing"][0]
    assert (p["chain"], p["roi"], p["mean_change"], p["contrast_change"], p["by"]) == (
        "CLAHE → Gaussian", "x=1, y=2, w=3, h=4", 10.0, 50.0, "판독의1")
    assert "| CLAHE → Gaussian |" in R.report_markdown(r) and "+50.0%" in R.report_markdown(r)


@pytest.mark.parametrize(
    "before, after, expected",
    [(10.0, 15.0, 50.0), (10.0, 5.0, -50.0), (0.0, 5.0, None), (None, 5.0, None)],
)
def test_change_percent(before, after, expected):
    # 원본 표준편차가 0(균일한 영역)이면 비율을 낼 수 없다 (PR #11 리뷰)
    assert R.change_percent(before, after) == expected
