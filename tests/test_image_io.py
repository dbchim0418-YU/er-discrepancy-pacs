import io

import numpy as np
import pytest
from PIL import Image

from core.image_io import ImageFormatError, check_chest_xray, detect_format, load_image
from core.ui import dicom_summary
from tests.dicom_helpers import dicom_bytes


def _dicom_bytes(pixels: np.ndarray, photometric: str = "MONOCHROME2") -> bytes:
    """테스트용 최소 DICOM (공용 도우미 tests/dicom_helpers.py, 장비 종류는 DX)."""
    return dicom_bytes(pixels, photometric=photometric, modality="DX")


def test_unsupported_extension_is_rejected():
    with pytest.raises(ImageFormatError, match="지원하지 않는 형식"):
        detect_format("report.pdf")


@pytest.mark.parametrize("name", ["a.png", "a.jpg", "a.jpeg"])
def test_png_and_jpeg_are_rejected(name):
    """교수님 조건(2026-12-01): DICOM만 사용. PNG·JPEG는 확장자 단계에서 거절한다."""
    buf = io.BytesIO()
    Image.fromarray(np.zeros((4, 5), dtype=np.uint8)).save(buf, format="PNG")
    with pytest.raises(ImageFormatError, match="DICOM 파일만"):
        load_image(buf.getvalue(), filename=name)


def test_png_renamed_to_dcm_is_rejected():
    """확장자만 .dcm으로 바꾼 PNG도 DICOM으로 읽히지 않아 거절된다."""
    buf = io.BytesIO()
    Image.fromarray(np.zeros((4, 5), dtype=np.uint8)).save(buf, format="PNG")
    with pytest.raises(ImageFormatError, match="읽을 수 없습니다"):
        load_image(buf.getvalue(), filename="fake.dcm")


def test_broken_file_is_rejected():
    with pytest.raises(ImageFormatError, match="읽을 수 없습니다"):
        load_image(b"not an image", filename="a.dcm")


def test_dicom_is_scaled_to_0_255():
    pixels = np.array([[0, 1000], [2000, 4000]])
    image, meta = load_image(_dicom_bytes(pixels), filename="a.dcm")
    assert image.dtype == np.uint8
    assert image.min() == 0 and image.max() == 255
    assert meta["format"] == "dicom" and meta["modality"] == "DX"


def test_monochrome1_is_inverted():
    # MONOCHROME1은 값이 작을수록 밝게 보여야 한다
    pixels = np.array([[0, 4000]])
    mono2, _ = load_image(_dicom_bytes(pixels, "MONOCHROME2"), filename="a.dcm")
    mono1, _ = load_image(_dicom_bytes(pixels, "MONOCHROME1"), filename="b.dcm")
    assert mono2[0, 0] == 0 and mono2[0, 1] == 255
    assert mono1[0, 0] == 255 and mono1[0, 1] == 0


def test_first_handles_string_and_multivalue():
    # 리뷰 반영: "40"이 4.0이 되던 문제
    from core.image_io import _first
    assert _first("40") == 40.0
    assert _first(["40", "400"]) == 40.0
    assert _first(1500) == 1500.0



# ----- DICOM 메타데이터 -----

def test_metadata_is_read():
    data = dicom_bytes(shape=(6, 7), modality="CR", body_part="CHEST", view_position="AP",
                       pixel_spacing=(0.143, 0.143), sop_instance_uid="1.2.3.4")
    _, meta = load_image(data, filename="a.dcm")
    assert (meta["modality"], meta["body_part"], meta["view_position"]) == ("CR", "CHEST", "AP")
    assert meta["pixel_spacing"] == [0.143, 0.143]
    assert meta["sop_instance_uid"] == "1.2.3.4"
    assert meta["transfer_syntax"] == "Explicit VR Little Endian"
    assert (meta["width"], meta["height"], meta["bits_stored"]) == (7, 6, 16)


def test_missing_tags_become_empty_or_none():
    data = dicom_bytes(modality=None, body_part=None, view_position=None, pixel_spacing=None)
    _, meta = load_image(data, filename="a.dcm")
    assert (meta["modality"], meta["body_part"], meta["view_position"], meta["pixel_spacing"]) == ("", "", "", None)


@pytest.mark.parametrize("modality, body_part, ok", [
    ("CR", "CHEST", True),
    ("DX", "THORAX", True),
    ("DX", "", True),            # 촬영 부위를 안 적는 장비도 있어 통과
    ("RG", "CHEST", True),       # 일반 방사선 촬영 (pydicom 공개 테스트 영상 RG1_UNCR 등)
    ("CT", "CHEST", False),      # 흉부라도 CT는 대상 아님
    ("", "CHEST", False),        # 장비 종류 정보 없음
    ("CR", "HAND", False),
])
def test_check_chest_xray(modality, body_part, ok):
    meta = {"modality": modality, "body_part": body_part}
    if ok:
        check_chest_xray(meta)
    else:
        with pytest.raises(ImageFormatError):
            check_chest_xray(meta)


def test_dicom_summary():
    meta = {"modality": "CR", "body_part": "CHEST", "view_position": "AP",
            "pixel_spacing": [0.143, 0.143], "width": 1024, "height": 1024}
    assert dicom_summary(meta) == "CR · CHEST · AP(누워서·앉아서 앞→뒤) · 픽셀 간격 0.143 mm · 1024×1024"
    assert "정보 없음" in dicom_summary({})              # DICOM만 받기 전 기록도 화면이 깨지지 않음
    # 헤더 픽셀 간격이 0인 영상(RG1_UNCR)은 "0.000 mm"가 아니라 "정보 없음"
    assert "픽셀 간격 정보 없음" in dicom_summary({**meta, "pixel_spacing": [0.0, 0.0]})
