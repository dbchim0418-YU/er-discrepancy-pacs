"""실험 1. CLAHE clip_limit 1·2·4·8 비교 (공개 테스트 영상) — PR #9

질문: clip_limit을 키우면 대비는 얼마나 오르고, 잡음은 얼마나 커지나? → 기본값 근거
지표
  대비 = 영상 가운데 영역(폐야 쪽, 가로·세로 절반)의 밝기 표준편차
  잡음 = 원래 크기 확대 영역에서 std(영상 − GaussianBlur 5×5)  (미세한 자글자글함만 남긴 값)
실행: 저장소 폴더에서  .venv/bin/python experiments/clahe_clip_limit.py
"""
import cv2
import numpy as np
from PIL import Image, ImageDraw

from _common import out_path, public_xray
from imaging.algorithms import process

CLIPS = [1.0, 2.0, 4.0, 8.0]


def noise(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return float((x - cv2.GaussianBlur(x, (5, 5), 0)).std())


image, _ = public_xray()
h, w = image.shape
center = (slice(h // 4, h // 4 + h // 2), slice(w // 4, w // 4 + w // 2))
crop = (slice(1100, 1500), slice(900, 1300))   # 원래 크기로 본 영역(잡음 확인)

print(f"영상: RG1_UNCR.dcm {w}×{h}\n")
print(f"{'설정':<14}{'전체 std':>10}{'가운데 std(대비)':>18}{'잡음':>8}")
print(f"{'원본':<14}{image.std():>10.1f}{image[center].std():>18.1f}{noise(image[crop]):>8.2f}")
tiles = [("original", image)]
for clip in CLIPS:
    out = process(image, {"algorithm": "clahe", "clip_limit": clip, "tile_size": 8})
    tiles.append((f"clip {clip:g}", out))
    print(f"{'clip ' + format(clip, 'g'):<14}{out.std():>10.1f}{out[center].std():>18.1f}{noise(out[crop]):>8.2f}")

small = [(t, Image.fromarray(a).resize((w // 4, h // 4))) for t, a in tiles]
canvas = Image.new("L", (sum(s.width for _, s in small), small[0][1].height + 30), 255)
draw, x = ImageDraw.Draw(canvas), 0
for title, s in small:
    canvas.paste(s, (x, 30))
    draw.text((x + 10, 8), title, fill=0)
    x += s.width
canvas.save(out_path("clahe_clip_limit.png"))
print(f"\n비교 이미지: {out_path('clahe_clip_limit.png')}")
