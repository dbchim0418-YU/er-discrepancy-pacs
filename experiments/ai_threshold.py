"""실험 6. AI 기흉 분류 모델 비교와 경고 기준값 (실제 SIIM-ACR 영상) — PR (AI 연결)

질문 1: TorchXRayVision 공개 사전학습 모델 중 어느 것을 쓸까? (DenseNet121-224 vs ResNet50-512)
질문 2: "기흉 의심" 경고 기준값을 몇으로 둘까?
방법: 기준을 정하는 영상과 성능을 재는 영상을 나눈다(같은 영상으로 정하고 재면 숫자가 좋게 나온다 — PR #51 리뷰, 채민).
  ① 기준 정하기 세트: SIIM 학습 영상에서 기흉 300 + 정상 300 (시드 11) → 두 모델 비교, ResNet 기준값 표 → 0.05 선택
  ② 성능 재기 세트: ①과 겹치지 않는 기흉 300 + 정상 300 (시드 12) → 0.05를 고정하고 성능만 잰다
지표: AUC(기흉 점수가 정상 점수보다 높을 확률), 기준값별 민감도(기흉을 찾은 비율)·특이도(정상을 정상으로 본 비율)
주의: ResNet50-512는 학습 데이터에 SIIM이 포함돼(가중치 이름 pc-nih-rsna-siim-vin) 여기서 잰 성능은 과대평가일 수 있다.
      SIIM 영상은 NIH ChestX-ray14 출신이고 두 모델 모두 NIH로 학습해서 DenseNet 결과도 과대평가일 수 있다.
준비: data/siim/train-rle.csv, data/siim/dicom-images-train/ + torch·torchxrayvision (가중치는 처음 실행 때 자동 다운로드)
실행: 저장소 폴더에서  .venv/bin/python experiments/ai_threshold.py   (몇 분 걸림)
"""
import random
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from core.image_io import load_image  # noqa: E402
from imaging.rle import case_mask, load_rle_csv  # noqa: E402

SIIM = REPO / "data" / "siim"
if not (SIIM / "train-rle.csv").exists():
    raise SystemExit("data/siim/train-rle.csv가 없습니다. experiments/README.md를 보고 SIIM 데이터를 받아 주세요.")

import torch  # noqa: E402
import torchvision  # noqa: E402
import torchxrayvision as xrv  # noqa: E402

cases = load_rle_csv(SIIM / "train-rle.csv")
dicoms = {p.stem: p for p in (SIIM / "dicom-images-train").rglob("*.dcm")}
pos = sorted(i for i, rs in cases.items() if i in dicoms and any(x.strip() != "-1" for x in rs))
neg = sorted(i for i, rs in cases.items() if i in dicoms and all(x.strip() == "-1" for x in rs))
random.seed(11)
TUNE = (random.sample(pos, 300), random.sample(neg, 300))
used = set(TUNE[0]) | set(TUNE[1])
random.seed(12)
EVAL = (random.sample([i for i in pos if i not in used], 300), random.sample([i for i in neg if i not in used], 300))
assert not (set(EVAL[0]) | set(EVAL[1])) & used      # 두 세트는 겹치지 않는다
THRESHOLD = 0.05                                      # imaging/ai.py와 같은 값 (① 세트에서 정함)

area = {i: int(case_mask([x for x in cases[i] if x.strip() != "-1"], 1024, 1024).sum()) for i in TUNE[0] + EVAL[0]}
small_cut = np.median([area[i] for i in TUNE[0]])     # 작은 기흉 기준도 ① 세트에서 정한다


def load(i):
    return load_image(dicoms[i].read_bytes(), dicoms[i].name)[0]


def scorer(kind: str):
    model, size = ((xrv.models.DenseNet(weights="densenet121-res224-all"), 224) if kind == "densenet"
                   else (xrv.models.ResNet(weights="resnet50-res512-all"), 512))
    model.eval()
    tf = torchvision.transforms.Compose([xrv.datasets.XRayCenterCrop(), xrv.datasets.XRayResizer(size)])
    k = model.pathologies.index("Pneumothorax")

    def score(img):
        x = tf(xrv.utils.normalize(img.astype(np.float32), 255)[None, ...])
        with torch.no_grad():
            return float(model(torch.from_numpy(x)[None, ...])[0, k])
    return score


def auc(a, b):
    a, b = np.asarray(a)[:, None], np.asarray(b)[None, :]
    return float((a > b).mean() + 0.5 * (a == b).mean())


def pct(mask) -> str:
    return f"{np.mean(mask) * 100:.0f}% ({int(np.sum(mask))}/{len(mask)})"


for title, (P, N) in (("① 기준 정하기 세트 (시드 11)", TUNE), ("② 성능 재기 세트 (시드 12, ①과 겹치지 않음)", EVAL)):
    print(f"\n===== {title}: 기흉 {len(P)} + 정상 {len(N)}")
    imgs = {i: load(i) for i in P + N}
    for kind in ("densenet", "resnet"):
        score = scorer(kind)
        sp = np.array([score(imgs[i]) for i in P])
        sn = np.array([score(imgs[i]) for i in N])
        small = np.array([s for i, s in zip(P, sp) if area[i] <= small_cut])
        name = ("DenseNet121-224 (SIIM 라벨로 학습 안 함, NIH 영상은 겹칠 수 있음)" if kind == "densenet"
                else "ResNet50-512 (학습 데이터에 SIIM 포함)")
        print(f"[{name}]  AUC {auc(sp, sn):.3f} / 작은 기흉(면적 ≤ {small_cut:.0f}px) AUC {auc(small, sn):.3f}")
        if kind != "resnet":
            continue
        if P is TUNE[0]:
            print(f"  {'기준':>5} | {'민감도':>6} {'작은 기흉':>8} | {'특이도':>6}")
            for th in [0.03, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3, 0.5]:
                print(f"  {th:>5} | {np.mean(sp >= th) * 100:>5.0f}% {np.mean(small >= th) * 100:>7.0f}% "
                      f"| {np.mean(sn < th) * 100:>5.0f}%")
        else:
            print(f"  기준 {THRESHOLD} 고정: 기흉 찾음 {pct(sp >= THRESHOLD)}, 작은 기흉 {pct(small >= THRESHOLD)}, "
                  f"정상 맞힘 {pct(sn < THRESHOLD)}")
