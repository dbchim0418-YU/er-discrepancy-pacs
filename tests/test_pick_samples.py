import pytest

from scripts.pick_samples import choose, read_areas, rle_area


def test_rle_area_sums_run_lengths():
    assert rle_area("-1") == 0
    assert rle_area(" 1 2 3 1 ") == 3          # 2칸 + 1칸
    with pytest.raises(ValueError):
        rle_area("1 2 3")


def test_read_areas_merges_multiple_regions(tmp_path):
    f = tmp_path / "train-rle.csv"
    f.write_text("ImageId, EncodedPixels\na, 1 2\na, 5 3\nb, -1\n", encoding="utf-8")
    assert read_areas(f) == {"a": 5, "b": 0}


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
