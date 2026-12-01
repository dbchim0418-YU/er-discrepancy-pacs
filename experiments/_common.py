"""실험 스크립트 공통 설정. 주인: 주연

- 저장소 폴더를 import 경로에 넣어 core/, imaging/을 그대로 쓴다(앱과 같은 코드로 실험).
- 결과 이미지는 data/experiments/에 저장한다. data/는 .gitignore라 GitHub에 올라가지 않는다.
  (SIIM-ACR 영상은 재배포 금지라 결과 그림도 올리지 않는다. 숫자만 README에 남긴다)
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

OUT = REPO / "data" / "experiments"
SIIM = REPO / "data" / "siim"          # Kaggle jesperdramsch/siim-acr-pneumothorax-segmentation-data 압축 푼 곳


def out_path(name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    return OUT / name


def public_xray():
    """pydicom에 들어 있는 공개 테스트용 흉부 X-ray(CR, RG1_UNCR.dcm, 1841×1955)."""
    from pydicom.data import get_testdata_file

    from core.image_io import load_image

    return load_image(get_testdata_file("RG1_UNCR.dcm"))


def require_siim() -> None:
    if not (SIIM / "train-rle.csv").exists():
        raise SystemExit(
            f"{SIIM}/train-rle.csv가 없습니다. Kaggle에서 SIIM-ACR 데이터를 받아 data/siim/에 풀어 주세요 "
            "(experiments/README.md 참고)."
        )
