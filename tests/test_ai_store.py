"""imaging/ai_store.py: AI 결과를 한 번만 계산해 저장하고 재사용하는지 (가짜 모델·가짜 DB, torch 필요 없음)."""
import datetime as dt

import numpy as np
import pytest

from imaging import ai as AI
from imaging import ai_store as S
from tests.fake_firestore import FakeFirestore

NOW = dt.datetime(2026, 12, 2, tzinfo=dt.timezone.utc)


class CountingModel:
    """predict_pneumothorax 대신 쓰는 가짜 모델. 몇 번 불렸는지 센다."""

    def __init__(self, score=0.08):
        self.calls, self.score = 0, score

    def __call__(self, image):
        self.calls += 1
        return {"score": self.score, "flag": self.score >= AI.THRESHOLD, "threshold": AI.THRESHOLD,
                "model": AI.MODEL_WEIGHTS, "version": AI.VERSION, "source": AI.MODEL_SOURCE}


def _img(seed=0, shape=(64, 64)):
    return np.random.default_rng(seed).integers(0, 256, shape, dtype=np.uint8)


def test_hash_same_image_same_value_different_image_different_value():
    a = _img(0)
    assert S.image_hash(a) == S.image_hash(a.copy())
    assert S.image_hash(a) != S.image_hash(_img(1))
    # 픽셀 바이트가 같아도 모양이 다르면 다른 영상
    assert S.image_hash(a) != S.image_hash(a.reshape(32, 128))


def test_prediction_id_contains_model_and_version():
    pid = S.prediction_id(_img())
    assert pid.startswith(f"{AI.MODEL_WEIGHTS}-v{AI.VERSION}-") and "/" not in pid


def test_first_call_predicts_and_saves_second_uses_saved():
    db, model, img = FakeFirestore(), CountingModel(), _img()
    r1 = S.get_or_predict(db, img, predictor=model, now=NOW)
    r2 = S.get_or_predict(db, img.copy(), predictor=model, now=NOW)
    assert model.calls == 1
    assert r1["cached"] is False and r2["cached"] is True
    assert {k: r1[k] for k in S.RESULT_KEYS} == {k: r2[k] for k in S.RESULT_KEYS}
    doc = db.collection(S.AI_PREDICTIONS).document(S.prediction_id(img)).get().to_dict()
    assert doc["score"] == 0.08 and doc["flag"] is True and doc["image_shape"] == [64, 64]
    assert doc["image_hash"] == S.image_hash(img) and doc["created_at"] == NOW


def test_different_images_each_predicted_once():
    db, model = FakeFirestore(), CountingModel()
    for seed in (0, 1, 0, 1):
        S.get_or_predict(db, _img(seed), predictor=model, now=NOW)
    assert model.calls == 2


def test_old_version_result_is_not_used(monkeypatch):
    db, model, img = FakeFirestore(), CountingModel(), _img()
    S.get_or_predict(db, img, predictor=model, now=NOW)
    monkeypatch.setattr(AI, "VERSION", "2")          # 모델·기준을 바꿔 버전을 올리면
    model2 = CountingModel()
    r = S.get_or_predict(db, img, predictor=model2, now=NOW)
    assert model2.calls == 1 and r["cached"] is False


def test_broken_saved_doc_is_recomputed():
    db, model, img = FakeFirestore(), CountingModel(), _img()
    db.collection(S.AI_PREDICTIONS).document(S.prediction_id(img)).set({"model": AI.MODEL_WEIGHTS})
    r = S.get_or_predict(db, img, predictor=model, now=NOW)
    assert model.calls == 1 and r["cached"] is False and r["score"] == 0.08


def test_without_db_just_predicts():
    model = CountingModel()
    r = S.get_or_predict(None, _img(), predictor=model)
    assert model.calls == 1 and r["cached"] is False


class BrokenDB:
    """읽기·쓰기가 모두 실패하는 DB."""

    def collection(self, name):
        return self

    def document(self, doc_id):
        return self

    def get(self):
        raise RuntimeError("DB 연결 끊김")

    def set(self, data):
        raise RuntimeError("DB 연결 끊김")


def test_db_failure_still_returns_result():
    model = CountingModel()
    r = S.get_or_predict(BrokenDB(), _img(), predictor=model)
    assert model.calls == 1 and r["score"] == 0.08 and r["cached"] is False


def test_ai_unavailable_is_raised_and_not_saved():
    db = FakeFirestore()

    def unavailable(image):
        raise AI.AIUnavailable("설치 안 됨")
    with pytest.raises(AI.AIUnavailable):
        S.get_or_predict(db, _img(), predictor=unavailable)
    assert not list(db.collection(S.AI_PREDICTIONS).stream())


def test_stored_predictor_has_same_shape_as_predict_pneumothorax(monkeypatch):
    """예찬 check_images(images, predictor)에 그대로 넣을 수 있다: predictor(image) → 같은 키."""
    db, model = FakeFirestore(), CountingModel()
    monkeypatch.setattr(AI, "predict_pneumothorax", model)
    predict = S.stored_predictor(db)
    r1, r2 = predict(_img()), predict(_img())
    assert model.calls == 1
    assert set(S.RESULT_KEYS) <= set(r1) and r2["cached"] is True
