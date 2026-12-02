"""예비 소견 AI 경고 테스트 (workflow/ai_check.py). 실제 모델 대신 가짜 predict 함수를 쓴다."""
import datetime as dt

import pytest

from core import cases as C
from tests.fake_firestore import FakeFirestore
from workflow import actions as A
from workflow import ai_check as AIC
from workflow import report as R
from workflow import state as S

ER = {"uid": "er1", "role": "er", "name": "응급의1"}
ABSENT = {"finding": "absent"}
PRESENT = {"finding": "present", "side": "left", "size": "small"}


def result(score, flag=None, **extra):
    return {"score": score, "flag": score >= 0.05 if flag is None else flag, "threshold": 0.05,
            "model": "m", "version": "1", **extra}


def by_image(scores: dict):
    """영상(여기서는 문자열)마다 정해진 결과를 돌려주는 가짜 predict"""
    def predict(image):
        value = scores[image]
        if isinstance(value, Exception):
            raise value
        return value
    return predict


def test_no_predictor_means_unavailable():
    s = AIC.check_images([("i1", "a")], None)
    assert s["available"] is False and "쓸 수 없습니다" in s["error"]


def test_highest_score_image_decides():
    s = AIC.check_images([("i1", "a"), ("i2", "b")], by_image({"a": result(0.02), "b": result(0.4)}))
    assert (s["available"], s["flag"], s["score"], s["image_id"]) == (True, True, 0.4, "i2")
    assert [x["image_id"] for x in s["images"]] == ["i1", "i2"]


def test_one_failed_image_keeps_others():
    s = AIC.check_images([("i1", "a"), ("i2", "b")], by_image({"a": RuntimeError("실패"), "b": result(0.01)}))
    assert s["available"] is True and s["score"] == 0.01 and "i1: 실패" in s["error"]


def test_all_failed_is_unavailable():
    s = AIC.check_images([("i1", "a")], by_image({"a": RuntimeError("가중치 없음")}))
    assert s["available"] is False and "가중치 없음" in s["error"]


@pytest.mark.parametrize("bad", [None, {"score": 1.5, "flag": True}, {"score": True, "flag": True},
                                 {"score": float("nan"), "flag": False}, {"score": 0.3, "flag": "yes"}])
def test_bad_model_output_is_rejected(bad):
    s = AIC.check_images([("i1", "a")], by_image({"a": bad}))
    assert s["available"] is False


@pytest.mark.parametrize("reading, score, expected", [
    (ABSENT, 0.3, True),                     # 없음 + AI 높음 → 경고
    (ABSENT, 0.01, False),                   # AI 낮음
    (PRESENT, 0.3, False),                   # 이미 있음으로 봄
    ({"finding": "suspected", "side": "left"}, 0.3, False),
])
def test_should_warn(reading, score, expected):
    s = AIC.check_images([("i1", "a")], by_image({"a": result(score)}))
    assert AIC.should_warn(reading, s) is expected


def test_score_text_shows_three_digits():
    # 기준 0.05 근처는 둘째 자리로 반올림하면 헷갈린다 (PR #49 리뷰, 주연)
    assert AIC.score_text(0.046, 0.05) == "점수 0.046 < 기준 0.050"
    assert AIC.score_text(0.074, 0.05) == "점수 0.074 ≥ 기준 0.050"
    assert AIC.score_text(0.074, None) == "점수 0.074"


def test_default_predictor_prefers_stored(monkeypatch):
    import sys
    import types
    store = types.ModuleType("imaging.ai_store")
    store.stored_predictor = lambda db: ("stored", db)
    monkeypatch.setitem(sys.modules, "imaging.ai_store", store)
    assert AIC.default_predictor("db") == ("stored", "db")


def test_default_predictor_none_when_torch_missing(monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "imaging.ai_store", None)          # 저장 모듈 없음
    ai = types.ModuleType("imaging.ai")
    ai.is_available = lambda: False
    ai.predict_pneumothorax = lambda image: {}
    monkeypatch.setitem(sys.modules, "imaging.ai", ai)
    import imaging
    monkeypatch.setattr(imaging, "ai", ai, raising=False)              # 진짜 모듈을 이미 불러온 경우에도
    assert AIC.default_predictor("db") is None


def test_should_warn_false_without_ai():
    assert AIC.should_warn(ABSENT, None) is False
    assert AIC.should_warn(ABSENT, AIC.check_images([], None)) is False


def test_record_and_text():
    now = C.now_utc()
    s = AIC.check_images([("i1", "a")], by_image({"a": result(0.31)}))
    rec = AIC.ai_check_record(s, warned=True, now=now)
    assert (rec["warned"], rec["score"], rec["image_id"], rec["checked_at"]) == (True, 0.31, "i1", now)
    assert AIC.ai_check_text(rec) == "경고 표시 (점수 0.310 ≥ 기준 0.050, 모델 m)"
    assert AIC.ai_check_text({**rec, "warned": False}) == "기준 넘음 (점수 0.310 ≥ 기준 0.050, 모델 m)"
    assert AIC.ai_check_text(AIC.ai_check_record(AIC.check_images([], None), False, now)) == "AI 사용 불가"
    assert AIC.ai_check_text(None) == "AI 확인 안 함"
    assert AIC.ai_check_record(None, False, now) is None
    with pytest.raises(ValueError):
        AIC.ai_check_record(s, True, dt.datetime(2026, 12, 1))   # 시간대 없는 시각


# ----- 저장·리포트 연결 -----

@pytest.fixture
def db(tmp_path):
    d = FakeFirestore()
    d.put("users/er1", {"name": "응급의1", "role": "er"})
    C.create_case(d, ER, "MOCK-9001", C.now_utc() - dt.timedelta(hours=1), "흉통")
    C.add_image(d, ER, "C-0001", _png(), "chest.png", storage_root=tmp_path)
    return d


def _png():
    import io

    import numpy as np
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(np.zeros((8, 8), dtype=np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def _record(score, warned):
    return AIC.ai_check_record(AIC.check_images([("i1", "a")], by_image({"a": result(score)})), warned, C.now_utc())


def test_save_prelim_keeps_ai_check(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, ABSENT, "", _record(0.31, True))
    assert db.read("readings/C-0001_prelim")["ai_check"]["warned"] is True

    # 수정할 때 AI를 다시 돌리지 않았으면 이전 기록 유지, 다시 돌렸으면 새 기록
    A.save_prelim(db, ER, "C-0001", S.PRELIM_DONE, ABSENT, "메모만 수정")
    assert db.read("readings/C-0001_prelim")["ai_check"]["score"] == 0.31
    A.save_prelim(db, ER, "C-0001", S.PRELIM_DONE, PRESENT, "", _record(0.31, False))
    doc = db.read("readings/C-0001_prelim")
    assert doc["ai_check"]["warned"] is False and doc["finding"] == "present"


def test_save_prelim_without_ai_has_no_field(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, ABSENT)
    assert "ai_check" not in db.read("readings/C-0001_prelim")


def test_report_shows_ai_check(db):
    A.save_prelim(db, ER, "C-0001", S.RECEIVED, ABSENT, "", _record(0.31, True))
    r = R.load_case_report(db, "C-0001", processing_loader=lambda db, case, images: [])
    assert r["prelim"]["ai"] == "경고 표시 (점수 0.310 ≥ 기준 0.050, 모델 m)"
    assert "- AI 보조 확인: 경고 표시" in R.report_markdown(r)
