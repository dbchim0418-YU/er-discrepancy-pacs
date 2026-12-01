"""실험 4. SIIM-ACR RLE 해석 검증 (실제 데이터) — PR #18 / #18 리뷰(예찬)

SIIM-ACR 영상은 모두 1024×1024 정사각형이라 픽셀 순서(열/행)를 틀려도 오류 없이
마스크가 대각선으로 뒤집힌 자리에 그려진다. 그래서 세 가지로 확인한다.
  ① 공식 mask_functions.py의 rle2mask와 비교 (공식 결과는 [x][y] 순서라 .T를 해야 화면 방향)
  ② 우리 mask_to_rle로 되돌렸을 때 원래 문자열과 같은지
  ③ 실제 영상에서 마스크 안 평균 밝기: 열 방향(우리) vs 행 방향(틀린 경우).
     기흉은 공기라 어둡게 찍히므로 올바른 마스크가 더 어두워야 한다.
준비: data/siim/train-rle.csv, data/siim/dicom-images-train/, data/siim/official/mask_functions.py
실행: 저장소 폴더에서  .venv/bin/python experiments/rle_verification.py
"""
import importlib.util
import random

import numpy as np

from _common import SIIM, require_siim
from core.image_io import load_image
from imaging.rle import case_mask, load_rle_csv, mask_to_rle, rle_to_mask

require_siim()
cases = load_rle_csv(SIIM / "train-rle.csv")
lines = [r for rs in cases.values() for r in rs if r.strip() != "-1"]
print(f"train-rle.csv: 영상 {len(cases)}장, 기흉 RLE 줄 {len(lines)}개")

random.seed(0)
sample = random.sample(lines, 300)
official_file = SIIM / "official" / "mask_functions.py"
if official_file.exists():
    spec = importlib.util.spec_from_file_location("mask_functions", official_file)
    official = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(official)
    same_t = sum(np.array_equal(rle_to_mask(r, 1024, 1024), (official.rle2mask(r, 1024, 1024).T > 0).astype(np.uint8))
                 for r in sample)
    same_raw = sum(np.array_equal(rle_to_mask(r, 1024, 1024), (official.rle2mask(r, 1024, 1024) > 0).astype(np.uint8))
                   for r in sample)
    print(f"① 공식 rle2mask(...).T 와 같음: {same_t}/{len(sample)}  (전치 없이 같음: {same_raw}/{len(sample)})")
else:
    print("① 공식 mask_functions.py가 없어 건너뜀 (Kaggle 대회 Data 탭에서 받아 data/siim/official/에)")
back = sum(mask_to_rle(rle_to_mask(r, 1024, 1024)) == " ".join(r.split()) for r in sample)
print(f"② mask_to_rle로 되돌려 원래 문자열과 같음: {back}/{len(sample)}")

dicoms = {p.stem: p for p in (SIIM / "dicom-images-train").rglob("*.dcm")}
positive = sorted(i for i, rs in cases.items() if i in dicoms and any(r.strip() != "-1" for r in rs))
random.seed(1)
inside_col, inside_row, whole, darker = [], [], [], 0
for image_id in random.sample(positive, 200):
    img, _ = load_image(dicoms[image_id].read_bytes(), dicoms[image_id].name)
    m = case_mask([r for r in cases[image_id] if r.strip() != "-1"], 1024, 1024).astype(bool)
    col, row = img[m].mean(), img[m.T].mean()     # m.T = 행 방향으로 잘못 풀었을 때
    inside_col.append(col); inside_row.append(row); whole.append(img.mean())
    darker += col < row
print(f"③ 기흉 영상 200장, 마스크 안 평균 밝기(0~255): 열 방향(우리) {np.mean(inside_col):.1f} / "
      f"행 방향(틀린 경우) {np.mean(inside_row):.1f} / 영상 전체 {np.mean(whole):.1f}")
print(f"   열 방향 마스크가 더 어두운 영상: {darker}/200 ({darker / 2:.0f}%)")
