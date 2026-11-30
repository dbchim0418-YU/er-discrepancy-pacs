"""화면 공통 표시 규칙. 주인: 채민

주연 디자인 시안 원칙: 강조색은 따로 두지 않고, 빨강·주황은 상태를 나타낼 때만 쓴다.
(화면에 색이 보이면 곧 "확인할 것"이라는 뜻)
"""
from __future__ import annotations

RED = "#B42318"      # 중대 불일치 · 기한 초과
ORANGE = "#B54708"   # 경미 불일치
MUTED = "#5B6168"    # 보조 글자

DISCLAIMER = "교육용 프로토타입 · 모의 케이스만 사용 · 실제 진단 목적이 아님"
GRADE_LABELS = {None: "-", "major": "중대", "minor": "경미"}

_GRADE_CELL = {
    "중대": f"color:{RED};background-color:#FEF3F2;font-weight:600",
    "경미": f"color:{ORANGE};background-color:#FFFAEB;font-weight:600",
}


def grade_cell_style(label: str) -> str:
    """표의 '불일치' 칸 스타일 (pandas Styler.map 용). 중대·경미가 아니면 빈 문자열."""
    return _GRADE_CELL.get(label, "")


def overdue_cell_style(text: str) -> str:
    """표의 '재연락 기한' 칸 스타일. 'N시간 초과'면 빨간 굵은 글자."""
    return f"color:{RED};font-weight:600" if text.endswith("초과") else ""
