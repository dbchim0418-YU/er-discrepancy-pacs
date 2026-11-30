"""홈: 로그인 화면과 로그인 후 대시보드. 주인: 채민

- 로그인 전: 서비스 소개(왼쪽) + 로그인 카드(오른쪽)
- 로그인 후: 인사·역할 표시, 역할별 '오늘의 할 일' 숫자, 바로가기 카드
세션 키 접두어: auth_, home_
"""
import streamlit as st

from core import cases as C
from core.auth import ROLES, auth_mode, get_current_user, login_fake, login_firebase, logout
from core.db import get_db

DISCLAIMER = "교육용 프로토타입 · 모의 케이스만 사용 · 실제 진단 목적이 아님"

# 바로가기: (파일, 아이콘, 제목, 설명, 보이는 역할)
SHORTCUTS = [
    ("pages/1_Cases.py", ":material/folder_open:", "케이스",
     "케이스 등록·검색, 영상 업로드와 보기", ("er", "radiologist", "admin")),
    ("pages/2_Imaging.py", ":material/image_search:", "영상처리",
     "흉막선 강조 보기(CLAHE·Unsharp·Sobel), ROI 분석", ("er", "radiologist", "admin")),
    ("pages/3_Reading.py", ":material/edit_note:", "판독",
     "예비·최종 소견 입력, 불일치 자동 판정", ("er", "radiologist", "admin")),
    ("pages/4_Admin.py", ":material/admin_panel_settings:", "관리자",
     "담당 판독의 배정, 재연락 현황", ("admin",)),
]

user = get_current_user()


def show_login() -> None:
    left, _, right = st.columns([1.15, 0.1, 1])

    with left:
        st.markdown("### :material/monitor_heart: ER Discrepancy PACS")
        st.title("응급실 판독 불일치 관리", anchor=False)
        st.markdown(
            "야간 응급실의 **예비 판독**과 영상의학과의 **최종 판독**을 비교해, "
            "놓친 소견을 자동으로 찾아 **환자 재연락**까지 추적합니다."
        )
        st.write("")
        for icon, title, desc in [
            (":material/contrast:", "흉막선 강조 보기", "CLAHE·Gaussian·Unsharp·Sobel로 작은 기흉을 잘 보이게"),
            (":material/compare_arrows:", "불일치 자동 판정", "유무·좌우·크기를 비교해 중대·경미로 분류"),
            (":material/phone_callback:", "재연락 추적", "중대 불일치는 24시간 기한으로 재연락 기록"),
        ]:
            with st.container(border=True):
                st.markdown(f"**{icon} {title}**  \n{desc}")
        st.caption(DISCLAIMER)

    with right:
        st.write("")
        with st.container(border=True):
            st.subheader("로그인", anchor=False)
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
                st.caption("테스트 계정은 팀 노션 또는 제출 정보를 확인하세요.")
            else:
                st.info("임시 로그인 모드입니다. 역할을 골라 들어가세요. (개발용)")
                with st.form("auth_fake_form", border=False):
                    role = st.selectbox("역할", list(ROLES), format_func=lambda r: f"{ROLES[r]} ({r})")
                    name = st.text_input("이름(선택)")
                    if st.form_submit_button("로그인", type="primary", width="stretch"):
                        login_fake(role, name)
                        st.rerun()


def show_dashboard() -> None:
    head, out = st.columns([5, 1])
    with head:
        st.title(f"안녕하세요, {user['name']} 님", anchor=False)
        st.markdown(f":material/badge: **{ROLES.get(user['role'], user['role'])}** 권한으로 로그인했습니다.")
    with out:
        st.write("")
        if st.button("로그아웃", key="auth_logout", icon=":material/logout:", width="stretch"):
            logout()
            st.rerun()

    st.subheader("오늘의 할 일", anchor=False)
    db = get_db()
    if db is None:
        st.info("Firestore가 연결되지 않아 할 일 숫자를 보여줄 수 없습니다. (secrets.toml 확인)")
    else:
        try:
            summary = C.home_summary(C.list_cases(db), user)
        except Exception as exc:  # 홈 화면은 DB 오류가 나도 바로가기는 보여준다
            st.warning(f"할 일을 불러오지 못했습니다: {exc}")
        else:
            for col, item in zip(st.columns(len(summary)), summary):
                with col:
                    alert = item.get("alert", False)
                    st.metric(item["label"], f"{item['value']}건", help=item["help"], border=True, icon=item.get("icon"),
                              delta="확인 필요" if alert else None, delta_color="inverse", delta_arrow="off")

    st.subheader("바로가기", anchor=False)
    visible = [s for s in SHORTCUTS if user["role"] in s[4]]
    for col, (path, icon, title, desc, _) in zip(st.columns(len(visible)), visible):
        with col, st.container(border=True, height=120):
            st.page_link(path, label=f"**{title}**", icon=icon)
            st.caption(desc)

    st.caption(DISCLAIMER)


if user is None:
    show_login()
else:
    show_dashboard()
