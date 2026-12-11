"""판독: 예비 소견(응급의), 최종 판독(판독의), 불일치 결과, 재연락·확인 메모. 주인: 예찬

업무 동작은 workflow/actions.py, 규칙은 workflow/state.py·docs/state_rules.md.
화면에서 버튼을 숨기는 것과 별개로, 모든 저장 함수가 역할·담당자·상태를 다시 검사한다.
세션 키 접두어: read_, disc_
"""
import streamlit as st

from core import cases as C
from core.auth import require_login
from core.db import get_db
from core.image_io import ImageFormatError, load_image
from core.storage import read_file
from core.ui import LIME, RED
from core.viewer import show_image
from workflow import actions as A
from workflow import ai_check as AIC
from workflow import report as R
from workflow import state as S
from workflow.discrepancy import NOT_REACHED, callback_progress, explain_differences
from workflow.readings import FINAL, PRELIM

FINDING_LABELS = {"absent": "없음", "suspected": "의심", "present": "있음"}
SIDE_LABELS = {"left": "좌", "right": "우", "both": "양쪽", "none": "-"}
SIZE_LABELS = {"small": "작음", "large": "큼"}
GRADE_TEXT = {"major": "중대 불일치", "minor": "경미 불일치"}
# 검은 판 디자인(#72)에 맞춘 색. 배지는 밝은 바탕 + 검은 글자 (대비 중대 7.0:1, 경미 15.5:1)
GRADE_COLOR = {"major": RED, "minor": LIME}
SOFT_TEXT = "#A1A1AA"  # 검은 바탕 보조 글자 (대비 7.6:1, 홈과 같은 회색)
CALLBACK_LABELS = {"reached": "연락 완료", "no_answer": "부재", "revisit": "재내원 예약"}
ACTION_ERRORS = (C.ConflictError, C.TransitionError, C.NotFoundError, PermissionError, ValueError)

user = require_login()
st.title("판독")
st.caption("교육용 프로토타입 · 모의 케이스만 사용 · 판정 결과는 교육용이며 실제 진단이 아님")

db = get_db()
if db is None:
    st.warning("Firestore가 연결되지 않았습니다. `.streamlit/secrets.toml`의 [firebase] 설정을 확인하세요.")
    st.stop()


# ----- 공통 표시 -----

def fmt_time(value) -> str:
    v = C.to_kst(value)
    return v.strftime("%Y-%m-%d %H:%M") if v else "-"


def reading_text(r) -> str:
    if not r:
        return "아직 없음"
    parts = [FINDING_LABELS.get(r.get("finding"), "-")]
    if r.get("finding") != "absent":
        parts.append(SIDE_LABELS.get(r.get("side"), "-"))
    if r.get("size"):
        parts.append(SIZE_LABELS.get(r["size"], r["size"]))
    return " · ".join(parts)


def badge(grade) -> str:
    if grade not in GRADE_TEXT:
        return f"<span style='color:{SOFT_TEXT}'>불일치 없음</span>"
    return (f"<span style='background:{GRADE_COLOR[grade]};color:#0D0D0D;padding:2px 8px;"
            f"border-radius:4px;font-weight:600'>{GRADE_TEXT[grade]}</span>")


def run_action(fn, *args, success) -> None:
    """저장 함수를 부르고, 실패하면 이유를 보여준다. 성공 문구는 화면을 새로 그려도 보이게 남긴다.

    success는 문구, 또는 저장 후 케이스를 받아 문구를 만드는 함수.
    """
    try:
        result = fn(db, user, *args)
    except ACTION_ERRORS as exc:
        st.error(str(exc))
    else:
        st.session_state["read_flash"] = success(result) if callable(success) else success
        st.rerun()


def judged_message(case: dict) -> str:
    """최종 판독 뒤 케이스가 '처리할 업무'에서 빠져도 판정 결과를 바로 알 수 있게 문구에 넣는다."""
    grade = case.get("discrepancy_grade")
    result = GRADE_TEXT.get(grade, "일치(불일치 없음)")
    return f"{case['case_id']} 최종 판독을 저장했습니다. 판정: {result} → {S.STATE_LABELS.get(case['state'], case['state'])}"


def reading_input(prefix: str, default=None) -> dict:
    """소견 입력칸. 소견에 따라 필요한 칸만 보인다 (docs/state_rules.md 5절 입력 규칙)."""
    default = default or {}
    findings = list(FINDING_LABELS)
    finding = st.radio("소견", findings, format_func=FINDING_LABELS.get, horizontal=True,
                       index=findings.index(default.get("finding", "absent")), key=f"{prefix}_finding")
    reading = {"finding": finding, "side": "none", "size": None}
    if finding in ("suspected", "present"):
        sides = ["left", "right", "both"]
        side_default = default.get("side") if default.get("side") in sides else "left"
        help_text = "'양쪽'은 양쪽 모두 의심될 때만 고르세요." if finding == "suspected" else None
        reading["side"] = st.radio("좌우", sides, format_func=SIDE_LABELS.get, horizontal=True,
                                   index=sides.index(side_default), key=f"{prefix}_side", help=help_text)
    if finding == "present":
        sizes = list(SIZE_LABELS)
        size_default = default.get("size") if default.get("size") in sizes else "small"
        reading["size"] = st.radio("크기", sizes, format_func=SIZE_LABELS.get, horizontal=True,
                                   index=sizes.index(size_default), key=f"{prefix}_size")
    return reading


def ai_summary(case_id: str, images: list[dict]) -> dict:
    """케이스 영상의 AI 기흉 확인 결과 (주연 imaging/ai.py). 같은 영상은 세션 안에서 다시 돌리지 않는다."""
    cache = st.session_state.setdefault("read_ai_cache", {})
    key = f"{case_id}:" + ",".join(i["image_id"] for i in images)
    if key not in cache:
        predictor = AIC.default_predictor(db)
        arrays = []
        if predictor is not None:
            for i in images:
                try:
                    arrays.append((i["image_id"], load_image(read_file(i["path"]), i["filename"])[0]))
                except (FileNotFoundError, ImageFormatError):
                    continue   # 파일이 없는 영상은 빼고 확인 (영상 칸에 이미 오류 안내)
        with st.spinner("AI가 영상을 확인하는 중... (영상마다 처음 한 번은 서버에서 10초쯤 걸립니다)"):
            cache[key] = AIC.check_images(arrays, predictor)
    return cache[key]


def prelim_ai_check(case_id: str, reading: dict, images: list[dict]):
    """예비 소견 입력 중 AI 보조 확인. "없음"인데 AI 점수가 높으면 경고한다 (저장은 막지 않음).

    돌려주는 값: 저장할 때 ai_check_record()에 넘길 (요약, 경고를 보여 줬는지). 영상이 없으면 (None, False).
    경고를 한 번이라도 보여 줬으면 소견을 바꿔 저장해도 '경고 표시'로 남는다 → AI가 잡은 사례를 셀 수 있다.
    """
    if not images:
        return None, False
    summary = ai_summary(case_id, images)
    warned_key = f"read_ai_warned_{case_id}"
    if AIC.should_warn(reading, summary):
        st.session_state[warned_key] = True
        st.warning(AIC.warning_text(summary))
    elif not summary["available"]:
        st.caption(f"AI 보조 확인 사용 불가: {summary['error']}")
    else:
        st.caption(f"AI 보조 확인: 기흉 {AIC.score_text(summary['score'], summary['threshold'])} · 참고용 (확률 아님)")
    return summary, bool(st.session_state.get(warned_key))


def save_prelim_with_ai(case_id: str, state: str, reading: dict, memo: str, ai, success: str) -> None:
    summary, warned = ai
    record = AIC.ai_check_record(summary, warned, C.now_utc())
    st.session_state.pop(f"read_ai_warned_{case_id}", None)   # 다음 입력은 새로 센다
    run_action(A.save_prelim, case_id, state, reading, memo, record, success=success)


# ----- 업무 목록 -----

def is_my_todo(case: dict) -> bool:
    """역할별 '처리할 업무' (안내문 2쪽: 목록에서 처리할 업무와 완료된 업무를 구분)."""
    state, role = case.get("state"), user["role"]
    if role == "er":
        return state in (S.RECEIVED, S.NEEDS_REVIEW, S.NEEDS_CALLBACK)
    if role == "radiologist":
        return case.get("assigned_radiologist_uid") == user["uid"] and state in (S.PRELIM_DONE, S.FINAL_IN_PROGRESS)
    return state == S.FINAL_DONE   # 관리자: 판정 반영이 멈춘 케이스


TODO_HELP = {
    "er": "예비 판독 전, 확인 필요(경미), 재연락 필요(중대) 케이스",
    "radiologist": "나에게 배정된 최종 판독 대기·판독 중 케이스",
    "admin": "판정 반영이 멈춘 케이스 (배정·재연락 현황은 관리자 메뉴)",
}

message = st.session_state.pop("read_flash", None)
if message:
    st.success(message)

all_cases = C.list_cases(db)
todo = [c for c in all_cases if is_my_todo(c)]
view = st.radio("목록", ["처리할 업무", "전체 케이스"], horizontal=True, key="read_view",
                help=TODO_HELP.get(user["role"]))
rows = todo if view == "처리할 업무" else all_cases
st.caption(f"처리할 업무 {len(todo)}건 · 전체 {len(all_cases)}건 (최근 {C.SEARCH_LIMIT}건 기준)")

if not rows:
    st.info("처리할 업무가 없습니다." if view == "처리할 업무" else "케이스가 없습니다.")
    st.stop()

labels = {c["case_id"]: f"{c['case_id']} · {c['patient_id']} · {S.STATE_LABELS.get(c['state'], c['state'])}"
          + (f" · {GRADE_TEXT[c['discrepancy_grade']]}" if c.get("discrepancy_grade") in GRADE_TEXT else "")
          for c in rows}
case_id = st.selectbox("케이스", list(labels), format_func=labels.get, key="read_case")

try:
    case = C.get_case(db, case_id)
except C.NotFoundError as exc:
    st.error(str(exc))
    st.stop()

# 최종 판독 완료 뒤 판정 반영이 중간에 멈춘 케이스는 여기서 다시 반영한다 (workflow/actions.py 저장 순서)
if case["state"] == S.FINAL_DONE:
    try:
        case = A.apply_pending_judgement(db, case_id)
    except ACTION_ERRORS as exc:
        st.error(f"판정 반영 실패: {exc}")

names = C.user_names(db)
state, role = case["state"], user["role"]
st.divider()

# ----- 케이스 요약 -----
st.subheader(f"{case['case_id']} · {case['patient_id']}")
m1, m2, m3, m4 = st.columns(4)
m1.metric("상태", S.STATE_LABELS.get(state, state))
m2.metric("담당 판독의", names.get(case.get("assigned_radiologist_uid"), "미배정"))
m3.metric("내원(한국)", fmt_time(case.get("visit_at")))
m4.metric("재연락 기한(한국)", fmt_time(case.get("callback_due_at")))
st.caption(f"주증상: {case.get('chief_complaint') or '-'} · 영상 {case.get('image_count', 0)}장")

# 예비·최종 비교를 화면 위쪽에 크게 (검증 실험 12/4 검토자 의견: "예비/최종이 어디 있는지 헤맸다")
prelim = A.get_reading(db, case_id, PRELIM)
final = A.get_reading(db, case_id, FINAL)
judged = final is not None and state in S.REJUDGE_STATES
top_disc = A.get_latest_discrepancy(db, case) if judged else None
k1, k2, k3 = st.columns([2, 2, 2])
k1.metric("예비 소견 (응급의)", reading_text(prelim))
k2.metric("최종 판독 (판독의)", reading_text(final))
with k3:
    st.caption("판정")
    if judged:
        st.markdown(badge(case.get("discrepancy_grade")), unsafe_allow_html=True)
        if top_disc is not None:
            progress = callback_progress(top_disc)
            (st.warning if NOT_REACHED in progress else st.caption)(f"재연락: {progress}")
    else:
        st.markdown(f"<span style='color:{SOFT_TEXT}'>최종 판독 전</span>", unsafe_allow_html=True)

left, right = st.columns([3, 2], gap="large")

# ----- 영상 -----
with left:
    images = C.list_images(db, case_id)
    if images:
        img_labels = {i["image_id"]: f"{i['filename']} ({i['width']}×{i['height']})" for i in images}
        image_id = st.selectbox("영상", list(img_labels), format_func=img_labels.get, key=f"read_img_pick_{case_id}")
        img = next(i for i in images if i["image_id"] == image_id)
        try:
            array, _ = load_image(read_file(img["path"]), img["filename"])
            show_image(array, key=f"read_img_{image_id}")
        except FileNotFoundError:
            st.error("영상 기록은 있지만 서버에 파일이 없습니다. 관리자에게 알려주세요.")
        except ImageFormatError as exc:
            st.error(str(exc))
        try:   # 이 케이스 영상을 영상처리 화면에서 바로 연다 (PR #38의 ?case=)
            st.page_link("pages/2_Imaging.py", label="이 케이스를 영상처리(흉막선 강조 보기)에서 열기",
                         query_params={"case": case_id}, icon=":material/tune:")   # 홈 "흉막선 강조" 버튼과 같은 아이콘
        except Exception:   # 메뉴에 없는 실행 환경(단독 실행·테스트)에서는 안내만
            st.caption("흉막선 강조 보기는 '영상처리' 메뉴에서 볼 수 있습니다.")
    else:
        st.info("등록된 영상이 없습니다. 케이스 메뉴에서 영상을 올리세요.")

# ----- 소견 -----
with right:
    st.markdown("**예비 소견 (응급의)**")
    st.write(reading_text(prelim))
    if prelim and prelim.get("memo"):
        st.caption(f"메모: {prelim['memo']}")

    if role == "er" and state == S.RECEIVED:
        new_prelim = reading_input("read_prelim", prelim)
        ai = prelim_ai_check(case_id, new_prelim, images)
        memo = st.text_input("메모 (선택)", key="read_prelim_memo")
        if st.button("예비 판독 완료", type="primary", key="read_prelim_submit"):
            save_prelim_with_ai(case_id, state, new_prelim, memo, ai, success="예비 판독을 완료했습니다.")
    elif role == "er" and state == S.PRELIM_DONE:
        with st.expander("예비 소견 수정 (최종 판독 시작 전까지)"):
            # 경고는 처음 저장할 때 이미 보여 줬다. 접힌 칸도 Streamlit이 실행하므로 여기서는 AI를 다시 돌리지 않고
            # 저장된 결과만 보여 준다 (서버에서 한 장 11초, PR #49 리뷰). 수정 저장해도 AI 기록은 그대로 남는다.
            st.caption(f"AI 보조 확인(처음 저장 때): {AIC.ai_check_text((prelim or {}).get('ai_check'))}")
            new_prelim = reading_input("read_prelim_edit", prelim)
            memo = st.text_input("메모", value=(prelim or {}).get("memo", ""), key="read_prelim_edit_memo")
            if st.button("수정 저장", key="read_prelim_edit_submit"):
                run_action(A.save_prelim, case_id, state, new_prelim, memo, success="예비 소견을 수정했습니다.")

    st.divider()
    st.markdown("**최종 판독 (판독의)**")
    st.write(reading_text(final))
    if final and final.get("memo"):
        st.caption(f"메모: {final['memo']}")

    if role == "radiologist" and state == S.PRELIM_DONE:
        if S.can_transition(case, S.FINAL_IN_PROGRESS, user, check_inputs=False):
            if st.button("판독 시작", type="primary", key="read_final_start"):
                run_action(A.start_final, case_id, success="최종 판독을 시작했습니다.")
        else:
            st.caption(S.check_transition(case, S.FINAL_IN_PROGRESS, user, check_inputs=False))
    elif role == "radiologist" and state == S.FINAL_IN_PROGRESS:
        if S.can_transition(case, S.FINAL_DONE, user, check_inputs=False):
            new_final = reading_input("read_final", final)
            memo = st.text_input("메모 (선택)", key="read_final_memo")
            if st.button("최종 판독 완료", type="primary", key="read_final_submit"):
                run_action(A.save_final, case_id, new_final, memo, success=judged_message)
        else:
            st.caption(S.check_transition(case, S.FINAL_DONE, user, check_inputs=False))
    elif role == "radiologist" and state in S.REJUDGE_STATES and S.check_final_edit(case, user) is None:
        with st.expander("최종 판독 수정 (다시 판정)"):
            st.caption("이전 값은 수정 이력에 남습니다. 새 불일치가 생기거나 좌우처럼 크게 바뀌면 케이스가 다시 열립니다.")
            new_final = reading_input("read_final_edit", final)
            memo = st.text_input("수정 사유", key="read_final_edit_memo")
            if st.button("수정 저장", key="read_final_edit_submit"):
                run_action(A.update_final, case_id, state, new_final, memo or None,
                           success=judged_message)

# ----- 판정 결과와 후속 조치 -----
disc = top_disc   # 위쪽 요약에서 읽은 판정을 그대로 쓴다 (판정은 judged일 때만 보여 줌, PR #60 리뷰)
if final and state in S.REJUDGE_STATES:
    st.divider()
    st.markdown("**판정 결과**")
    if disc is None:
        st.markdown(badge(None), unsafe_allow_html=True)
    else:
        # 다른 항목의 방향까지 글로 (예: "좌우: 예비가 더 넓게 봄 (경미)") — 검증 실험 후 개선, PR #62 리뷰
        st.markdown(badge(disc["grade"]) + "&nbsp; " + " · ".join(explain_differences(disc["prelim"], disc["final"])),
                    unsafe_allow_html=True)
        st.table([
            {"구분": "예비 소견", "소견": reading_text(disc["prelim"])},
            {"구분": "최종 판독", "소견": reading_text(disc["final"])},
        ])

        if disc["grade"] == "major":
            due = case.get("callback_due_at") or disc.get("due_at")
            if state == S.NEEDS_CALLBACK and due and due < C.now_utc():
                st.error(f"재연락 기한이 지났습니다 (기한: {fmt_time(due)})")
            attempts = disc.get("callback_attempts", [])
            if attempts:
                st.caption("재연락 기록")
                st.table([{
                    "시각(한국)": fmt_time(a["at"]),
                    "결과": CALLBACK_LABELS.get(a["result"], a["result"]),
                    "기록한 사람": names.get(a["by_uid"], a["by_uid"]),
                    "메모": a.get("note") or "-",
                } for a in attempts])
            if role == "er" and state == S.NEEDS_CALLBACK:
                result = st.radio("재연락 결과", list(CALLBACK_LABELS), format_func=CALLBACK_LABELS.get,
                                  horizontal=True, key="disc_callback_result")
                note = st.text_input("재연락 메모", key="disc_callback_note")
                if st.button("재연락 기록", type="primary", key="disc_callback_submit"):
                    done = "재연락 완료로 처리했습니다." if result != "no_answer" else "부재로 기록했습니다. 다시 연락해 주세요."
                    run_action(A.save_callback, case_id, result, note, success=done)
        elif disc["grade"] == "minor":
            st.caption("경미 불일치는 재연락 대상이 아닙니다. 응급의가 확인 메모를 남기면 종료됩니다.")
            if disc.get("review_memo"):
                st.caption(f"확인 메모: {disc['review_memo']} ({names.get(disc.get('resolved_by'), '-')}, "
                           f"{fmt_time(disc.get('resolved_at'))})")
            if role == "er" and state == S.NEEDS_REVIEW:
                memo = st.text_area("확인 메모", key="disc_review_memo", placeholder="예: 크기 차이 확인, 추가 조치 불필요")
                if st.button("확인 완료", type="primary", key="disc_review_submit"):
                    run_action(A.save_review_memo, case_id, memo, success="확인 메모를 남기고 종료했습니다.")

# ----- 이력 -----
with st.expander("소견 수정 이력"):
    shown = False
    for label, doc in (("예비 소견", prelim), ("최종 판독", final)):
        for rev in (doc or {}).get("revisions", []):
            shown = True
            st.write(f"{label} · {fmt_time(rev['at'])}에 {names.get(rev['by_uid'], rev['by_uid'])}가 쓴 "
                     f"이전 버전: {reading_text(rev)}" + (f" (메모: {rev['memo']})" if rev.get("memo") else ""))
    if not shown:
        st.caption("수정 이력이 없습니다.")
with st.expander("상태 변경 이력"):
    for h in C.get_history(db, case_id):
        frm = S.STATE_LABELS.get(h["from_state"], "-") if h["from_state"] else "-"
        by = "시스템" if h["by_uid"] is None else names.get(h["by_uid"], h["by_uid"])
        st.write(f"{fmt_time(h['at'])} · {frm} → {S.STATE_LABELS.get(h['to_state'], h['to_state'])} · {by} · {h['reason']}")

# ----- 케이스 요약 리포트 (안내문 2쪽: 검토 메모와 요약 리포트) -----
st.divider()
st.markdown("**케이스 요약 리포트**")
st.caption("저장된 소견·판정·재연락·처리 이력·상태 이력으로 그때그때 만듭니다. 기록이 바뀌면 리포트도 바로 바뀝니다.")
# 화면을 다시 그릴 때마다 만들면 DB를 매번 더 읽으므로, 버튼을 누른 케이스만 만든다 (PR #36 리뷰)
report_key = f"read_report_{case_id}"
if st.button("리포트 만들기", key=f"read_report_make_{case_id}"):
    st.session_state[report_key] = True
if st.session_state.get(report_key):
    try:
        report = R.load_case_report(db, case_id)
    except ACTION_ERRORS as exc:
        st.error(f"리포트를 만들지 못했습니다: {exc}")
    else:
        markdown = R.report_markdown(report)
        with st.expander("리포트 보기", expanded=True):
            st.markdown(markdown)
        st.download_button("리포트 내려받기 (.md)", markdown.encode("utf-8"),
                           file_name=f"{case_id}_요약리포트.md", mime="text/markdown",
                           key=f"read_report_dl_{case_id}")
