"""화면 공통 표시 규칙. 주인: 채민

주연 디자인 원칙: 빨강·라임은 불일치 상태를 나타낼 때 쓴다 (12/11 검은 판 디자인으로 주황 → 라임).
(표에 색이 보이면 곧 "확인할 것"이라는 뜻)
"""
from __future__ import annotations

# 12/11 검은 판 디자인에 맞춤 (홈 불일치 대조판과 같은 색): 중대 = 빨강, 경미 = 라임
RED = "#FF6B6F"      # 중대 불일치 · 기한 초과 (검은 바탕에서 읽히는 밝은 빨강)
LIME = "#CDF545"     # 경미 불일치 (홈 대조판의 '경미' 알약과 같은 색)
MUTED = "#5B6168"    # 보조 글자

DISCLAIMER = "교육용 프로토타입 · 모의 케이스만 사용 · 실제 진단 목적이 아님"
GRADE_LABELS = {None: "-", "major": "중대", "minor": "경미"}

_GRADE_CELL = {   # 칸 바탕은 검은 표 위에서 튀지 않게 아주 어두운 같은 색 계열
    "중대": f"color:{RED};background-color:#2E1416;font-weight:600",
    "경미": f"color:{LIME};background-color:#1F2610;font-weight:600",
}


def grade_cell_style(label: str) -> str:
    """표의 '불일치' 칸 스타일 (pandas Styler.map 용). 중대·경미가 아니면 빈 문자열."""
    return _GRADE_CELL.get(label, "")


def overdue_cell_style(text: str) -> str:
    """표의 '재연락 기한' 칸 스타일. 'N시간 초과'면 빨간 굵은 글자."""
    return f"color:{RED};font-weight:600" if text.endswith("초과") else ""


VIEW_LABELS = {"PA": "PA(서서 뒤→앞)", "AP": "AP(누워서·앉아서 앞→뒤)", "LL": "측면", "LATERAL": "측면"}


def dicom_summary(meta: dict) -> str:
    """DICOM 메타데이터 한 줄 요약. images 문서나 load_image()의 meta를 그대로 넣는다.

    예: "CR · CHEST · PA(서서 뒤→앞) · 픽셀 간격 0.143 mm · 1024×1024"
    응급실은 누워서 찍는 AP가 많고, AP는 PA보다 심장·종격동이 커 보이는 등 판독 조건이 달라 함께 보여준다.
    """
    parts = [meta.get("modality") or "?", meta.get("body_part") or "부위 정보 없음"]
    view = meta.get("view_position")
    parts.append(VIEW_LABELS.get(view, view) if view else "촬영 방향 정보 없음")
    spacing = meta.get("pixel_spacing")
    # 헤더에 0이 적힌 영상도 있다(pydicom 예제 RG1_UNCR). 0 mm는 실제 값이 아니므로 "정보 없음"으로 보여준다
    has_spacing = bool(spacing) and spacing[0] > 0
    parts.append(f"픽셀 간격 {spacing[0]:.3f} mm" if has_spacing else "픽셀 간격 정보 없음")
    if meta.get("width") and meta.get("height"):
        parts.append(f"{meta['width']}×{meta['height']}")
    return " · ".join(parts)
