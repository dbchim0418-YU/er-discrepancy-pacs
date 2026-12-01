"""모의(가짜) DICOM 만들기. 주인: 채민 (팀 공용)

이 프로젝트는 DICOM만 받는다(교수님 조건: PNG 사용·변환 금지, 메타데이터 사용).
테스트나 실험용 케이스 입력 스크립트에서 영상이 필요하면 PNG 대신 이걸로 DICOM을 만든다.
만든 영상은 실제 환자 영상이 아니다(환자 정보 태그도 넣지 않는다).

    from scripts.mock_dicom import dicom_bytes
    data = dicom_bytes()                                  # 8×10 흉부 X-ray(CR, CHEST, PA)
    data = dicom_bytes(pixels)                            # 직접 만든 그림(0~255 또는 0~65535 배열)
    data = dicom_bytes(modality="CT")                      # 업로드 검사 실패 시험
"""
from __future__ import annotations

import io
from typing import Optional

import numpy as np


def dicom_bytes(
    pixels: Optional[np.ndarray] = None,
    *,
    shape: tuple[int, int] = (8, 10),
    modality: Optional[str] = "CR",
    body_part: Optional[str] = "CHEST",
    view_position: Optional[str] = "PA",
    pixel_spacing: Optional[tuple[float, float]] = (0.14, 0.14),
    photometric: str = "MONOCHROME2",
    sop_instance_uid: Optional[str] = None,
    window: Optional[tuple[float, float]] = None,
) -> bytes:
    """최소 DICOM(16비트 흑백) 바이트. None을 넣은 태그는 아예 넣지 않는다(태그 없는 파일 시험용)."""
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    if pixels is None:
        pixels = np.zeros(shape, dtype=np.uint16)
    pixels = np.clip(np.asarray(pixels), 0, 65535)
    uid = sop_instance_uid or generate_uid()
    cr_image_storage = "1.2.840.10008.5.1.4.1.1.1"   # Computed Radiography Image Storage

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = cr_image_storage
    meta.MediaStorageSOPInstanceUID = uid
    meta.TransferSyntaxUID = ExplicitVRLittleEndian

    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = cr_image_storage
    ds.SOPInstanceUID = uid
    if modality is not None:
        ds.Modality = modality
    if body_part is not None:
        ds.BodyPartExamined = body_part
    if view_position is not None:
        ds.ViewPosition = view_position
    if pixel_spacing is not None:
        ds.PixelSpacing = [str(v) for v in pixel_spacing]
    if window is not None:
        ds.WindowCenter, ds.WindowWidth = str(window[0]), str(window[1])
    ds.Rows, ds.Columns = pixels.shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = photometric
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.PixelData = pixels.astype(np.uint16).tobytes()

    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()
