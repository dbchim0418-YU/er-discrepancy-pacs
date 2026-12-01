"""홈: 로그인 화면과 로그인 후 '작업 목록'. 주인: 채민

디자인: 주연 시안 (인사말·이모지·아이콘 카드 없이, 바로 일할 목록)
- 로그인 전: 가운데 로그인 칸 하나. 이 화면만 연한 회색 배경
- 로그인 후: 역할별 숫자 3개 + 처리할 케이스 표 (+ 응급의는 케이스 등록 버튼)
세션 키 접두어: auth_, home_
"""
import pandas as pd
import streamlit as st

from core import cases as C
from core.auth import ROLES, auth_mode, get_current_user, login_fake, login_firebase
from core.db import get_db
from core.ui import DISCLAIMER, GRADE_LABELS, MUTED, RED, grade_cell_style, overdue_cell_style

WEEKDAYS = "월화수목금토일"

# 로그인 화면만 배경을 연한 회색으로, 로그인 칸은 흰색으로.
# .stApp 과 st-key-<key>(st.container(key=...)) 클래스만 쓴다. 로그인하면 이 스타일은 사라진다.
LOGIN_CSS = """<style>
.stApp { background-color: #F4F5F7; }
.st-key-home_login_card { background-color: #FFFFFF; }
</style>"""

user = get_current_user()


def right_text(text: str) -> None:
    st.markdown(f"<div style='text-align:right'><small style='color:{MUTED}'>{text}</small></div>",
                unsafe_allow_html=True)


def show_login() -> None:
    st.html(LOGIN_CSS)
    top_l, top_r = st.columns(2)
    top_l.markdown("**ER·PACS**")
    with top_r:
        right_text("응급실 판독 불일치 관리")
    for _ in range(7):
        st.write("")

    _, mid, _ = st.columns([1.3, 1, 1.3])
    with mid, st.container(border=True, key="home_login_card"):
        st.subheader("로그인", anchor=False)
        st.caption("예비 판독과 최종 판독을 비교하고  \n재연락까지 기록합니다.")
        if auth_mode() == "firebase":
            with st.form("auth_login_form", border=False):
                email = st.text_input("이메일", placeholder="er1@test.com")
                password = st.text_input("비밀번호", type="password")
                if st.form_submit_button("로그인", type="primary", width="stretch"):
                    try:
                        login_firebase(email, password)
                        st.rerun()  # 역할에 맞는 메뉴로 다시 그리기
                    except Exception as exc:
                        st.error(str(exc))
            st.caption("테스트 계정은 제출 정보를 확인하세요.")
        else:
            st.caption("임시 로그인 모드입니다. 역할을 골라 들어가세요. (개발용)")
            with st.form("auth_fake_form", border=False):
                role = st.selectbox("역할", list(ROLES), format_func=lambda r: f"{ROLES[r]} ({r})")
                name = st.text_input("이름(선택)")
                if st.form_submit_button("로그인", type="primary", width="stretch"):
                    login_fake(role, name)
                    st.rerun()

    for _ in range(12):
        st.write("")
    foot_l, foot_r = st.columns(2)
    foot_l.caption(DISCLAIMER)
    with foot_r:
        right_text("초급프로젝트 PBL")


def stat_card(label: str, value: int, alert: bool) -> None:
    """숫자 카드. 기한이 지난 건이 있을 때만 빨간색 (시안: 색 = 확인할 것)."""
    with st.container(border=True):
        st.caption(label + (" · :red[확인 필요]" if alert else ""))
        color = RED if alert else "inherit"
        st.markdown(f"<span style='font-size:1.6rem;font-weight:700;color:{color}'>{value}</span> <small>건</small>",
                    unsafe_allow_html=True)


def case_table(rows: list[dict]) -> None:
    df = pd.DataFrame([{
        "케이스": r["case_id"],
        "환자": r["patient_id"],
        "내원": f"{C.to_kst(r['visit_at']):%m/%d %H:%M}" if r.get("visit_at") else "-",
        "상태": "● " + C.STATE_LABELS.get(r["state"], r["state"]),
        "불일치": GRADE_LABELS.get(r["grade"], "-"),
        "재연락 기한": r["due_text"],
    } for r in rows])
    styled = df.style.map(grade_cell_style, subset=["불일치"]).map(overdue_cell_style, subset=["재연락 기한"])
    st.dataframe(styled, hide_index=True, width="stretch")


def show_dashboard() -> None:
    now = C.now_utc()
    kst = C.to_kst(now)
    head, btn = st.columns([5, 1])
    with head:
        st.subheader("작업 목록", anchor=False)
        st.caption(f"{kst.month}월 {kst.day}일 ({WEEKDAYS[kst.weekday()]}) {kst:%H:%M} 기준")
    if user["role"] == "er":
        with btn, st.container(horizontal_alignment="right"):
            if st.button("케이스 등록", key="home_new_case", type="primary"):
                st.switch_page("pages/1_Cases.py")

    db = get_db()
    if db is None:
        st.info("Firestore가 연결되지 않아 작업 목록을 보여줄 수 없습니다. (secrets.toml 확인)")
        return
    try:
        cases = C.list_cases(db)
    except Exception as exc:  # DB 오류가 나도 메뉴는 쓸 수 있게 화면을 멈추지 않는다
        st.warning(f"작업 목록을 불러오지 못했습니다: {exc}")
        return

    for col, item in zip(st.columns(3), C.home_summary(cases, user, now)):
        with col:
            stat_card(item["label"], item["value"], item.get("alert", False))

    st.write("")
    rows = C.home_rows(cases, user, now)
    title, count = st.columns([3, 1])
    title.markdown("**처리할 케이스**")
    with count:
        right_text(f"최근 순 · {len(rows)}건")
    if rows:
        case_table(rows)
    else:
        st.caption("처리할 케이스가 없습니다.")


if user is None:
    show_login()
else:
    show_dashboard()
