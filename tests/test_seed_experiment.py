"""실험 케이스 만들기 스크립트 테스트 (가짜 Firestore, 실제 실험 케이스 내용은 쓰지 않는다)"""
import json

import pytest

from core import cases as C
from core.image_io import check_chest_xray, load_image
from scripts import seed_experiment as SE
from tests.fake_firestore import FakeFirestore
from workflow import actions as A
from workflow import state as S

USERS = {
    "er1": {"name": "응급의1", "role": "er"},
    "rad1": {"name": "판독의1", "role": "radiologist"},
    "adm1": {"name": "관리자", "role": "admin"},
}
ABSENT = {"finding": "absent"}
LEFT = {"finding": "present", "side": "left", "size": "small"}


@pytest.fixture
def db():
    d = FakeFirestore()
    for uid, data in USERS.items():
        d.put(f"users/{uid}", data)
    return d


def dummy_rows():
    """테스트용 세트: 1번 중대+부재, 2번 중대+연락 완료, 3번 중대, 나머지 일치 (실제 실험 케이스와 무관)"""
    rows = [{"no": n, "prelim": ABSENT, "final": ABSENT, "callback": None} for n in range(1, 11)]
    rows[0].update(final=LEFT, callback="no_answer")
    rows[1].update(final=LEFT, callback="reached")
    rows[2].update(final=LEFT)
    return rows


def test_patient_ids():
    assert SE.patient_id("A", 1) == "MOCK-9101" and SE.patient_id("B", 10) == "MOCK-9210"
    with pytest.raises(ValueError):
        SE.patient_id("C", 1)


def test_mock_image_is_chest_xray_dicom_and_same_pixels_for_same_seed():
    a, meta = load_image(SE.mock_chest_dicom(1, 64), "a.dcm")
    check_chest_xray(meta)                                   # 업로드 검사를 통과하는 흉부 X-ray(CR)
    assert (meta["modality"], a.shape) == ("CR", (64, 64))
    b, _ = load_image(SE.mock_chest_dicom(1, 64), "b.dcm")
    assert (a == b).all()


def test_create_dry_run_writes_nothing(db, tmp_path):
    log = SE.create_sets(db, SE.find_users(db)["er"], yes=False, storage_root=tmp_path)
    assert len(log) == 20 and all("만들 예정" in line for line in log)
    assert C.list_cases(db) == []


def test_create_makes_20_cases_with_images_and_is_rerunnable(db, tmp_path):
    er = SE.find_users(db)["er"]
    SE.create_sets(db, er, yes=True, storage_root=tmp_path)
    cases = C.list_cases(db)
    assert len(cases) == 20 and all(c["image_count"] == 1 and c["state"] == S.RECEIVED for c in cases)
    log = SE.create_sets(db, er, yes=True, storage_root=tmp_path)       # 다시 실행해도 중복 없음
    assert all("이미 있음" in line for line in log) and len(C.list_cases(db)) == 20


def test_judge_only_given_set_and_callbacks(db, tmp_path):
    users = SE.find_users(db)
    SE.create_sets(db, users["er"], yes=True, storage_root=tmp_path)
    SE.judge_set(db, users, "A", dummy_rows(), yes=True)

    a = SE.existing_cases(db, "A")
    states = {pid: C.get_case(db, c["case_id"])["state"] for pid, c in a.items()}
    assert states["MOCK-9101"] == S.NEEDS_CALLBACK          # 부재: 그대로
    assert states["MOCK-9102"] == S.CALLBACK_DONE           # 연락 완료
    assert states["MOCK-9103"] == S.NEEDS_CALLBACK          # 기록 없음
    assert all(states[f"MOCK-91{n:02d}"] == S.CLOSED for n in range(4, 11))
    disc = A.get_latest_discrepancy(db, C.get_case(db, a["MOCK-9101"]["case_id"]))
    assert [x["result"] for x in disc["callback_attempts"]] == ["no_answer"]
    # 세트 B는 그대로 접수 상태 (다른 회차 검토자가 판정을 미리 보지 않게)
    assert all(c["state"] == S.RECEIVED for c in SE.existing_cases(db, "B").values())
    # 다시 실행해도 건너뜀
    assert all("건너뜀" in line for line in SE.judge_set(db, users, "A", dummy_rows(), yes=True))


def test_judge_dry_run_and_missing_cases(db, tmp_path):
    users = SE.find_users(db)
    assert all("케이스 없음" in line for line in SE.judge_set(db, users, "A", dummy_rows(), yes=False))
    SE.create_sets(db, users["er"], yes=True, storage_root=tmp_path)
    SE.judge_set(db, users, "A", dummy_rows(), yes=False)
    assert all(c["state"] == S.RECEIVED for c in SE.existing_cases(db, "A").values())


def test_case_file_is_checked(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"A": dummy_rows()}), encoding="utf-8")
    assert len(SE.load_case_file(good)["A"]) == 10
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"A": dummy_rows()[:9]}), encoding="utf-8")
    with pytest.raises(SystemExit, match="1~10"):
        SE.load_case_file(bad)


def test_missing_test_account_stops(db):
    db.put("users/adm1", {"name": "x", "role": "er"})
    with pytest.raises(SystemExit, match="admin"):
        SE.find_users(db)
