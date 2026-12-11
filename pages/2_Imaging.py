"""흉막선 강조 보기, ROI 분석, 원본/결과 비교. 주인: 주연

흐름: 영상 고르기(케이스 영상 또는 파일) → 처리 단계(1~3개) 고르기 → 원본·결과 비교 + ROI 통계·히스토그램
      → (케이스 영상이면) 처리 이력 저장
- 케이스 영상: core.cases.list_cases()/list_images() → core.storage.read_file()
- 영상 읽기: core.image_io.load_image()  → 흑백 uint8 배열
- 처리: imaging.algorithms.run_steps()   → 단계를 순서대로 적용, 실제 적용 값 목록도 돌려줌
- 표시: core.viewer.show_image(원본, compare=결과, roi=ROI)
- 통계: imaging.roi.compare_roi()        → ROI 안 전·후·차이
- 이력: imaging.history.save_processing() / get_processing_history()
- AI: imaging.ai.predict_pneumothorax()  → 원본 영상의 기흉 점수(보조 판정, 분류 task)
       imaging.ai_store.get_or_predict()  → 영상마다 한 번만 계산해 Firestore에 저장하고 재사용
세션 키 접두어: proc_, roi_
"""
import pandas as pd
import streamlit as st

from core import cases as C
from core.auth import require_login
from core.db import get_db
from core.image_io import SUPPORTED_FORMATS, ImageFormatError, load_image, to_png_bytes
from core.storage import StorageError, read_file
from core.ui import LIME, RED
from core.viewer import show_image
from imaging import ai as AI
from imaging import ai_store
from imaging import history as H
from imaging.algorithms import ALGORITHMS, MAX_STEPS, PARAM_SPECS, PRESETS, describe_steps, run_steps
from imaging.roi import compare_roi, validate_roi
from workflow.state import STATE_LABELS

HIST_ORIGINAL = "#A1A1AA"   # 히스토그램 원본 선: 검은 판 보조 회색 (홈·판독 화면과 같은 회색)

ALGO_LABELS = {
    "clahe": "CLAHE · 대비 올리기",
    "gaussian": "Gaussian · 잡음 줄이기",
    "unsharp": "Unsharp · 선 선명하게",
    "sobel": "Sobel · 경계만 보기",
}
PARAM_LABELS = {
    "clip_limit": "대비 제한 (clip_limit)",
    "tile_size": "칸 수 (tile_size)",
    "ksize": "커널 크기 (ksize)",
    "sigma": "흐림 정도 (sigma, 0=자동)",
    "amount": "선명하게 할 양 (amount)",
    "clip_percent": "표시 기준 상위 % (clip_percent)",
}
STAT_ROWS = [("mean", "평균"), ("std", "표준편차 (대비)"), ("median", "중앙값"), ("min", "최솟값"), ("max", "최댓값")]
EXTS = sorted({e.lstrip(".") for e in SUPPORTED_FORMATS})

user = require_login()
st.title("흉막선 강조 보기")
st.caption("교육용 프로토타입 · 모의 케이스만 사용 · 실제 진단 목적이 아님 · 통계는 표시 밝기(0~255) 기준")


# ----- 계산 (같은 입력이면 다시 계산하지 않도록 캐시) -----

@st.cache_data(show_spinner=False, max_entries=4)
def load_cached(data: bytes, name: str):
    return load_image(data, name)


@st.cache_data(show_spinner="AI 판정 중… (처음 보는 영상은 서버에서 10초쯤 걸리고, 그다음부터는 저장된 결과를 씁니다)", max_entries=16)
def ai_cached(_db, image):
    # 같은 영상은 Firestore ai_predictions에 저장된 결과를 쓴다 (서버에서 한 장 약 11초라서, imaging/ai_store.py)
    return ai_store.get_or_predict(_db, image)


@st.cache_data(show_spinner="처리 중…", max_entries=8)
def run_cached(image, steps: list[dict]):
    return run_steps(image, steps)


# ----- 처리 단계 입력 -----

def _param_key(i: int, algorithm: str, name: str) -> str:
    # 알고리즘마다 키를 따로 둬서, 단계의 알고리즘을 바꿨다 돌아와도 값이 섞이지 않게 한다
    return f"proc_{i}_{algorithm}_{name}"


def apply_preset(name: str) -> None:
    """프리셋 버튼: 단계 수·알고리즘·파라미터 입력칸 값을 한 번에 바꾼다."""
    steps = PRESETS[name]
    st.session_state["proc_n_steps"] = len(steps)
    for i, step in enumerate(steps):
        algorithm = step["algorithm"]
        st.session_state[f"proc_algo_{i}"] = algorithm
        for pname, spec in PARAM_SPECS[algorithm].items():
            st.session_state[_param_key(i, algorithm, pname)] = spec[0](step.get(pname, spec[3]))


def param_input(i: int, algorithm: str, name: str, spec: tuple):
    """PARAM_SPECS의 (타입, 최솟값, 최댓값, 기본값)으로 슬라이더를 만든다. 범위가 표와 항상 같다."""
    typ, low, high, default = spec
    key = _param_key(i, algorithm, name)
    st.session_state.setdefault(key, typ(default))
    label = PARAM_LABELS.get(name, name)
    if typ is int:
        step = 2 if name == "ksize" else 1   # ksize는 홀수만 (3, 5, 7, ...)
        return st.slider(label, int(low), int(high), step=step, key=key)
    return st.slider(label, float(low), float(high), step=0.1, key=key)


def steps_input() -> list[dict]:
    st.markdown("**처리 단계**")
    # 좁은 화면에서 버튼 글자가 "흉…"처럼 잘려서 한 줄에 하나씩 둔다
    for name in PRESETS:
        st.button(name, key=f"proc_preset_{name}", on_click=apply_preset, args=(name,), width="stretch")

    st.session_state.setdefault("proc_n_steps", 1)
    n = st.segmented_control("단계 수", list(range(1, MAX_STEPS + 1)), key="proc_n_steps") or 1

    steps = []
    for i in range(n):
        with st.container(border=True):
            st.session_state.setdefault(f"proc_algo_{i}", ALGORITHMS[0])
            algorithm = st.selectbox(f"{i + 1}단계", ALGORITHMS, format_func=ALGO_LABELS.get, key=f"proc_algo_{i}")
            params = {name: param_input(i, algorithm, name, spec) for name, spec in PARAM_SPECS[algorithm].items()}
            steps.append({"algorithm": algorithm, **params})
    return steps


# ----- ROI 입력 -----

def roi_input(shape: tuple[int, int]):
    """ROI 좌표 입력. 영상이 바뀌면 가운데 작은 사각형으로 다시 맞춘다. 끄면 None."""
    height, width = shape
    if st.session_state.get("roi_shape") != shape:
        side = max(1, min(height, width) // 8)
        st.session_state.update({
            "roi_shape": shape, "roi_x": (width - side) // 2, "roi_y": (height - side) // 2,
            "roi_w": side, "roi_h": side,
        })

    st.markdown("**ROI (픽셀, 왼쪽 위 기준)**")
    if not st.toggle("ROI 통계 보기", value=True, key="roi_on"):
        return None
    a, b = st.columns(2)
    x = a.number_input("x (가로 위치)", min_value=0, max_value=width - 1, step=10, key="roi_x")
    y = b.number_input("y (세로 위치)", min_value=0, max_value=height - 1, step=10, key="roi_y")
    w = a.number_input("w (너비)", min_value=1, max_value=width, step=10, key="roi_w")
    h = b.number_input("h (높이)", min_value=1, max_value=height, step=10, key="roi_h")
    st.caption(f"영상 크기: 너비 {width} × 높이 {height}")
    return {"x": int(x), "y": int(y), "w": int(w), "h": int(h)}


# ----- 결과 표시 -----

def show_roi_stats(c: dict, title: str) -> None:
    """compare_roi() 결과를 표와 히스토그램으로 보여준다."""
    roi = c["roi"]
    table = pd.DataFrame(
        {
            "원본": [c["before"][k] for k, _ in STAT_ROWS],
            "결과": [c["after"][k] for k, _ in STAT_ROWS],
            "차이 (결과 − 원본)": [c["diff"][k] for k, _ in STAT_ROWS],
        },
        index=[label for _, label in STAT_ROWS],
    )
    st.markdown(f"**ROI 통계** · {roi['w']}×{roi['h']} = {c['before']['pixel_count']:,}픽셀")
    st.dataframe(table.style.format("{:.1f}"), width="stretch")

    # 범례는 "원본"·"결과" 두 글자로 짧게 (처리 단계 이름은 위 제목에): 2단계 이름이 길면 범례가 겹쳤다.
    # 색도 나눈다: 원본 = 회색, 결과 = 라임 (검은 판에서 둘 다 파랑이면 원본이 안 보였다)
    st.markdown(f"**ROI 히스토그램** · 밝기(0~255)별 픽셀 수 · 결과 = {title}")
    hist = pd.DataFrame({"원본": c["before"]["histogram"], "결과": c["after"]["histogram"]})
    hist.index.name = "밝기"
    st.line_chart(hist, height=220, color=[HIST_ORIGINAL, LIME])


# ----- 영상 고르기 -----

@st.cache_data(ttl=60, show_spinner=False)
def user_names_cached() -> dict:
    return C.user_names(get_db())


def pick_case_image(db):
    """케이스 → 영상 고르기. (case_id, images 문서) 또는 None.

    주소에 ?case=C-0001 이 있으면 그 케이스를 먼저 골라 둔다(판독 화면에서 넘어올 때 쓸 수 있게).
    """
    cases = [c for c in C.list_cases(db) if c.get("image_count", 0) > 0]
    if not cases:
        st.info("영상이 등록된 케이스가 없습니다. 케이스 화면에서 먼저 영상을 올리세요.")
        return None
    labels = {c["case_id"]: f"{c['case_id']} · {c['patient_id']} · {STATE_LABELS.get(c['state'], c['state'])}"
              for c in cases}
    wanted = st.query_params.get("case")
    if wanted in labels and "proc_case" not in st.session_state:
        st.session_state["proc_case"] = wanted

    a, b = st.columns(2)
    case_id = a.selectbox("케이스 (영상이 있는 최근 케이스)", list(labels), format_func=labels.get, key="proc_case")
    images = C.list_images(db, case_id)
    if not images:
        b.info("이 케이스에는 영상이 없습니다.")
        return None
    names = {i["image_id"]: f"{i['filename']} ({i['width']}×{i['height']})" for i in images}
    image_id = b.selectbox("영상", list(names), format_func=names.get, key=f"proc_image_{case_id}")
    return case_id, next(i for i in images if i["image_id"] == image_id)


# ----- 처리 이력 -----

def change_text(before, after) -> str:
    if before is None or after is None:
        return "-"
    if before == 0:
        return "-"   # 균일한 영역은 원본 std가 0이라 변화율을 계산할 수 없다 (PR #11 리뷰)
    return f"{(after - before) / before * 100:+.0f}%"


def history_section(db, case_id: str, image_doc: dict, image, result, applied, roi, compare, window) -> None:
    st.markdown("**처리 이력** · 이 영상에 저장된 강조 보기 설정")
    if st.button("이 설정으로 처리 이력 저장", key="proc_save", type="primary"):
        try:
            rec = H.save_processing(
                db, user, case_id=case_id, image_id=image_doc["image_id"], steps=applied, roi=roi,
                compare=compare, image_shape=image.shape, window=window, result_png=to_png_bytes(result),
            )
        except (H.ProcessingError, PermissionError, StorageError) as exc:
            st.error(str(exc))
        else:
            if rec["duplicate"]:
                st.info("방금 같은 설정으로 저장한 기록이 있어 새로 만들지 않았습니다.")
            else:
                st.success("처리 이력을 저장했습니다. 케이스 리포트에도 표시됩니다.")

    rows = H.get_processing_history(db, image_doc["image_id"])
    if not rows:
        st.caption("아직 저장된 처리 이력이 없습니다.")
        return
    names = user_names_cached()
    table = []
    for r in rows:
        stats = r.get("stats") or {}
        roi_r = r.get("roi")
        table.append({
            "저장 시각(한국)": (C.to_kst(r.get("created_at")).strftime("%m/%d %H:%M") if r.get("created_at") else "-"),
            "저장한 사람": names.get(r.get("created_by"), r.get("created_by")),
            "처리 단계": describe_steps(r.get("steps") or []),
            "ROI": f"{roi_r['x']},{roi_r['y']} {roi_r['w']}×{roi_r['h']}" if roi_r else "-",
            "대비(std) 변화": change_text((stats.get("before") or {}).get("std"), (stats.get("after") or {}).get("std")),
        })
    st.dataframe(table, hide_index=True, width="stretch")


# ======================================================================
# 화면
# ======================================================================

db = get_db()
sources = ["케이스 영상", "파일 올리기"] if db is not None else ["파일 올리기"]
source = st.segmented_control("영상 불러오기", sources, default=sources[0], key="proc_source") or sources[0]
if db is None:
    st.caption("Firestore가 연결되지 않아 파일 올리기만 쓸 수 있습니다. (처리 이력 저장 안 됨)")

picked = None   # 케이스 영상이면 (case_id, images 문서)
if source == "케이스 영상":
    picked = pick_case_image(db)
    if picked is None:
        st.stop()
    case_id, image_doc = picked
    try:
        data, filename = read_file(image_doc["path"]), image_doc["filename"]
    except FileNotFoundError:
        st.error("영상 기록은 있지만 서버에 파일이 없습니다. 관리자에게 알려주세요.")
        st.stop()
else:
    uploaded = st.file_uploader(
        "영상 파일 (DICOM) — 열어보기만 하고 저장하지 않습니다", type=EXTS, key="proc_upload"
    )
    if uploaded is None:
        st.info("영상을 올리면 처리 단계를 골라 원본과 결과를 비교할 수 있습니다. "
                "처리 이력을 남기려면 '케이스 영상'에서 고르세요.")
        st.stop()
    data, filename = uploaded.getvalue(), uploaded.name

try:
    image, meta = load_cached(data, filename)
except ImageFormatError as exc:
    st.error(str(exc))
    st.stop()

info = [meta.get("format", "").upper(), meta.get("modality") or "", f"{meta['width']}×{meta['height']}"]
if meta.get("window"):
    low, high = meta["window"]
    info.append(f"표시 범위(window) {low:g}~{high:g}")
st.caption(" · ".join(s for s in info if s))


def ai_section(db, image) -> None:
    """AI 기흉 판정(보조). 강조 보기 결과가 아니라 '원본' 영상에 대해 한 번 판정한다."""
    with st.container(border=True):
        st.markdown("**AI 기흉 판정 (보조)** · 원본 영상 기준")
        try:
            r = ai_cached(db, image)
        except AI.AIUnavailable as exc:
            st.info(f"{exc} 영상 처리 기능은 그대로 쓸 수 있습니다.")
            return
        a, b = st.columns([1, 2.4])
        a.metric("기흉 점수", f"{r['score']:.3f}", help="0~1, 클수록 기흉 쪽. 확률이 아니라 모델 점수입니다.")
        with b:
            if r["flag"]:
                st.markdown(
                    f'<span style="color:{RED};font-weight:600">기흉 의심 — 다시 확인하세요</span> '
                    f'(점수 {r["score"]:.3f} ≥ 기준 {r["threshold"]})', unsafe_allow_html=True)
            else:
                st.markdown(f"기흉 의심 낮음 (점수 {r['score']:.3f} < 기준 {r['threshold']})")
            st.caption(
                f"{AI.MODEL_NAME} · 출처 {AI.MODEL_SOURCE}. 진단이 아니라 놓친 소견을 다시 보게 하는 보조 경고입니다. "
                "정상을 의심으로 보거나 기흉을 놓칠 수 있고, 위치는 알려주지 않습니다."
                + (" · 저장된 판정 결과" if r.get("cached") else "")
            )


ai_section(db, image)

controls, viewer = st.columns([1, 2.6], gap="large")

with controls:
    steps = steps_input()
    roi = roi_input(image.shape)

with viewer:
    try:
        result, applied = run_cached(image, steps)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    if roi is not None:
        try:
            roi = validate_roi(roi, image.shape)
        except ValueError as exc:
            # 영상 밖으로 나간 ROI: 이유를 보여주고, 영상 비교는 ROI 없이 계속 보여준다
            st.error(f"{exc} — ROI 좌표를 고치면 통계가 다시 보입니다.")
            roi = None

    title = describe_steps(applied)
    show_image(image, key="proc_view", compare=result, titles=("원본", f"결과: {title}"), roi=roi)
    compare = compare_roi(image, result, roi) if roi is not None else None
    if compare is not None:
        show_roi_stats(compare, title)

    if picked is not None:
        history_section(db, case_id, image_doc, image, result, applied, roi, compare, meta.get("window"))
    else:
        st.caption("파일 올리기로 연 영상은 처리 이력을 저장하지 않습니다.")

    with st.expander("적용된 설정 (처리 이력에 저장될 값)"):
        st.caption("기본값까지 채운 실제 값과 알고리즘 버전입니다. 같은 설정이면 같은 결과를 다시 만들 수 있습니다.")
        st.json({"steps": applied, "roi": roi, "image_shape": list(image.shape), "window": meta.get("window")})
