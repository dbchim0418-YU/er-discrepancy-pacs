"""AI 기흉 분류 (보조 판정). 주인: 주연

교수님 정정 공지(2026-12-01): AI 모델을 활용한 task 1개를 "영상 입력 → AI 추론 → 결과 표시"로 연결한다.
이 프로젝트의 task = 분류: 흉부 X-ray 한 장 → 기흉(Pneumothorax) 점수 0~1.

모델: TorchXRayVision ResNet50, 512×512 입력, 공개 사전학습 가중치 "resnet50-res512-all"
      https://github.com/mlmed/torchxrayvision (Apache-2.0). 직접 학습하지 않고 그대로 쓴다.
  입력  흑백 1채널, 가운데를 정사각형으로 자른 뒤 512×512, 밝기 −1024~1024 (라이브러리 규칙)
  출력  소견 18종 점수. 그중 "Pneumothorax" 하나만 쓴다.
        이 모델은 소견마다 "0.5 = 판정 기준"이 되도록 보정한 값을 내지만, 우리 데이터(SIIM-ACR)에서는
        기흉 영상도 대부분 0.5 아래라 그대로 쓰면 놓치는 게 많았다. 그래서 경고 기준을 따로 정했다.

경고 기준 THRESHOLD = 0.05  (experiments/ai_threshold.py)
  ① 기준 정하기 세트(SIIM 기흉 300 + 정상 300, 시드 11)에서 기준값별 표를 보고 0.05를 골랐다.
  ② 겹치지 않는 성능 재기 세트(기흉 300 + 정상 300, 시드 12)에서 0.05로 재면
     기흉을 찾은 비율 85%(256/300, 작은 기흉 85%), 정상을 정상으로 본 비율 78%(234/300), AUC 0.896.
     (같은 세트로 정하고 재면 89%로 좋게 나왔다 — PR #51 리뷰, 채민)
  응급실 보조 판독은 "놓치는 것"이 더 위험해서 찾는 비율을 우선했다. 경고는 진단이 아니라 "다시 확인" 신호다.

한계 (보고서에 기록)
  - 이 모델의 학습 데이터에 SIIM-ACR이 들어 있어(가중치 파일 이름 pc-nih-rsna-siim-vin) SIIM에서 잰 성능
    (②에서 AUC 0.896)은 과대평가일 수 있다. SIIM 라벨로 학습하지 않은 DenseNet121-224는 ②에서 AUC 0.772였다.
  - 다만 SIIM 영상은 NIH ChestX-ray14에서 나왔고(예찬 문헌 확인), 두 모델 모두 NIH로 학습해서
    DenseNet도 같은 영상을 봤을 수 있다. 그래서 두 숫자 모두 새 영상에서의 성능보다 높게 나왔을 수 있다.
  - 위치는 알려 주지 않는다(분류). 정상을 기흉으로 보는 경우도 있다.

torch·torchxrayvision은 무거워서 필요할 때(처음 추론할 때)만 불러온다. 설치되지 않은 환경에서도
앱의 다른 기능은 그대로 동작하고, 이 파일의 함수만 AIUnavailable을 낸다.
가중치(약 94MB)는 처음 불러올 때 GitHub 릴리스에서 ~/.torchxrayvision/에 받아진다.
"""
from __future__ import annotations

import threading

import numpy as np

MODEL_WEIGHTS = "resnet50-res512-all"
MODEL_NAME = "TorchXRayVision ResNet50 (512×512, 공개 사전학습)"
MODEL_SOURCE = "https://github.com/mlmed/torchxrayvision (Apache-2.0)"
INPUT_SIZE = 512
TARGET = "Pneumothorax"
THRESHOLD = 0.05
VERSION = "1"   # 모델·전처리·기준이 바뀌면 올린다 (처리 이력의 VERSIONS와 같은 생각)

_lock = threading.Lock()
_model = None


class AIUnavailable(RuntimeError):
    """AI 모델을 쓸 수 없음(라이브러리 미설치, 가중치 다운로드 실패 등). 메시지를 화면에 그대로 보여준다."""


def is_available() -> bool:
    """torch·torchxrayvision이 설치돼 있는지 (모델을 불러오지는 않는다)."""
    import importlib.util

    return all(importlib.util.find_spec(m) is not None for m in ("torch", "torchxrayvision"))


def load_model():
    """모델을 한 번만 불러와서 계속 재사용한다. 여러 사용자가 동시에 불러도 한 번만 불러오게 잠근다."""
    global _model
    if _model is not None:
        return _model
    with _lock:
        if _model is None:
            if not is_available():
                raise AIUnavailable("AI 모델 라이브러리(torch, torchxrayvision)가 설치되지 않았습니다.")
            try:
                import torchxrayvision as xrv

                model = xrv.models.ResNet(weights=MODEL_WEIGHTS)
                model.eval()
            except Exception as exc:   # 가중치 다운로드 실패(인터넷 없음) 등
                raise AIUnavailable(f"AI 모델을 불러오지 못했습니다: {exc}") from exc
            if TARGET not in model.pathologies:
                raise AIUnavailable(f"모델 출력에 {TARGET}이 없습니다.")
            _model = model
    return _model


def preprocess(image: np.ndarray) -> np.ndarray:
    """load_image()의 흑백 uint8 영상 → 모델 입력 (1, 512, 512) float32, 밝기 −1024~1024."""
    _check_image(image)
    import torchvision
    import torchxrayvision as xrv

    x = xrv.utils.normalize(image.astype(np.float32), 255)[None, ...]       # 0~255 → −1024~1024
    tf = torchvision.transforms.Compose([xrv.datasets.XRayCenterCrop(), xrv.datasets.XRayResizer(INPUT_SIZE)])
    return tf(x).astype(np.float32)


def predict_pneumothorax(image: np.ndarray) -> dict:
    """흉부 X-ray 한 장의 기흉 점수.

    image: core.image_io.load_image()가 돌려준 흑백 uint8 2차원 배열
    돌려주는 값:
      score      기흉 점수 0~1 (클수록 기흉 쪽)
      flag       score >= threshold 이면 True → "기흉 의심, 다시 확인"
      threshold  경고 기준 (0.05)
      model, version, source  어떤 모델로 낸 결과인지 (기록·리포트용)
    """
    model = load_model()
    import torch

    x = torch.from_numpy(preprocess(image))[None, ...]                     # (1, 1, 512, 512)
    with torch.no_grad():
        out = model(x)[0, model.pathologies.index(TARGET)]
    # 화면에 보이는 자리(소수 3자리, 영상처리·판독 화면 모두 :.3f)로 반올림한 점수로 경고를 정한다.
    # 그래야 화면에 "0.050"인데 경고가 안 뜨는 일이 없다 (#51 리뷰 예찬, #56 리뷰 채민)
    score = round(float(np.clip(float(out), 0.0, 1.0)), 3)
    return {
        "score": score,
        "flag": score >= THRESHOLD,
        "threshold": THRESHOLD,
        "model": MODEL_WEIGHTS,
        "version": VERSION,
        "source": MODEL_SOURCE,
    }


def _check_image(image) -> None:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 2:
        raise ValueError("AI 입력 영상은 흑백 uint8 2차원 배열이어야 합니다.")
    if min(image.shape) < 32:
        raise ValueError(f"영상이 너무 작습니다: {image.shape}")
