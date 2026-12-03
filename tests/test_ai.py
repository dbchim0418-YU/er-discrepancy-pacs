"""imaging/ai.py 테스트.

torch·torchxrayvision이 설치되지 않은 환경(requirements 반영 전)에서는 모델이 필요한 테스트를 건너뛴다.
모델 가중치(약 94MB)는 처음 실행할 때 ~/.torchxrayvision/에 받아진다.
"""
import numpy as np
import pytest

import imaging.ai as ai

needs_model = pytest.mark.skipif(not ai.is_available(), reason="torch·torchxrayvision 미설치")


@pytest.fixture(scope="module")
def xray():
    from pydicom.data import get_testdata_file

    from core.image_io import load_image

    return load_image(get_testdata_file("RG1_UNCR.dcm"))[0]   # 공개 테스트 흉부 X-ray 1841×1955


@pytest.mark.parametrize(
    "image",
    [
        np.zeros((64, 64), dtype=np.float32),     # uint8 아님
        np.zeros((64, 64, 3), dtype=np.uint8),    # 컬러
        np.zeros((10, 10), dtype=np.uint8),       # 너무 작음
    ],
)
def test_bad_image_is_rejected(image):
    with pytest.raises(ValueError):
        ai._check_image(image)


def test_threshold_and_names_are_fixed():
    assert ai.THRESHOLD == 0.05 and ai.TARGET == "Pneumothorax" and ai.INPUT_SIZE == 512


def test_missing_library_gives_clear_message(monkeypatch):
    monkeypatch.setattr(ai, "_model", None)
    monkeypatch.setattr(ai, "is_available", lambda: False)
    with pytest.raises(ai.AIUnavailable, match="설치되지 않았습니다"):
        ai.predict_pneumothorax(np.zeros((64, 64), dtype=np.uint8))


@needs_model
def test_preprocess_matches_model_input_rule(xray):
    x = ai.preprocess(xray)
    assert x.shape == (1, 512, 512) and x.dtype == np.float32
    assert -1024.5 <= x.min() and x.max() <= 1024.5        # 라이브러리 규칙: 밝기 −1024~1024


@needs_model
def test_predict_returns_score_flag_and_model_info(xray):
    r = ai.predict_pneumothorax(xray)
    assert set(r) == {"score", "flag", "threshold", "model", "version", "source"}
    assert 0.0 <= r["score"] <= 1.0
    assert r["flag"] == (r["score"] >= ai.THRESHOLD)
    assert r["model"] == "resnet50-res512-all" and r["threshold"] == 0.05


@needs_model
def test_same_image_gives_same_score(xray):
    assert ai.predict_pneumothorax(xray)["score"] == ai.predict_pneumothorax(xray)["score"]


@needs_model
def test_original_image_is_not_modified(xray):
    before = xray.copy()
    ai.predict_pneumothorax(xray)
    assert np.array_equal(xray, before)


@needs_model
def test_model_is_loaded_once():
    assert ai.load_model() is ai.load_model()


@needs_model
@pytest.mark.parametrize("raw, flag", [(0.0496, True), (0.0494, False), (0.05, True)])
def test_flag_uses_rounded_score(monkeypatch, raw, flag):
    """화면에 보이는 점수(소수 3자리)와 경고가 항상 맞는다: 0.0496 → 0.050 → 경고 (#51 리뷰 예찬, #56 리뷰 채민)."""
    import torch

    class FakeModel:
        pathologies = ["Atelectasis", ai.TARGET]

        def __call__(self, x):
            return torch.tensor([[0.0, raw]])
    monkeypatch.setattr(ai, "_model", FakeModel())
    r = ai.predict_pneumothorax(np.zeros((64, 64), dtype=np.uint8))
    assert r["flag"] is flag and r["flag"] == (r["score"] >= ai.THRESHOLD)
