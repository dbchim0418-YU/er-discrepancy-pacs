"""AI 판정 결과 저장·재사용. 주인: 주연

왜: JCloud 서버(2코어)에서 ResNet50-512 한 장 판정이 약 10.8초 걸린다(채민 측정, 맥은 0.2초).
    영상을 열 때마다 다시 계산하면 영상처리 화면과 판독 화면 경고가 매번 11초씩 늦게 뜬다.
방법: 영상마다 한 번만 계산해서 Firestore에 저장하고, 다음부터는 저장된 결과를 바로 쓴다.
      영상처리 화면(주연)과 판독 화면 경고(예찬 workflow/ai_check.py) 어느 쪽에서 먼저 열든 한 번만 계산된다.

Firestore ai_predictions/{문서 ID} 필드 (docs/data_model.md)
  문서 ID    {model}-v{version}-{image_hash 앞 32자}
  image_hash 영상 픽셀(load_image() 결과)의 SHA-256 → 같은 영상이면 같은 값.
             image_id가 아니라 픽셀로 찾아서, 케이스 영상이든 직접 올린 파일이든 같은 방식으로 쓰고
             함수 모양 predictor(image)도 그대로 둔다(예찬 check_images가 그대로 쓸 수 있음).
  score, flag, threshold, model, version, source   predict_pneumothorax() 결과 그대로
  image_shape [높이, 너비]
  created_at  처음 계산한 시각 (UTC)
모델·전처리·기준이 바뀌면 imaging/ai.py의 VERSION을 올린다 → 문서 ID가 달라져서 옛 결과를 쓰지 않는다.

DB를 쓸 수 없거나(연결 없음) 읽기·쓰기가 실패해도 판정은 그대로 계산해서 돌려준다(느려질 뿐 화면은 동작).
"""
from __future__ import annotations

import datetime as dt
import hashlib
from typing import Callable, Optional

import numpy as np

from imaging import ai as AI

AI_PREDICTIONS = "ai_predictions"
RESULT_KEYS = ("score", "flag", "threshold", "model", "version", "source")


def image_hash(image: np.ndarray) -> str:
    """영상 픽셀과 크기로 만든 SHA-256. 같은 영상이면 같은 값 (1024×1024 한 장 약 1ms)."""
    h = hashlib.sha256(f"{image.dtype}:{image.shape}".encode())
    h.update(np.ascontiguousarray(image).tobytes())
    return h.hexdigest()


def prediction_id(image: np.ndarray) -> str:
    return f"{AI.MODEL_WEIGHTS}-v{AI.VERSION}-{image_hash(image)[:32]}"


def _is_current(doc: Optional[dict]) -> bool:
    """저장된 결과가 지금 모델·버전으로 낸 것인지 (문서 ID로 이미 나뉘지만 한 번 더 확인)."""
    return bool(doc) and doc.get("model") == AI.MODEL_WEIGHTS and doc.get("version") == AI.VERSION \
        and all(k in doc for k in RESULT_KEYS)


def get_or_predict(db, image: np.ndarray, *, predictor: Optional[Callable] = None,
                   now: Optional[dt.datetime] = None) -> dict:
    """저장된 AI 결과가 있으면 그걸, 없으면 계산해서 저장하고 돌려준다.

    돌려주는 값: predict_pneumothorax()와 같은 키 + "cached"(저장된 결과를 썼으면 True)
    predictor: 테스트용으로 바꿔 끼울 수 있게 둠 (기본 AI.predict_pneumothorax)
    AI를 쓸 수 없으면 AI.AIUnavailable을 그대로 낸다 (저장하지 않음).
    """
    predictor = predictor or AI.predict_pneumothorax
    if db is None:
        return {**predictor(image), "cached": False}

    doc_id = prediction_id(image)
    ref = db.collection(AI_PREDICTIONS).document(doc_id)
    try:
        snap = ref.get()
        saved = snap.to_dict() if snap.exists else None
    except Exception:   # DB 읽기 실패 → 계산만 한다
        saved = None
    if _is_current(saved):
        return {**{k: saved[k] for k in RESULT_KEYS}, "cached": True}

    result = predictor(image)
    record = {
        **{k: result[k] for k in RESULT_KEYS},
        "image_hash": image_hash(image),
        "image_shape": [int(n) for n in image.shape],
        "created_at": now or dt.datetime.now(dt.timezone.utc),
    }
    try:
        ref.set(record)
    except Exception:   # 저장 실패해도 결과는 보여준다 (다음에 다시 계산)
        pass
    return {**{k: result[k] for k in RESULT_KEYS}, "cached": False}


def stored_predictor(db) -> Callable:
    """predictor(image) 모양 그대로 저장된 결과를 쓰는 함수. 예찬 check_images(images, predictor)에 넣으면 된다."""
    def predict(image: np.ndarray) -> dict:
        return get_or_predict(db, image)
    return predict


__all__ = ["AI_PREDICTIONS", "get_or_predict", "image_hash", "prediction_id", "stored_predictor"]
