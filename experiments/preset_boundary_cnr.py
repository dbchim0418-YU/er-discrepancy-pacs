"""실험 7. "흉막선 강조" 프리셋이 실제 기흉 경계를 얼마나 또렷하게 하나 (실제 SIIM-ACR 기흉 영상 + RLE 마스크)

질문: 주력 보기 모드 "흉막선 강조"(당시 CLAHE → Gaussian → Unsharp)가 실제 기흉 경계의 대비를 올리나?
      단계마다 얼마나 보태고, 어느 단계가 잡음을 키우나? (안내문 5쪽: "보기 좋아졌다"가 아니라 숫자로 비교)
결론: 세 지표 모두 CLAHE → Gaussian 2단계가 나아서 프리셋을 2단계로 바꿨다 (12/10 팀 결정).

방법
- 실험 5와 같은 기흉 영상(시드 7, 200장)을 쓴다.
- 정답 마스크(RLE)로 영역 두 개를 만든다.
  안쪽 띠: 기흉 영역(공기) 안 테두리에서 0~12픽셀
  바깥 띠: 기흉 영역 밖 테두리에서 0~12픽셀 (폐·흉벽)
- 지표
  경계 대비 = |바깥 띠 평균 − 안쪽 띠 평균|
  잡음      = 두 띠에서 std(영상 − GaussianBlur 5×5)    ← 실험 1·2와 같은 잡음 정의
  CNR       = 경계 대비 / 잡음                           ← 클수록 경계가 잡음보다 또렷
  (#64 리뷰, 예찬: 띠 안 잡음에는 경계선 자체의 날카로움도 섞여 Unsharp가 불리할 수 있다 → 두 가지를 더 잰다)
  먼 잡음     = 경계에서 15~40픽셀 떨어진 고리에서 잰 잡음 (실험 5와 같은 고리) → CNR(먼) = 경계 대비 / 먼 잡음
  경계 가파름 = 경계 ±2픽셀의 Sobel 크기 평균 / 고리의 Sobel 크기 평균  ← 경계가 주변 무늬보다 얼마나 가파른지
- 원본, 프리셋 1단계까지, 2단계까지, 3단계 전부, 비교용 CLAHE clip 4를 같은 영상에서 잰다.
- 작은 기흉(면적 하위 절반)과 큰 기흉을 나눠서도 보고, 영상마다 원본보다 CNR이 오른 비율을 센다.

한계: 바깥 띠에 폐 쪽(흉막선)과 흉벽 쪽이 섞여 있다. 표시 밝기(0~255) 기준이다. 학습용 영상(SIIM)만 썼다.

준비: data/siim/train-rle.csv, data/siim/dicom-images-train/
실행: 저장소 폴더에서  .venv/bin/python experiments/preset_boundary_cnr.py [장수, 기본 200]   (약 20초)
"""
import random
import sys

import cv2
import numpy as np

from _common import SIIM, require_siim
from core.image_io import load_image
from imaging.algorithms import run_steps
from imaging.rle import case_mask, load_rle_csv

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
SEED = 7          # 실험 5와 같은 영상
BAND = 12         # 띠 두께(픽셀)
K5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

require_siim()
cases = load_rle_csv(SIIM / "train-rle.csv")
dicoms = {p.stem: p for p in (SIIM / "dicom-images-train").rglob("*.dcm")}
positive = sorted(i for i, rs in cases.items() if i in dicoms and any(r.strip() != "-1" for r in rs))
random.seed(SEED)
sample = random.sample(positive, N)

# 이 실험 당시의 "흉막선 강조" 3단계를 그대로 적어 둔다. 이 결과로 프리셋을 2단계(CLAHE → Gaussian)로 바꿨으므로
# PRESETS에서 가져오면 표의 "3단계" 줄이 말없이 2단계가 된다 (12/10).
STEPS_3 = [
    {"algorithm": "clahe", "clip_limit": 2.0, "tile_size": 8},
    {"algorithm": "gaussian", "ksize": 5, "sigma": 0.0},
    {"algorithm": "unsharp", "amount": 1.0, "ksize": 5, "sigma": 0.0},
]
VARIANTS = {
    "원본": [],
    "CLAHE까지": STEPS_3[:1],
    "CLAHE → Gaussian (지금 프리셋)": STEPS_3[:2],
    "3단계 (예전 프리셋)": STEPS_3,
    "(비교) CLAHE clip 4만": [{"algorithm": "clahe", "clip_limit": 4.0, "tile_size": 8}],
}

rows = {name: [] for name in VARIANTS}   # (경계 대비, 잡음, CNR, 먼 잡음, CNR(먼), 경계 가파름)
areas = []
for image_id in sample:
    img, _ = load_image(dicoms[image_id].read_bytes(), dicoms[image_id].name)
    mask = case_mask([r for r in cases[image_id] if r.strip() != "-1"], 1024, 1024)
    if img.shape != mask.shape:
        continue
    dist_in = cv2.distanceTransform(mask, cv2.DIST_L2, 5)                          # 마스크 안 테두리까지 거리
    dist_out = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 5)  # 마스크 밖 테두리까지 거리
    inner = (mask > 0) & (dist_in <= BAND)
    outer = (mask == 0) & (dist_out <= BAND)
    if inner.sum() < 100 or outer.sum() < 100:
        continue
    areas.append(int(mask.sum()))
    bands = inner | outer
    dist = np.where(mask > 0, dist_in, dist_out)
    ring = (dist >= 15) & (dist <= 40)                                      # 경계에서 떨어진 고리 (실험 5)
    edge = (cv2.dilate(mask, K5) - cv2.erode(mask, K5)).astype(bool)        # 경계 ±2픽셀
    if ring.sum() < 200 or edge.sum() < 20:
        continue
    for name, chosen in VARIANTS.items():
        out = run_steps(img, chosen)[0] if chosen else img
        f = out.astype(np.float64)
        high = f - cv2.GaussianBlur(f, (5, 5), 0)
        noise, noise_far = high[bands].std(), high[ring].std()
        diff = abs(f[outer].mean() - f[inner].mean())
        grad = np.hypot(cv2.Sobel(f, cv2.CV_64F, 1, 0, ksize=3), cv2.Sobel(f, cv2.CV_64F, 0, 1, ksize=3))
        rows[name].append((diff, noise, diff / noise if noise > 0 else np.nan,
                           noise_far, diff / noise_far if noise_far > 0 else np.nan,
                           grad[edge].mean() / grad[ring].mean()))

small = np.array(areas) <= np.median(areas)
base = np.array(rows["원본"])
print(f"기흉 영상 {len(areas)}장 사용 (시드 {SEED}, 면적 중앙값 {np.median(areas):.0f}px), 띠 두께 {BAND}px\n")
print(f"{'처리':<24} | 경계 대비 | 잡음 | CNR 중앙값 | 작은 기흉 | 큰 기흉 | 원본보다 CNR 높은 영상")
for name, r in rows.items():
    a = np.array(r)
    better = "-" if name == "원본" else f"{np.mean(a[:, 2] > base[:, 2]) * 100:.0f}%"
    print(f"{name:<24} | {np.median(a[:, 0]):9.1f} | {np.median(a[:, 1]):4.2f} | {np.nanmedian(a[:, 2]):10.2f} |"
          f" {np.nanmedian(a[small, 2]):9.2f} | {np.nanmedian(a[~small, 2]):7.2f} | {better}")

print(f"\n{'처리':<24} | 먼 잡음 | CNR(먼) | 원본보다 CNR(먼) 높은 영상 | 경계 가파름")
for name, r in rows.items():
    a = np.array(r)
    better = "-" if name == "원본" else f"{np.mean(a[:, 4] > base[:, 4]) * 100:.0f}%"
    print(f"{name:<24} | {np.median(a[:, 3]):7.2f} | {np.nanmedian(a[:, 4]):7.2f} | {better:>25} | {np.median(a[:, 5]):10.2f}")
