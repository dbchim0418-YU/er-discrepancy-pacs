"""케이스 요약 리포트. 주인: 예찬

안내문 2쪽 "케이스에 검토 메모와 요약 리포트를 남긴다. 처리 알고리즘·설정값·작성자·시간을 저장하고,
이전 결과와 기록을 다시 조회한다."

리포트는 따로 저장하지 않고 **DB에 남은 기록으로 그때그때 만든다**. 그래서 소견을 수정하거나 재연락을 기록하면
리포트도 바로 최신이 되고, 앱을 다시 켜도 같은 리포트가 나온다. 화면에서 Markdown 파일로 내려받을 수 있다.

- load_case_report(db, case_id): DB에서 모아 리포트 dict를 만든다
- build_case_report(...): 모은 기록으로 리포트 dict를 만든다 (DB 없이 테스트)
- report_markdown(report): 내려받기·화면 표시용 Markdown
"""
from __future__ import annotations

import datetime as dt
import inspect
from typing import Callable, Optional

from core import cases as C
from core.ui import dicom_summary
from workflow import actions as A
from workflow.ai_check import ai_check_text
from workflow.discrepancy import explain_differences
from workflow.readings import FINAL, PRELIM
from workflow.state import FINAL_IN_PROGRESS, PRELIM_DONE, RECEIVED, STATE_LABELS

FINDING_LABELS = {"absent": "없음", "suspected": "의심", "present": "있음"}
SIDE_LABELS = {"left": "좌", "right": "우", "both": "양쪽", "none": "-"}
SIZE_LABELS = {"small": "작음", "large": "큼"}
FIELD_LABELS = {"finding": "소견 유무", "side": "좌우", "size": "크기"}
GRADE_LABELS = {"major": "중대 불일치", "minor": "경미 불일치", None: "일치(불일치 없음)"}
CALLBACK_LABELS = {"reached": "연락 완료", "no_answer": "부재", "revisit": "재내원 예약"}
ALGORITHM_LABELS = {"clahe": "CLAHE", "gaussian": "Gaussian", "unsharp": "Unsharp", "sobel": "Sobel"}

DISCLAIMER = "교육용 프로토타입의 모의 케이스입니다. 판정 결과는 교육용이며 실제 진단·임상 판단에 쓰지 않습니다."


# ======================================================================
# 표시용 도우미
# ======================================================================

def fmt_time(value: Optional[dt.datetime]) -> str:
    v = C.to_kst(value)
    return v.strftime("%Y-%m-%d %H:%M") if v else "-"


def reading_text(r: Optional[dict]) -> str:
    """{"finding","side","size"} → "있음 · 좌 · 작음" """
    if not r:
        return "없음(기록 전)"
    parts = [FINDING_LABELS.get(r.get("finding"), "-")]
    if r.get("finding") != "absent":
        parts.append(SIDE_LABELS.get(r.get("side"), "-"))
    if r.get("size"):
        parts.append(SIZE_LABELS.get(r["size"], r["size"]))
    return " · ".join(parts)


def cell(value) -> str:
    """Markdown 표 칸에 넣을 글자. '|'와 줄바꿈이 있으면 표가 깨져서 바꾼다 (PR #36 리뷰)."""
    text = "-" if value is None or value == "" else str(value)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def change_percent(before: Optional[float], after: Optional[float]) -> Optional[float]:
    """처리 전후 변화율(%). 원본이 0이면 비율을 낼 수 없어 None (PR #11 리뷰: 변화율은 리포트에서 계산)."""
    if before is None or after is None or before == 0:
        return None
    return round((after - before) / before * 100, 1)


# ======================================================================
# 리포트 만들기
# ======================================================================

def build_case_report(
    case: dict,
    images: list[dict],
    prelim: Optional[dict],
    final: Optional[dict],
    discrepancy: Optional[dict],
    history: list[dict],
    processing: Optional[list[dict]],
    names: dict,
    now: dt.datetime,
) -> dict:
    """DB 기록으로 리포트 dict를 만든다.

    processing  처리 이력 목록. None이면 "처리 이력 기능 준비 중"(주연 imaging/history.py 완성 전)
    names       {uid: 이름}. 없는 uid는 uid 그대로 보여준다
    """
    def who(uid):
        return "시스템" if uid is None else names.get(uid, uid)

    def reading_block(doc):
        if not doc:
            return None
        return {
            "text": reading_text(doc),
            "memo": doc.get("memo") or "",
            "author": who(doc.get("author_uid")),
            "written_at": fmt_time(doc.get("created_at")),
            "updated_by": who(doc.get("updated_by", doc.get("author_uid"))),
            "updated_at": fmt_time(doc.get("updated_at")),
            "ai": ai_check_text(doc["ai_check"]) if doc.get("ai_check") else None,   # 예비 소견만 (AI 경고)
            "revisions": [
                {"text": reading_text(r), "memo": r.get("memo") or "", "by": who(r.get("by_uid")), "at": fmt_time(r.get("at"))}
                for r in doc.get("revisions", [])
            ],
        }

    judgement = None
    if final is not None and case.get("state") not in (RECEIVED, PRELIM_DONE, FINAL_IN_PROGRESS):
        if discrepancy is None:
            judgement = {"grade": None, "label": GRADE_LABELS[None], "fields": [], "follow_up": None}
        else:
            grade = discrepancy["grade"]
            follow_up = None
            if grade == "major":
                follow_up = {
                    "kind": "callback",
                    "due_at": fmt_time(discrepancy.get("due_at")),
                    "overdue": (discrepancy.get("callback_status") == "pending"
                                and discrepancy.get("due_at") is not None and discrepancy["due_at"] < now),
                    "status": "완료" if discrepancy.get("callback_status") == "done" else "재연락 필요",
                    "result": CALLBACK_LABELS.get(discrepancy.get("callback_result"), "-"),
                    "attempts": [
                        {"result": CALLBACK_LABELS.get(a["result"], a["result"]), "note": a.get("note") or "",
                         "by": who(a.get("by_uid")), "at": fmt_time(a.get("at"))}
                        for a in discrepancy.get("callback_attempts", [])
                    ],
                }
            elif grade == "minor":
                follow_up = {
                    "kind": "review",
                    "memo": discrepancy.get("review_memo") or "",
                    "by": who(discrepancy.get("resolved_by")) if discrepancy.get("resolved_by") else "-",
                    "at": fmt_time(discrepancy.get("resolved_at")),
                }
            judgement = {
                "grade": grade,
                "label": GRADE_LABELS[grade],
                "fields": [FIELD_LABELS.get(f, f) for f in discrepancy.get("fields", [])],
                "reasons": explain_differences(discrepancy["prelim"], discrepancy["final"]),
                "judged_prelim": reading_text(discrepancy.get("prelim")),
                "judged_final": reading_text(discrepancy.get("final")),
                "judged_at": fmt_time(discrepancy.get("created_at")),
                "follow_up": follow_up,
            }

    return {
        "case_id": case["case_id"],
        "patient_id": case.get("patient_id", "-"),
        "visit_at": fmt_time(case.get("visit_at")),
        "chief_complaint": case.get("chief_complaint") or "-",
        "state": STATE_LABELS.get(case.get("state"), case.get("state")),
        "radiologist": who(case.get("assigned_radiologist_uid")) if case.get("assigned_radiologist_uid") else "미배정",
        "generated_at": fmt_time(now),
        "images": [{"filename": i.get("filename", "-"), "size": f"{i.get('width', '?')}×{i.get('height', '?')}",
                    "format": i.get("format", "-"), "dicom": dicom_summary(i),
                    "uploaded_at": fmt_time(i.get("uploaded_at"))} for i in images],
        "prelim": reading_block(prelim),
        "final": reading_block(final),
        "judgement": judgement,
        "processing": None if processing is None else [_processing_row(p, who) for p in processing],
        "history": [{
            "at": fmt_time(h.get("at")),
            "from": STATE_LABELS.get(h.get("from_state"), "-") if h.get("from_state") else "-",
            "to": STATE_LABELS.get(h.get("to_state"), h.get("to_state")),
            "by": who(h.get("by_uid")),
            "reason": h.get("reason", ""),
        } for h in history],
        "disclaimer": DISCLAIMER,
    }


def _processing_row(p: dict, who: Callable) -> dict:
    """처리 이력 한 건 → 리포트 한 줄. 형식은 #29의 "적용된 설정"(steps·roi·image_shape) + ROI 통계 요약(#29 리뷰)."""
    steps = p.get("steps") or []
    chain = " → ".join(ALGORITHM_LABELS.get(s.get("algorithm"), s.get("algorithm", "?")) for s in steps) or "-"
    stats = p.get("stats") or {}
    before, after = stats.get("before") or {}, stats.get("after") or {}
    roi = p.get("roi")
    return {
        "chain": chain,
        "params": [{k: v for k, v in s.items() if k not in ("algorithm",)} for s in steps],
        "roi": f"x={roi['x']}, y={roi['y']}, w={roi['w']}, h={roi['h']}" if roi else "-",
        "mean_change": change_percent(before.get("mean"), after.get("mean")),
        "contrast_change": change_percent(before.get("std"), after.get("std")),
        "by": who(p.get("created_by")),
        "at": fmt_time(p.get("created_at")),
    }


def default_processing_loader(db, case: dict, images: list[dict]) -> Optional[list[dict]]:
    """주연의 처리 이력 조회 함수로 케이스 영상들의 처리 이력을 모은다.

    호출 형태는 주연과 정한 get_processing_history(db, image_id) 하나다 (PR #36·#38 리뷰).
    함수가 아직 구현 전(NotImplementedError)이면 None → 리포트에 "준비 중"으로 표시.
    그 밖의 오류는 숨기지 않고 그대로 올린다(진짜 버그가 묻히지 않게).
    """
    try:
        from imaging import history as H
    except ImportError:
        return None
    # #38 머지 전의 뼈대는 get_processing_history(image_id) 인자 1개 + NotImplementedError라 "준비 중"으로 본다.
    # 오류를 잡아서 넘기지 않고 인자 개수로 미리 구분해서, 함수 안의 진짜 오류는 숨기지 않는다.
    if len(inspect.signature(H.get_processing_history).parameters) < 2:
        return None
    rows = []
    for img in images:
        image_id = img.get("image_id")
        try:
            found = H.get_processing_history(db, image_id)
        except NotImplementedError:
            return None
        rows.extend(found or [])
    return sorted(rows, key=lambda r: r.get("created_at") or dt.datetime.min.replace(tzinfo=dt.timezone.utc))


def load_case_report(db, case_id: str, processing_loader: Optional[Callable] = None,
                     now: Optional[dt.datetime] = None) -> dict:
    """DB에서 케이스 기록을 모아 리포트를 만든다. 조회만 하고 아무것도 쓰지 않는다."""
    case = C.get_case(db, case_id)
    images = C.list_images(db, case_id)
    loader = processing_loader or default_processing_loader
    return build_case_report(
        case=case,
        images=images,
        prelim=A.get_reading(db, case_id, PRELIM),
        final=A.get_reading(db, case_id, FINAL),
        discrepancy=A.get_latest_discrepancy(db, case),
        history=C.get_history(db, case_id),
        processing=loader(db, case, images),
        names=C.user_names(db),
        now=now or C.now_utc(),
    )


# ======================================================================
# Markdown
# ======================================================================

def report_markdown(r: dict) -> str:
    """리포트 dict → Markdown. 화면 표시와 .md 내려받기에 같이 쓴다."""
    out = [
        f"# 케이스 요약 리포트: {r['case_id']}",
        "",
        f"> {r['disclaimer']}",
        "",
        f"- 모의 환자 ID: {r['patient_id']}",
        f"- 내원(한국 시간): {r['visit_at']} · 주증상: {r['chief_complaint']}",
        f"- 현재 상태: **{r['state']}** · 담당 판독의: {r['radiologist']}",
        f"- 리포트 생성: {r['generated_at']} (한국 시간)",
        "",
        "## 영상",
        "",
    ]
    if r["images"]:
        # DICOM만 받으므로 형식 대신 판독 조건(PA/AP, 픽셀 간격 등)을 보여 준다 (#52, core.ui.dicom_summary)
        out += ["| 파일 | DICOM 정보 | 등록(한국) |", "| --- | --- | --- |"]
        out += [f"| {cell(i['filename'])} | {cell(i['dicom'])} | {cell(i['uploaded_at'])} |" for i in r["images"]]
    else:
        out.append("등록된 영상 없음")

    for title, block in (("예비 소견 (응급의)", r["prelim"]), ("최종 판독 (판독의)", r["final"])):
        out += ["", f"## {title}", ""]
        if not block:
            out.append("아직 기록 없음")
            continue
        out.append(f"- 소견: **{block['text']}**")
        if block["memo"]:
            out.append(f"- 메모: {block['memo']}")
        if block.get("ai"):
            out.append(f"- AI 보조 확인: {block['ai']}")
        out.append(f"- 작성: {block['author']} · {block['written_at']}")
        if block["revisions"]:
            out.append(f"- 수정 {len(block['revisions'])}회 (마지막: {block['updated_by']} · {block['updated_at']})")
            for n, rev in enumerate(block["revisions"], 1):
                memo = f" (메모: {rev['memo']})" if rev["memo"] else ""
                out.append(f"  - 이전 버전 {n}: {rev['text']}{memo} — {rev['by']} · {rev['at']}")

    out += ["", "## 판정", ""]
    j = r["judgement"]
    if j is None:
        out.append("최종 판독 전이라 아직 판정하지 않음")
    else:
        out.append(f"- 결과: **{j['label']}**")
        if j["grade"] is not None:
            out.append(f"- 다른 항목: {', '.join(j['reasons'] or j['fields'])}")
            out.append(f"- 판정에 쓴 소견: 예비 {j['judged_prelim']} / 최종 {j['judged_final']} ({j['judged_at']})")
        f = j.get("follow_up")
        if f and f["kind"] == "callback":
            out += ["", "### 재연락", "",
                    f"- 상태: **{f['status']}** · 결과: {f['result']} · 기한: {f['due_at']}"
                    + (" · **기한 지남**" if f["overdue"] else "")]
            if f["attempts"]:
                out += ["", "| 시각(한국) | 결과 | 기록한 사람 | 메모 |", "| --- | --- | --- | --- |"]
                out += [f"| {cell(a['at'])} | {cell(a['result'])} | {cell(a['by'])} | {cell(a['note'])} |"
                        for a in f["attempts"]]
            else:
                out.append("- 아직 재연락 기록 없음")
        elif f and f["kind"] == "review":
            out += ["", "### 확인 메모", ""]
            out.append(f"- {f['memo']} — {f['by']} · {f['at']}" if f["memo"] else "- 아직 확인 메모 없음")

    out += ["", "## 영상처리 이력", ""]
    if r["processing"] is None:
        out.append("처리 이력 저장 기능 준비 중 (영상처리 화면에서 적용한 설정은 처리 이력 기능이 완성되면 이곳에 표시)")
    elif not r["processing"]:
        out.append("이 케이스 영상에 저장된 처리 이력 없음")
    else:
        out += ["| 시각(한국) | 처리 단계 | ROI | ROI 평균 변화 | ROI 대비(표준편차) 변화 | 실행 |",
                "| --- | --- | --- | --- | --- | --- |"]
        for p in r["processing"]:
            mean = "-" if p["mean_change"] is None else f"{p['mean_change']:+.1f}%"
            contrast = "-" if p["contrast_change"] is None else f"{p['contrast_change']:+.1f}%"
            out.append(f"| {cell(p['at'])} | {cell(p['chain'])} | {cell(p['roi'])} | {mean} | {contrast} | {cell(p['by'])} |")

    out += ["", "## 상태 변경 이력", "", "| 시각(한국) | 이전 → 다음 | 실행 | 이유 |", "| --- | --- | --- | --- |"]
    out += [f"| {cell(h['at'])} | {cell(h['from'])} → {cell(h['to'])} | {cell(h['by'])} | {cell(h['reason'])} |"
            for h in r["history"]]
    return "\n".join(out) + "\n"
