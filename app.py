"""앱 진입점: 페이지 설정과 역할별 메뉴. 주인: 채민

실행: streamlit run app.py

- 메뉴에 보이는 이름은 여기서 정한다(파일 이름은 영어 그대로). 시안대로 메뉴 아이콘은 쓰지 않는다.
- 역할마다 보이는 메뉴가 다르다. 메뉴를 숨기는 것과 별개로,
  각 화면과 저장 함수의 require_role() 권한 검사는 그대로 유지한다.
"""
import streamlit as st

from core.auth import ROLES, get_current_user, logout

st.set_page_config(page_title="응급실 판독 불일치 관리 PACS", page_icon="assets/favicon.svg", layout="wide")

home = st.Page("pages/0_Home.py", title="홈", default=True)
cases = st.Page("pages/1_Cases.py", title="케이스")
imaging = st.Page("pages/2_Imaging.py", title="영상처리")
reading = st.Page("pages/3_Reading.py", title="판독")
admin = st.Page("pages/4_Admin.py", title="관리자")

# 역할별 메뉴 (개발 규칙 3번 권한표 기준). 로그인 전에는 홈(로그인 화면)만 보인다.
MENU_BY_ROLE = {
    "er": [home, cases, imaging, reading],
    "radiologist": [home, cases, imaging, reading],
    "admin": [home, cases, imaging, reading, admin],
}

user = get_current_user()
menu = MENU_BY_ROLE.get(user["role"], [home]) if user else [home]
nav = st.navigation(menu, position="sidebar" if user else "hidden")

if user:
    st.logo("assets/logo.svg", size="large")
    with st.sidebar:
        st.caption(f"**{user['name']}**  \n{ROLES.get(user['role'], user['role'])}")
        if st.button("로그아웃", key="auth_logout", type="tertiary"):
            logout()
            st.rerun()

nav.run()
