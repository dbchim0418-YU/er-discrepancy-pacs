"""앱 진입점: 페이지 설정과 역할별 메뉴. 주인: 채민

실행: streamlit run app.py

- 메뉴에 보이는 이름·아이콘은 여기서 정한다(파일 이름은 영어 그대로). 메뉴는 화면 위쪽 가로줄 알약 모양,
  로그인한 사람·로그아웃은 오른쪽 위 버튼(팝오버)에 둔다.
- 역할마다 보이는 메뉴가 다르다. 메뉴를 숨기는 것과 별개로,
  각 화면과 저장 함수의 require_role() 권한 검사는 그대로 유지한다.
"""
import streamlit as st
import streamlit.components.v1 as components

from core.auth import ROLES, get_current_user, logout

st.set_page_config(page_title="응급실 판독 불일치 관리 PACS", page_icon="assets/favicon.svg", layout="wide")

home = st.Page("pages/0_Home.py", title="홈", icon=":material/dashboard:", default=True)
cases = st.Page("pages/1_Cases.py", title="케이스", icon=":material/folder_open:")
imaging = st.Page("pages/2_Imaging.py", title="영상처리", icon=":material/tune:")
reading = st.Page("pages/3_Reading.py", title="판독", icon=":material/compare_arrows:")
admin = st.Page("pages/4_Admin.py", title="관리자", icon=":material/admin_panel_settings:")

# 역할별 메뉴 (개발 규칙 3번 권한표 기준). 로그인 전에는 홈(로그인 화면)만 보인다.
MENU_BY_ROLE = {
    "er": [home, cases, imaging, reading],
    "radiologist": [home, cases, imaging, reading],
    "admin": [home, cases, imaging, reading, admin],
}

user = get_current_user()
menu = MENU_BY_ROLE.get(user["role"], [home]) if user else [home]
nav = st.navigation(menu, position="top" if user else "hidden")

# 공통 화면 스타일 (12/10 개편, 주연 참고 이미지 "ORION"): 밝은 바깥, 그 안에 큰 판 하나 = 위 세이지 띠 + 아래 검은 판.
# - 테마는 어두운 판 기준(config.toml base="dark"), 강조색 라임 #CDF545 하나, 빨강·주황은 불일치 상태 표시 전용
# - 주 버튼: 라임 알약, 보조 버튼: 검은 바탕 + 회색 테두리 알약. 글꼴: Pretendard (config.toml)
# - 선택자는 Streamlit이 붙이는 kind 속성·data-testid와 st.container(key=...)의 .st-key-<key> 클래스만 쓴다
BASE_CSS = """<style>
.stApp { background: #FAFAFC; }
button[kind="primary"], button[kind="primaryFormSubmit"] { background: #CDF545; color: #0D0D0D; border: none; }
button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover { background: #FFFFFF; color: #0D0D0D; }
button[kind="primary"] *, button[kind="primaryFormSubmit"] * { color: inherit; }
button[kind="secondary"], button[kind="secondaryFormSubmit"] { background: transparent; color: #E8E8E8; border: 1px solid #3A3A3A; }
button[kind="secondary"]:hover, button[kind="secondaryFormSubmit"]:hover { border-color: #CDF545; color: #CDF545; }
</style>"""

# 로그인 후: 위쪽 메뉴를 흰 알약 묶음으로, 지금 화면은 검은 알약 + 라임 점. 로그인한 사람 버튼은 오른쪽 끝
# 화면마다: 제목(st.title)과 바로 밑 안내문(caption)은 판 위쪽을 꽉 채우는 세이지 띠, 나머지는 검은 판.
#   탭은 알약(지금 탭 라임), 숫자(st.metric)·표는 어두운 카드. 홈은 자기 판(pages/0_Home.py)을 따로 그린다
APP_CSS = """<style>
header[data-testid="stHeader"] { background: #FAFAFC; height: 4.4rem; }
.stMainBlockContainer { flex-shrink: 0; background: #0D0D0D; border-radius: 28px 28px 0 0; margin-top: 4.6rem; margin-bottom: 0;
  min-height: calc(100dvh - 4.6rem); padding: 2.2rem 2.4rem 2.6rem !important; overflow: clip; }
  /* 모든 화면: 검은 큰 판. 내용이 짧아도 창 아래 끝까지 검게 (아래 흰 여백 없음).
     overflow는 hidden이 아니라 clip: hidden이면 팝업이 열릴 때 브라우저가 판을 옆으로 밀어버린다 */
header[data-testid="stHeader"] nav, header[data-testid="stHeader"] [data-testid="stTopNavLinkContainer"] { gap: 2px; }
a[data-testid="stTopNavLink"] { border-radius: 999px; padding: .5rem 1.1rem; background: #FFFFFF; border: 1px solid #E2E2E2; }
a[data-testid="stTopNavLink"] * { color: #1A1A1A !important; font-weight: 500; }
a[data-testid="stTopNavLink"]:hover { border-color: #0D0D0D; }
a[data-testid="stTopNavLink"][aria-current="page"] { background: #0D0D0D; border-color: #0D0D0D; }
a[data-testid="stTopNavLink"][aria-current="page"] * { color: #FFFFFF !important; }
a[data-testid="stTopNavLink"][aria-current="page"]::after { content: ""; width: 6px; height: 6px; border-radius: 50%;
  background: #CDF545; margin-left: 8px; }   /* 지금 화면: 검은 알약 + 라임 점 (홈 강조색과 같게) */
/* 제목 띠: 판 위쪽 끝까지 꽉 (판 안쪽 여백만큼 밖으로) */
.stElementContainer:has(h1) { background: radial-gradient(110% 160% at 60% 20%, #B3BAB1 0%, #8C9489 52%, #6A7268 100%);
  margin: -3.2rem -2.4rem .6rem; width: calc(100% + 4.8rem) !important; max-width: none !important; padding: 44px 2.4rem 34px; }
.stElementContainer:has(h1):has(+ .stElementContainer [data-testid="stCaptionContainer"]) { padding-bottom: 70px; }
.stElementContainer:has(h1) h1 { color: #FFFFFF; font-weight: 600; font-size: 2rem; letter-spacing: -.02em; padding: 0; }
.stElementContainer:has(h1) + .stElementContainer:has([data-testid="stCaptionContainer"]) { margin-top: -78px;
  padding: 0 0 34px; position: relative; z-index: 1; }
.stElementContainer:has(h1) + .stElementContainer [data-testid="stCaptionContainer"] { color: rgba(255,255,255,.85); }
[role="tablist"] { gap: 6px; border: none; }
[role="tablist"]::before, [role="tablist"]::after, [data-testid="stTab"]::before, [data-testid="stTab"]::after { display: none !important; }
[data-testid="stTab"] { border-radius: 999px; border: 1px solid #3A3A3A; background: transparent; padding: .45rem 1.1rem; }
[data-testid="stTab"] p { font-weight: 500; color: #E8E8E8; }
[data-testid="stTab"][aria-selected="true"] { background: #CDF545; border-color: #CDF545; }
[data-testid="stTab"][aria-selected="true"] p { color: #0D0D0D; }
div[data-testid="stMetric"] { background: #161616; border: 1px solid #2A2A2A; border-radius: 20px; padding: 14px 18px; }
div[data-testid="stMetricValue"] { font-size: 1.7rem; font-weight: 400; letter-spacing: -.02em; }
div[data-testid="stDataFrame"] { background: #161616; border: 1px solid #2A2A2A; border-radius: 18px; padding: 6px; }
/* 뉴모피즘 (12/10, 주연): 카드가 검은 판에서 살짝 솟은 느낌 = 같은 색 바탕 + 왼쪽 위 밝은 그림자, 오른쪽 아래 어두운 그림자.
   입력칸은 반대로 눌린(안쪽 그림자) 느낌, 고른 탭·누른 버튼도 눌린 느낌. 글자 대비는 그대로 둔다 */
div[data-testid="stMetric"], div[data-testid="stDataFrame"] { background: #121212; border-color: rgba(255,255,255,.04);
  box-shadow: 9px 9px 20px #030303, -7px -7px 18px #1E1E1E; }
[data-testid="stTab"], button[kind="secondary"], button[kind="secondaryFormSubmit"] { background: #121212;
  border-color: rgba(255,255,255,.05); box-shadow: 5px 5px 12px #030303, -4px -4px 10px #1F1F1F; transition: box-shadow .15s ease; }
button[kind="secondary"]:active, button[kind="secondaryFormSubmit"]:active {
  box-shadow: inset 4px 4px 9px #030303, inset -3px -3px 8px #1F1F1F; }
[data-testid="stTab"][aria-selected="true"] { box-shadow: inset 3px 3px 7px #9DBE2E, inset -3px -3px 7px #F0FF7A; }
button[kind="primary"], button[kind="primaryFormSubmit"] { box-shadow: 5px 5px 12px #030303, -4px -4px 10px #1F1F1F; }
.stMainBlockContainer [data-baseweb="input"], .stMainBlockContainer [data-baseweb="select"] > div,
.stMainBlockContainer [data-baseweb="textarea"] { background: #101010; border-color: rgba(255,255,255,.04);
  box-shadow: inset 4px 4px 9px #030303, inset -3px -3px 8px #1C1C1C; }
.stMainBlockContainer [data-baseweb="input"] input, .stMainBlockContainer [data-baseweb="textarea"] textarea { background: transparent; }
/* 회색 글씨 조금 밝게 (12/11 채민 의견): 검은 판 위 안내문(caption)은 기본 투명도 .6이라 흐려서 .78로,
   판독 화면의 "최종 판독 전"·"불일치 없음"(#5F6670, 밝은 화면용 회색)은 검은 판에서 안 보여서 밝은 회색으로 */
.stMainBlockContainer [data-testid="stCaptionContainer"] { opacity: .78; }
.stMainBlockContainer span[style*="#5F6670" i], .stMainBlockContainer span[style*="rgb(95, 102, 112)"] { color: #A3A9B1 !important; }
/* 좁은 창(휴대폰·좁은 브라우저): 위 메뉴 알약이 숨으면 ☰ 버튼으로 왼쪽 메뉴를 연다 (12/11 주연)
   Streamlit이 좁을 때 위 메뉴를 왼쪽 사이드바로 옮기는데, 여는 버튼이 흐린 »라 안 보여서 검은 동그라미 ☰로 바꾼다 */
[data-testid="stExpandSidebarButton"] { width: 40px; height: 40px; border-radius: 50%; background: #0D0D0D; }
[data-testid="stExpandSidebarButton"] > * { display: none; }
[data-testid="stExpandSidebarButton"]::before { content: "menu"; font-family: "Material Symbols Rounded"; font-size: 22px;
  color: #FFFFFF; line-height: 1; }
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"] * { color: #F2F2F2; }
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-current="page"] { background: #CDF545; }
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-current="page"] * { color: #0D0D0D; }
[data-testid="stSidebar"] [data-testid="stSidebarLogo"], [data-testid="stSidebar"] [data-testid="stLogo"] { filter: invert(1); }
.stApp:has([data-testid="stSidebar"][data-collapsed="false"]) .st-key-app_user_bar { display: none; }
@media (max-width: 640px) {
  [data-testid="stExpandSidebarButton"] { position: fixed; right: 1rem; top: .9rem; z-index: 999992; }
  .st-key-app_user_bar { right: 4.1rem !important; }
  .st-key-app_user_bar button { max-width: 46vw; }
  .st-key-app_user_bar button p { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .stMainBlockContainer { padding: 1.6rem 1.1rem 2rem !important; border-radius: 22px 22px 0 0; }
  .stElementContainer:has(h1) { margin: -2.6rem -1.1rem .6rem; width: calc(100% + 2.2rem) !important; padding: 36px 1.1rem 28px; }
  .stElementContainer:has(h1):has(+ .stElementContainer [data-testid="stCaptionContainer"]) { padding-bottom: 76px; }
  .stElementContainer:has(h1) h1 { font-size: 1.6rem; }
  .stElementContainer:has(h1) + .stElementContainer:has([data-testid="stCaptionContainer"]) { margin-top: -84px; }
  [role="tablist"] { flex-wrap: wrap; }
  [data-testid="stMetricValue"] { font-size: 1.5rem; }
}
.st-key-app_fx { display: none; }
.st-key-app_user_bar { position: fixed; top: 0.9rem; right: 1.5rem; width: auto !important; z-index: 999991; }
.st-key-app_user_bar button { background: #FFFFFF; color: #1A1A1A; border: none; box-shadow: none; border-radius: 999px; font-weight: 600;
  padding: .5rem 1rem; }
.st-key-app_user_bar button * { color: #1A1A1A; }
</style>"""

# 메뉴를 누르면 큰 판이 바로 스켈레톤(회색 띠 + 빈 카드가 반짝이는 자리 표시)으로 바뀌고,
# 새 화면이 다 그려지면 스켈레톤이 빠지면서 새 화면이 스르륵 나타난다. (옆으로 미는 슬라이드는 끊겨 보여서 뺐다)
# st.html은 스크립트를 지우므로 높이 0짜리 components.html에서 바깥 화면(window.parent)에 한 번만 붙인다.
# 스켈레톤은 Streamlit이 관리하는 칸 안이 아니라 body에 따로 띄워서, 화면 그리기와 부딪치지 않게 한다.
# 움직임 줄이기(prefers-reduced-motion)를 켠 사람에게는 반짝임·페이드 없이 바로 바뀐다.
PAGE_FX_JS = """<script>
(() => {
  const P = window.parent, D = P.document;
  if (P.__erFx) return;
  P.__erFx = true;
  const css = D.createElement("style");
  css.textContent = `
    .stMainBlockContainer { transition: opacity .22s ease; }
    .stMainBlockContainer.er-hide { opacity: 0; transition: opacity .1s ease; }
    #er-skel { position: fixed; z-index: 999990; border-radius: 28px; overflow: hidden; background: #0D0D0D;
      opacity: 0; pointer-events: none; transition: opacity .18s ease; }
    #er-skel.on { opacity: 1; transition: opacity .08s ease; }
    #er-skel .b { height: 150px; box-sizing: border-box; padding: 46px 2.4rem 0;
      background: radial-gradient(110% 160% at 60% 20%, #B3BAB1 0%, #8C9489 52%, #6A7268 100%); }
    #er-skel .r { display: flex; gap: 16px; padding: 24px 2.4rem 0; }
    #er-skel i { display: block; position: relative; overflow: hidden; }
    #er-skel .b i { border-radius: 10px; background: rgba(255,255,255,.26); }
    #er-skel .r i { flex: 1; height: 84px; border-radius: 20px; background: #1A1A1A; }
    #er-skel .r i.w { height: 360px; }
    #er-skel i::after { content: ""; position: absolute; inset: 0; transform: translateX(-100%);
      background: linear-gradient(100deg, transparent 20%, rgba(255,255,255,.10) 50%, transparent 80%);
      animation: erShim 1s ease-in-out infinite; }
    @keyframes erShim { to { transform: translateX(100%); } }
    @media (prefers-reduced-motion: reduce) {
      .stMainBlockContainer, .stMainBlockContainer.er-hide, #er-skel { transition: none; }
      #er-skel i::after { animation: none; display: none; } }`;
  D.head.appendChild(css);
  const skel = D.createElement("div");
  skel.id = "er-skel";
  skel.setAttribute("aria-hidden", "true");
  skel.innerHTML = '<div class="b"><i style="width:170px;height:30px"></i><i style="width:320px;height:11px;margin-top:16px"></i></div>'
    + '<div class="r"><i></i><i></i><i></i><i></i></div><div class="r"><i class="w"></i><i class="w" style="flex:.6"></i></div>';
  D.body.appendChild(skel);
  const box = () => D.querySelector(".stMainBlockContainer");
  const running = () => D.querySelector(".stApp")?.getAttribute("data-test-script-state") === "running";
  const cover = (m) => {   // 큰 판 자리에 스켈레톤을 겹친다
    const r = m.getBoundingClientRect();
    Object.assign(skel.style, { top: r.top + "px", left: r.left + "px", width: r.width + "px",
      height: Math.max(320, P.innerHeight - r.top - 24) + "px" });
    skel.classList.add("on");
  };
  let last = P.location.pathname, wait = 0;
  const swap = () => {
    const m = box();
    if (!m) return;
    m.classList.add("er-hide");
    cover(m);
    P.clearInterval(wait);
    const t0 = Date.now();
    let idle = 0;
    wait = P.setInterval(() => {
      idle = running() ? 0 : idle + 1;
      if (Date.now() - t0 < 140 || (idle < 2 && Date.now() - t0 < 6000)) return;   // 다 그린 뒤 ~60ms 더 기다림
      P.clearInterval(wait);
      (box() || m).classList.remove("er-hide");
      skel.classList.remove("on");
    }, 30);
  };
  // 메뉴를 누르는 순간 바로 시작 (주소는 새 화면이 그려진 뒤에야 바뀌어서 그걸 기다리면 늦다)
  D.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest('a[data-testid="stTopNavLink"]');
    if (a && new URL(a.href).pathname !== P.location.pathname) { last = new URL(a.href).pathname; swap(); }
  }, true);
  // 메뉴 말고 버튼(switch_page)으로 화면이 바뀐 경우
  P.setInterval(() => {
    const now = P.location.pathname;
    if (now === last) return;
    last = now;
    swap();
  }, 30);
})();
</script>"""

st.html(BASE_CSS)
if user:
    st.logo("assets/logo.svg", size="large")
    st.html(APP_CSS)
    with st.container(key="app_fx"):   # 화면에 안 보이는 칸 (화면 전환 스크립트만)
        components.html(PAGE_FX_JS, height=0)
    with st.container(horizontal=True, horizontal_alignment="right", key="app_user_bar"):
        with st.popover(f"{user['name']} · {ROLES.get(user['role'], user['role'])}", icon=":material/account_circle:"):
            if st.button("로그아웃", key="auth_logout", icon=":material/logout:", width="stretch"):
                logout()
                st.rerun()

nav.run()
