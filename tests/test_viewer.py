import numpy as np
import pytest

from core.viewer import validate_images


def test_valid_pair_passes():
    img = np.zeros((4, 5), dtype=np.uint8)
    validate_images(img, img.copy())


def test_float_result_is_rejected():
    img = np.zeros((4, 5), dtype=np.uint8)
    with pytest.raises(ValueError, match="처리 결과 영상"):
        validate_images(img, img.astype(np.float32))


def test_different_size_result_is_rejected():
    img = np.zeros((4, 5), dtype=np.uint8)
    with pytest.raises(ValueError, match="크기"):
        validate_images(img, np.zeros((5, 5), dtype=np.uint8))


def test_color_original_is_rejected():
    with pytest.raises(ValueError, match="원본 영상"):
        validate_images(np.zeros((4, 5, 3), dtype=np.uint8))


# --- Issue #5: ROI 사각형 표시 ---
from core.viewer import _figure, roi_rect_shape


def test_roi_rect_wraps_pixel_edges():
    # x=10, w=5면 10~14번 열을 감싸야 하므로 9.5~14.5
    shape = roi_rect_shape({"x": 10, "y": 20, "w": 5, "h": 3})
    assert (shape["x0"], shape["x1"]) == (9.5, 14.5)
    assert (shape["y0"], shape["y1"]) == (19.5, 22.5)


def test_figure_draws_one_rect_when_roi_given():
    img = np.zeros((50, 60), dtype=np.uint8)
    fig = _figure(img, "", {"x": 1, "y": 2, "w": 3, "h": 4})
    assert len(fig.layout.shapes) == 1
    assert fig.layout.shapes[0].type == "rect"


def test_figure_has_no_rect_without_roi():
    img = np.zeros((50, 60), dtype=np.uint8)
    assert len(_figure(img, "").layout.shapes) == 0


# --- 전송량 줄이기: PNG로 보내기 ---

def test_figure_sends_png_not_number_array():
    img = np.zeros((50, 60), dtype=np.uint8)
    trace = _figure(img, "").data[0]
    assert trace.type == "image"
    assert trace.source.startswith("data:image/png;base64,")   # 무손실 PNG (JPEG 아님)


def test_png_is_smaller_than_number_array():
    """매끈한 영상(실제 X-ray처럼)은 PNG가 숫자 배열보다 훨씬 작다."""
    import plotly.express as px
    y, x = np.mgrid[0:512, 0:512]
    img = ((x + y) // 4 % 256).astype(np.uint8)
    as_array = len(px.imshow(img, zmin=0, zmax=255).to_json())
    as_png = len(_figure(img, "").to_json())
    assert as_png < as_array / 2


def test_roi_still_lines_up_with_png_pixels():
    """PNG로 바꿔도 픽셀 i의 중심이 좌표 i라서 ROI 사각형 위치는 그대로다."""
    img = np.zeros((50, 60), dtype=np.uint8)
    trace = _figure(img, "", {"x": 1, "y": 2, "w": 3, "h": 4}).data[0]
    assert trace.x0 in (None, 0) and trace.dx in (None, 1)
