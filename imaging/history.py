"""처리 이력 저장·조회. 주인: 주연

강조 보기를 "어느 케이스의 어떤 영상에, 어떤 설정으로, 누가, 언제" 적용했는지 남긴다.
(안내문: 결과가 어느 영상과 설정에서 생성됐는지 추적 / 예찬 요약 리포트 #36의 처리 이력 칸)

Firestore processing/{processing_id} 필드 (docs/data_model.md)
  case_id, image_id       어느 케이스의 어떤 영상
  steps                   단계별 실제 적용 값 + 버전 (imaging.algorithms.run_steps()의 두 번째 반환값)
  roi                     {"x","y","w","h"} 또는 None
  stats                   ROI 통계 요약 {"before","after","diff"} (히스토그램 256칸은 무거워서 뺌) 또는 None
  image_shape, window     영상 크기 [높이, 너비], 표시 범위 [낮음, 높음] (통계가 이 window 기준 밝기라서)
  result_path             처리 결과 PNG (서버 저장소 기준 results/{image_id}/{processing_id}.png)
  record_key              같은 설정인지 비교하는 값 (연속 저장 방지)
  created_by, created_at  누가·언제 (UTC)

저장 순서: 결과 파일 저장 → DB 기록. DB 기록이 실패하면 core.storage.save_with_record()가 파일을 지운다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Optional

from core.auth import require_role
from core.storage import save_with_record

PROCESSING = "processing"
IMAGES = "images"
SAVE_ROLES = ("er", "radiologist", "admin")   # 강조 보기는 세 역할 모두 쓴다 (state_rules.md 4절)
STAT_KEYS = ("mean", "std", "median", "min", "max")
DUPLICATE_SECONDS = 60   # 같은 사람이 같은 설정을 이 시간 안에 다시 저장하면 새로 만들지 않는다


class ProcessingError(ValueError):
    """저장할 수 없는 요청. 메시지를 화면에 그대로 보여준다."""


# ----- 순수 함수 (DB 없이 테스트) -----

def summarize_stats(compare: Optional[dict]) -> Optional[dict]:
    """compare_roi() 결과에서 리포트에 필요한 숫자만 남긴다. 히스토그램은 뺀다."""
    if compare is None:
        return None
    return {part: {k: compare[part][k] for k in STAT_KEYS} for part in ("before", "after", "diff")}


def record_key(image_id: str, steps: list[dict], roi: Optional[dict]) -> str:
    """같은 영상·같은 설정·같은 ROI면 같은 값. 연속 저장(버튼 두 번 클릭)을 알아보는 데 쓴다."""
    text = json.dumps({"image_id": image_id, "steps": steps, "roi": roi}, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def build_record(*, processing_id: str, case_id: str, image_id: str, steps: list[dict],
                 roi: Optional[dict], compare: Optional[dict], image_shape, window,
                 result_path: str, created_by: str, now: dt.datetime) -> dict:
    """processing 문서 한 건. Firestore에 바로 넣을 수 있게 파이썬 기본 타입만 쓴다."""
    if not steps:
        raise ProcessingError("저장할 처리 단계가 없습니다.")
    return {
        "processing_id": processing_id,
        "case_id": case_id,
        "image_id": image_id,
        "steps": [dict(s) for s in steps],
        "roi": dict(roi) if roi else None,
        "stats": summarize_stats(compare),
        "image_shape": [int(n) for n in image_shape],
        # load_image()의 window는 numpy 숫자일 수 있어 float로 바꾼다 (Firestore가 numpy 타입을 못 받음)
        "window": [float(v) for v in window] if window else None,
        "result_path": result_path,
        "record_key": record_key(image_id, steps, roi),
        "created_by": created_by,
        "created_at": now,
    }


def newest_first(records: list[dict]) -> list[dict]:
    return sorted(records, key=lambda r: r.get("created_at") or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
                  reverse=True)


# ----- DB 함수 -----

def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def get_processing_history(db, image_id: str) -> list[dict]:
    """영상의 처리 이력 목록, 최신순. 예찬 리포트(workflow/report.py)가 (db, image_id)로 부른다.

    Firestore 복합 색인을 만들지 않으려고 image_id로만 거르고 정렬은 파이썬에서 한다(list_images와 같은 방식).
    """
    rows = [s.to_dict() for s in db.collection(PROCESSING).where("image_id", "==", image_id).stream()]
    return newest_first(rows)


def save_processing(db, user: dict, *, case_id: str, image_id: str, steps: list[dict],
                    roi: Optional[dict], compare: Optional[dict], image_shape, window,
                    result_png: bytes, storage_root: Optional[str] = None) -> dict:
    """처리 결과 파일을 저장하고 이력을 남긴다. 저장된 문서를 돌려준다.

    - 권한: 응급의·판독의·관리자 (로그인 필수)
    - 영상이 실제로 그 케이스의 영상인지 확인한다 (다른 케이스에 잘못 붙는 것 방지)
    - 같은 사람이 같은 설정을 DUPLICATE_SECONDS 안에 다시 저장하면 새로 만들지 않고 이전 기록을 돌려준다
      (돌려준 문서의 "duplicate"가 True)
    """
    require_role(*SAVE_ROLES, user=user)

    image_snap = db.collection(IMAGES).document(image_id).get()
    if not image_snap.exists:
        raise ProcessingError(f"영상을 찾을 수 없습니다: {image_id}")
    if (image_snap.to_dict() or {}).get("case_id") != case_id:
        raise ProcessingError(f"영상 {image_id}는 케이스 {case_id}의 영상이 아닙니다.")
    if not steps:
        raise ProcessingError("저장할 처리 단계가 없습니다.")
    if not result_png:
        raise ProcessingError("처리 결과 영상이 비어 있습니다.")

    now = _now()
    key = record_key(image_id, steps, roi)
    for prev in get_processing_history(db, image_id):
        recent = prev.get("created_at") and (now - prev["created_at"]).total_seconds() < DUPLICATE_SECONDS
        if recent and prev.get("record_key") == key and prev.get("created_by") == user["uid"]:
            return {**prev, "duplicate": True}

    ref = db.collection(PROCESSING).document()
    path = f"results/{image_id}/{ref.id}.png"

    def write_record(saved_path: str) -> dict:
        record = build_record(
            processing_id=ref.id, case_id=case_id, image_id=image_id, steps=steps, roi=roi,
            compare=compare, image_shape=image_shape, window=window,
            result_path=saved_path, created_by=user["uid"], now=now,
        )
        ref.set(record)
        return record

    record = save_with_record(result_png, path, write_record, root=storage_root)
    return {**record, "duplicate": False}
