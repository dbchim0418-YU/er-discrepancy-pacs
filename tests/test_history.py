import datetime as dt

import numpy as np
import pytest

import imaging.history as H
from core.image_io import to_png_bytes
from core.storage import StorageError
from imaging.algorithms import PRESETS, run_steps
from imaging.roi import compare_roi
from tests import fake_firestore
from tests.fake_firestore import FakeFirestore

ER = {"uid": "er1", "role": "er", "name": "응급의1"}
RAD = {"uid": "rad1", "role": "radiologist", "name": "판독의1"}
ROI = {"x": 2, "y": 2, "w": 4, "h": 4}


@pytest.fixture
def db():
    d = FakeFirestore()
    d.put("images/img1", {"image_id": "img1", "case_id": "C-0001"})
    d.put("images/img2", {"image_id": "img2", "case_id": "C-0002"})
    return d


def _processed(steps=None):
    img = np.tile(np.arange(10, dtype=np.uint8) * 20, (10, 1))
    result, applied = run_steps(img, steps or PRESETS["흉막선 강조"])
    return img, result, applied


def _save(db, tmp_path, user=ER, image_id="img1", case_id="C-0001", steps=None, roi=ROI):
    img, result, applied = _processed(steps)
    return H.save_processing(
        db, user, case_id=case_id, image_id=image_id, steps=applied, roi=roi,
        compare=compare_roi(img, result, roi) if roi else None,
        image_shape=img.shape, window=(np.float64(0.0), np.float64(255.0)),
        result_png=to_png_bytes(result), storage_root=tmp_path,
    )


def test_save_writes_file_and_record(db, tmp_path):
    rec = _save(db, tmp_path)
    assert rec["duplicate"] is False
    assert (tmp_path / rec["result_path"]).exists()
    assert rec["result_path"] == f"results/img1/{rec['processing_id']}.png"

    stored = db.read(f"processing/{rec['processing_id']}")
    assert stored["case_id"] == "C-0001" and stored["image_id"] == "img1"
    assert stored["created_by"] == "er1" and stored["created_at"].tzinfo is not None
    assert [s["algorithm"] for s in stored["steps"]] == [s["algorithm"] for s in PRESETS["흉막선 강조"]]   # 적용한 단계 그대로
    assert all("version" in s for s in stored["steps"])
    assert stored["roi"] == ROI and stored["image_shape"] == [10, 10]


def test_record_is_plain_python_types_for_firestore(db, tmp_path):
    stored = db.read(f"processing/{_save(db, tmp_path)['processing_id']}")
    assert stored["window"] == [0.0, 255.0] and all(type(v) is float for v in stored["window"])
    assert set(stored["stats"]) == {"before", "after", "diff"}
    assert "histogram" not in stored["stats"]["before"]       # 히스토그램 256칸은 저장하지 않는다
    assert type(stored["stats"]["after"]["std"]) is float


def test_history_is_newest_first_and_per_image(db, tmp_path, monkeypatch):
    times = iter([dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc),
                  dt.datetime(2026, 12, 1, 1, 0, tzinfo=dt.timezone.utc),
                  dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc)])
    monkeypatch.setattr(H, "_now", lambda: next(times))
    first = _save(db, tmp_path)
    second = _save(db, tmp_path, steps=PRESETS["경계 보기"])
    _save(db, tmp_path, image_id="img2", case_id="C-0002")
    rows = H.get_processing_history(db, "img1")
    assert [r["processing_id"] for r in rows] == [second["processing_id"], first["processing_id"]]


def test_same_settings_saved_twice_quickly_is_not_duplicated(db, tmp_path):
    first = _save(db, tmp_path)
    again = _save(db, tmp_path)
    assert again["duplicate"] is True and again["processing_id"] == first["processing_id"]
    assert len(H.get_processing_history(db, "img1")) == 1
    assert len(list(tmp_path.rglob("*.png"))) == 1


def test_same_settings_by_another_user_or_later_is_saved(db, tmp_path, monkeypatch):
    t0 = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    times = iter([t0, t0 + dt.timedelta(seconds=5), t0 + dt.timedelta(seconds=5 + H.DUPLICATE_SECONDS + 1)])
    monkeypatch.setattr(H, "_now", lambda: next(times))
    _save(db, tmp_path)
    assert _save(db, tmp_path, user=RAD)["duplicate"] is False      # 다른 사람
    assert _save(db, tmp_path)["duplicate"] is False                # 시간이 지난 뒤
    assert len(H.get_processing_history(db, "img1")) == 3


def test_image_must_belong_to_case(db, tmp_path):
    with pytest.raises(H.ProcessingError, match="영상이 아닙니다"):
        _save(db, tmp_path, image_id="img2", case_id="C-0001")
    with pytest.raises(H.ProcessingError, match="찾을 수 없습니다"):
        _save(db, tmp_path, image_id="nope")
    assert not any(tmp_path.rglob("*.png"))


def test_login_required(db, tmp_path):
    with pytest.raises(PermissionError):
        _save(db, tmp_path, user={"uid": "x", "role": "guest"})


def test_db_failure_removes_saved_file(db, tmp_path, monkeypatch):
    def broken_set(self, data):
        raise RuntimeError("가짜 DB 오류")
    monkeypatch.setattr(fake_firestore.FakeDocRef, "set", broken_set)
    with pytest.raises(StorageError):
        _save(db, tmp_path)
    assert not any(tmp_path.rglob("*.png"))


def test_roi_off_saves_without_stats(db, tmp_path):
    stored = db.read(f"processing/{_save(db, tmp_path, roi=None)['processing_id']}")
    assert stored["roi"] is None and stored["stats"] is None


def test_record_key_changes_with_settings():
    steps = [{"algorithm": "clahe", "clip_limit": 2.0, "tile_size": 8, "version": "1"}]
    other = [{"algorithm": "clahe", "clip_limit": 3.0, "tile_size": 8, "version": "1"}]
    assert H.record_key("a", steps, ROI) == H.record_key("a", list(steps), dict(ROI))
    assert H.record_key("a", steps, ROI) != H.record_key("a", other, ROI)
    assert H.record_key("a", steps, ROI) != H.record_key("a", steps, None)


def test_report_loader_can_call_it(db, tmp_path):
    """예찬 workflow/report.py는 get_processing_history(db, image_id)를 먼저 부른다."""
    _save(db, tmp_path)
    row = H.get_processing_history(db, "img1")[0]
    for key in ("steps", "roi", "stats", "created_by", "created_at"):
        assert key in row
    assert {"mean", "std"} <= set(row["stats"]["before"])
