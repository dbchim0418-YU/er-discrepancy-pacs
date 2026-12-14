"""홈: 로그인 화면과 로그인 후 대시보드. 주인: 채민

디자인: 주연 (12/10 2차 개편, 참고 이미지 "ORION" 대시보드)
- 로그인 전: 가운데 로그인 카드 하나
- 로그인 후 (큰 판 하나, 강조색 라임 #CDF545 하나, 중대·기한 초과만 빨강):
  위 세이지 판  이번 주 판독 그래프, 가운데 가장 최근 AI 경고 X-ray(둥근 네모) + 알약 막대, 유리 카드(판독 현황 · AI 점수 · 이번 주)
  아래 검은 판  요일 알약, 처리할 케이스 카드(처리 단계 고리), 불일치 대조판(예비 → 최종)
  맨 아래      전체 처리할 케이스 표(펼치기)
- 계산은 core/dashboard.py (테스트: tests/test_dashboard.py)
- 꾸밈 CSS는 st.container(key=...)가 만드는 .st-key-<key> 클래스만 쓴다
세션 키 접두어: auth_, home_
"""
import base64
import html

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from core import cases as C
from core import dashboard as D
from core.auth import ROLES, auth_mode, get_current_user, login_fake, login_firebase
from core.db import get_db
from core.image_io import load_image
from core.storage import read_file
from core.ui import DISCLAIMER, GRADE_LABELS, MUTED, RED, grade_cell_style, overdue_cell_style

WEEKDAYS = "월화수목금토일"

# 로그인 칸: 흰 카드. 바탕은 app.py 공통 CSS (연회색)
# st-key-<key>(st.container(key=...)) 클래스만 쓴다. 로그인하면 이 스타일은 사라진다.
LOGIN_CSS = """<style>
.st-key-home_login_card { background: #FFFFFF; border: 1px solid #E2E2E2 !important; border-radius: 20px; padding: 32px 32px 24px; }
.st-key-home_login_card h3 { font-weight: 600; font-size: 1.8rem; letter-spacing: -.02em; }
/* 테마가 어두운 판 기준(config.toml)이라, 밝은 로그인 화면은 글자색만 진하게 되돌린다. 입력칸은 검은 칸 그대로 */
.stApp h3, .stApp label, .stApp label p { color: #1A1A1A; }
.stApp [data-testid="stCaptionContainer"], .stApp [data-testid="stCaptionContainer"] p { color: #707070; }
</style>"""

user = get_current_user()


def right_text(text: str, color: str = MUTED) -> None:
    st.markdown(f"<div style='text-align:right'><small style='color:{color}'>{text}</small></div>",
                unsafe_allow_html=True)


def show_login() -> None:
    st.html(LOGIN_CSS)
    top = st.container(key="home_login_top")
    top_l, top_r = top.columns(2)
    top_l.image("assets/logo.svg", width=180)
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
                email = st.text_input("이메일", placeholder="name@example.com")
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
    foot = st.container(key="home_login_foot")
    foot_l, foot_r = foot.columns(2)
    foot_l.caption(DISCLAIMER)
    with foot_r:
        right_text("초급프로젝트 PBL")


# ======================================================================
# 대시보드 (로그인 후)
# ======================================================================
# 디자인 (12/10 2차 개편, 주연 참고 이미지 "ORION" 대시보드):
#   위 세이지 회색 판: 가운데 가장 최근 AI 경고 X-ray(둥근 모서리 네모),
#     위 가운데 알약 막대(흉막선 강조 · 판독 열기), 반투명 유리 카드(판독 현황 · AI 기흉 점수 · 이번 주 불일치),
#     왼쪽 아래 어두운 유리 카드(이번 주 판독: 빗금 띠 그래프)
#   아래 검은 판: 요일 알약 + 케이스 수, 처리할 케이스 카드(진행 단계 고리), 불일치 대조판(예비 → 최종)
#   강조색은 라임 #CDF545 하나, 중대·기한 초과만 빨강

# 검은 판 위 보조 글자색. core.ui MUTED(#5B6168)는 흰 바탕용이라 여기선 흐려서 따로 둔다
SUB_DARK = "#A1A1AA"

DASH_CSS = """<style>
.mi { font-family:'Material Symbols Rounded'; font-weight:normal; font-style:normal; font-size:20px; line-height:1;
  letter-spacing:normal; text-transform:none; display:inline-block; white-space:nowrap; -webkit-font-feature-settings:'liga'; }
/* 큰 판 하나 = 위 세이지 판 + 아래 검은 판. 앱 공통 검은 판(app.py)을 여백 없이 꽉 채운다 */
.stMainBlockContainer { padding:0 0 2.2rem !important; }
.st-key-home_fx { display:none; }
.st-key-home_panel { overflow:clip; gap:0 !important; background:#0D0D0D; margin-top:-1rem; }
.stMainBlockContainer [data-testid="stExpander"] { margin:0 28px; width:calc(100% - 56px) !important; }
.st-key-home_top { background:radial-gradient(110% 95% at 52% 42%, #B3BAB1 0%, #8C9489 52%, #6A7268 100%);
  padding:22px 28px 28px; }
.st-key-home_dark { background:#0D0D0D; padding:22px 28px 30px; gap:14px !important; }
.hello { color:#FFFFFF; font-size:.9rem; padding-top:8px; display:flex; justify-content:space-between; align-items:center; gap:12px; }
.hello > span { opacity:.9; }
.hello .edu { font-size:.72rem; border:1px solid rgba(255,255,255,.45); border-radius:999px; padding:4px 12px; white-space:nowrap; }
.hello b { font-weight:600; }
/* 유리 카드 */
.gl { background:rgba(255,255,255,.17); border:1px solid rgba(255,255,255,.30); border-radius:22px; padding:16px 18px;
  color:#FFFFFF; backdrop-filter:blur(14px); -webkit-backdrop-filter:blur(14px); }
.gl.dk { background:rgba(38,42,37,.62); border-color:rgba(255,255,255,.10); }
.gl .h { font-size:.98rem; font-weight:500; display:flex; justify-content:space-between; align-items:center; }
.gl .h small { font-size:.7rem; opacity:.75; font-weight:400; }
.gl .num { font-size:2rem; font-weight:400; letter-spacing:-.02em; }
.gl .num sup { font-size:.62rem; margin-left:2px; opacity:.85; vertical-align:top; position:relative; top:.5em; }
.gl .cap { font-size:.68rem; opacity:.75; }
.gl3 { display:grid; grid-template-columns:repeat(3,1fr); gap:6px; margin:14px 0 12px; }
.gl3 div { display:flex; flex-direction:column; align-items:center; text-align:center; }   /* 숫자와 아래 글자 가운데 맞춤 */
.gl3 .num { position:relative; line-height:1.2; }
.gl3 .num sup { position:absolute; left:100%; top:.25em; margin-left:3px; }   /* '건'이 숫자 가운데 맞춤을 밀지 않게 */
.gl3 .cap { margin-top:2px; }
/* 판독 현황 카드 (안에 누를 수 있는 칸이 있어서 st.container로 만든 유리 카드) */
.st-key-home_status { background:rgba(255,255,255,.17); border:1px solid rgba(255,255,255,.30); border-radius:22px;
  padding:16px 18px; color:#FFFFFF; backdrop-filter:blur(14px); -webkit-backdrop-filter:blur(14px); margin-top:58px; gap:0 !important;
  box-shadow:10px 10px 24px rgba(58,64,56,.45), -8px -8px 22px rgba(214,220,210,.30); }
.st-key-home_status .gl3 { color:#FFFFFF; }
.st-key-home_status .h { font-size:.98rem; font-weight:500; display:flex; justify-content:space-between; align-items:center; }
.st-key-home_status .h small { font-size:.7rem; opacity:.75; font-weight:400; }
.st-key-home_status .num { font-size:2rem; font-weight:400; letter-spacing:-.02em; }
.st-key-home_status .num sup { font-size:.62rem; opacity:.85; }
.st-key-home_status .cap { font-size:.68rem; opacity:.75; }
/* 아래 비율 알약: 칸마다 누르면 그 케이스 목록이 뜬다 (st.popover) */
.st-key-home_seg { background:rgba(255,255,255,.92); border-radius:999px; padding:3px; gap:4px !important;
  flex-wrap:nowrap !important; }
.st-key-home_seg > div { min-width:0; }
.st-key-home_seg button { height:28px; min-height:28px; width:100%; border:none !important; border-radius:999px !important;
  background:transparent !important; color:#1A1A1A !important; box-shadow:none !important; font-size:.72rem; padding:0 8px; }
.st-key-home_seg button:hover { background:rgba(13,13,13,.08) !important; }
.st-key-home_seg button * { color:inherit !important; font-size:.72rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.st-key-home_seg button [data-testid="stIconMaterial"] { display:none; }   /* 좁은 칸이라 펼침 화살표는 숨김 */
.gl2 { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:12px; }
.track { position:relative; height:16px; border-radius:999px; margin-top:12px;
  background:repeating-linear-gradient(90deg, rgba(255,255,255,.55) 0 1px, transparent 1px 4px); }
.track b { position:absolute; left:0; top:0; bottom:0; border-radius:999px; background:#FFFFFF; }
.track i { position:absolute; top:-3px; bottom:-3px; width:2px; background:#CDF545; border-radius:2px; }
/* 그래프 점·막대에 마우스를 올리면 뜨는 케이스 상자 */
.chart { position:relative; }
.chart .hv { position:absolute; top:0; bottom:14px; cursor:default; border-radius:10px; }
.chart .hv { cursor:pointer; }
.chart .hv:hover, .chart .hv:focus-visible { background:rgba(255,255,255,.07); outline:none; }
.tip { display:none; position:absolute; bottom:calc(100% + 6px); left:50%; transform:translateX(-50%); z-index:20;
  min-width:200px; max-width:260px; width:max-content; background:#0D0D0D; color:#FFFFFF; border-radius:14px; padding:10px 12px;
  font-style:normal; font-size:.7rem; line-height:1.45; text-align:left; box-shadow:0 10px 26px rgba(0,0,0,.35);
  pointer-events:none; white-space:normal; }
.chart .hv .tip { bottom:auto; top:8%; }
/* :focus가 아니라 :focus-visible — 마우스로 누르면 상자가 남지 않고, 키보드(Tab)로 갈 때만 보인다 */
.hv:hover .tip, .hv:focus-visible .tip, .tk span:hover .tip, .tk span:focus-visible .tip { display:block; }
.tip strong { display:block; font-weight:600; margin-bottom:6px; }
.tip ul { list-style:none; margin:0; padding:0; }
.tip li { display:flex; gap:8px; align-items:center; padding:2px 0; white-space:nowrap; }
/* 상자가 아래·옆 카드에 가려지지 않게 그래프 카드를 위로 */
.stElementContainer:has(.chart), .stElementContainer:has(.tk) { position:relative; z-index:6; }
.tip li i { margin-left:auto; font-style:normal; font-size:.62rem; padding:1px 8px; border-radius:999px; background:#2A2A2A; }
.tip li i.red { background:__RED__; } .tip li i.lime { background:#CDF545; color:#0D0D0D; }
.tip small { color:__SUB__; }
.tip small.go { display:block; margin-top:6px; color:#CDF545; }
.tk span { position:relative; cursor:default; border-radius:8px; }
.tk span { cursor:pointer; }
.tk span:hover, .tk span:focus-visible { background:rgba(255,255,255,.10); outline:none; }
.tk span .tip { bottom:calc(100% + 4px); }
.tk span:first-child .tip { left:0; transform:none; } .tk span:last-child .tip { left:auto; right:0; transform:none; }
.chart .hv:first-of-type .tip { left:0; transform:none; } .chart .hv:last-child .tip { left:auto; right:0; transform:none; }
.tk { display:flex; gap:6px; height:92px; margin-top:8px; }
.tk span { flex:1; display:grid; grid-template-rows:1fr 1fr; justify-items:center; row-gap:4px; }
.tk span i { width:4px; border-radius:2px; background:#FFFFFF; display:block; align-self:end; }
.tk span i.dn { align-self:start; }
.tk span i.dn { background:rgba(255,255,255,.4); }
.tk span.on i:first-child { background:#CDF545; }
/* 다음 처리 카드 */
/* 다음 처리 카드 (‹ › 버튼이 있어서 st.container로 만든 유리 카드) */
.st-key-home_next { background:rgba(255,255,255,.17); border:1px solid rgba(255,255,255,.30); border-radius:22px;
  padding:16px 18px; color:#FFFFFF; backdrop-filter:blur(14px); -webkit-backdrop-filter:blur(14px); margin-top:12px; gap:0 !important;
  box-shadow:10px 10px 24px rgba(58,64,56,.45), -8px -8px 22px rgba(214,220,210,.30); }
.st-key-home_next .h { font-size:.98rem; font-weight:500; display:flex; gap:10px; align-items:baseline; color:#FFFFFF; }
.st-key-home_next .h small { font-size:.7rem; opacity:.75; font-weight:400; }
.st-key-home_next .cap { font-size:.68rem; opacity:.75; color:#FFFFFF; }
.st-key-home_next_head { gap:4px !important; flex-wrap:nowrap !important; }
.st-key-home_next_head > div:first-child { flex:1 1 auto; }
.st-key-home_next_head button { width:30px; height:30px; min-height:30px; padding:0; border-radius:50% !important;
  background:rgba(255,255,255,.18) !important; border:1px solid rgba(255,255,255,.35) !important; color:#FFFFFF !important;
  box-shadow:none !important; }
.st-key-home_next_head button:hover:not(:disabled) { background:#CDF545 !important; color:#0D0D0D !important; border-color:#CDF545 !important; }
.st-key-home_next_head button * { color:inherit !important; }
.st-key-home_next_open button { background:transparent !important; border:none !important; box-shadow:none !important; padding:0;
  min-height:0; color:#FFFFFF !important; margin-top:8px; justify-content:flex-start; }
.st-key-home_next_open button p { font-size:2rem !important; font-weight:400; letter-spacing:-.02em; color:#FFFFFF; }
.st-key-home_next_open button:hover p { color:#CDF545; }
.nx .id { font-size:2rem; font-weight:400; letter-spacing:-.02em; margin-top:10px; }
.nx .meta { display:flex; flex-wrap:wrap; gap:6px; margin-top:10px; }
.nx .meta span { border:1px solid rgba(255,255,255,.55); border-radius:999px; padding:4px 11px; font-size:.7rem; white-space:nowrap; }
.nx .meta span.on { background:#CDF545; border-color:#CDF545; color:#0D0D0D; }
.nx .meta span.red { background:__RED__; border-color:__RED__; }
.nx .due { display:flex; gap:6px; align-items:center; font-size:.74rem; margin-top:14px; opacity:.9; }
.nx .due .mi { font-size:16px; }
/* 가운데 X-ray: 둥근 모서리 네모 */
.xr { position:relative; display:flex; justify-content:center; margin-top:10px; }
.xr img { width:100%; max-width:400px; aspect-ratio:1/1; object-fit:cover; filter:grayscale(1) contrast(1.05);
  border-radius:22px; border:1px solid rgba(255,255,255,.30); box-shadow:0 18px 40px rgba(0,0,0,.18); }
.xr .none { color:#FFFFFF; opacity:.8; padding:120px 0; text-align:center; }
.xr .lb { position:absolute; bottom:14px; left:50%; transform:translateX(-50%); font-size:.68rem; color:#FFFFFF;
  background:rgba(13,13,13,.45); border-radius:999px; padding:4px 12px; white-space:nowrap; }
/* 위 가운데 알약 막대 */
.st-key-home_bar { background:rgba(255,255,255,.22); border:1px solid rgba(255,255,255,.35); border-radius:999px;
  padding:4px 4px 4px 16px; gap:4px !important; align-items:center; flex-wrap:nowrap !important; width:fit-content !important;
  margin:0 auto; backdrop-filter:blur(14px); -webkit-backdrop-filter:blur(14px); }
.st-key-home_bar .stElementContainer, .st-key-home_bar .stButton { width:auto !important; }
.pillid { font-size:.8rem; color:#FFFFFF; white-space:nowrap; padding-right:10px; border-right:1px solid rgba(255,255,255,.4); }
.st-key-home_bar button { border-radius:999px !important; height:36px; min-height:36px; padding:0 14px; font-size:.8rem;
  white-space:nowrap; }
.st-key-home_open_imaging button { background:transparent !important; border:none !important; color:#FFFFFF !important; }
.st-key-home_open_imaging button:hover { background:rgba(255,255,255,.18) !important; }
.st-key-home_open_imaging button * , .st-key-home_open_reading button * { color:inherit !important; }
.st-key-home_open_reading button { background:#FFFFFF !important; color:#0D0D0D !important; border:none !important; }
.st-key-home_open_reading button:hover { background:#CDF545 !important; }
/* 아래 검은 판 */
.st-key-home_tools { align-items:center; gap:10px !important; }
.st-key-home_days [data-testid="stButtonGroup"] > div { gap:6px; flex-wrap:wrap; }
.st-key-home_days [data-testid="stButtonGroup"] button { height:38px; min-width:46px; border-radius:999px !important;
  background:transparent; border:1px solid #3A3A3A !important; color:#E8E8E8; font-size:.8rem; }
.st-key-home_days [data-testid="stButtonGroup"] button * { color:#E8E8E8; }
.st-key-home_days [data-testid="stButtonGroup"] button[aria-checked="true"] { background:#CDF545; border-color:#CDF545 !important; }
.st-key-home_days [data-testid="stButtonGroup"] button[aria-checked="true"] * { color:#0D0D0D; }
.st-key-home_to_cases button { background:transparent !important; border:1px solid #3A3A3A !important; color:#E8E8E8 !important;
  border-radius:999px !important; height:38px; min-height:38px; white-space:nowrap; }
.st-key-home_to_cases button * { color:inherit !important; }
.st-key-home_to_cases button:hover { border-color:#CDF545 !important; color:#CDF545 !important; }
.cnt { color:#FFFFFF; font-size:1.9rem; font-weight:300; white-space:nowrap; text-align:right; }
.cnt small { font-size:.8rem; color:__SUB__; }
.dsec { color:__SUB__; font-size:.78rem; margin:6px 0 -2px; }
.dsec::before { content:""; display:inline-block; width:6px; height:6px; border-radius:50%; background:#CDF545;
  margin-right:8px; vertical-align:middle; }
.cards { display:grid; grid-template-columns:repeat(3,1fr); gap:14px; }
.cd { background:#161616; border:1px solid #2A2A2A; border-radius:22px; padding:18px; display:grid;
  grid-template-columns:1fr auto; gap:6px 12px; color:#FFFFFF; min-width:0; }
.cd .tp { display:flex; gap:12px; align-items:center; grid-column:1 / 3; }
.cd .lg { width:40px; height:40px; border-radius:12px; background:#FFFFFF; color:#0D0D0D; display:flex; align-items:center;
  justify-content:center; flex:none; }
.cd .lg.red { background:__RED__; color:#FFFFFF; }
.cd .tp b { display:block; font-size:1.02rem; font-weight:500; }
.cd .tp small { display:block; font-size:.72rem; color:__SUB__; margin-top:2px; }
.tags { display:flex; flex-wrap:wrap; gap:6px; align-content:flex-start; margin-top:8px; min-width:0; }
.tags span { border:1px solid #333; border-radius:999px; padding:5px 11px; font-size:.7rem; color:#DADADA; white-space:nowrap; }
.tags span.red { border-color:__RED__; color:__RED__; }
.ring { position:relative; width:104px; height:104px; margin-top:4px; }
.ring div { position:absolute; inset:0; display:flex; flex-direction:column; align-items:center; justify-content:center; }
.ring div b { font-size:1.5rem; font-weight:400; } .ring div b small { font-size:.75rem; color:__SUB__; }
.ring div span { font-size:.62rem; color:__SUB__; }
.cd .ft { grid-column:1 / 3; font-size:.7rem; color:__SUB__; display:flex; gap:6px; align-items:center; margin-top:4px; }
.cd .ft .mi { font-size:15px; }
.cd .ft.late { color:__RED__; }
.empty { color:__SUB__; padding:14px 4px; font-size:.88rem; }
.brd { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
.bc { background:#161616; border:1px solid #2A2A2A; border-radius:18px; padding:14px 16px; color:#FFFFFF; min-width:0; }
.bc .r1 { display:flex; justify-content:space-between; align-items:center; gap:8px; }
.bc .gr { border-radius:999px; padding:3px 10px; font-size:.68rem; font-weight:600; background:#CDF545; color:#0D0D0D; }
.bc.major .gr { background:__RED__; color:#FFFFFF; }
.bc .r1 small { font-size:.68rem; color:__SUB__; white-space:nowrap; } .bc .r1 small.late { color:__RED__; }
.bc b { display:block; font-size:.9rem; font-weight:500; margin-top:10px; }
.bc .pf { display:grid; grid-template-columns:1fr auto 1fr; gap:6px; align-items:center; margin-top:8px; font-size:.7rem; }
.bc .pf span { color:#BDBDBD; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.bc .pf .mi { font-size:15px; color:#CDF545; }
.bc .pf span:last-child { color:#FFFFFF; }
.bc .gr, .tags span { white-space:nowrap; flex:none; }
/* 좁은 창: 1100px 아래에선 세 칸(그래프·X-ray·현황)이 끼어 보이므로 세로로 한 줄씩 쌓는다 */
@media (max-width: 1100px) {
  .st-key-home_top [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) { flex-direction:column !important; align-items:center; }
  .st-key-home_top [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { width:100% !important; max-width:620px; flex:1 1 auto !important; }
  .stMainBlockContainer:has(.st-key-home_panel) { padding:0 0 2rem !important; }
  .gl[style*="margin-top:58px"], .st-key-home_status { margin-top:0 !important; }
  .hello { flex-direction:column; align-items:flex-start; }
  .gl2 { grid-template-columns:1fr; }
  .st-key-home_bar { flex-wrap:wrap !important; width:auto !important; justify-content:center; }
  .st-key-home_top, .st-key-home_dark { padding-left:16px !important; padding-right:16px !important; }
}
@media (max-width: 460px) {
  .pillid { display:none; }
  .st-key-home_seg { flex-direction:column !important; border-radius:18px; }
  .st-key-home_seg > div { width:100% !important; }
  .gl3 .cap { font-size:.62rem; }
}
/* 창이 좁을 때: 카드 줄 수를 줄여서 글자·동그라미가 겹치지 않게 (3·4칸 → 2칸 → 1칸) */
@media (max-width: 1200px) {
  .cards { grid-template-columns:repeat(2,1fr); }
  .brd { grid-template-columns:repeat(2,1fr); }
}
@media (max-width: 760px) {
  .cards { grid-template-columns:1fr; }
  .ring { width:88px; height:88px; }
}
@media (max-width: 560px) {
  .brd { grid-template-columns:1fr; }
}
/* 뉴모피즘 (12/10): 세이지 위 카드는 밝은 세이지·어두운 세이지 그림자, 검은 판 카드는 검정·짙은 회색 그림자 */
.gl { box-shadow:10px 10px 24px rgba(58,64,56,.45), -8px -8px 22px rgba(214,220,210,.30); }
.gl.dk { box-shadow:10px 10px 24px rgba(40,44,38,.55), -8px -8px 22px rgba(214,220,210,.22); }
.st-key-home_bar button { box-shadow:none !important; }
.st-key-home_bar { box-shadow:7px 7px 16px rgba(58,64,56,.40), -6px -6px 14px rgba(214,220,210,.28); }
.cd, .bc { background:#121212; border-color:rgba(255,255,255,.04); box-shadow:9px 9px 20px #030303, -7px -7px 18px #1E1E1E; }
.st-key-home_days [data-testid="stButtonGroup"] button, .st-key-home_to_cases button { background:#121212 !important;
  border-color:rgba(255,255,255,.05) !important; box-shadow:5px 5px 12px #030303, -4px -4px 10px #1F1F1F; }
.st-key-home_days [data-testid="stButtonGroup"] button[aria-checked="true"] { background:#CDF545 !important;
  box-shadow:inset 3px 3px 7px #9DBE2E, inset -3px -3px 7px #F0FF7A; }
</style>"""
# 빨강은 core.ui RED 하나로 (케이스 표와 같은 색), 검은 판 보조 글자는 읽히게 밝은 회색 (12/11 채민 리뷰)
DASH_CSS = DASH_CSS.replace("__RED__", RED).replace("__SUB__", SUB_DARK)

# 처리 단계 고리: 접수 → 예비 → 최종 → 재연락 → 종료 (5단계 중 몇 번째까지 왔나)
STATE_STEP = {"RECEIVED": 1, "PRELIM_DONE": 2, "FINAL_IN_PROGRESS": 2, "FINAL_DONE": 3, "NEEDS_REVIEW": 3,
              "NEEDS_CALLBACK": 3, "CALLBACK_DONE": 4, "CLOSED": 5}
STATE_ICON = {"RECEIVED": "inbox", "PRELIM_DONE": "edit_note", "FINAL_IN_PROGRESS": "pending", "FINAL_DONE": "task_alt",
              "NEEDS_REVIEW": "rate_review", "NEEDS_CALLBACK": "call", "CALLBACK_DONE": "done_all", "CLOSED": "lock"}

@st.cache_data(ttl=60, show_spinner=False)
def hero_image_uri(path: str, filename: str) -> str | None:
    """서버에 저장된 DICOM을 읽어 화면용 JPEG data URI로. 못 읽으면 None (로컬에서 서버 영상이 없을 때 등)."""
    try:
        from PIL import Image
        import io
        array, _ = load_image(read_file(path), filename)
        img = Image.fromarray(array)
        img.thumbnail((700, 700))
        buf = io.BytesIO()
        img.convert("L").save(buf, format="JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


@st.cache_data(ttl=30, show_spinner=False)
def home_data(_db, cases_key: str, _cases: list[dict], _now) -> dict:
    """대시보드 값. 같은 케이스 목록이면 30초 동안 다시 읽지 않는다 (Firestore 읽기 횟수 줄이기)."""
    return D.load_home_data(_db, _cases, _now)


# 그래프의 요일(점·막대)을 누르면: 아래 검은 판의 요일 알약에서 그 요일을 고르고, 그 자리까지 부드럽게 내려간다.
# st.html은 스크립트를 지우므로 높이 0짜리 components.html에서 바깥 화면(window.parent)에 한 번만 붙인다.
DAY_JUMP_JS = """<script>
(() => {
  const P = window.parent, D = P.document;
  if (P.__erDayJump) return;
  P.__erDayJump = true;
  const go = (el) => {
    const day = el.dataset.day;
    el.blur();
    const btn = [...D.querySelectorAll('.st-key-home_days [data-testid="stButtonGroup"] button')]
      .find(b => b.textContent.trim() === day);
    if (btn && btn.getAttribute("aria-checked") !== "true") btn.click();
    const target = D.querySelector(".st-key-home_dark");
    if (target) target.scrollIntoView({ behavior: P.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
                                        block: "start" });
  };
  D.addEventListener("click", (e) => {
    const el = e.target.closest && e.target.closest(".chart .hv[data-day], .tk span[data-day]");
    if (el) go(el);
  }, true);
  D.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const el = e.target.closest && e.target.closest(".chart .hv[data-day], .tk span[data-day]");
    if (el) { e.preventDefault(); go(el); }
  }, true);
})();
</script>"""


def svg_img(svg: str, alt: str, style: str = "") -> str:
    """st.html은 <svg>를 지우므로 data URI <img>로 넣는다."""
    uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    return f'<img src="{uri}" alt="{html.escape(alt)}" style="display:block;{style}">'


def ago(when, now) -> str:
    mins = max(0, int((now - when).total_seconds() // 60))
    return f"{mins}분 전" if mins < 60 else (f"{mins // 60}시간 전" if mins < 1440 else f"{mins // 1440}일 전")


def band_chart(weekly: list[dict]) -> str:
    """이번 주 판독: 최종 판독 수(위 선)와 불일치 수(아래 선) 사이를 빗금 띠로. 오늘 점에 라임 이름표."""
    w, h, top, bot = 300, 112, 14, 96
    finals = [r["match"] + r["minor"] + r["major"] for r in weekly]
    miss = [r["minor"] + r["major"] for r in weekly]
    mx = max(finals + [1])
    xs = [12 + i * (w - 24) / 6 for i in range(7)]
    y = lambda v: bot - v / mx * (bot - top)  # noqa: E731
    up = [(x, y(v)) for x, v in zip(xs, finals)]
    dn = [(x, y(v)) for x, v in zip(xs, miss)]
    poly = " ".join(f"{x:.1f},{yy:.1f}" for x, yy in up + dn[::-1])
    line = lambda pts: " ".join(f"{x:.1f},{yy:.1f}" for x, yy in pts)  # noqa: E731
    dots = "".join(f'<circle cx="{x:.1f}" cy="{yy:.1f}" r="3" fill="#FFFFFF"/>' for x, yy in up + dn)
    tag = ""
    for i, r in enumerate(weekly):
        if r["today"]:
            x, yy = up[i]
            tag = (f'<line x1="{x:.1f}" y1="{yy:.1f}" x2="{x:.1f}" y2="{bot}" stroke="#CDF545" stroke-dasharray="2 3"/>'
                   f'<rect x="{x - 26:.1f}" y="{(yy + dn[i][1]) / 2 - 10:.1f}" width="52" height="20" rx="10" fill="#CDF545"/>'
                   f'<text x="{x:.1f}" y="{(yy + dn[i][1]) / 2 + 4:.1f}" text-anchor="middle" font-size="10" '
                   f'font-weight="600" fill="#0D0D0D">불일치 {miss[i]}</text>')
    labels = "".join(f'<text x="{x:.1f}" y="{h + 6}" text-anchor="middle" font-size="10" '
                     f'fill="{"#CDF545" if r["today"] else "rgba(255,255,255,.7)"}">{r["day"]}</text>'
                     for x, r in zip(xs, weekly))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h + 12}" font-family="Pretendard, sans-serif">'
            '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            '<line x1="0" y1="0" x2="0" y2="6" stroke="rgba(255,255,255,.75)" stroke-width="2"/></pattern></defs>'
            f'<polygon points="{poly}" fill="url(#hatch)"/>'
            f'<polyline points="{line(up)}" fill="none" stroke="#FFFFFF" stroke-width="1.2"/>'
            f'<polyline points="{line(dn)}" fill="none" stroke="rgba(255,255,255,.6)" stroke-width="1.2"/>'
            f'{dots}{tag}{labels}</svg>')
    # 요일마다 투명한 세로 칸을 겹쳐서, 마우스를 올리면 그날 최종 판독된 케이스가 뜬다 (st.html은 스크립트 불가 → CSS :hover)
    hits = "".join(f'<span class="hv" style="left:{(x - (w - 24) / 12) / w * 100:.2f}%;width:{(w - 24) / 6 / w * 100:.2f}%" '
                   f'tabindex="0" data-day="{r["day"]}" role="button" aria-label="{r["day"]}요일 케이스 아래에서 보기">'
                   f'{day_tip(r, f"{r["day"]} · 최종 판독 {f}건 · 불일치 {m}건")}</span>'
                   for x, r, f, m in zip(xs, weekly, finals, miss))
    return (f'<div class="chart">{svg_img(svg, "이번 주 요일별 최종 판독 수(위 선)와 불일치 수(아래 선)", "width:100%")}'
            f'{hits}</div>')


def day_tip(r: dict, title: str) -> str:
    """그래프 점에 마우스를 올렸을 때 뜨는 작은 상자: 그날 최종 판독된 케이스와 판정."""
    esc = html.escape
    grade = {"major": ("중대", "red"), "minor": ("경미", "lime"), None: ("일치", "")}
    lines = "".join(f'<li><b>{esc(c["case_id"])}</b> {esc(c.get("patient_id") or "-")}'
                    f'<i class="{grade.get(c.get("grade"), ("", ""))[1]}">{grade.get(c.get("grade"), ("-", ""))[0]}</i></li>'
                    for c in r.get("cases", [])[:6])
    more = len(r.get("cases", [])) - 6
    total = r.get("match", 0) + r.get("minor", 0) + r.get("major", 0)
    if lines:
        body = f"<ul>{lines}</ul>" + (f'<small>외 {more}건</small>' if more > 0 else "")
    else:
        body = "<small>최종 판독 없음</small>" if total == 0 else ""
    return f'<em class="tip" role="tooltip"><strong>{esc(title)}</strong>{body}<small class="go">눌러서 아래에서 보기</small></em>'


def left_side(weekly: list[dict], rows: list[dict]) -> None:
    finals = sum(r["match"] + r["minor"] + r["major"] for r in weekly)
    st.html(f'<div class="gl dk" style="margin-top:58px"><div class="h">이번 주 판독<small>최종 판독 {finals}건</small></div>'
            '<div class="cap" style="margin:8px 0 2px">위 선 최종 판독 · 아래 선 불일치 · 사이 빗금 = 일치</div>'
            f'{band_chart(weekly)}</div>')
    # 다음 처리: 처리할 케이스를 한 건씩. ‹ › 로 넘겨 보고, 케이스 번호를 누르면 판독을 연다
    esc = html.escape
    n = len(rows)
    i = st.session_state.get("home_next_i", 0) % n if n else 0
    with st.container(key="home_next"):
        if not rows:
            st.html('<div class="h">다음 처리<small>처리할 케이스 0건</small></div>'
                    '<div class="cap" style="margin-top:12px">처리할 케이스가 없습니다</div>')
            return
        r = rows[i]
        late = bool(r.get("overdue"))
        state = C.STATE_LABELS.get(r["state"], r["state"])
        tags = [f'<span class="{"red" if late or r["state"] == "NEEDS_CALLBACK" else "on"}">{esc(state)}</span>']
        if r.get("visit_at"):
            tags.append(f'<span>{C.to_kst(r["visit_at"]):%m/%d %H:%M} 내원</span>')
        if r.get("grade"):
            tags.append(f'<span>{esc(GRADE_LABELS.get(r["grade"], r["grade"]))} 불일치</span>')
        due = r["due_text"] if r["due_text"] not in ("", "-") else "재연락 대상 아님"
        with st.container(horizontal=True, key="home_next_head", vertical_alignment="center"):
            st.html(f'<div class="h">다음 처리<small>{i + 1} / {n}</small></div>')
            st.button("", icon=":material/chevron_left:", key="home_next_prev", help="이전 케이스",
                      on_click=lambda: st.session_state.update(home_next_i=(i - 1) % n), disabled=n < 2)
            st.button("", icon=":material/chevron_right:", key="home_next_next", help="다음 케이스",
                      on_click=lambda: st.session_state.update(home_next_i=(i + 1) % n), disabled=n < 2)
        if st.button(r["case_id"], key="home_next_open", help="이 케이스 판독 열기"):
            st.session_state["read_case"] = r["case_id"]
            st.switch_page("pages/3_Reading.py")
        st.html(f'<div class="nx"><div class="cap">{esc(r["patient_id"])}</div>'
                f'<div class="meta">{"".join(tags)}</div>'
                f'<div class="due"><span class="mi">schedule</span>{esc(due)}</div></div>')


def center(ai: dict | None) -> None:
    """위 가운데 알약 막대 + 가장 최근 AI 경고 X-ray."""
    esc = html.escape
    if ai:
        with st.container(horizontal=True, key="home_bar"):
            st.html(f'<div class="pillid"><b>{esc(ai["case_id"])}</b> · AI 경고</div>')
            if st.button("흉막선 강조", key="home_open_imaging", icon=":material/tune:",
                         help="이 케이스를 영상처리 화면에서 열기"):
                st.switch_page("pages/2_Imaging.py", query_params={"case": ai["case_id"]})
            if st.button("판독 열기", key="home_open_reading", help="이 케이스 판독 열기"):
                st.session_state["read_case"] = ai["case_id"]
                st.switch_page("pages/3_Reading.py")
    uri = None
    if ai and ai.get("image"):
        uri = hero_image_uri(ai["image"].get("path", ""), ai["image"].get("filename", "image.dcm"))
    if uri:
        im = ai.get("image") or {}
        meta = " · ".join(x for x in [ai["case_id"], ai.get("patient_id"), im.get("modality")] if x)
        st.html(f'<div class="xr"><img src="{uri}" alt="가장 최근 AI 경고 흉부 X-ray">'
                f'<div class="lb">가장 최근 AI 경고 · {esc(meta)}</div></div>')
    else:
        st.html('<div class="xr"><div class="none">AI 경고가 뜬 영상이<br>아직 없습니다</div></div>')


def right_side(summary: list[dict], ai: dict | None, weekly: list[dict]) -> None:
    """유리 카드: 판독 현황(숫자 3개 + 비율 알약) / AI 기흉 점수 / 이번 주 불일치."""
    on = next((i for i, it in enumerate(summary) if it.get("alert") and it["value"]), len(summary) - 1)
    nums = "".join(f'<div><span class="num">{it["value"]}<sup>건</sup></span>'
                   f'<span class="cap">{html.escape(it["label"])}</span></div>' for it in summary)
    if ai:
        score, thr = ai["score"], ai["threshold"]
        ai_card = (f'<div class="gl"><div class="h">AI 기흉 점수</div>'
                   f'<div class="num" style="margin-top:8px">{score:.3f}<sup>기준 {thr:.2f}</sup></div>'
                   f'<div class="track"><b style="width:{min(score / .25, 1) * 100:.0f}%"></b>'
                   f'<i style="left:{min(thr / .25, 1) * 100:.0f}%"></i></div>'
                   f'<div class="cap" style="margin-top:8px">확률 아님 · 다시 보라는 보조 경고</div></div>')
    else:
        ai_card = '<div class="gl"><div class="h">AI 기흉 점수</div><div class="cap" style="margin-top:12px">경고 없음</div></div>'
    miss = [r["minor"] + r["major"] for r in weekly]
    finals = [r["match"] + r["minor"] + r["major"] for r in weekly]
    mx = max(finals + [1])
    ticks = "".join(f'<span class="{"on" if r["today"] else ""}" tabindex="0" data-day="{r["day"]}" role="button" '
                    f'aria-label="{r["day"]}요일 케이스 아래에서 보기"><i style="height:{4 + m / mx * 36:.0f}px"></i>'
                    f'<i class="dn" style="height:{4 + f / mx * 36:.0f}px"></i>'
                    f'{day_tip(r, f"{r["day"]} · 불일치 {m}건 / 최종 {f}건")}</span>'
                    for r, m, f in zip(weekly, miss, finals))
    wk = (f'<div class="gl"><div class="h">이번 주 불일치</div>'
          f'<div class="num" style="margin-top:8px">{sum(miss)}<sup>/ {sum(finals)}건</sup></div>'
          f'<div class="tk">{ticks}</div><div class="cap" style="margin-top:6px">위 불일치 · 아래 최종 판독 · 라임 = 오늘</div></div>')
    with st.container(key="home_status"):
        st.html(f'<div class="h">판독 현황<small>오늘</small></div><div class="gl3">{nums}</div>')
        status_segments(summary, on)
    st.html(f'<div class="gl2">{ai_card}{wk}</div>')


def status_segments(summary: list[dict], on: int) -> None:
    """판독 현황 아래 알약. 칸을 누르면 그 칸의 케이스 목록이 뜨고 눌러서 판독을 연다."""
    # 칸 너비는 똑같이 3등분: 각 칸이 위 숫자·글자 바로 아래에 오게 (건수는 위 숫자로 본다)
    widths = "".join(f".st-key-home_seg_{i} {{ flex:1 1 0 !important; width:auto !important; }}"
                     for i, _ in enumerate(summary))
    k = ".st-key-home_seg .st-key-home_seg_0 button"   # 마우스를 올려도 색이 유지되게 :hover도 같이
    k_rule = f"{k}, {k}:hover {{ background:#0D0D0D !important; color:#FFFFFF !important; }}" if on != 0 else ""
    o = f".st-key-home_seg .st-key-home_seg_{on} button"
    widths += k_rule + (f"{o}, {o}:hover {{ background:#CDF545 !important; color:#0D0D0D !important;"
                        " background-image:repeating-linear-gradient(135deg, rgba(0,0,0,.0) 0 5px, rgba(0,0,0,.06) 5px 7px)"
                        " !important; }")
    st.html(f"<style>{widths}</style>")
    with st.container(horizontal=True, key="home_seg"):
        for i, it in enumerate(summary):
            # 첫 칸은 검정, 강조 칸(기한 지남 등)은 라임 빗금 (위 <style>에서 칸 key로 색을 준다)
            with st.container(key=f"home_seg_{i}"):
                with st.popover(it["label"], width="stretch", help=f'{it["help"]} · 눌러서 케이스 보기'):
                    st.markdown(f'**{it["label"]}** · {it["value"]}건')
                    if not it.get("cases"):
                        st.caption("해당 케이스가 없습니다.")
                    for c in it.get("cases", [])[:8]:
                        state = C.STATE_LABELS.get(c.get("state"), c.get("state") or "-")
                        if st.button(f'{c["case_id"]} · {c.get("patient_id", "-")} · {state}',
                                     key=f'home_seg_go_{i}_{c["case_id"]}', width="stretch", help="이 케이스 판독 열기"):
                            st.session_state["read_case"] = c["case_id"]
                            st.switch_page("pages/3_Reading.py")
                    if len(it.get("cases", [])) > 8:
                        st.caption(f'외 {len(it["cases"]) - 8}건 · 케이스 메뉴에서 전체 보기')


def ring(step: int, total: int = 5) -> str:
    r, c = 44, 2 * 3.14159 * 44
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 104 104"><circle cx="52" cy="52" r="{r}" fill="none" stroke="#2A2A2A" '
            f'stroke-width="7"/><circle cx="52" cy="52" r="{r}" fill="none" stroke="#CDF545" stroke-width="7" '
            f'stroke-linecap="round" stroke-dasharray="{c * step / total:.1f} {c:.1f}" transform="rotate(-90 52 52)"/></svg>')
    return (f'<div class="ring">{svg_img(svg, f"처리 단계 {step}/{total}", "position:absolute;inset:0;width:100%")}'
            f'<div><b>{step}<small>/{total}</small></b><span>처리 단계</span></div></div>')


def dark_zone(rows: list[dict], weekly: list[dict], timeline: list[dict], now) -> None:
    """검은 판: 요일 알약 · 케이스 목록 버튼 · 개수 / 처리할 케이스 카드 / 불일치 대조판."""
    today = next((r["day"] for r in weekly if r["today"]), WEEKDAYS[0])
    # 요일 알약은 위 '이번 주 판독' 그래프와 같은 기준: 이번 주 월요일 0시(한국)부터.
    # 예전엔 '최근 7일'이라 지난주 금요일 케이스가 이번 주 '금'에 잡혀 그래프(0건)와 어긋났다.
    monday = D.week_start(now)
    with st.container(horizontal=True, key="home_tools"):
        with st.container(key="home_days", width="content"):
            day = st.segmented_control("요일", list(WEEKDAYS), default=today, key="home_day",
                                       label_visibility="collapsed")
        if st.button("케이스 목록 열기", key="home_to_cases", icon=":material/arrow_forward:", icon_position="right"):
            st.switch_page("pages/1_Cases.py")
        st.space("stretch")
        picked = [r for r in rows if r.get("visit_at") and WEEKDAYS[C.to_kst(r["visit_at"]).weekday()] == day
                  and r["visit_at"] >= monday] if day else rows
        st.html(f'<div class="cnt">{len(picked):02d} <small>/ {len(rows):02d} 처리할 케이스</small></div>')

    st.html('<div class="dsec">처리할 케이스</div>')
    if not picked:
        st.html('<div class="empty">이 요일에 내원한 처리할 케이스가 없습니다.</div>')
    else:
        cards = []
        for r in picked[:3]:
            esc = html.escape
            state = C.STATE_LABELS.get(r["state"], r["state"])
            late = bool(r.get("overdue"))
            red = late or r["state"] == "NEEDS_CALLBACK"
            tags = [f'{C.to_kst(r["visit_at"]):%m/%d %H:%M} 내원', state]
            if r.get("grade"):
                tags.append(GRADE_LABELS.get(r["grade"], r["grade"]) + " 불일치")
            tag_html = "".join(f'<span class="{"red" if red and i == 1 else ""}">{esc(t)}</span>'
                               for i, t in enumerate(tags))
            due = r["due_text"] if r["due_text"] not in ("", "-") else "재연락 대상 아님"
            cards.append(
                f'<div class="cd"><div class="tp"><div class="lg {"red" if red else ""}">'
                f'<span class="mi">{STATE_ICON.get(r["state"], "description")}</span></div>'
                f'<div><b>{esc(r["case_id"])}</b><small>{esc(r["patient_id"])} · {ago(r["visit_at"], now)}</small></div></div>'
                f'<div class="tags">{tag_html}</div>{ring(STATE_STEP.get(r["state"], 1))}'
                f'<div class="ft {"late" if late else ""}"><span class="mi">schedule</span>{esc(due)}</div></div>')
        st.html(f'<div class="cards">{"".join(cards)}</div>')

    st.html('<div class="dsec">불일치 대조판</div>')
    if not timeline:
        st.html('<div class="empty">확인할 불일치가 없습니다.</div>')
        return
    items = []
    for x in timeline[:4]:
        esc = html.escape
        when = x["due_text"] or (x["time"] if x["bucket"] == "오늘" else x["bucket"])
        items.append(
            f'<div class="bc {x["grade"]}" title="{esc("; ".join(x["reasons"]))}"><div class="r1">'
            f'<span class="gr">{"중대" if x["grade"] == "major" else "경미"}</span>'
            f'<small class="{"late" if x["overdue"] else ""}">{esc(when)}</small></div>'
            f'<b>{esc(x["case_id"])} · {esc(x["patient_id"])}</b>'
            f'<div class="pf"><span>예비 {esc(x["prelim_text"])}</span><span class="mi">arrow_forward</span>'
            f'<span>최종 {esc(x["final_text"])}</span></div></div>')
    st.html(f'<div class="brd">{"".join(items)}</div>')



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
    st.dataframe(styled, hide_index=True, width="stretch", alt="처리할 케이스 목록")


def show_dashboard() -> None:
    st.html(DASH_CSS)
    now = C.now_utc()
    db = get_db()
    if db is None:
        st.info("Firestore가 연결되지 않아 작업 목록을 보여줄 수 없습니다. (secrets.toml 확인)")
        return
    try:
        cases = C.list_cases(db)
        key = "|".join(f"{c.get('case_id')}:{c.get('state')}:{c.get('updated_at')}" for c in cases)
        data = home_data(db, key, cases, now.replace(second=0, microsecond=0))
    except Exception as exc:  # DB 오류가 나도 메뉴는 쓸 수 있게 화면을 멈추지 않는다
        st.warning(f"작업 목록을 불러오지 못했습니다: {exc}")
        return
    rows = C.home_rows(cases, user, now)

    with st.container(key="home_panel"):
        with st.container(key="home_top"):
            st.html(f'<div class="hello"><span>안녕하세요, <b>{html.escape(user.get("name") or "")}</b>님 · '
                    f'오늘 확인할 판독 불일치입니다</span><span class="edu">교육용 프로토타입 · 실제 진단 아님</span></div>')
            left, mid, right = st.columns([1, 1.05, 1.05], gap="medium")
            with left:
                left_side(data["weekly"], rows)
            with mid:
                center(data["ai"])
            with right:
                right_side(C.home_summary(cases, user, now), data["ai"], data["weekly"])
        with st.container(key="home_fx"):   # 화면에 안 보이는 칸 (요일 누르면 아래로 가는 스크립트만)
            components.html(DAY_JUMP_JS, height=0)
        with st.container(key="home_dark"):
            dark_zone(rows, data["weekly"], data["timeline"], now)

    with st.expander(f"전체 처리할 케이스 표 · {len(rows)}건", icon=":material/table_rows:"):
        if rows:
            case_table(rows)
        else:
            st.caption("처리할 케이스가 없습니다.")


if user is None:
    show_login()
else:
    show_dashboard()
