"""시연용 샘플 고르기. 주인: 채민

SIIM-ACR 학습 데이터(dicom-images-train + train-rle.csv)에서 시연용 영상을 골라
한 폴더에 복사하고, 고른 목록을 CSV로 남긴다. 같은 시드면 누가 돌려도 같은 영상이 골라진다.

  작은 기흉  : 기흉 면적이 작은 쪽(양성 영상 중 하위 5~25% 구간)에서 3장
               → 이 프로젝트의 주제인 "야간에 놓치기 쉬운 작은 기흉"
  큰 기흉    : 면적이 큰 쪽(상위 10% 구간)에서 3장 → 비교용
  정상       : 기흉 없음("-1")에서 4장

면적은 영상을 열지 않고 RLE로 계산한다. 한 영상에 기흉 영역(RLE 줄)이 여러 개면
마스크를 합친(합집합) 픽셀 수를 쓴다 → imaging/rle.py의 rank_by_area()와 같은 정의라
보고서의 "면적"이 하나로 통일된다 (#27 주연 리뷰). 예전 방식(줄마다 길이를 더함)은
영역이 겹치면 겹친 부분을 두 번 센다. --compare로 두 방식의 선택 결과를 비교할 수 있다.
가장 작은 0~5%는 점처럼 작은 표시라 시연에서 안 보일 수 있어 뺐다.
DICOM 폴더에 실제로 있는 영상 중에서만 고른다(없는 영상을 골라 10장보다 적어지지 않게).

확정 샘플: 팀이 쓰는 10장은 data/demo_samples.csv에 영상 ID로 적어 둔다.
SIIM 영상 ID와 정답 마스크 면적도 대회 데이터에서 나온 자료라 GitHub에 올리지 않는다
(data/는 .gitignore, 12/3 교수님 답장·대회 규칙 7절 B). 파일은 규칙에 동의한 팀원끼리만 주고받는다.
이 파일이 있으면 기본으로 그 10장을 복사하므로, 고르는 방식이 바뀌어도 누가 돌려도 같은 10장이 나온다.
(#27의 10장은 합집합 면적으로 다시 재도 모두 원래 그룹 구간 안이라 그대로 확정했다: --compare)

실행 (프로젝트 폴더에서):
  python scripts/pick_samples.py --data C:\\Users\\유채민\\Downloads\\archive --out data\\samples
  python scripts/pick_samples.py --data ... --compare     예전 방식과 비교 + 확정 샘플 구간 검사 (복사 안 함)
  python scripts/pick_samples.py --data ... --repick      확정 샘플을 무시하고 새로 고르기
  python scripts/pick_samples.py --freeze                 data/samples/samples.csv를 확정 샘플로 저장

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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 프로젝트 폴더(core/)를 불러올 수 있게

NO_PNEUMOTHORAX = "-1"
GROUPS = {  # 이름: (장수, 양성 영상 중 면적 순위 구간 [시작, 끝) 비율)
    "small": (3, (0.05, 0.25)),
    "large": (3, (0.90, 1.00)),
}
NORMAL_COUNT = 4
FIXED_SAMPLES = Path(__file__).resolve().parents[1] / "data" / "demo_samples.csv"   # 팀 확정 샘플 (GitHub에 안 올림)
FIXED_FIELDS = ["file", "image_id", "group", "area_px"]


def rle_area(rle: str) -> int:
    """SIIM RLE("간격 길이 간격 길이 ...")의 기흉 픽셀 수. "-1"이면 0."""
    rle = (rle or "").strip()
    if not rle or rle == NO_PNEUMOTHORAX:
        return 0
    numbers = [int(x) for x in rle.split()]
    if len(numbers) % 2:
        raise ValueError(f"RLE 숫자 개수가 홀수입니다: {rle[:40]}...")
    return sum(numbers[1::2])


def read_areas_sum(csv_path: Path) -> dict[str, int]:
    """예전 방식: ImageId → 줄마다 구간 길이를 더한 값. 영역이 겹치면 두 번 센다. --compare 비교용."""
    from imaging.rle import load_rle_csv

    return {image_id: sum(rle_area(r) for r in rles) for image_id, rles in load_rle_csv(csv_path).items()}


def read_areas(csv_path: Path) -> dict[str, int]:
    """ImageId → 기흉 면적(픽셀 수). 영역이 여러 개면 마스크 합집합. 기흉 없음은 0.

    imaging/rle.py의 load_rle_csv() + rank_by_area()를 그대로 쓴다 (면적 정의를 하나로).
    """
    from imaging.rle import load_rle_csv, rank_by_area

    cases = load_rle_csv(csv_path)
    areas = {image_id: 0 for image_id in cases}
    areas.update({row["image_id"]: row["area"] for row in rank_by_area(cases)})
    return areas


def only_available(areas: dict[str, int], available) -> dict[str, int]:
    """DICOM 파일이 실제로 있는 영상만 남긴다. 고른 뒤에 거르면 말없이 10장보다 적어진다 (#27 주연 리뷰)."""
    return {image_id: a for image_id, a in areas.items() if image_id in available}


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


def old_choice(csv_path: Path, dicoms, seed: int) -> list[tuple[str, str, int]]:
    """#27에서 실제로 고른 방식을 그대로 재현: 길이 합 면적으로 전체에서 고른 뒤, DICOM 없는 영상을 뺀다."""
    return [p for p in choose(read_areas_sum(csv_path), seed) if p[0] in dicoms]


def current_samples(out_dir: Path) -> list[dict] | None:
    """이미 만든 data/samples/samples.csv의 행 목록 (없으면 None)."""
    path = out_dir / "samples.csv"
    if not path.exists():
        return None
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def group_check(areas: dict[str, int], samples: list[dict]) -> list[dict]:
    """지금 샘플이 합집합 면적 기준으로도 원래 그룹 구간(작은 기흉 5~25% 등)에 들어가는지 확인한다.

    돌려주는 값: [{"file", "image_id", "group", "area", "rank_pct"(양성 중 면적 순위 %), "ok"}, ...]
    """
    positive = sorted(a for a in areas.values() if a > 0)
    rows = []
    for row in samples:
        image_id, group = row["image_id"], row["group"]
        area = areas.get(image_id, 0)
        if group == "normal":
            rank_pct, ok = None, area == 0
        else:
            below = sum(1 for a in positive if a < area)        # 나보다 작은 양성 영상 수
            rank_pct = below / len(positive) * 100
            lo, hi = GROUPS[group][1]
            ok = area > 0 and lo * 100 <= rank_pct < hi * 100
        rows.append({"file": row["file"], "image_id": image_id, "group": group,
                     "area": area, "rank_pct": rank_pct, "ok": ok})
    return rows


def read_fixed(path: Path = FIXED_SAMPLES) -> list[dict] | None:
    """확정 샘플 목록 (없으면 None)."""
    if not path.exists():
        return None
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def freeze(samples_csv: Path, path: Path = FIXED_SAMPLES) -> int:
    """samples.csv에서 file·image_id·group·area_px만 뽑아 확정 샘플 파일로 저장한다. 저장한 장수를 돌려준다."""
    with open(samples_csv, newline="", encoding="utf-8") as f:
        rows = [{k: r[k] for k in FIXED_FIELDS} for r in csv.DictReader(f)]
    if not rows:
        raise ValueError(f"{samples_csv}가 비어 있습니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIXED_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def fixed_choice(fixed: list[dict], areas: dict[str, int], dicoms) -> list[tuple[str, str, int]]:
    """확정 샘플을 choose()와 같은 형태로. 파일이 없거나 RLE에 없는 영상이 있으면 멈춘다(말없이 줄지 않게)."""
    missing = [r["image_id"] for r in fixed if r["image_id"] not in dicoms or r["image_id"] not in areas]
    if missing:
        raise SystemExit(f"확정 샘플 중 데이터에 없는 영상이 있습니다: {missing}")
    return [(r["image_id"], r["group"], areas[r["image_id"]]) for r in fixed]


def compare(csv_path: Path, areas: dict[str, int], dicoms, seed: int, out_dir: Path) -> None:
    """지금 방식으로 고를 10장을 #27 방식(=지금 팀이 쓰는 샘플)과 나란히 보여준다. 파일은 복사하지 않는다."""
    old_areas = read_areas_sum(csv_path)
    overlap = sum(1 for i, a in areas.items() if a > 0 and a != old_areas.get(i))
    print(f"\n영역이 겹쳐서 두 방식 면적이 다른 영상: {overlap}장")

    new_pick, old_pick = choose(areas, seed), old_choice(csv_path, dicoms, seed)
    print(f"{'번호':4} {'그룹':6} {'지금(합집합)':>22} {'#27 방식(길이 합)':>22}  같음")
    for n in range(max(len(new_pick), len(old_pick))):
        a = new_pick[n] if n < len(new_pick) else ("-", "-", 0)
        b = old_pick[n] if n < len(old_pick) else ("-", "-", 0)
        same = "O" if a[0] == b[0] else "X"
        print(f"{n + 1:02d}   {a[1]:6} {a[0][-12:]:>12} {a[2]:>8}px {b[0][-12:]:>12} {b[2]:>8}px  {same}")

    new_ids, old_ids = [p[0] for p in new_pick], [p[0] for p in old_pick]
    changed = len(set(new_ids) - set(old_ids))   # 새로 들어오는 영상 수 (순서만 바뀐 건 다름으로 안 셈)
    print("\n결과: " + ("10장 모두 같음 → 지금 샘플 그대로" if changed == 0
                         else f"{changed}장 다름 → 어느 쪽으로 할지 팀과 정하기"))

    existing = current_samples(out_dir)
    if existing is None:
        return
    print(f"\n지금 샘플({out_dir / 'samples.csv'})을 합집합 면적으로 다시 재면:")
    checks = group_check(areas, existing)
    for c in checks:
        rank = "-" if c["rank_pct"] is None else f"양성 중 하위 {c['rank_pct']:.1f}%"
        print(f"  {c['file']:16} {c['group']:6} 면적 {c['area']:>7}px  {rank:18} {'구간 안' if c['ok'] else '구간 밖'}")
    print("→ " + ("10장 모두 원래 그룹 구간 안: 지금 샘플을 그대로 써도 정의와 맞음" if all(c["ok"] for c in checks)
                  else "구간 밖인 샘플이 있음: 팀과 정하기"))


def main() -> None:
    ap = argparse.ArgumentParser(description="SIIM-ACR 시연용 샘플 고르기")
    ap.add_argument("--data", type=Path, help="압축을 푼 폴더(train-rle.csv가 있는 곳)")
    ap.add_argument("--out", default=Path("data/samples"), type=Path)
    ap.add_argument("--seed", default=42, type=int)
    ap.add_argument("--compare", action="store_true", help="예전 방식과 비교·확정 샘플 검사만 하고 끝낸다")
    ap.add_argument("--repick", action="store_true", help="확정 샘플을 무시하고 새로 고른다")
    ap.add_argument("--freeze", action="store_true", help="--out의 samples.csv를 확정 샘플로 저장하고 끝낸다")
    args = ap.parse_args()

    if args.freeze:
        n = freeze(args.out / "samples.csv")
        print(f"확정 샘플 {n}장 → {FIXED_SAMPLES} (GitHub에 올리지 않음, 팀원끼리만 공유)")
        return
    if args.data is None:
        ap.error("--data가 필요합니다")

    csv_path = next(args.data.rglob("train-rle.csv"), None)
    if csv_path is None:
        raise SystemExit(f"{args.data} 아래에서 train-rle.csv를 찾지 못했습니다.")
    areas = read_areas(csv_path)
    positive = sum(1 for a in areas.values() if a > 0)
    print(f"train-rle.csv: 영상 {len(areas)}장 (기흉 있음 {positive}, 없음 {len(areas) - positive})")

    train_dir = next((p for p in args.data.rglob("dicom-images-train") if p.is_dir()), args.data)
    dicoms = find_dicoms(train_dir)
    print(f"DICOM 파일: {len(dicoms)}개")

    missing = len(areas) - len(only_available(areas, dicoms))
    areas = only_available(areas, dicoms)
    if missing:
        print(f"  DICOM 파일이 없는 영상 {missing}장은 빼고 고름")

    if args.compare:
        compare(csv_path, areas, dicoms, args.seed, args.out)
        return

    fixed = None if args.repick else read_fixed()
    if fixed is None and not args.repick:
        # 파일이 없을 때 말없이 새로 고르면 팀원마다 다른 10장으로 실험 숫자를 내게 된다 (12/8 data/로 옮긴 뒤)
        raise SystemExit(f"확정 샘플 파일이 없습니다: {FIXED_SAMPLES}\n"
                         "팀과 같은 10장을 쓰려면 규칙에 동의한 팀원에게 demo_samples.csv를 받아 data/에 넣으세요.\n"
                         "새로 고르려면 --repick을 붙이세요.")
    if fixed is not None:
        print(f"확정 샘플 사용: {FIXED_SAMPLES.name} ({len(fixed)}장). 새로 고르려면 --repick")
        picked = fixed_choice(fixed, areas, dicoms)
    else:
        picked = choose(areas, args.seed)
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
