"""테스트 케이스 정리 스크립트 테스트 (가짜 Firestore + 임시 폴더)"""
import pytest

from core import cases as C
from scripts import cleanup_mock as CM
from scripts import seed_experiment as SE
from tests.dicom_helpers import dicom_bytes
from tests.fake_firestore import FakeDocRef, FakeFirestore
from workflow import state as S

USERS = {
    "er1": {"name": "응급의1", "role": "er"},
    "rad1": {"name": "판독의1", "role": "radiologist"},
    "adm1": {"name": "관리자", "role": "admin"},
}
ABSENT = {"finding": "absent"}
LEFT = {"finding": "present", "side": "left", "size": "small"}


@pytest.fixture
def db(monkeypatch, tmp_path):
    # 가짜 DB(채민 파일)에는 삭제가 없어서 이 테스트에서만 붙인다
    monkeypatch.setattr(FakeDocRef, "delete", lambda self: self._db._docs.pop(self.path, None), raising=False)
    d = FakeFirestore()
    for uid, data in USERS.items():
        d.put(f"users/{uid}", data)
    d.storage_root = tmp_path
    return d


def make_data(db):
    """MOCK-9101~9110(판정·재연락까지), 처리 이력 1건, 시연용 MOCK-0001 1건"""
    users = SE.find_users(db)
    SE.create_sets(db, users["er"], yes=True, storage_root=db.storage_root)
    rows = [{"no": n, "prelim": ABSENT, "final": ABSENT, "callback": None} for n in range(1, 11)]
    rows[0].update(final=LEFT, callback="no_answer")
    SE.judge_set(db, users, "A", rows, yes=True)
    first = SE.existing_cases(db, "A")["MOCK-9101"]
    image = C.list_images(db, first["case_id"])[0]
    (db.storage_root / "results").mkdir(exist_ok=True)
    (db.storage_root / "results" / "p1.png").write_bytes(b"png")
    db.put("processing/p1", {"case_id": first["case_id"], "image_id": image["image_id"], "result_path": "results/p1.png"})
    demo = C.create_case(db, users["er"], "MOCK-0001", C.now_utc(), "시연")
    C.add_image(db, users["er"], demo["case_id"], dicom_bytes(), "demo.dcm", storage_root=db.storage_root)
    return first, demo


def left_for(db, case_id):
    """케이스에 딸린 문서가 몇 개 남았나"""
    return [p for p in db._docs if case_id in p or db._docs[p].get("case_id") == case_id]


def test_dry_run_deletes_nothing(db):
    first, _ = make_data(db)
    before = len(db._docs)
    log = CM.cleanup(db, yes=False, storage_root=db.storage_root)
    assert len(log) == 20 and all("지울 예정" in line for line in log)
    assert len(db._docs) == before
    assert any("영상 1, 처리 이력 1, 판정 1, 소견 2" in line for line in log if first["case_id"] in line)


def test_deletes_everything_of_test_cases_only(db):
    first, demo = make_data(db)
    image_path = C.list_images(db, first["case_id"])[0]["path"]
    CM.cleanup(db, yes=True, storage_root=db.storage_root)

    assert left_for(db, first["case_id"]) == []                         # 케이스·이력·영상·소견·판정·처리 이력
    assert not (db.storage_root / image_path).exists()                  # 원본 파일
    assert not (db.storage_root / "results" / "p1.png").exists()        # 처리 결과 파일
    assert [c["patient_id"] for c in C.list_cases(db)] == ["MOCK-0001"]  # 시연 케이스는 남음
    assert C.list_images(db, demo["case_id"])                           # 시연 영상도 남음
    assert db.read("users/er1") is not None and db.read("counters/cases") is not None


def test_keep_and_only(db):
    make_data(db)
    CM.cleanup(db, yes=True, only=["MOCK-9201"], storage_root=db.storage_root)     # 고른 것만
    left = {c["patient_id"] for c in C.list_cases(db)}
    assert "MOCK-9201" not in left and len(left) == 20                              # 21건 중 1건만 지움
    CM.cleanup(db, yes=True, keep=["MOCK-9101"], storage_root=db.storage_root)     # 하나만 남기고 전부
    assert {c["patient_id"] for c in C.list_cases(db)} == {"MOCK-0001", "MOCK-9101"}


def test_refuses_non_test_patients(db):
    make_data(db)
    with pytest.raises(SystemExit, match="MOCK-9"):
        CM.cleanup(db, yes=True, only=["MOCK-0001"], storage_root=db.storage_root)
    with pytest.raises(SystemExit, match="MOCK-9"):
        CM.cleanup(db, yes=True, keep=["MOCK-0001"], storage_root=db.storage_root)


def test_rerun_is_safe_and_missing_files_are_skipped(db, tmp_path_factory):
    first, _ = make_data(db)
    other_root = tmp_path_factory.mktemp("other_pc")                    # 파일이 없는 다른 컴퓨터에서 실행
    log = CM.cleanup(db, yes=True, only=["MOCK-9101"], storage_root=other_root)
    assert "이 컴퓨터에 없음" in log[0] and left_for(db, first["case_id"]) == []
    assert CM.cleanup(db, yes=True, only=["MOCK-9101"], storage_root=db.storage_root) == [
        "지울 MOCK-9xxx 케이스가 없습니다."]


def test_outside_path_is_never_deleted(db, tmp_path):
    first, _ = make_data(db)
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("keep")
    db.put("processing/p2", {"case_id": first["case_id"], "result_path": "../outside.txt"})
    log = CM.cleanup(db, yes=True, only=["MOCK-9101"], storage_root=db.storage_root)
    assert "멈춤" in log[0] and outside.exists()
    assert C.get_case(db, first["case_id"])["state"] == S.NEEDS_CALLBACK   # DB 기록도 그대로
