"""실험 2. Unsharp amount 0.5·1·2 + Sobel 전처리 유무 (공개 테스트 영상) — PR #16

질문 1: amount를 키우면 선명도와 잡음이 어떻게 바뀌나? → 기본값 근거
질문 2: Sobel을 원본에 바로 쓰는 것과 Gaussian 후에 쓰는 것 중 어느 쪽이 경계가 잘 보이나?
지표
  선명도 = Sobel 크기(경계 세기)의 평균
  잡음   = std(영상 − GaussianBlur 5×5)
  Sobel  = 최댓값 기준(clip_percent=100, PR #16 당시 방식)으로 표시했을 때 밝은 픽셀(최댓값의 20% 이상) 비율
실행: 저장소 폴더에서  .venv/bin/python experiments/unsharp_amount.py
"""
import cv2
import numpy as np

from _common import public_xray
from imaging.algorithms import process


def sharpness(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return float(np.hypot(cv2.Sobel(x, cv2.CV_64F, 1, 0), cv2.Sobel(x, cv2.CV_64F, 0, 1)).mean())


def noise(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return float((x - cv2.GaussianBlur(x, (5, 5), 0)).std())


image, _ = public_xray()
print(f"{'설정':<22}{'선명도':>8}{'잡음':>8}")
print(f"{'원본':<22}{sharpness(image):>8.2f}{noise(image):>8.2f}")
for amount in [0.5, 1.0, 2.0]:
    out = process(image, {"algorithm": "unsharp", "amount": amount})
    print(f"{'unsharp amount ' + format(amount, 'g'):<22}{sharpness(out):>8.2f}{noise(out):>8.2f}")

print()
raw = process(image, {"algorithm": "sobel", "clip_percent": 100})
smooth = process(process(image, {"algorithm": "gaussian", "ksize": 7}), {"algorithm": "sobel", "clip_percent": 100})
for name, s in [("Sobel (원본에 바로)", raw), ("Sobel (Gaussian 7 후)", smooth)]:
    print(f"{name:<22} 밝은 픽셀 비율 {np.mean(s > 51) * 100:5.2f}%   평균 밝기 {s.mean():5.1f}")
