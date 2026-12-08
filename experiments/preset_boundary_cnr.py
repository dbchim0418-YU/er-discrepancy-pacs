"""실험 7. "흉막선 강조" 프리셋이 실제 기흉 경계를 얼마나 또렷하게 하나 (실제 SIIM-ACR 기흉 영상 + RLE 마스크)

질문: 주력 보기 모드 "흉막선 강조"(CLAHE → Gaussian → Unsharp)가 실제 기흉 경계의 대비를 올리나?
      단계마다 얼마나 보태고, 어느 단계가 잡음을 키우나? (안내문 5쪽: "보기 좋아졌다"가 아니라 숫자로 비교)

방법
- 실험 5와 같은 기흉 영상(시드 7, 200장)을 쓴다.
- 정답 마스크(RLE)로 영역 두 개를 만든다.
  안쪽 띠: 기흉 영역(공기) 안 테두리에서 0~12픽셀
  바깥 띠: 기흉 영역 밖 테두리에서 0~12픽셀 (폐·흉벽)
- 지표
  경계 대비 = |바깥 띠 평균 − 안쪽 띠 평균|
  잡음      = 두 띠에서 std(영상 − GaussianBlur 5×5)    ← 실험 1·2와 같은 잡음 정의
  CNR       = 경계 대비 / 잡음                           ← 클수록 경계가 잡음보다 또렷
- 원본, 프리셋 1단계까지, 2단계까지, 3단계 전부, 비교용 CLAHE clip 4를 같은 영상에서 잰다.
- 작은 기흉(면적 하위 절반)과 큰 기흉을 나눠서도 보고, 영상마다 원본보다 CNR이 오른 비율을 센다.

한계: 바깥 띠에 폐 쪽(흉막선)과 흉벽 쪽이 섞여 있다. 표시 밝기(0~255) 기준이다. 학습용 영상(SIIM)만 썼다.

준비: data/siim/train-rle.csv, data/siim/dicom-images-train/
실행: 저장소 폴더에서  .venv/bin/python experiments/preset_boundary_cnr.py [장수, 기본 200]   (약 15초)
"""
import random
import sys

import cv2
import numpy as np

from _common import SIIM, require_siim
from core.image_io import load_image
from imaging.algorithms import PRESETS, run_steps
from imaging.rle import case_mask, load_rle_csv

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
SEED = 7          # 실험 5와 같은 영상
BAND = 12         # 띠 두께(픽셀)

require_siim()
cases = load_rle_csv(SIIM / "train-rle.csv")
dicoms = {p.stem: p for p in (SIIM / "dicom-images-train").rglob("*.dcm")}
positive = sorted(i for i, rs in cases.items() if i in dicoms and any(r.strip() != "-1" for r in rs))
random.seed(SEED)
sample = random.sample(positive, N)

steps = PRESETS["흉막선 강조"]
VARIANTS = {
    "원본": [],
    "CLAHE까지": steps[:1],
    "CLAHE → Gaussian까지": steps[:2],
    "흉막선 강조 (3단계)": steps,
    "(비교) CLAHE clip 4만": [{"algorithm": "clahe", "clip_limit": 4.0, "tile_size": 8}],
}

rows = {name: [] for name in VARIANTS}   # (경계 대비, 잡음, CNR)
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
    for name, chosen in VARIANTS.items():
        out = run_steps(img, chosen)[0] if chosen else img
        f = out.astype(np.float64)
        noise = (f - cv2.GaussianBlur(f, (5, 5), 0))[bands].std()
        diff = abs(f[outer].mean() - f[inner].mean())
        rows[name].append((diff, noise, diff / noise if noise > 0 else np.nan))

small = np.array(areas) <= np.median(areas)
print(f"기흉 영상 {len(areas)}장 사용 (시드 {SEED}, 면적 중앙값 {np.median(areas):.0f}px), 띠 두께 {BAND}px\n")
print(f"{'처리':<20} | 경계 대비 | 잡음 | CNR 중앙값 | 작은 기흉 | 큰 기흉 | 원본보다 CNR 높은 영상")
base = np.array(rows["원본"])
for name, r in rows.items():
    a = np.array(r)
    better = "-" if name == "원본" else f"{np.mean(a[:, 2] > base[:, 2]) * 100:.0f}%"
    print(f"{name:<20} | {np.median(a[:, 0]):9.1f} | {np.median(a[:, 1]):4.2f} | {np.nanmedian(a[:, 2]):10.2f} |"
          f" {np.nanmedian(a[small, 2]):9.2f} | {np.nanmedian(a[~small, 2]):7.2f} | {better}")
