"""실험 5. Sobel clip_percent 98~100 비교 (실제 SIIM-ACR 기흉 영상 + RLE 마스크) — PR #26 리뷰(예찬)

질문: Sobel 표시 기준(clip_percent)을 몇으로 두면 기흉 경계가 가장 잘 구별되나? (예찬 #26 리뷰: 99 vs 99.5)

방법
- 기흉 있는 영상을 무작위로 N장 고른다(시드 고정 → 누가 돌려도 같은 영상).
- 처리: Gaussian(ksize 7) → Sobel(ksize 3, clip_percent = 98 / 99 / 99.5 / 99.9 / 100)
  (Gaussian을 먼저 하는 이유: PR #16 실험에서 잡음 점이 최댓값을 차지했음)
- 영역 두 개를 정답 마스크(RLE)로 만든다.
  경계 띠  : 마스크 테두리 ±2픽셀 (기흉 경계 = 흉막선 쪽 + 흉벽 쪽)
  주변 배경: 마스크 테두리에서 15~40픽셀 떨어진 고리 (경계가 아닌 근처 폐·흉벽 조직)
- 지표
  CNR = (경계 띠 평균 − 배경 평균) / 배경 표준편차   ← 클수록 경계가 배경보다 또렷
  경계 밝기 = 경계 띠 평균(0~255)                    ← 화면에서 얼마나 밝게 보이나
  경계 포화 = 경계 띠 중 255로 잘린 비율             ← 선이 같이 잘려 정보가 사라지는 정도
- 작은 기흉(면적 하위 절반)과 큰 기흉을 나눠서도 본다.

한계: 경계 띠에는 흉막선뿐 아니라 흉벽 쪽 경계도 들어간다. 표시 밝기(0~255) 기준이다.

준비: data/siim/train-rle.csv, data/siim/dicom-images-train/
실행: 저장소 폴더에서  .venv/bin/python experiments/sobel_clip_cnr.py [장수, 기본 200]
"""
import random
import sys

import cv2
import numpy as np

from _common import SIIM, require_siim
from core.image_io import load_image
from imaging.algorithms import process
from imaging.rle import case_mask, load_rle_csv

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
CLIPS = [98.0, 99.0, 99.5, 99.9, 100.0]
SEED = 7

require_siim()
cases = load_rle_csv(SIIM / "train-rle.csv")
dicoms = {p.stem: p for p in (SIIM / "dicom-images-train").rglob("*.dcm")}
positive = sorted(i for i, rs in cases.items() if i in dicoms and any(r.strip() != "-1" for r in rs))
random.seed(SEED)
sample = random.sample(positive, N)

k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
rows = []   # (면적, clip, cnr, 경계 밝기, 경계 포화)
for image_id in sample:
    img, _ = load_image(dicoms[image_id].read_bytes(), dicoms[image_id].name)
    mask = case_mask([r for r in cases[image_id] if r.strip() != "-1"], 1024, 1024)
    edge = (cv2.dilate(mask, k) - cv2.erode(mask, k)).astype(bool)                 # 테두리 ±2px
    dist_out = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 5)  # 마스크 밖까지 거리
    dist_in = cv2.distanceTransform(mask, cv2.DIST_L2, 5)                          # 마스크 안까지 거리
    dist = np.where(mask > 0, dist_in, dist_out)
    ring = (dist >= 15) & (dist <= 40)
    if edge.sum() < 20 or ring.sum() < 200:
        continue
    smooth = process(img, {"algorithm": "gaussian", "ksize": 7})
    for clip in CLIPS:
        s = process(smooth, {"algorithm": "sobel", "clip_percent": clip}).astype(np.float64)
        bg_std = s[ring].std()
        cnr = (s[edge].mean() - s[ring].mean()) / bg_std if bg_std > 0 else np.nan
        rows.append((int(mask.sum()), clip, cnr, s[edge].mean(), (s[edge] >= 255).mean() * 100))

data = np.array(rows, dtype=float)
areas = np.unique(data[:, 0])
cut = np.median(areas)
used = len(areas)
print(f"기흉 영상 {used}장 사용 (시드 {SEED}, 면적 중앙값 {cut:.0f}px = 영상의 {cut / 1024 ** 2 * 100:.2f}%)\n")
print(f"{'clip':>6} | {'CNR 중앙값':>9} {'(작은 기흉)':>10} {'(큰 기흉)':>9} | {'경계 밝기':>8} | {'경계 포화 %':>10}")
for clip in CLIPS:
    d = data[data[:, 1] == clip]
    small, large = d[d[:, 0] <= cut], d[d[:, 0] > cut]
    print(f"{clip:>6} | {np.nanmedian(d[:, 2]):>9.2f} {np.nanmedian(small[:, 2]):>10.2f} {np.nanmedian(large[:, 2]):>9.2f}"
          f" | {np.median(d[:, 3]):>8.1f} | {np.median(d[:, 4]):>10.1f}")

# 같은 영상에서 clip을 바꿨을 때 CNR이 오르는지 내리는지 (영상마다 짝지어 비교)
by_clip = {c: data[data[:, 1] == c][:, 2] for c in CLIPS}
for a, b in [(99.0, 99.5), (99.5, 99.9), (99.0, 100.0)]:
    better = np.mean(by_clip[b] > by_clip[a]) * 100
    print(f"\n같은 영상에서 clip {b}이 {a}보다 CNR이 높은 비율: {better:.0f}%", end="")
print()
