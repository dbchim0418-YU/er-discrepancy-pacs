"""예비 소견 AI 경고. 주인: 예찬 (모델·추론은 주연 imaging/ai.py의 predict_pneumothorax, Issue #45)

목적: 응급의가 예비 소견을 "없음"으로 고를 때 AI 기흉 확률이 높으면 귀가 전에 한 번 더 보게 한다.
      불일치가 생긴 뒤에는 자동 판정·재연락으로 관리하고(docs/state_rules.md), 이 경고는 생기기 전 단계를 맡는다.

- AI는 참고용이다. 경고가 떠도 저장을 막지 않는다.
- AI를 쓸 수 없으면(torch 없음, 가중치 못 받음, 추론 실패) 앱은 그대로 쓰고 "AI 사용 불가"만 알린다.
- 케이스에 영상이 여러 장이면 가장 높은 점수의 영상으로 판단한다.
- 서버(2코어)에서는 한 장에 약 11초라, 주연 imaging/ai_store.py의 stored_predictor(db)가 있으면 그걸 쓴다
  (영상마다 처음 한 번만 계산해 Firestore ai_predictions에 저장, 다음부터 바로 읽음).
- 점수는 "확률"이 아니라 모델 점수다(보정된 값). 기준이 0.05라 소수 셋째 자리까지 보여 준다.
- 경고를 보여 줬는지와 점수를 예비 판독 기록(readings.ai_check)에 남긴다 → 보고서에서 "AI가 잡은 사례"를 센다.

predict_pneumothorax(image) 약속 (Issue #45)
  입력  core.image_io.load_image()가 돌려준 2차원 배열(0~255)
  출력  {"score": 0~1, "flag": bool, "threshold": float, "model": str, "version": str}
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Callable, Iterable, Optional

WARN_FINDINGS = ("absent",)   # 경고를 보여 줄 예비 소견 (없음)


def default_predictor(db=None) -> Optional[Callable]:
    """주연의 AI 함수. 쓸 수 없으면 None (앱은 AI 없이 동작).

    1순위 imaging.ai_store.stored_predictor(db): 저장된 결과가 있으면 바로 쓰고, 없을 때만 계산해 저장
    2순위 imaging.ai.predict_pneumothorax: 매번 계산 (torch가 없으면 None)
    """
    if db is not None:
        try:
            from imaging.ai_store import stored_predictor
            return stored_predictor(db)
        except Exception:   # 모듈이 아직 없거나 만들 수 없으면 직접 계산으로
            pass
    try:
        from imaging import ai
    except Exception:   # 모듈 없음 등 무엇이든 AI 없이 동작
        return None
    is_available = getattr(ai, "is_available", None)
    if callable(is_available) and not is_available():
        return None     # torch 미설치: 영상을 읽기 전에 바로 "사용 불가"
    return getattr(ai, "predict_pneumothorax", None)


def _clean_result(raw) -> dict:
    """모델 결과를 확인해 필요한 값만 남긴다. 약속과 다르면 ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("AI 결과 형식이 올바르지 않습니다.")
    score, flag = raw.get("score"), raw.get("flag")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("AI 점수가 0~1 사이 숫자가 아닙니다.")
    if not isinstance(flag, bool):
        raise ValueError("AI 경고 여부가 참/거짓이 아닙니다.")
    threshold = raw.get("threshold")
    return {
        "score": float(score),
        "flag": flag,
        "threshold": float(threshold) if isinstance(threshold, (int, float)) and not isinstance(threshold, bool) else None,
        "model": str(raw.get("model") or ""),
        "version": str(raw.get("version") or ""),
    }


def check_images(images: Iterable[tuple[str, object]], predictor: Optional[Callable]) -> dict:
    """케이스 영상들을 AI로 확인한 요약.

    images     [(image_id, 배열), ...]
    predictor  predict_pneumothorax 또는 None
    돌려주는 값
      available  AI 결과가 한 장이라도 있으면 True
      flag       가장 높은 점수 영상의 경고 여부
      score, threshold, model, version, image_id   가장 높은 점수 영상의 값
      images     [{"image_id", "score", "flag"}] 영상별 결과 (실패한 영상은 빠짐)
      error      AI를 쓸 수 없거나 일부 영상이 실패한 이유 (없으면 "")
    """
    empty = {"available": False, "flag": False, "score": None, "threshold": None, "model": "", "version": "",
             "image_id": None, "images": [], "error": ""}
    if predictor is None:
        return {**empty, "error": "이 서버에서는 AI 모델을 쓸 수 없습니다."}
    results, errors = [], []
    for image_id, array in images:
        try:
            results.append({"image_id": image_id, **_clean_result(predictor(array))})
        except Exception as exc:   # 한 장이 실패해도 나머지 영상과 화면은 그대로
            errors.append(f"{image_id}: {exc}")
    if not results:
        return {**empty, "error": "; ".join(errors) or "확인할 영상이 없습니다."}
    top = max(results, key=lambda r: r["score"])
    return {
        "available": True,
        "flag": top["flag"],
        "score": top["score"],
        "threshold": top["threshold"],
        "model": top["model"],
        "version": top["version"],
        "image_id": top["image_id"],
        "images": [{"image_id": r["image_id"], "score": r["score"], "flag": r["flag"]} for r in results],
        "error": "; ".join(errors),
    }


def should_warn(reading: dict, summary: Optional[dict]) -> bool:
    """예비 소견이 "없음"인데 AI가 기흉 가능성을 높게 봤을 때만 경고한다."""
    return bool(summary and summary.get("available") and summary.get("flag")
                and (reading or {}).get("finding") in WARN_FINDINGS)


def score_text(score: float, threshold: Optional[float]) -> str:
    """"점수 0.074 ≥ 기준 0.050" (기준이 0.05라 소수 셋째 자리까지)."""
    if threshold is None:
        return f"점수 {score:.3f}"
    return f"점수 {score:.3f} {'≥' if score >= threshold else '<'} 기준 {threshold:.3f}"


def warning_text(summary: dict) -> str:
    return (f"AI 기흉 점수가 경고 기준을 넘었습니다 ({score_text(summary['score'], summary.get('threshold'))}). "
            "예비 소견이 '없음'이면 귀가 전에 흉막선을 한 번 더 확인하세요. "
            "AI는 참고용이며 저장은 막지 않습니다.")


def ai_check_record(summary: Optional[dict], warned: bool, now: dt.datetime) -> Optional[dict]:
    """예비 판독 기록에 붙일 AI 확인 기록. AI를 돌리지 않았으면 None (필드를 남기지 않음)."""
    if summary is None:
        return None
    if now.tzinfo is None or now.utcoffset() != dt.timedelta(0):
        raise ValueError("시각은 UTC로 저장합니다.")
    return {
        "available": bool(summary.get("available")),
        "flag": bool(summary.get("flag")),
        "score": summary.get("score"),
        "threshold": summary.get("threshold"),
        "model": summary.get("model", ""),
        "version": summary.get("version", ""),
        "image_id": summary.get("image_id"),
        "warned": bool(warned),
        "error": summary.get("error", ""),
        "checked_at": now,
    }


def ai_check_text(record: Optional[dict]) -> str:
    """리포트·화면에 쓰는 한 줄 설명."""
    if not record:
        return "AI 확인 안 함"
    if not record.get("available"):
        return "AI 사용 불가"
    head = "경고 표시" if record.get("warned") else ("기준 넘음" if record.get("flag") else "기준 아래")
    model = f", 모델 {record['model']}" if record.get("model") else ""
    return f"{head} ({score_text(record['score'], record.get('threshold'))}{model})"


__all__ = ["WARN_FINDINGS", "ai_check_record", "ai_check_text", "check_images", "default_predictor",
           "score_text", "should_warn", "warning_text"]
