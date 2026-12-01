"""영상 읽기. 주인: 채민

모든 영상을 흑백 uint8(0~255) NumPy 배열로 바꾸는 곳은 이 파일 하나뿐이다(개발 규칙 2번).
뷰어와 알고리즘은 load_image()가 돌려준 배열만 쓴다.

DICOM만 받는다 (교수님 조건, 2026-12-01): PNG·JPEG는 받지도 변환해서 쓰지도 않는다.
DICOM 메타데이터(장비 종류, 촬영 부위·방향, 픽셀 간격, 영상 고유번호 등)를 함께 읽어
업로드 검사(check_chest_xray)와 저장(images 문서)·표시에 쓴다.

DICOM 변환 순서: 픽셀 읽기 → Rescale Slope/Intercept → windowing → MONOCHROME1이면 반전 → 0~255
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional, Union

import numpy as np

SUPPORTED_FORMATS = {
    ".dcm": "dicom",
    ".dicom": "dicom",
}

# 흉부 X-ray로 받는 값. Modality: CR(컴퓨터 방사선)·DX(디지털 X-ray)·RG(일반 방사선 촬영)
XRAY_MODALITIES = {"CR", "DX", "RG"}
CHEST_BODY_PARTS = {"CHEST", "THORAX"}

Source = Union[str, Path, bytes]


class ImageFormatError(ValueError):
    """지원하지 않거나 읽을 수 없는 파일. 메시지를 화면에 그대로 보여준다."""


def detect_format(filename: str) -> str:
    """파일 이름의 확장자로 형식을 판단한다. 지원하지 않으면 ImageFormatError."""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_FORMATS:
        allowed = ", ".join(sorted(SUPPORTED_FORMATS))
        raise ImageFormatError(
            f"지원하지 않는 형식입니다({ext or '확장자 없음'}). DICOM 파일만 올릴 수 있습니다({allowed})."
        )
    return SUPPORTED_FORMATS[ext]


def load_image(source: Source, filename: str | None = None) -> tuple[np.ndarray, dict]:
    """영상을 읽어 (흑백 uint8 배열, 메타데이터 dict)를 돌려준다.

    source: 파일 경로 또는 바이트(업로드한 파일 내용)
    filename: source가 바이트일 때 형식 판단용 파일 이름
    """
    if isinstance(source, (str, Path)):
        filename = filename or str(source)
        data = Path(source).read_bytes()
    else:
        data = source
        if filename is None:
            raise ValueError("바이트로 읽을 때는 filename이 필요합니다.")

    fmt = detect_format(filename)
    try:
        image, meta = _load_dicom(data)
    except ImageFormatError:
        raise
    except Exception as exc:
        raise ImageFormatError(f"파일을 읽을 수 없습니다. 손상되었거나 형식이 다릅니다. ({exc})") from exc

    meta["format"] = fmt
    meta["height"], meta["width"] = image.shape
    return image, meta


# ----- DICOM -----

def _first(value):
    """DICOM 다중값(MultiValue)이면 첫 값을 쓴다.

    문자열은 value[0]이 첫 글자가 되므로("40" → "4") 바로 숫자로 바꾼다.
    """
    if isinstance(value, (str, bytes)):
        return float(value)
    try:
        return float(value[0])
    except (TypeError, IndexError):
        return float(value)


def _load_dicom(data: bytes) -> tuple[np.ndarray, dict]:
    import pydicom

    ds = pydicom.dcmread(io.BytesIO(data))
    if "PixelData" not in ds:
        raise ImageFormatError("영상 픽셀이 없는 DICOM입니다(예: 보고서·윤곽 객체).")

    arr = ds.pixel_array.astype(np.float32)
    photometric = str(getattr(ds, "PhotometricInterpretation", "MONOCHROME2"))
    frames = int(getattr(ds, "NumberOfFrames", 1) or 1)

    # 여러 프레임이면 첫 프레임, 컬러면 흑백으로
    if frames > 1:
        arr = arr[0]
    if arr.ndim == 3:
        arr = arr[..., :3].mean(axis=-1)

    # 저장값 → 실제 값 (CT는 HU)
    slope = float(getattr(ds, "RescaleSlope", 1) or 1)
    intercept = float(getattr(ds, "RescaleIntercept", 0) or 0)
    arr = arr * slope + intercept

    # windowing: 헤더 값이 있으면 쓰고, 없으면 최솟값~최댓값
    center = getattr(ds, "WindowCenter", None)
    width = getattr(ds, "WindowWidth", None)
    if center is not None and width is not None and _first(width) > 0:
        c, w = _first(center), _first(width)
        low, high = c - w / 2, c + w / 2
    else:
        low, high = float(arr.min()), float(arr.max())
    image = _to_uint8(arr, low, high)

    # MONOCHROME1은 값이 클수록 어둡게 보여야 하므로 반전
    if photometric == "MONOCHROME1":
        image = 255 - image

    # 픽셀 간격(mm/픽셀): PixelSpacing이 없으면 CR·DX에서 흔한 ImagerPixelSpacing을 쓴다
    spacing = getattr(ds, "PixelSpacing", None) or getattr(ds, "ImagerPixelSpacing", None)
    meta = {
        "modality": str(getattr(ds, "Modality", "")).strip().upper(),
        "body_part": str(getattr(ds, "BodyPartExamined", "")).strip().upper(),
        "view_position": str(getattr(ds, "ViewPosition", "")).strip().upper(),
        "photometric": photometric,
        "frames": frames,
        "pixel_spacing": [float(v) for v in spacing] if spacing else None,
        "window": [low, high],
        "sop_instance_uid": str(getattr(ds, "SOPInstanceUID", "")) or None,
        "transfer_syntax": _transfer_syntax_name(ds),
        "bits_stored": int(getattr(ds, "BitsStored", 0) or 0) or None,
    }
    return image, meta


def _transfer_syntax_name(ds) -> Optional[str]:
    try:
        return ds.file_meta.TransferSyntaxUID.name
    except AttributeError:
        return None


def check_chest_xray(meta: dict) -> None:
    """흉부 X-ray DICOM인지 확인한다. 아니면 ImageFormatError (메시지를 화면에 그대로 보여준다).

    - Modality가 CR·DX·RG가 아니면 거절 (CT·MR 등은 이 시스템 대상이 아님)
    - BodyPartExamined가 적혀 있는데 흉부(CHEST·THORAX)가 아니면 거절. 비어 있으면 통과(태그를 안 쓰는 장비도 있음)
    """
    modality = meta.get("modality") or ""
    if modality not in XRAY_MODALITIES:
        shown = modality or "정보 없음"
        raise ImageFormatError(f"흉부 X-ray(CR·DX·RG) DICOM만 올릴 수 있습니다. 이 파일의 장비 종류(Modality): {shown}")
    body = meta.get("body_part") or ""
    if body and body not in CHEST_BODY_PARTS:
        raise ImageFormatError(f"흉부 영상만 올릴 수 있습니다. 이 파일의 촬영 부위(BodyPartExamined): {body}")


# ----- 공통 -----

def _to_uint8(arr: np.ndarray, low: float, high: float) -> np.ndarray:
    if high <= low:
        return np.zeros(arr.shape, dtype=np.uint8)
    scaled = (np.clip(arr, low, high) - low) / (high - low) * 255.0
    return np.round(scaled).astype(np.uint8)


def to_png_bytes(image: np.ndarray) -> bytes:
    """uint8 배열을 PNG 바이트로. 처리 결과(강조 화면) 저장용. 입력 영상으로는 쓰지 않는다."""
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(image).save(buf, format="PNG")
    return buf.getvalue()
