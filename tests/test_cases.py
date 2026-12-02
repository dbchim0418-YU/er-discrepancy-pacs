import datetime as dt

import pytest

from core import cases as C
from core.image_io import ImageFormatError
from core.storage import StorageError
from tests.dicom_helpers import dicom_bytes
from tests.fake_firestore import FakeFirestore

UTC = dt.timezone.utc
ER = {"uid": "er1", "role": "er", "name": "응급의1"}
RAD = {"uid": "rad1", "role": "radiologist", "name": "판독의1"}
ADMIN = {"uid": "adm1", "role": "admin", "name": "관리자"}
VISIT = dt.datetime(2026, 11, 23, 18, 10, tzinfo=UTC)



def OK(case):
    """규칙 검사를 통과시키는 check (상태 변경 자체를 시험할 때)."""
    return None

def dicom_image(h=8, w=10):
    """흉부 X-ray 가짜 DICOM (CR · CHEST · PA). 이 프로젝트는 DICOM만 받는다."""
    return dicom_bytes(shape=(h, w))


@pytest.fixture
def db():
    d = FakeFirestore()
    d.put("users/rad1", {"name": "판독의1", "role": "radiologist"})
    d.put("users/er1", {"name": "응급의1", "role": "er"})
    return d


# ----- 순수 함수 -----

@pytest.mark.parametrize("n, expected", [(1, "C-0001"), (42, "C-0042"), (10000, "C-10000")])
def test_format_case_id(n, expected):
    assert C.format_case_id(n) == expected


@pytest.mark.parametrize("bad", [0, -1, True, 1.0])
def test_format_case_id_rejects_bad_numbers(bad):
    with pytest.raises(ValueError):
        C.format_case_id(bad)


@pytest.mark.parametrize("pid", ["홍길동", "12345", "MOCK-12", "MOCK-ABCD", ""])
def test_real_or_wrong_patient_id_is_rejected(pid):
    with pytest.raises(ValueError, match="모의 ID"):
        C.validate_new_case(pid, VISIT)


def test_patient_id_is_normalized():
    assert C.validate_new_case(" mock-0001 ", VISIT)["patient_id"] == "MOCK-0001"


def test_visit_time_is_saved_in_utc():
    kst = C.to_utc(dt.date(2026, 11, 24), dt.time(3, 10))   # 한국 03:10
    cleaned = C.validate_new_case("MOCK-0001", kst)
    assert cleaned["visit_at"] == dt.datetime(2026, 11, 23, 18, 10, tzinfo=UTC)


def test_naive_or_future_visit_time_is_rejected():
    with pytest.raises(ValueError, match="시간대"):
        C.validate_new_case("MOCK-0001", dt.datetime(2026, 11, 23, 18, 10))
    with pytest.raises(ValueError, match="미래"):
        C.validate_new_case("MOCK-0001", C.now_utc() + dt.timedelta(days=1))


def test_long_chief_complaint_is_rejected():
    with pytest.raises(ValueError, match="100자"):
        C.validate_new_case("MOCK-0001", VISIT, "가" * 101)


def test_filter_cases():
    rows = [
        {"patient_id": "MOCK-0001", "state": "RECEIVED", "discrepancy_grade": None, "visit_at": VISIT},
        {"patient_id": "MOCK-0002", "state": "NEEDS_CALLBACK", "discrepancy_grade": "major",
         "visit_at": VISIT + dt.timedelta(days=2)},
        {"patient_id": "MOCK-0102", "state": "NEEDS_REVIEW", "discrepancy_grade": "minor",
         "visit_at": VISIT + dt.timedelta(days=5)},
    ]
    ids = lambda rs: [r["patient_id"] for r in rs]
    assert ids(C.filter_cases(rows)) == ["MOCK-0001", "MOCK-0002", "MOCK-0102"]
    assert ids(C.filter_cases(rows, patient_id="02")) == ["MOCK-0002", "MOCK-0102"]
    assert ids(C.filter_cases(rows, grades=["major"])) == ["MOCK-0002"]
    assert ids(C.filter_cases(rows, grades=[None])) == ["MOCK-0001"]
    assert ids(C.filter_cases(rows, states=["NEEDS_REVIEW", "RECEIVED"])) == ["MOCK-0001", "MOCK-0102"]
    assert ids(C.filter_cases(rows, visit_from=VISIT + dt.timedelta(days=1),
                              visit_to=VISIT + dt.timedelta(days=3))) == ["MOCK-0002"]


# ----- 케이스 등록 -----

def test_create_case_issues_sequential_ids_and_history(db):
    a = C.create_case(db, ER, "MOCK-0001", VISIT, "흉통")
    b = C.create_case(db, ER, "MOCK-0002", VISIT)
    assert (a["case_id"], b["case_id"]) == ("C-0001", "C-0002")
    assert a["state"] == "RECEIVED" and a["image_count"] == 0 and a["created_by"] == "er1"
    assert db.read("counters/cases") == {"last_number": 2}

    history = C.get_history(db, "C-0001")
    assert len(history) == 1
    assert (history[0]["from_state"], history[0]["to_state"], history[0]["by_uid"]) == (None, "RECEIVED", "er1")


@pytest.mark.parametrize("user", [RAD, ADMIN, None])
def test_only_er_can_create_case(db, user):
    with pytest.raises(PermissionError):
        C.create_case(db, user, "MOCK-0001", VISIT)
    assert db.read("counters/cases") is None


def test_list_cases_newest_first_and_search(db):
    for i in range(1, 4):
        C.create_case(db, ER, f"MOCK-000{i}", VISIT)
    assert [c["case_id"] for c in C.list_cases(db)] == ["C-0003", "C-0002", "C-0001"]
    assert [c["case_id"] for c in C.list_cases(db, limit=2)] == ["C-0003", "C-0002"]
    assert [c["case_id"] for c in C.search_cases(db, patient_id="0002")] == ["C-0002"]


def test_same_created_at_is_ordered_by_case_number():
    """윈도우에서 발견: 연달아 등록하면 created_at이 같을 수 있다. 그때는 번호가 큰 쪽이 최근."""
    rows = [{"case_id": f"C-000{i}", "created_at": VISIT} for i in (1, 3, 2)]
    assert [r["case_id"] for r in C.newest_first(rows)] == ["C-0003", "C-0002", "C-0001"]


def test_limit_keeps_newest_when_created_at_is_same(db, monkeypatch):
    """윈도우처럼 모든 등록 시각이 같아도 limit은 번호가 큰(최근) 케이스를 남긴다."""
    monkeypatch.setattr(C, "now_utc", lambda: VISIT)
    for i in range(1, 4):
        C.create_case(db, ER, f"MOCK-000{i}", VISIT)
    assert [c["case_id"] for c in C.list_cases(db, limit=2)] == ["C-0003", "C-0002"]


def test_get_missing_case(db):
    with pytest.raises(C.NotFoundError):
        C.get_case(db, "C-9999")


# ----- 영상 업로드 -----

def test_add_image_saves_file_record_and_count(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    img = C.add_image(db, ER, "C-0001", dicom_image(), "chest.dcm", storage_root=tmp_path)

    assert (tmp_path / img["path"]).exists()
    assert img["path"] == f"originals/C-0001/{img['image_id']}.dcm"
    assert (img["format"], img["width"], img["height"]) == ("dicom", 10, 8)
    assert (img["modality"], img["body_part"], img["view_position"]) == ("CR", "CHEST", "PA")
    assert img["pixel_spacing"] == [0.14, 0.14] and img["sop_instance_uid"]
    assert C.get_case(db, "C-0001")["image_count"] == 1
    assert [i["image_id"] for i in C.list_images(db, "C-0001")] == [img["image_id"]]

    C.add_image(db, ER, "C-0001", dicom_image(), "chest2.dcm", storage_root=tmp_path)
    assert C.get_case(db, "C-0001")["image_count"] == 2


def test_non_chest_xray_is_rejected_before_saving(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(ImageFormatError, match="흉부 X-ray"):
        C.add_image(db, ER, "C-0001", dicom_bytes(modality="CT"), "ct.dcm", storage_root=tmp_path)
    assert not any(tmp_path.rglob("*.dcm"))
    assert C.get_case(db, "C-0001")["image_count"] == 0


def test_png_upload_is_rejected(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(ImageFormatError, match="DICOM 파일만"):
        C.add_image(db, ER, "C-0001", b"\x89PNG...", "chest.png", storage_root=tmp_path)
    assert not any(tmp_path.iterdir())


def test_same_dicom_twice_in_same_case_is_rejected(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    data = dicom_bytes(sop_instance_uid="1.2.3.99")
    C.add_image(db, ER, "C-0001", data, "a.dcm", storage_root=tmp_path)
    with pytest.raises(C.DuplicateImageError, match="이 케이스에 이미"):
        C.add_image(db, ER, "C-0001", data, "a.dcm", storage_root=tmp_path)
    assert len(list(tmp_path.rglob("*.dcm"))) == 1
    assert C.get_case(db, "C-0001")["image_count"] == 1


def test_same_dicom_in_other_case_is_allowed_with_warning(db, tmp_path):
    """시연·실험은 같은 샘플을 여러 모의 케이스에 쓰므로 막지 않고 경고만 (DB에는 경고 저장 안 함)."""
    C.create_case(db, ER, "MOCK-0001", VISIT)
    C.create_case(db, ER, "MOCK-0002", VISIT)
    data = dicom_bytes(sop_instance_uid="1.2.3.99")
    first = C.add_image(db, ER, "C-0001", data, "a.dcm", storage_root=tmp_path)
    second = C.add_image(db, ER, "C-0002", data, "a.dcm", storage_root=tmp_path)
    assert "warning" not in first
    assert "C-0001" in second["warning"]
    assert "warning" not in C.list_images(db, "C-0002")[0]
    assert C.get_case(db, "C-0002")["image_count"] == 1


def test_broken_file_is_rejected_before_saving(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(ValueError):
        C.add_image(db, ER, "C-0001", b"not an image", "x.dcm", storage_root=tmp_path)
    assert not any(tmp_path.rglob("*.dcm"))
    assert C.get_case(db, "C-0001")["image_count"] == 0


def test_db_failure_removes_saved_file(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    db.fail_next_commit = True
    with pytest.raises(StorageError):
        C.add_image(db, ER, "C-0001", dicom_image(), "chest.dcm", storage_root=tmp_path)
    assert not any(tmp_path.rglob("*.dcm"))
    assert C.get_case(db, "C-0001")["image_count"] == 0


def test_no_image_upload_after_prelim(db, tmp_path):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비 판독 완료", check=OK)
    with pytest.raises(C.TransitionError, match="예비 판독 전까지만"):
        C.add_image(db, ER, "C-0001", dicom_image(), "late.dcm", storage_root=tmp_path)
    assert not any(tmp_path.rglob("*.dcm"))


def test_image_to_missing_case_is_rejected(db, tmp_path):
    with pytest.raises(C.NotFoundError):
        C.add_image(db, ER, "C-0404", dicom_image(), "x.dcm", storage_root=tmp_path)
    assert not any(tmp_path.rglob("*.dcm"))


def test_state_changed_after_precheck_still_blocked_in_transaction(db, tmp_path, monkeypatch):
    """미리 확인한 뒤 저장하는 사이에 예비 판독이 끝나도 트랜잭션 안에서 다시 막고 파일을 지운다."""
    C.create_case(db, ER, "MOCK-0001", VISIT)
    real_get_case = C.get_case

    def get_case_then_finish_prelim(db_, case_id):
        case = real_get_case(db_, case_id)
        db.put("cases/C-0001", {**case, "state": "PRELIM_DONE"})
        return case

    monkeypatch.setattr(C, "get_case", get_case_then_finish_prelim)
    with pytest.raises(StorageError) as exc:
        C.add_image(db, ER, "C-0001", dicom_image(), "race.dcm", storage_root=tmp_path)
    assert isinstance(exc.value.__cause__, C.TransitionError)
    assert not any(tmp_path.rglob("*.dcm"))


# ----- 상태 변경 -----

def test_update_state_writes_history(db):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    case = C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비 판독 완료", check=OK)
    assert case["state"] == "PRELIM_DONE"
    assert C.get_case(db, "C-0001")["state"] == "PRELIM_DONE"
    assert [h["to_state"] for h in C.get_history(db, "C-0001")] == ["RECEIVED", "PRELIM_DONE"]


def test_double_click_is_rejected_without_duplicate_history(db):
    """PR #14 리뷰: 두 번째 요청은 화면이 보던 상태와 DB 상태가 달라 거절된다."""
    C.create_case(db, ER, "MOCK-0001", VISIT)
    C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비 판독 완료", check=OK)
    with pytest.raises(C.ConflictError, match="새로고침"):
        C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비 판독 완료", check=OK)
    assert len(C.get_history(db, "C-0001")) == 2


def test_system_moved_state_is_reported_as_conflict(db):
    """최종 판독 저장 직후 시스템이 다음 상태로 넘긴 경우도 같은 방식으로 막는다."""
    db.put("cases/C-0001", {"case_id": "C-0001", "state": "NEEDS_CALLBACK"})
    with pytest.raises(C.ConflictError, match="재연락"):
        C.update_case_state(db, "C-0001", "FINAL_IN_PROGRESS", "FINAL_DONE", "rad1", "최종 판독", check=OK)


def test_check_runs_on_fresh_case_and_blocks(db):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    seen = {}

    def check(case):
        seen.update(case)
        return "영상을 1장 이상 등록해야 예비 판독을 완료할 수 있습니다." if case["image_count"] < 1 else None

    with pytest.raises(C.TransitionError, match="영상을 1장"):
        C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비", check=check)
    assert seen["case_id"] == "C-0001"
    assert C.get_case(db, "C-0001")["state"] == "RECEIVED"
    assert len(C.get_history(db, "C-0001")) == 1


def test_system_transition_with_extra_fields(db):
    db.put("cases/C-0001", {"case_id": "C-0001", "state": "FINAL_DONE", "discrepancy_grade": None})
    due = VISIT + dt.timedelta(hours=24)
    C.update_case_state(db, "C-0001", "FINAL_DONE", "NEEDS_CALLBACK", None, "중대 불일치 판정",
                        extra_fields={"discrepancy_grade": "major", "callback_due_at": due})
    case = C.get_case(db, "C-0001")
    assert (case["state"], case["discrepancy_grade"], case["callback_due_at"]) == ("NEEDS_CALLBACK", "major", due)
    assert C.get_history(db, "C-0001")[-1]["by_uid"] is None


@pytest.mark.parametrize("field", ["state", "case_id", "created_by", "created_at",
                                   "image_count", "assigned_radiologist_uid"])
def test_extra_fields_cannot_overwrite_protected_fields(db, field):
    with pytest.raises(ValueError, match="바꿀 수 없는"):
        C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "x", check=OK, extra_fields={field: "x"})


def test_run_in_transaction_is_public_and_old_name_still_works(db):
    """다른 모듈이 쓰는 공개 함수. 예전 이름(_run_in_transaction)도 같은 함수 (PR #31 호환)."""
    assert C._run_in_transaction is C.run_in_transaction
    assert C.run_in_transaction(db, lambda tx: "ok") == "ok"


def test_human_change_without_check_is_rejected(db):
    """PR #22 리뷰: 사람이 하는 변경에서 check를 빠뜨리면 규칙 검사 없이 넘어가므로 막는다."""
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(ValueError, match="check="):
        C.update_case_state(db, "C-0001", "RECEIVED", "PRELIM_DONE", "er1", "예비 판독 완료")
    assert C.get_case(db, "C-0001")["state"] == "RECEIVED"


def test_unknown_state_is_rejected(db):
    with pytest.raises(ValueError, match="알 수 없는 상태"):
        C.update_case_state(db, "C-0001", "RECEIVED", "DONE", "er1", "x", check=OK)


# ----- 판독의 배정 -----

def test_admin_assigns_radiologist(db):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    assert C.list_radiologists(db) == [{"uid": "rad1", "name": "판독의1"}]
    case = C.assign_radiologist(db, ADMIN, "C-0001", "rad1")
    assert case["assigned_radiologist_uid"] == "rad1"
    assert C.get_case(db, "C-0001")["assigned_radiologist_uid"] == "rad1"


def test_user_names_for_history_display(db):
    assert C.user_names(db) == {"rad1": "판독의1", "er1": "응급의1"}


def test_only_admin_can_assign(db):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(PermissionError):
        C.assign_radiologist(db, ER, "C-0001", "rad1")


def test_cannot_assign_non_radiologist(db):
    C.create_case(db, ER, "MOCK-0001", VISIT)
    with pytest.raises(C.NotFoundError, match="판독의"):
        C.assign_radiologist(db, ADMIN, "C-0001", "er1")


def test_cannot_reassign_after_reading_started(db):
    db.put("cases/C-0001", {"case_id": "C-0001", "state": "FINAL_IN_PROGRESS"})
    with pytest.raises(C.TransitionError, match="판독 시작 전"):
        C.assign_radiologist(db, ADMIN, "C-0001", "rad1")


# ----- 홈 화면 할 일 요약 -----

def test_home_summary_by_role():
    now = VISIT + dt.timedelta(days=2)
    rows = [
        {"state": "RECEIVED", "created_by": "er1", "assigned_radiologist_uid": None},
        {"state": "RECEIVED", "created_by": "er2", "assigned_radiologist_uid": "rad1"},
        {"state": "PRELIM_DONE", "created_by": "er1", "assigned_radiologist_uid": "rad1"},
        {"state": "FINAL_IN_PROGRESS", "assigned_radiologist_uid": "rad1"},
        {"state": "NEEDS_CALLBACK", "assigned_radiologist_uid": "rad1", "discrepancy_grade": "major",
         "callback_due_at": now - dt.timedelta(hours=1)},
        {"state": "NEEDS_CALLBACK", "assigned_radiologist_uid": "rad2", "discrepancy_grade": "major",
         "callback_due_at": now + dt.timedelta(hours=5)},
    ]
    values = lambda user: [m["value"] for m in C.home_summary(rows, user, now)]
    assert values(ER) == [1, 2, 1]
    assert values(RAD) == [1, 1, 1]
    assert values(ADMIN) == [1, 2, 1]
    assert all(len(C.home_summary([], u, now)) == 3 for u in (ER, RAD, ADMIN))


# ----- 홈 '처리할 케이스' 표 -----

def test_callback_due_text():
    now = VISIT + dt.timedelta(days=1)
    case = {"state": "NEEDS_CALLBACK", "callback_due_at": now + dt.timedelta(hours=19, minutes=30)}
    assert C.callback_due_text(case, now) == ("남은 시간 19시간", False)
    case["callback_due_at"] = now - dt.timedelta(hours=2, minutes=10)
    assert C.callback_due_text(case, now) == ("2시간 초과", True)
    case["callback_due_at"] = now - dt.timedelta(minutes=5)   # 1시간 미만은 분 단위
    assert C.callback_due_text(case, now) == ("5분 초과", True)
    case["callback_due_at"] = now + dt.timedelta(minutes=40)
    assert C.callback_due_text(case, now) == ("남은 시간 40분", False)
    assert C.callback_due_text({"state": "CALLBACK_DONE", "callback_due_at": now}, now) == ("-", False)
    assert C.callback_due_text({"state": "NEEDS_CALLBACK", "callback_due_at": None}, now) == ("-", False)


def test_home_rows_hides_closed_and_filters_by_role():
    now = VISIT + dt.timedelta(days=1)
    rows = [
        {"case_id": f"C-000{i}", "patient_id": f"MOCK-000{i}", "visit_at": VISIT, "state": state,
         "created_at": VISIT + dt.timedelta(minutes=i), "assigned_radiologist_uid": rad}
        for i, (state, rad) in enumerate([("RECEIVED", None), ("FINAL_IN_PROGRESS", "rad1"),
                                          ("CLOSED", "rad1"), ("PRELIM_DONE", "rad2")], start=1)
    ]
    ids = lambda user: [r["case_id"] for r in C.home_rows(rows, user, now)]  # noqa: E731
    assert ids(ER) == ["C-0004", "C-0002", "C-0001"]          # 최근 순, 종료(C-0003) 제외
    assert ids(ADMIN) == ["C-0004", "C-0002", "C-0001"]
    assert ids(RAD) == ["C-0002"]                             # 판독의는 내 배정 케이스만
    assert len(C.home_rows(rows, ER, now, limit=2)) == 2
