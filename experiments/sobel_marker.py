"""실험 3. Sobel 표시 기준: 최댓값(버전 1) vs 상위 99%(버전 2), 가짜 마커 유무 (공개 테스트 영상) — PR #26

질문: L/R 마커처럼 아주 밝은 물체가 있으면 최댓값 기준 Sobel에서 폐 경계가 묻히나? 상위 99% 기준이면 나아지나?
방법: 공개 테스트 영상에 흰 사각형(마커 흉내)을 넣고, Gaussian 7 → Sobel(clip 100 / 99)의 폐 영역 평균 밝기를 비교
실행: 저장소 폴더에서  .venv/bin/python experiments/sobel_marker.py
"""
from PIL import Image, ImageDraw

from _common import out_path, public_xray
from imaging.algorithms import process

image, _ = public_xray()
with_marker = image.copy()
with_marker[80:200, 80:200] = 0       # 마커 테두리(검정)
with_marker[95:185, 95:185] = 255     # 마커 글자(흰색) → 아주 센 경계
lung = (slice(500, 1300), slice(1200, 1600))


def sobel(img, clip):
    smooth = process(img, {"algorithm": "gaussian", "ksize": 7})
    return process(smooth, {"algorithm": "sobel", "clip_percent": clip})


print(f"{'':<12}{'clip 100 (예전)':>16}{'clip 99 (지금)':>16}   ← 폐 영역 Sobel 밝기 평균")
results = {}
for name, img in [("마커 없음", image), ("마커 있음", with_marker)]:
    a, b = sobel(img, 100), sobel(img, 99)
    results[name] = (a, b)
    print(f"{name:<12}{a[lung].mean():>16.1f}{b[lung].mean():>16.1f}")

a, b = results["마커 있음"]
w, h = a[lung].shape[1], a[lung].shape[0]
canvas = Image.new("L", (w * 2, h + 30), 255)
draw = ImageDraw.Draw(canvas)
for i, (title, t) in enumerate([("marker + clip 100 (v1)", a[lung]), ("marker + clip 99 (v2)", b[lung])]):
    canvas.paste(Image.fromarray(t), (i * w, 30))
    draw.text((i * w + 10, 8), title, fill=0)
canvas.save(out_path("sobel_marker.png"))
print(f"\n비교 이미지: {out_path('sobel_marker.png')}")
