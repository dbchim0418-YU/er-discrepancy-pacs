"""관리자: 판독의 배정, 불일치·재연락 현황, 기한 초과, 종료 확인. 주인: 예찬

업무 동작은 workflow/actions.py, 배정은 core/cases.assign_radiologist(채민).
세션 키 접두어: admin_
"""
import pandas as pd
import streamlit as st

from core import cases as C
from core.auth import require_login, require_role
from core.db import get_db
from core.ui import GRADE_LABELS, LIME, RED, grade_cell_style, overdue_cell_style
from workflow import actions as A
from workflow import state as S
from workflow.discrepancy import CALLBACK_RESULT_LABELS, callback_progress

GRADE_TEXT = {"major": "중대", "minor": "경미"}
ACTION_ERRORS = (C.ConflictError, C.TransitionError, C.NotFoundError, PermissionError, ValueError)

user = require_login()
st.title("관리자")

try:
    require_role("admin", user=user)
except PermissionError as exc:
    st.error(str(exc))
    st.stop()

db = get_db()
if db is None:
    st.warning("Firestore가 연결되지 않았습니다. `.streamlit/secrets.toml`의 [firebase] 설정을 확인하세요.")
    st.stop()


def fmt_time(value) -> str:
    v = C.to_kst(value)
    return v.strftime("%Y-%m-%d %H:%M") if v else "-"


def done(message: str) -> None:
    st.session_state["admin_flash"] = message
    st.rerun()


message = st.session_state.pop("admin_flash", None)
if message:
    st.success(message)

now = C.now_utc()
cases = C.list_cases(db)
names = C.user_names(db)
counts = A.discrepancy_counts(cases, now)

m1, m2, m3, m4 = st.columns(4)
m1.metric("담당 미배정", sum(1 for c in cases if c.get("state") in C.ASSIGN_STATES and not c.get("assigned_radiologist_uid")))
m2.metric("재연락 필요", counts["needs_callback"])
m3.metric("재연락 기한 초과", counts["overdue"])
m4.metric("종료 확인 대기", counts["callback_done"])
if counts["overdue"]:
    st.error(f"재연락 기한(판정 후 24시간)이 지난 케이스가 {counts['overdue']}건 있습니다.")

tab_assign, tab_callback, tab_stuck = st.tabs(["판독의 배정", "불일치·재연락 현황", "판정 반영 확인"])

# ----- 판독의 배정 -----
with tab_assign:
    targets = [c for c in cases if c.get("state") in C.ASSIGN_STATES]
    st.caption("판독 시작 전(접수·예비 판독 완료) 케이스만 배정·변경할 수 있습니다.")
    if not targets:
        st.info("배정할 케이스가 없습니다.")
    else:
        st.dataframe([{
            "케이스": c["case_id"],
            "환자": c["patient_id"],
            "상태": S.STATE_LABELS.get(c["state"], c["state"]),
            "담당 판독의": names.get(c.get("assigned_radiologist_uid"), "미배정"),
            "등록(한국)": fmt_time(c.get("created_at")),
        } for c in targets], hide_index=True, width="stretch")
        radiologists = C.list_radiologists(db)
        if not radiologists:
            st.warning("판독의 계정이 없습니다.")
        else:
            a1, a2, a3 = st.columns([2, 2, 1])
            case_id = a1.selectbox("케이스", [c["case_id"] for c in targets], key="admin_assign_case")
            rad_names = {r["uid"]: r["name"] for r in radiologists}
            rad_uid = a2.selectbox("판독의", list(rad_names), format_func=rad_names.get, key="admin_assign_rad")
            a3.write("")
            if a3.button("배정", type="primary", key="admin_assign_submit"):
                try:
                    C.assign_radiologist(db, user, case_id, rad_uid)
                except ACTION_ERRORS as exc:
                    st.error(str(exc))
                else:
                    done(f"{case_id}에 {rad_names[rad_uid]}를 배정했습니다.")

# ----- 불일치·재연락 현황 -----
with tab_callback:
    # 중대 = 빨강, 경미 = 라임 (홈 대조판·케이스 표와 같은 색, core/ui.py). 숫자와 왼쪽 띠에 색을 준다
    st.html(f"""<style>
.st-key-admin_m_major [data-testid="stMetricValue"] {{ color:{RED}; }}
.st-key-admin_m_minor [data-testid="stMetricValue"] {{ color:{LIME}; }}
.st-key-admin_m_major [data-testid="stMetric"] {{ box-shadow: inset 4px 0 0 {RED}; }}
.st-key-admin_m_minor [data-testid="stMetric"] {{ box-shadow: inset 4px 0 0 {LIME}; }}
</style>""")
    c1, c2, c3 = st.columns(3)
    with c1.container(key="admin_m_major"):
        st.metric("중대 불일치(누적)", counts["major"])
    with c2.container(key="admin_m_minor"):
        st.metric("경미 불일치(누적)", counts["minor"])
    c3.metric("확인 필요(경미 · 재연락 대상 아님)", counts["needs_review"])

    st.markdown("**재연락 필요** · 기한이 가까운 순")
    board = A.callback_board(cases, now)
    if board:
        # 홈 표와 같은 표시: 이모지 없이 "N시간 초과" 빨간 글자 (PR #31 리뷰, core/ui.py)
        df = pd.DataFrame([{
            "케이스": c["case_id"],
            "환자": c["patient_id"],
            "불일치": GRADE_LABELS.get(c.get("discrepancy_grade"), "-"),
            "재연락 기한(한국)": fmt_time(c.get("callback_due_at")),
            "남은 시간": C.callback_due_text(c, now)[0],
            # 검증 실험(12/4): 부재 기록이 있으면 '연락함'으로 착각 → 진행 상황을 글로 보여 준다
            "연락 진행": callback_progress(A.get_latest_discrepancy(db, c)),
        } for c in board])
        styled = df.style.map(grade_cell_style, subset=["불일치"]).map(overdue_cell_style, subset=["남은 시간"])
        st.dataframe(styled, hide_index=True, width="stretch")
    else:
        st.info("재연락이 필요한 케이스가 없습니다.")

    st.markdown("**재연락 완료 → 종료 확인**")
    finished = [c for c in cases if c.get("state") == S.CALLBACK_DONE]
    if finished:
        f1, f2 = st.columns([3, 1])
        close_id = f1.selectbox("케이스", [c["case_id"] for c in finished], key="admin_close_case")
        disc = A.get_latest_discrepancy(db, next(c for c in finished if c["case_id"] == close_id))
        if disc:
            last = (disc.get("callback_attempts") or [{}])[-1]
            f1.caption(f"재연락 결과: {CALLBACK_RESULT_LABELS.get(last.get('result'), '-')} · "
                       f"{names.get(last.get('by_uid'), '-')} · "
                       f"{fmt_time(last.get('at'))} · 메모: {last.get('note') or '-'}")
        f2.write("")
        if f2.button("종료 확인", type="primary", key="admin_close_submit"):
            try:
                A.close_case(db, user, close_id)
            except ACTION_ERRORS as exc:
                st.error(str(exc))
            else:
                done(f"{close_id}를 종료했습니다.")
    else:
        st.caption("종료 확인을 기다리는 케이스가 없습니다.")

# ----- 판정 반영이 멈춘 케이스 -----
with tab_stuck:
    st.caption("최종 판독은 완료됐지만 판정 반영(시스템 전환)이 중간에 멈춘 케이스입니다. 다시 반영하면 저장된 소견으로 다시 판정합니다.")
    stuck = [c for c in cases if c.get("state") == S.FINAL_DONE]
    if not stuck:
        st.info("멈춘 케이스가 없습니다.")
    for c in stuck:
        s1, s2 = st.columns([3, 1])
        s1.write(f"{c['case_id']} · {c['patient_id']} · 최종 판독 완료 {fmt_time(c.get('updated_at'))}")
        if s2.button("다시 반영", key=f"admin_rejudge_{c['case_id']}"):
            try:
                A.apply_pending_judgement(db, c["case_id"])
            except ACTION_ERRORS as exc:
                st.error(str(exc))
            else:
                done(f"{c['case_id']} 판정을 반영했습니다.")
