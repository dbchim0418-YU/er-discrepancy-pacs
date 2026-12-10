"""테스트·실험용 모의 케이스(MOCK-9xxx) 정리. 주인: 예찬 (데이터 영역은 채민 리뷰)

README "실제 DB에 테스트 케이스를 만들 때는 환자 ID를 MOCK-9xxx로 쓰고 나중에 한 번에 지운다"를 실행하는 스크립트.
케이스 하나에 딸린 것을 모두 지운다.

  지우는 것                                  어디
  ------------------------------------------ -----------------------------------------
  처리 결과 파일 (results/…png)               서버 디스크 (storage_root)
  원본 영상 파일 (originals/…dcm)             서버 디스크
  processing (처리 이력)                      Firestore, case_id로 찾음
  images (영상 정보)                          Firestore, case_id로 찾음
  discrepancies (판정 기록)                   Firestore, case_id로 찾음
  readings ({case_id}_prelim / _final)        Firestore
  cases/{case_id}/history (상태 이력)          Firestore
  cases/{case_id}                             Firestore (마지막에)

  지우지 않는 것: ai_predictions(영상 픽셀 해시로 저장, 환자·케이스 정보 없음, 다른 케이스와 공유될 수 있음),
                 counters(케이스 번호는 다시 쓰지 않음), users

안전장치
- 환자 ID가 MOCK-9로 시작하는 케이스만 지운다. 시연용 MOCK-0xxx와 그 밖의 케이스는 절대 지우지 않는다.
- 기본은 무엇을 지울지 보여 주기만 하고, --yes를 붙여야 실제로 지운다.
- 파일을 먼저 지우고 DB 기록을 나중에 지운다. 중간에 멈추면 다시 실행하면 이어서 지운다 (여러 번 실행해도 안전).
- 영상 파일은 앱을 실행한 컴퓨터에 있으므로 JCloud 서버에서 실행한다. 다른 컴퓨터에서 실행하면 파일은 "없음"으로 건너뛴다.

    python scripts/cleanup_mock.py                         # MOCK-9xxx 전부, 계획만 보여 줌
    python scripts/cleanup_mock.py --keep MOCK-9301        # MOCK-9301만 남기고
    python scripts/cleanup_mock.py --only MOCK-9101 MOCK-9102   # 고른 것만
    python scripts/cleanup_mock.py --yes                   # 실제로 지움
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 프로젝트 폴더(core/, workflow/)를 불러올 수 있게

from core import cases as C  # noqa: E402
from core.storage import StorageError, _full_path  # noqa: E402

TEST_PREFIX = "MOCK-9"     # README 규칙: 실제 DB 테스트 케이스
READINGS = "readings"
DISCREPANCIES = "discrepancies"
PROCESSING = "processing"


def is_test_patient(patient_id: str) -> bool:
    return isinstance(patient_id, str) and patient_id.startswith(TEST_PREFIX)


def find_targets(db, only=None, keep=()) -> list[dict]:
    """지울 케이스. MOCK-9로 시작하는 것만, only가 있으면 그 환자들만, keep은 빼고."""
    only = set(only or [])
    bad = sorted(p for p in only | set(keep) if not is_test_patient(p))
    if bad:
        raise SystemExit(f"MOCK-9로 시작하는 테스트 환자만 고를 수 있습니다: {', '.join(bad)}")
    rows = []
    for case in C.list_cases(db, limit=1000):
        pid = case.get("patient_id", "")
        if not is_test_patient(pid) or pid in keep or (only and pid not in only):
            continue
        rows.append(case)
    return sorted(rows, key=lambda c: c["case_id"])


def _docs(db, collection: str, case_id: str) -> list:
    return list(db.collection(collection).where("case_id", "==", case_id).stream())


def collect(db, case: dict) -> dict:
    """케이스 하나에 딸린 문서 참조와 파일 경로."""
    cid = case["case_id"]
    case_ref = db.collection(C.CASES).document(cid)
    images = _docs(db, C.IMAGES, cid)
    processing = _docs(db, PROCESSING, cid)
    readings = [db.collection(READINGS).document(f"{cid}_{kind}") for kind in ("prelim", "final")]
    return {
        "files": [s.to_dict().get("result_path") for s in processing] + [s.to_dict().get("path") for s in images],
        "refs": (
            [db.collection(PROCESSING).document(s.id) for s in processing]
            + [db.collection(C.IMAGES).document(s.id) for s in images]
            + [db.collection(DISCREPANCIES).document(s.id) for s in _docs(db, DISCREPANCIES, cid)]
            + [r for r in readings if r.get().exists]
            + [case_ref.collection(C.HISTORY).document(s.id) for s in case_ref.collection(C.HISTORY).stream()]
            + [case_ref]
        ),
        "counts": {
            "영상": len(images), "처리 이력": len(processing),
            "판정": len(_docs(db, DISCREPANCIES, cid)), "소견": sum(r.get().exists for r in readings),
        },
    }


def delete_file(path: str, storage_root=None) -> str:
    """파일 하나 지우기. 결과: 지움 / 없음 / 거절"""
    if not path:
        return "없음"
    try:
        full = _full_path(path, storage_root)
    except StorageError:
        return "거절"                      # 저장소 밖 경로는 지우지 않는다
    if not full.exists():
        return "없음"
    full.unlink()
    return "지움"


def cleanup(db, yes: bool, only=None, keep=(), storage_root=None) -> list[str]:
    targets = find_targets(db, only, keep)
    if not targets:
        return ["지울 MOCK-9xxx 케이스가 없습니다."]
    log = []
    for case in targets:
        info = collect(db, case)
        counts = ", ".join(f"{k} {v}" for k, v in info["counts"].items())
        head = f"{case['case_id']} · {case['patient_id']} ({counts}, 파일 {sum(1 for f in info['files'] if f)})"
        if not yes:
            log.append(f"{head} → 지울 예정")
            continue
        results = [delete_file(f, storage_root) for f in info["files"] if f]
        if "거절" in results:
            log.append(f"{head} → 저장소 밖 파일 경로가 있어 멈춤 (DB 기록은 그대로)")
            continue
        for ref in info["refs"]:
            ref.delete()
        missing = results.count("없음")
        note = f", 파일 {missing}개는 이 컴퓨터에 없음" if missing else ""
        log.append(f"{head} → 지움{note}")
    return log


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="MOCK-9xxx 테스트 케이스 정리 (README 테스트 데이터 규칙)")
    parser.add_argument("--only", nargs="+", metavar="MOCK-9xxx", help="이 환자들만 지움")
    parser.add_argument("--keep", nargs="+", default=[], metavar="MOCK-9xxx", help="이 환자들은 남김")
    parser.add_argument("--yes", action="store_true", help="실제로 지운다 (없으면 계획만 보여줌)")
    args = parser.parse_args(argv)

    from core.db import get_db
    db = get_db()
    if db is None:
        raise SystemExit("Firestore 설정이 없습니다. .streamlit/secrets.toml을 확인하세요.")
    print("\n".join(cleanup(db, args.yes, args.only, args.keep)))
    if not args.yes:
        print("\n(계획만 보여줬습니다. 실제로 지우려면 --yes를 붙이세요. 영상 파일이 있는 JCloud 서버에서 실행하세요.)")


if __name__ == "__main__":
    main()
