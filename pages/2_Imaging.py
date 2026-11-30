"""흉막선 강조 보기, ROI 분석, 원본/결과 비교. 주인: 주연

흐름: 영상 올리기 → 처리 단계(1~3개) 고르기 → 원본·결과 비교 + ROI 통계·히스토그램
- 영상 읽기: core.image_io.load_image()  → 흑백 uint8 배열
- 처리: imaging.algorithms.run_steps()   → 단계를 순서대로 적용, 실제 적용 값 목록도 돌려줌
- 표시: core.viewer.show_image(원본, compare=결과, roi=ROI)
- 통계: imaging.roi.compare_roi()        → ROI 안 전·후·차이
케이스 영상 불러오기와 처리 이력 저장은 케이스 DB(#22)가 머지된 뒤 다음 PR에서 붙인다.
세션 키 접두어: proc_, roi_
"""
import pandas as pd
import streamlit as st

from core.auth import require_login
from core.image_io import SUPPORTED_FORMATS, ImageFormatError, load_image
from core.viewer import show_image
from imaging.algorithms import ALGORITHMS, MAX_STEPS, PARAM_SPECS, PRESETS, describe_steps, run_steps
from imaging.roi import compare_roi, validate_roi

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
    p1, p2 = st.columns(2)
    for col, name in zip((p1, p2), PRESETS):
        col.button(name, key=f"proc_preset_{name}", on_click=apply_preset, args=(name,), width="stretch")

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

def show_roi_stats(original, result, roi: dict, title: str) -> None:
    c = compare_roi(original, result, roi)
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

    st.markdown("**ROI 히스토그램** · 밝기(0~255)별 픽셀 수")
    hist = pd.DataFrame({"원본": c["before"]["histogram"], f"결과 ({title})": c["after"]["histogram"]})
    hist.index.name = "밝기"
    st.line_chart(hist, height=220)


# ======================================================================
# 화면
# ======================================================================

uploaded = st.file_uploader(
    "영상 파일 (DICOM·PNG·JPEG) — 열어보기만 하고 저장하지 않습니다", type=EXTS, key="proc_upload"
)
if uploaded is None:
    st.info("영상을 올리면 처리 단계를 골라 원본과 결과를 비교할 수 있습니다. "
            "케이스에 등록된 영상 불러오기는 다음 업데이트에서 추가됩니다.")
    st.stop()

try:
    image, meta = load_cached(uploaded.getvalue(), uploaded.name)
except ImageFormatError as exc:
    st.error(str(exc))
    st.stop()

info = [meta.get("format", "").upper(), meta.get("modality") or "", f"{meta['width']}×{meta['height']}"]
if meta.get("window"):
    low, high = meta["window"]
    info.append(f"표시 범위(window) {low:g}~{high:g}")
st.caption(" · ".join(s for s in info if s))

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
    if roi is not None:
        show_roi_stats(image, result, roi, title)

    with st.expander("적용된 설정 (처리 이력에 저장될 값)"):
        st.caption("기본값까지 채운 실제 값과 알고리즘 버전입니다. 같은 설정이면 같은 결과를 다시 만들 수 있습니다.")
        st.json({"steps": applied, "roi": roi, "image_shape": list(image.shape), "window": meta.get("window")})
