"""특화 기능 검증 실험용 케이스 만들기. 주인: 예찬 (docs/verification_plan.md)

실험 케이스는 두 단계로 만든다. 정답(케이스별 예비·최종 소견)이 저장소와 서버 실행자에게 보이지 않게 하기 위해서다.

1단계 create (서버에서, 채민)
  빈 케이스와 영상만 만든다. 케이스 내용(소견)은 없다.
  영상 파일은 앱을 실행하는 컴퓨터에 저장되므로 반드시 JCloud 서버에서 실행한다.
  영상은 이 스크립트가 만든 모의 흉부 그림을 DICOM(CR, CHEST, PA)으로 감싼 것이라 데이터 파일이 필요 없다.
  (DICOM만 받는다: 12/1 교수님 조건, PR #52. scripts/mock_dicom.py 사용)

    python scripts/seed_experiment.py create            # 무엇을 만들지 보여주기만 함
    python scripts/seed_experiment.py create --yes      # 실제로 만듦

2단계 judge (예찬 컴퓨터에서, 회차 직전에 세트 하나씩)
  비공개 케이스 파일(JSON)을 읽어 예비 소견 → 판독의 배정 → 최종 판독 → (시스템 판정) → 재연락 기록을 넣는다.
  소견·판정은 DB에만 저장돼 서버 파일이 필요 없다. 시스템을 쓰는 검토자가 다른 세트의 판정을 미리 보지 않도록
  회차 직전에 그 세트만 판정한다.

    python scripts/seed_experiment.py judge --set A --cases <비공개 JSON>          # 보여주기만
    python scripts/seed_experiment.py judge --set A --cases <비공개 JSON> --yes    # 실제로 넣음

케이스 파일 형식 (저장소에 올리지 않는다):
  {"A": [{"no": 1, "prelim": {...}, "final": {...}, "callback": null | "no_answer" | "reached"}, ...], "B": [...]}

환자 ID: 세트 A MOCK-9101~9110, 세트 B MOCK-9201~9210 (테스트 데이터 규칙 MOCK-9xxx, 결과 정리 후 일괄 삭제)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 프로젝트 폴더(core/, workflow/)를 불러올 수 있게

import numpy as np  # noqa: E402

from core import cases as C  # noqa: E402
from scripts.mock_dicom import dicom_bytes  # noqa: E402
from workflow import actions as A  # noqa: E402
from workflow import state as S  # noqa: E402

SETS = {"A": 9100, "B": 9200}
CASES_PER_SET = 10
CHIEF_COMPLAINT = "흉통, 호흡곤란 (실험용 모의 케이스)"


def patient_id(set_name: str, no: int) -> str:
    """세트 A 1번 → MOCK-9101"""
    if set_name not in SETS or not 1 <= no <= CASES_PER_SET:
        raise ValueError(f"세트·번호가 올바르지 않습니다: {set_name} {no}")
    return f"MOCK-{SETS[set_name] + no}"


def mock_chest_dicom(seed: int, size: int = 512) -> bytes:
    """모의 흉부 그림 (폐 두 개, 가운데 종격동, 갈비뼈 줄무늬, 잡음)을 DICOM으로. 실제 환자 영상이 아니다.

    같은 seed면 픽셀은 같고, 영상 고유번호(SOPInstanceUID)는 매번 새로 만든다.
    """
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size]
    c = size / 2
    img = np.full((size, size), 40.0)
    for cx in (c * 0.66, c * 1.34):
        img -= 15 * np.exp(-(((x - cx) / (size * 0.18)) ** 2 + ((y - c * 1.02) / (size * 0.33)) ** 2))
    img += 120 * np.exp(-(((x - c) / (size * 0.08)) ** 2))
    for k in range(6):
        row = size * 0.23 + k * size * 0.12
        img += 40 * np.exp(-((y - row - 0.15 * np.abs(x - c)) / 6) ** 2) * (np.abs(x - c) > size * 0.08)
    img += rng.normal(0, 4, (size, size))
    return dicom_bytes(np.clip(img, 0, 255).astype(np.uint16))


def find_users(db) -> dict:
    """역할별 첫 번째 테스트 계정 {"er": user, "radiologist": user, "admin": user}"""
    found = {}
    for snap in db.collection(C.USERS).stream():
        data = snap.to_dict() or {}
        role = data.get("role")
        if role in ("er", "radiologist", "admin") and role not in found:
            found[role] = {"uid": snap.id, "role": role, "name": data.get("name", snap.id)}
    missing = {"er", "radiologist", "admin"} - set(found)
    if missing:
        raise SystemExit(f"테스트 계정이 없습니다: {', '.join(sorted(missing))}")
    return found


def existing_cases(db, set_name: str) -> dict:
    """세트 환자 ID → 케이스 문서"""
    prefix = f"MOCK-{SETS[set_name] // 100}"
    return {c["patient_id"]: c for c in C.list_cases(db, limit=500) if c["patient_id"].startswith(prefix)}


# ----- 1단계: 빈 케이스와 영상 -----

def create_sets(db, er: dict, yes: bool, storage_root=None) -> list[str]:
    """세트 A·B 케이스 20건과 영상을 만든다. 이미 있는 환자 ID는 건너뛴다(여러 번 실행해도 안전)."""
    log = []
    visit = C.now_utc().replace(second=0, microsecond=0)
    for set_name in SETS:
        have = existing_cases(db, set_name)
        for no in range(1, CASES_PER_SET + 1):
            pid = patient_id(set_name, no)
            if pid in have:
                log.append(f"{pid}: 이미 있음 ({have[pid]['case_id']}) → 건너뜀")
                continue
            if not yes:
                log.append(f"{pid}: 만들 예정 (영상 1장)")
                continue
            case = C.create_case(db, er, pid, visit, CHIEF_COMPLAINT)
            C.add_image(db, er, case["case_id"], mock_chest_dicom(SETS[set_name] + no), f"{pid}.dcm",
                        storage_root=storage_root)
            log.append(f"{pid}: {case['case_id']} 만듦 (영상 1장)")
    return log


# ----- 2단계: 소견·판정·재연락 -----

def load_case_file(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for set_name, rows in data.items():
        if set_name not in SETS:
            raise SystemExit(f"케이스 파일의 세트 이름이 올바르지 않습니다: {set_name}")
        if sorted(r["no"] for r in rows) != list(range(1, CASES_PER_SET + 1)):
            raise SystemExit(f"세트 {set_name}의 번호는 1~{CASES_PER_SET}이어야 합니다.")
        for r in rows:
            if r.get("callback") not in (None, "no_answer", "reached"):
                raise SystemExit(f"세트 {set_name} {r['no']}번 callback 값이 올바르지 않습니다: {r.get('callback')}")
    return data


def judge_set(db, users: dict, set_name: str, rows: list[dict], yes: bool) -> list[str]:
    """세트 하나를 판정까지 진행한다. 예비 판독 전(접수) 케이스만 처리하므로 여러 번 실행해도 안전하다."""
    er, rad, admin = users["er"], users["radiologist"], users["admin"]
    have = existing_cases(db, set_name)
    log = []
    for r in sorted(rows, key=lambda r: r["no"]):
        pid = patient_id(set_name, r["no"])
        case = have.get(pid)
        if case is None:
            log.append(f"{pid}: 케이스 없음 → 1단계(create)를 먼저 실행")
            continue
        if case["state"] != S.RECEIVED:
            log.append(f"{pid}: 이미 진행됨({S.STATE_LABELS.get(case['state'])}) → 건너뜀")
            continue
        if not yes:
            log.append(f"{pid}: 판정까지 진행 예정" + (f" + 재연락 {r['callback']}" if r.get("callback") else ""))
            continue
        cid = case["case_id"]
        A.save_prelim(db, er, cid, S.RECEIVED, r["prelim"])
        C.assign_radiologist(db, admin, cid, rad["uid"])
        A.start_final(db, rad, cid)
        judged = A.save_final(db, rad, cid, r["final"])
        if r.get("callback"):
            judged = A.save_callback(db, er, cid, r["callback"], note="실험 준비: 어제 기록")
        log.append(f"{pid}: {cid} → {S.STATE_LABELS.get(judged['state'])}")
    return log


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="검증 실험용 케이스 만들기 (docs/verification_plan.md)")
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create", help="1단계: 서버에서 빈 케이스와 영상 만들기")
    p_create.add_argument("--yes", action="store_true", help="실제로 만든다 (없으면 계획만 보여줌)")
    p_judge = sub.add_parser("judge", help="2단계: 세트 하나를 판정까지 진행")
    p_judge.add_argument("--set", required=True, choices=sorted(SETS))
    p_judge.add_argument("--cases", required=True, help="비공개 케이스 파일(JSON) 경로")
    p_judge.add_argument("--yes", action="store_true", help="실제로 넣는다 (없으면 계획만 보여줌)")
    args = parser.parse_args(argv)

    from core.db import get_db
    db = get_db()
    if db is None:
        raise SystemExit("Firestore 설정이 없습니다. .streamlit/secrets.toml을 확인하세요.")
    users = find_users(db)

    if args.command == "create":
        log = create_sets(db, users["er"], args.yes)
    else:
        data = load_case_file(args.cases)
        log = judge_set(db, users, args.set, data[args.set], args.yes)
    print("\n".join(log))
    if not args.yes:
        print("\n(계획만 보여줬습니다. 실제로 하려면 --yes를 붙이세요.)")


if __name__ == "__main__":
    main()
