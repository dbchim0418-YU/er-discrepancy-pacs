"""기본 뷰어. 주인: 채민

show_image()는 uint8 배열을 받아 화면에 보여준다.
- 확대·축소: 마우스 휠 / 이동: 드래그 / 초기화: 더블클릭 또는 '화면 초기화' 버튼
- compare를 주면 원본과 결과를 나란히 보여준다(주연이 처리 결과 비교에 사용).
- roi를 주면 그 영역을 빨간 사각형으로 표시한다(Issue #5).
- 영상은 PNG로 압축해 보낸다(binary_string=True). 숫자 배열로 보내면 한 장에 수 MB라
  슬라이더를 움직일 때마다 화면이 끊겼다(주연 측정: 1024 영상 1.5MB → 0.63MB).
  대신 마우스를 올렸을 때 픽셀 값은 표시되지 않는다. 값은 ROI 통계로 확인한다.
- 영상 칸 배경은 어둡게(#0E1012) 둔다. 판독실 PACS처럼 영상만 잘 보이게 (주연 디자인 시안).
  형식은 imaging/roi.py와 같은 {"x", "y", "w", "h"}(픽셀, 왼쪽 위 기준)이고,
  검사도 같은 validate_roi()를 써서 통계 영역과 화면 표시 영역이 항상 같게 한다.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import plotly.graph_objects as go
from _plotly_utils.data_utils import image_array_to_data_uri
import streamlit as st

from imaging.roi import validate_roi

_PLOT_CONFIG = {
    "scrollZoom": True,
    "displaylogo": False,
    "modeBarButtonsToRemove": ["select2d", "lasso2d", "toImage"],
}


ROI_COLOR = "#FF5A4E"      # 주연 디자인 시안: 영상 위 ROI 표시
VIEWER_BG = "#0E1012"      # 영상 칸 배경
VIEWER_TEXT = "#A7ADB5"    # 영상 칸 제목 글자


def roi_rect_shape(roi: dict) -> dict:
    """검사를 통과한 ROI를 Plotly 사각형으로 바꾼다.

    px.imshow에서 픽셀 i의 중심 좌표가 i라서, 픽셀 경계에 맞추려고 0.5씩 뺀다.
    예: x=10, w=5 → 10~14번 열을 감싸는 9.5~14.5
    """
    return dict(
        type="rect",
        x0=roi["x"] - 0.5,
        y0=roi["y"] - 0.5,
        x1=roi["x"] + roi["w"] - 0.5,
        y1=roi["y"] + roi["h"] - 0.5,
        line=dict(color=ROI_COLOR, width=2),
        fillcolor="rgba(0,0,0,0)",
    )


@st.cache_data(show_spinner=False, max_entries=8)
def _png_uri(image: np.ndarray) -> str:
    # 큰 X-ray(약 2800×2300)는 PNG 만들기에 한 장 0.15~0.2초가 걸려서, 같은 영상이면 다시 만들지 않는다.
    # (영상처리 화면은 원본·결과 두 장을 매번 다시 그려서 메뉴를 누를 때마다 느렸다)
    return image_array_to_data_uri(image)


def _figure(image: np.ndarray, title: str, roi: Optional[dict] = None):
    # 숫자 배열 대신 PNG(무손실)로 보내 전송량을 줄인다. px.imshow(binary_string=True)와 같은 그림이다.
    fig = go.Figure(go.Image(source=_png_uri(image), name="0"))
    fig.update_traces(hovertemplate="x: %{x}<br>y: %{y}<extra></extra>")  # PNG라 픽셀 값은 없음
    fig.update_layout(
        title=dict(text=title, font=dict(color=VIEWER_TEXT, size=13)),
        dragmode="pan",
        paper_bgcolor=VIEWER_BG,
        plot_bgcolor=VIEWER_BG,
        margin=dict(l=0, r=0, t=40 if title else 0, b=0),
    )
    axis = dict(showticklabels=False, ticks="", showgrid=False, zeroline=False, showline=False)
    fig.update_xaxes(**axis)
    fig.update_yaxes(**axis)
    if roi is not None:
        fig.add_shape(**roi_rect_shape(roi))
    return fig


def _check_gray_uint8(image: np.ndarray, name: str) -> None:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 2:
        raise ValueError(f"{name}은(는) 흑백 uint8 2차원 배열이어야 합니다.")


def validate_images(image: np.ndarray, compare: Optional[np.ndarray] = None) -> None:
    """뷰어에 넣기 전 영상 형식 검사(개발 규칙 2번).

    알고리즘이 잘못된 결과를 넘기면 화면에 그려지기 전에 원인을 알려준다.
    """
    _check_gray_uint8(image, "원본 영상")
    if compare is not None:
        _check_gray_uint8(compare, "처리 결과 영상")
        if compare.shape != image.shape:
            raise ValueError(
                f"처리 결과 영상의 크기 {compare.shape}가 원본 {image.shape}과 다릅니다. "
                "알고리즘은 입력과 같은 크기를 돌려줘야 합니다."
            )


def show_image(
    image: np.ndarray,
    key: str,
    compare: Optional[np.ndarray] = None,
    titles: tuple[str, str] = ("원본", "처리 결과"),
    roi: Optional[dict] = None,
) -> None:
    """영상 표시. key는 화면마다 겹치지 않게 접두어를 붙인다(예: img_case_view).

    roi를 주면 원본과 처리 결과 양쪽에 같은 위치로 사각형을 그린다.
    영상 밖으로 나가는 ROI는 validate_roi()가 ValueError로 거절한다.
    """
    validate_images(image, compare)
    if roi is not None:
        roi = validate_roi(roi, image.shape)

    reset_key = f"img_reset_{key}"
    if st.button("화면 초기화", key=f"{key}_reset_btn"):
        st.session_state[reset_key] = st.session_state.get(reset_key, 0) + 1
    version = st.session_state.get(reset_key, 0)

    if compare is None:
        st.plotly_chart(_figure(image, "", roi), config=_PLOT_CONFIG, key=f"{key}_{version}")
        return

    left, right = st.columns(2)
    with left:
        st.plotly_chart(_figure(image, titles[0], roi), config=_PLOT_CONFIG, key=f"{key}_a_{version}")
    with right:
        st.plotly_chart(_figure(compare, titles[1], roi), config=_PLOT_CONFIG, key=f"{key}_b_{version}")
