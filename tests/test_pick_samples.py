from pathlib import Path

import pytest

from scripts.pick_samples import (
    choose, fixed_choice, freeze, group_check, read_fixed, old_choice,
    only_available, read_areas, read_areas_sum, rle_area,
)


def test_rle_area_sums_run_lengths():
    assert rle_area("-1") == 0
    assert rle_area(" 1 2 3 1 ") == 3          # 2칸 + 1칸
    with pytest.raises(ValueError):
        rle_area("1 2 3")


def test_read_areas_merges_multiple_regions(tmp_path):
    f = tmp_path / "train-rle.csv"
    f.write_text("ImageId, EncodedPixels\na, 1 2\na, 5 3\nb, -1\n", encoding="utf-8")
    assert read_areas(f) == {"a": 5, "b": 0}


def test_overlapping_regions_counted_once(tmp_path):
    """두 영역이 2칸 겹치면: 합집합 6칸(지금), 길이 합 8칸(예전). rank_by_area와 같은 정의 (#27 리뷰)."""
    f = tmp_path / "train-rle.csv"
    f.write_text("ImageId, EncodedPixels\na, 1 4\na, 3 4\n", encoding="utf-8")   # 1~4번, 3~6번 픽셀
    assert read_areas(f) == {"a": 6}
    assert read_areas_sum(f) == {"a": 8}


def test_only_available_keeps_ten_picks():
    """DICOM이 없는 영상은 고르기 전에 빼서, 항상 10장을 고른다 (#27 리뷰)."""
    areas = {f"p{i:03d}": i + 1 for i in range(100)}
    areas.update({f"n{i:02d}": 0 for i in range(10)})
    first = choose(areas, seed=1)
    missing = first[0][0]                                   # 처음 고른 영상의 파일이 없다고 가정
    available = set(areas) - {missing}
    picked = choose(only_available(areas, available), seed=1)
    assert len(picked) == 10
    assert missing not in [i for i, _, _ in picked]


def test_choose_is_reproducible_and_grouped():
    areas = {f"p{i:03d}": i + 1 for i in range(100)}     # 기흉 면적 1~100
    areas.update({f"n{i:02d}": 0 for i in range(10)})
    first, second = choose(areas, seed=1), choose(areas, seed=1)
    assert first == second
    groups = [g for _, g, _ in first]
    assert groups == ["small"] * 3 + ["large"] * 3 + ["normal"] * 4
    small = [a for _, g, a in first if g == "small"]
    large = [a for _, g, a in first if g == "large"]
    assert max(small) < min(large)
    assert all(6 <= a <= 25 for a in small)                # 하위 5~25% 구간
    assert all(a >= 91 for a in large)                     # 상위 10% 구간


def test_same_picks_as_before_when_no_overlap_and_all_files_exist(tmp_path):
    """영역이 안 겹치고 DICOM이 다 있으면, 바뀐 방식도 #27 때와 같은 10장을 고른다 (팀 샘플 유지)."""
    lines = ["ImageId, EncodedPixels"]
    lines += [f"p{i:03d}, 1 {i + 1}" for i in range(100)]          # 기흉 면적 1~100, 겹침 없음
    lines += [f"n{i:02d}, -1" for i in range(10)]
    f = tmp_path / "train-rle.csv"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    dicoms = {f"p{i:03d}" for i in range(100)} | {f"n{i:02d}" for i in range(10)}
    assert choose(only_available(read_areas(f), dicoms), seed=42) == old_choice(f, dicoms, seed=42)


def test_group_check_uses_rank_band():
    """작은 기흉은 양성 중 면적 하위 5~25%, 큰 기흉은 상위 10%, 정상은 면적 0이어야 구간 안."""
    areas = {f"p{i:03d}": i + 1 for i in range(100)}      # 면적 1~100 → 면적 k는 하위 (k-1)%
    areas["n0"] = 0
    samples = [
        {"file": "01_small.dcm", "image_id": "p010", "group": "small"},    # 면적 11 → 10%: 안
        {"file": "02_small.dcm", "image_id": "p002", "group": "small"},    # 면적 3 → 2%: 밖
        {"file": "03_large.dcm", "image_id": "p095", "group": "large"},    # 면적 96 → 95%: 안
        {"file": "04_normal.dcm", "image_id": "n0", "group": "normal"},
    ]
    assert [c["ok"] for c in group_check(areas, samples)] == [True, False, True, True]


def test_freeze_and_fixed_choice(tmp_path):
    """확정 샘플: samples.csv에서 영상 ID만 저장하고, 그 순서·그룹 그대로 다시 고른다."""
    samples = tmp_path / "samples.csv"
    samples.write_text("file,image_id,group,area_px,transfer_syntax,readable\n"
                       "01_small.dcm,a,small,5,JPEG,True\n02_normal.dcm,b,normal,0,JPEG,True\n", encoding="utf-8")
    fixed_path = tmp_path / "demo_samples.csv"
    assert freeze(samples, fixed_path) == 2
    fixed = read_fixed(fixed_path)
    assert list(fixed[0]) == ["file", "image_id", "group", "area_px"]        # 다른 열은 안 남김
    assert fixed_choice(fixed, {"a": 5, "b": 0}, {"a", "b"}) == [("a", "small", 5), ("b", "normal", 0)]
    with pytest.raises(SystemExit):                                         # 파일 없는 영상은 말없이 빼지 않음
        fixed_choice(fixed, {"a": 5, "b": 0}, {"a"})


def test_fixed_samples_live_in_gitignored_data_folder(tmp_path):
    """확정 샘플(SIIM 영상 ID·면적)은 GitHub에 안 올라가는 data/에 둔다 (12/3 교수님 답장, 대회 규칙 7절 B)."""
    from scripts.pick_samples import FIXED_SAMPLES
    root = Path(__file__).resolve().parents[1]
    assert FIXED_SAMPLES.parent == root / "data"
    assert "data/" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_freeze_makes_missing_folder(tmp_path):
    """data/ 폴더가 아직 없어도 확정 샘플을 저장할 수 있다."""
    samples = tmp_path / "samples.csv"
    samples.write_text("file,image_id,group,area_px,transfer_syntax,readable\n"
                       "01_small.dcm,a,small,5,JPEG,True\n", encoding="utf-8")
    target = tmp_path / "new" / "data" / "demo_samples.csv"
    assert freeze(samples, target) == 1
    assert read_fixed(target)[0]["image_id"] == "a"


def test_read_fixed_missing_file_is_none(tmp_path):
    assert read_fixed(tmp_path / "없음.csv") is None
