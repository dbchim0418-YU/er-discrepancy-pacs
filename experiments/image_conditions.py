"""실험 8. 밝기·잡음 조건이 다른 영상에서 알고리즘 4종 비교 (공개 테스트 영상) — 작성: 예찬, 보고서 03장 보강

질문: 같은 원본을 "어둡고 대비가 낮은 영상", "잡음이 많은 영상"으로 바꿨을 때
      각 알고리즘의 효과(대비·잡음·선명도)가 어떻게 달라지나? (안내문 5쪽 "조건이 다른 영상에 적용")
조건 (같은 원본 RG1_UNCR.dcm에서 만든다. 실제로 다르게 촬영한 영상이 아니라 조건을 흉내 낸 것)
  원본          load_image() 결과 그대로
  어둡고 저대비  원본 × 0.5 (평균 밝기와 밝기 범위가 절반, 노출 부족을 흉내)
  잡음 추가     원본 + 가우시안 잡음(표준편차 8, 시드 0), 0~255로 자름
처리 (앱 기본값 그대로, imaging.algorithms.process / run_steps)
  CLAHE(clip 2, tile 8) · Gaussian(ksize 5) · Unsharp(amount 1, ksize 5) · Sobel(clip 99)
  · 흉막선 강조 프리셋(CLAHE → Gaussian) · 경계 보기 프리셋(Gaussian 7 → Sobel)
지표 (실험 1·2와 같은 정의, 표시 밝기 0~255 기준)
  대비   = 영상 가운데 영역(가로·세로 절반)의 밝기 표준편차
  잡음   = 원래 크기 영역(1100:1500, 900:1300)에서 std(영상 − GaussianBlur 5×5)
  선명도 = 가운데 영역 Sobel 크기 평균
실행: 저장소 폴더에서  .venv/bin/python experiments/image_conditions.py
"""
import cv2
import numpy as np
from PIL import Image, ImageDraw

from _common import out_path, public_xray
from imaging.algorithms import PRESETS, process, run_steps

SEED = 0
NOISE_STD = 8.0
DARK_SCALE = 0.5


def noise(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return float((x - cv2.GaussianBlur(x, (5, 5), 0)).std())


def sharpness(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return float(np.hypot(cv2.Sobel(x, cv2.CV_64F, 1, 0), cv2.Sobel(x, cv2.CV_64F, 0, 1)).mean())


def make_conditions(image: np.ndarray) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(SEED)
    noisy = image.astype(np.float64) + rng.normal(0, NOISE_STD, image.shape)
    return {
        "original": image,
        "dark": np.round(image.astype(np.float64) * DARK_SCALE).astype(np.uint8),
        "noisy": np.clip(np.round(noisy), 0, 255).astype(np.uint8),
    }


PROCESSINGS = {
    "none": None,
    "CLAHE": {"algorithm": "clahe", "clip_limit": 2.0, "tile_size": 8},
    "Gaussian": {"algorithm": "gaussian", "ksize": 5, "sigma": 0.0},
    "Unsharp": {"algorithm": "unsharp", "amount": 1.0, "ksize": 5, "sigma": 0.0},
    "Sobel": {"algorithm": "sobel", "ksize": 3, "clip_percent": 99.0},
    "preset": "흉막선 강조",
    "edge": "경계 보기",
}


def apply(image: np.ndarray, how) -> np.ndarray:
    if how is None:
        return image
    if isinstance(how, str):
        return run_steps(image, PRESETS[how])[0]
    return process(image, how)


def main() -> None:
    image, _ = public_xray()
    h, w = image.shape
    center = (slice(h // 4, h // 4 + h // 2), slice(w // 4, w // 4 + w // 2))
    crop = (slice(1100, 1500), slice(900, 1300))

    results = {}
    print(f"영상: RG1_UNCR.dcm {w}×{h}, 잡음 표준편차 {NOISE_STD:g}(시드 {SEED}), 어둡게 ×{DARK_SCALE:g}\n")
    print(f"{'조건':<10}{'처리':<10}{'평균 밝기':>9}{'대비':>8}{'잡음':>8}{'선명도':>9}")
    for cname, cimg in make_conditions(image).items():
        for pname, how in PROCESSINGS.items():
            out = apply(cimg, how)
            results[(cname, pname)] = out
            if pname in ("Sobel", "edge"):   # Sobel·경계 보기 결과는 경계 세기 영상이라 밝기·대비 지표를 그대로 비교하지 않는다
                bright = float((out[center] >= 128).mean() * 100)
                print(f"{cname:<10}{pname:<10}{'':>9}{'':>8}{'':>8}{'':>9}   밝은 경계 픽셀 {bright:.1f}%")
                continue
            print(f"{cname:<10}{pname:<10}{out.mean():>9.1f}{out[center].std():>8.1f}"
                  f"{noise(out[crop]):>8.2f}{sharpness(out[center]):>9.2f}")
        print()

    # 비교 그림: 행 = 조건, 열 = 처리 (폐 위쪽 영역을 잘라 원래 크기의 1/2로)
    region = (slice(250, 1050), slice(150, 950))
    rows, cols = ["original", "dark", "noisy"], list(PROCESSINGS)
    tile = 400
    canvas = Image.new("L", (tile * len(cols), (tile + 24) * len(rows)), 255)
    draw = ImageDraw.Draw(canvas)
    for r, cname in enumerate(rows):
        for c, pname in enumerate(cols):
            img = Image.fromarray(results[(cname, pname)][region]).resize((tile, tile))
            x, y = c * tile, r * (tile + 24)
            canvas.paste(img, (x, y + 24))
            draw.text((x + 6, y + 6), f"{cname} / {pname}", fill=0)
    canvas.save(out_path("image_conditions.png"))
    print(f"비교 이미지: {out_path('image_conditions.png')}")


if __name__ == "__main__":
    main()
