"""시연용 샘플 고르기. 주인: 채민

SIIM-ACR 학습 데이터(dicom-images-train + train-rle.csv)에서 시연용 영상을 골라
한 폴더에 복사하고, 고른 목록을 CSV로 남긴다. 같은 시드면 누가 돌려도 같은 영상이 골라진다.

  작은 기흉  : 기흉 면적이 작은 쪽(양성 영상 중 하위 5~25% 구간)에서 3장
               → 이 프로젝트의 주제인 "야간에 놓치기 쉬운 작은 기흉"
  큰 기흉    : 면적이 큰 쪽(상위 10% 구간)에서 3장 → 비교용
  정상       : 기흉 없음("-1")에서 4장

면적은 영상을 열지 않고 RLE 숫자만으로 계산한다(구간 길이의 합 = 기흉 픽셀 수).
가장 작은 0~5%는 점처럼 작은 표시라 시연에서 안 보일 수 있어 뺐다.

실행 (프로젝트 폴더에서):
  python scripts/pick_samples.py --data C:\\Users\\유채민\\Downloads\\siim --out data\\samples

결과:
  data/samples/*.dcm          고른 영상 (data/는 .gitignore라 GitHub에 안 올라감)
  data/samples/samples.csv    file, image_id, group, area_px, transfer_syntax, readable
  → samples.csv의 image_id 목록은 README/보고서에 적어 팀원이 같은 영상을 쓰게 한다.
"""
from __future__ import annotations

import argparse
import csv
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 프로젝트 폴더(core/)를 불러올 수 있게

NO_PNEUMOTHORAX = "-1"
GROUPS = {  # 이름: (장수, 양성 영상 중 면적 순위 구간 [시작, 끝) 비율)
    "small": (3, (0.05, 0.25)),
    "large": (3, (0.90, 1.00)),
}
NORMAL_COUNT = 4


def rle_area(rle: str) -> int:
    """SIIM RLE("간격 길이 간격 길이 ...")의 기흉 픽셀 수. "-1"이면 0."""
    rle = (rle or "").strip()
    if not rle or rle == NO_PNEUMOTHORAX:
        return 0
    numbers = [int(x) for x in rle.split()]
    if len(numbers) % 2:
        raise ValueError(f"RLE 숫자 개수가 홀수입니다: {rle[:40]}...")
    return sum(numbers[1::2])


def read_areas(csv_path: Path) -> dict[str, int]:
    """ImageId → 기흉 면적. 같은 영상에 줄이 여러 개면(영역 여러 개) 더한다."""
    areas: dict[str, int] = defaultdict(int)
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if len(header) < 2 or "ImageId" not in header[0]:
            raise ValueError(f"train-rle.csv 형식이 아닙니다(첫 줄: {header})")
        for row in reader:
            if len(row) < 2:
                continue
            areas[row[0].strip()] += rle_area(row[1])
    return dict(areas)


def choose(areas: dict[str, int], seed: int = 42) -> list[tuple[str, str, int]]:
    """(image_id, group, area) 목록. 순서: small → large → normal."""
    rng = random.Random(seed)
    positive = sorted((a, i) for i, a in areas.items() if a > 0)
    normal = sorted(i for i, a in areas.items() if a == 0)
    if len(positive) < 20 or len(normal) < NORMAL_COUNT:
        raise ValueError("양성·정상 영상이 너무 적습니다. 전체 train-rle.csv인지 확인하세요.")

    picked = []
    for group, (count, (lo, hi)) in GROUPS.items():
        band = positive[int(len(positive) * lo):int(len(positive) * hi)]
        for area, image_id in sorted(rng.sample(band, count)):
            picked.append((image_id, group, area))
    for image_id in sorted(rng.sample(normal, NORMAL_COUNT)):
        picked.append((image_id, "normal", 0))
    return picked


def find_dicoms(root: Path) -> dict[str, Path]:
    """dicom-images-train/아이디/아이디/아이디.dcm 처럼 깊이 들어 있어도 찾는다."""
    return {p.stem: p for p in root.rglob("*.dcm")}


def inspect(path: Path) -> tuple[str, bool]:
    """(Transfer Syntax 이름, 우리 코드로 읽히는지). Issue #3 확인용."""
    try:
        import pydicom

        ds = pydicom.dcmread(path)
        syntax = ds.file_meta.TransferSyntaxUID.name
    except Exception as exc:  # pydicom이 없거나 파일 손상
        return f"오류: {exc}", False
    try:
        from core.image_io import load_image

        load_image(path.read_bytes(), path.name)
        return syntax, True
    except Exception:
        return syntax, False


def main() -> None:
    ap = argparse.ArgumentParser(description="SIIM-ACR 시연용 샘플 고르기")
    ap.add_argument("--data", required=True, type=Path, help="압축을 푼 폴더(train-rle.csv가 있는 곳)")
    ap.add_argument("--out", default=Path("data/samples"), type=Path)
    ap.add_argument("--seed", default=42, type=int)
    args = ap.parse_args()

    csv_path = next(args.data.rglob("train-rle.csv"), None)
    if csv_path is None:
        raise SystemExit(f"{args.data} 아래에서 train-rle.csv를 찾지 못했습니다.")
    areas = read_areas(csv_path)
    positive = sum(1 for a in areas.values() if a > 0)
    print(f"train-rle.csv: 영상 {len(areas)}장 (기흉 있음 {positive}, 없음 {len(areas) - positive})")

    train_dir = next((p for p in args.data.rglob("dicom-images-train") if p.is_dir()), args.data)
    dicoms = find_dicoms(train_dir)
    print(f"DICOM 파일: {len(dicoms)}개")

    picked = [p for p in choose(areas, args.seed) if p[0] in dicoms]
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for n, (image_id, group, area) in enumerate(picked, 1):
        name = f"{n:02d}_{group}.dcm"
        shutil.copy2(dicoms[image_id], args.out / name)
        syntax, ok = inspect(args.out / name)
        rows.append({"file": name, "image_id": image_id, "group": group, "area_px": area,
                     "transfer_syntax": syntax, "readable": ok})
        print(f"  {name:16} {group:6} 면적 {area:>7}px  {syntax}  {'읽힘' if ok else '안 읽힘'}")

    with open(args.out / "samples.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n{len(rows)}장 → {args.out} (목록: samples.csv)")
    if not all(r["readable"] for r in rows):
        print("⚠ 안 읽히는 영상이 있습니다. Issue #3: 디코더 추가가 필요한지 확인하세요.")


if __name__ == "__main__":
    main()
