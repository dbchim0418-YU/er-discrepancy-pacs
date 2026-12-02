"""케이스 등록·검색, 영상 업로드와 보기. 주인: 채민

DB 함수는 core/cases.py, 필드 설계는 docs/data_model.md.
세션 키 접두어: case_
"""
import datetime as dt

import pandas as pd
import streamlit as st

from core import cases as C
from core.auth import ROLES, require_login, require_role
from core.db import get_db
from core.image_io import SUPPORTED_FORMATS, ImageFormatError, load_image
from core.storage import StorageError, read_file
from core.ui import DISCLAIMER, GRADE_LABELS, dicom_summary, grade_cell_style
from core.viewer import show_image
from workflow.state import RECEIVED, STATE_LABELS

EXTS = sorted({e.lstrip(".") for e in SUPPORTED_FORMATS})

user = require_login()
st.subheader("케이스", anchor=False)
st.caption(DISCLAIMER)

db = get_db()
if db is None:
    st.warning("Firestore가 연결되지 않았습니다. `.streamlit/secrets.toml`의 [firebase] 설정을 확인하세요. "
               "아래 '영상 열어보기'만 쓸 수 있습니다.")


def fmt_time(value) -> str:
    v = C.to_kst(value)
    return v.strftime("%Y-%m-%d %H:%M") if v else "-"


@st.cache_data(ttl=60, show_spinner=False)
def radiologist_names() -> dict:
    return {r["uid"]: r["name"] for r in C.list_radiologists(get_db())}


@st.cache_data(ttl=60, show_spinner=False)
def all_user_names() -> dict:
    return C.user_names(get_db())


def show_case_detail(case_id: str) -> None:
    try:
        case = C.get_case(db, case_id)
    except C.NotFoundError as exc:
        st.error(str(exc))
        return

    names = radiologist_names()
    st.subheader(f"{case['case_id']} · {case['patient_id']}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("상태", STATE_LABELS.get(case["state"], case["state"]))
    c2.metric("영상 수", case.get("image_count", 0))
    c3.metric("담당 판독의", names.get(case.get("assigned_radiologist_uid"), "미배정"))
    c4.metric("불일치", GRADE_LABELS.get(case.get("discrepancy_grade"), "-"))
    st.write(f"내원: {fmt_time(case.get('visit_at'))} (한국 시간) · 주증상: {case.get('chief_complaint') or '-'}")

    images = C.list_images(db, case_id)
    if images:
        labels = {img["image_id"]: f"{img['filename']} ({img['width']}×{img['height']})" for img in images}
        chosen = st.selectbox("영상", list(labels), format_func=labels.get, key=f"case_img_pick_{case_id}")
        img = next(i for i in images if i["image_id"] == chosen)
        st.caption(f"DICOM 정보: {dicom_summary(img)}")
        try:
            array, _ = load_image(read_file(img["path"]), img["filename"])
            show_image(array, key=f"img_case_detail_{chosen}")
        except FileNotFoundError:
            st.error("영상 기록은 있지만 서버에 파일이 없습니다. 관리자에게 알려주세요.")
        except ImageFormatError as exc:   # DICOM만 받기 전에 올린 PNG·JPEG 기록 등
            st.error(f"이 영상은 열 수 없습니다: {exc}")
    else:
        st.info("등록된 영상이 없습니다.")

    if case["state"] == RECEIVED and user["role"] == "er":
        upload_images(case_id)

    with st.expander("상태 변경 이력"):
        for h in C.get_history(db, case_id):
            frm = STATE_LABELS.get(h["from_state"], "-") if h["from_state"] else "-"
            by = "시스템" if h["by_uid"] is None else all_user_names().get(h["by_uid"], h["by_uid"])
            st.write(f"{fmt_time(h['at'])} · {frm} → {STATE_LABELS.get(h['to_state'], h['to_state'])} · {by} · {h['reason']}")


def upload_error_message(exc: Exception) -> str:
    """StorageError가 감싼 원인이 상태·케이스 문제면 그 문구를 보여준다 (PR #22 리뷰)."""
    cause = exc.__cause__
    if isinstance(exc, StorageError) and isinstance(cause, (C.TransitionError, C.NotFoundError)):
        return str(cause)
    return str(exc)


def upload_images(case_id: str) -> None:
    # 업로드 후 st.rerun()으로 화면을 새로 그리면 그 전에 띄운 경고·오류가 사라지므로,
    # 결과 문구를 세션에 맡겨 두었다가 새로 그린 화면에서 보여준다.
    notes_key = f"case_upload_notes_{case_id}"
    for kind, text in st.session_state.pop(notes_key, []):
        getattr(st, kind)(text)

    files = st.file_uploader("영상 추가 (예비 판독 전까지)", type=EXTS, accept_multiple_files=True,
                             key=f"case_upload_{case_id}")
    if files and st.button("업로드", key=f"case_upload_btn_{case_id}"):
        notes, ok = [], 0
        for f in files:
            try:
                doc = C.add_image(db, user, case_id, f.getvalue(), f.name)
                ok += 1
                if doc.get("warning"):
                    notes.append(("warning", f"{f.name}: {doc['warning']}"))
            except (ImageFormatError, StorageError, PermissionError,
                    C.TransitionError, C.NotFoundError, C.DuplicateImageError) as exc:
                notes.append(("error", f"{f.name}: {upload_error_message(exc)}"))
        if ok:
            notes.insert(0, ("success", f"{ok}장 업로드했습니다."))
            st.session_state[notes_key] = notes
            st.rerun()   # 영상 목록·영상 수를 새로 읽어 오기
        for kind, text in notes:   # 하나도 못 올렸으면 새로 그릴 필요 없이 바로 보여준다
            getattr(st, kind)(text)


tab_list, tab_new, tab_view = st.tabs(["목록·검색", "케이스 등록", "영상 열어보기"])

with tab_list:
    if db is not None:
        f1, f2, f3 = st.columns([1, 2, 1])
        pid = f1.text_input("환자 ID", placeholder="0001", key="case_f_pid")
        states = f2.multiselect("상태", list(STATE_LABELS), format_func=STATE_LABELS.get, key="case_f_states",
                              placeholder="전체")
        grade_opts = ["전체", "major", "minor", "없음"]
        grade = f3.selectbox("불일치", grade_opts, key="case_f_grade",
                             format_func=lambda g: {"major": "중대", "minor": "경미"}.get(g, g))
        use_date = st.checkbox("내원 날짜로 거르기", key="case_f_use_date")
        date_range = None
        if use_date:
            date_range = st.date_input("내원 날짜 범위", value=(dt.date.today() - dt.timedelta(days=7), dt.date.today()),
                                       key="case_f_dates")

        filters = {"patient_id": pid, "states": states or None}
        if grade == "없음":
            filters["grades"] = [None]
        elif grade != "전체":
            filters["grades"] = [grade]
        if date_range and len(date_range) == 2:
            filters["visit_from"] = C.to_utc(date_range[0], dt.time(0, 0))
            filters["visit_to"] = C.to_utc(date_range[1], dt.time(23, 59, 59))

        rows = C.search_cases(db, **filters)
        st.caption(f"최근 {C.SEARCH_LIMIT}건 중 {len(rows)}건")
        if rows:
            names = radiologist_names()
            table = [{
                "케이스": r["case_id"],
                "환자": r["patient_id"],
                "내원(한국)": fmt_time(r.get("visit_at")),
                "상태": STATE_LABELS.get(r["state"], r["state"]),
                "영상": r.get("image_count", 0),
                "담당 판독의": names.get(r.get("assigned_radiologist_uid"), "미배정"),
                "불일치": GRADE_LABELS.get(r.get("discrepancy_grade"), "-"),
            } for r in rows]
            table = pd.DataFrame(table).style.map(grade_cell_style, subset=["불일치"])
            picked = st.dataframe(table, hide_index=True, width="stretch",
                                  on_select="rerun", selection_mode="single-row", key="case_table")
            sel = picked.selection.rows
            if sel:
                st.divider()
                show_case_detail(rows[sel[0]]["case_id"])
            else:
                st.caption("행을 누르면 상세 정보와 영상이 보입니다.")
        else:
            st.info("조건에 맞는 케이스가 없습니다.")

with tab_new:
    try:
        require_role("er", user=user)
    except PermissionError as exc:
        st.info(f"케이스 등록은 {ROLES['er']}만 할 수 있습니다. ({exc})")
    else:
        if db is not None:
            with st.form("case_new_form", clear_on_submit=True):
                pid = st.text_input("모의 환자 ID", placeholder="MOCK-0001",
                                    help="실제 환자 정보는 입력하지 마세요.")
                d1, d2 = st.columns(2)
                visit_date = d1.date_input("내원 날짜 (한국)", value=dt.date.today())
                visit_time = d2.time_input("내원 시각 (한국)", value=dt.time(3, 0), step=dt.timedelta(minutes=10))
                complaint = st.text_input("주증상 (선택)", max_chars=C.CHIEF_COMPLAINT_MAX, placeholder="흉통, 호흡곤란")
                files = st.file_uploader("영상 (여러 장 가능)", type=EXTS, accept_multiple_files=True)
                submitted = st.form_submit_button("등록")

            if submitted:
                try:
                    case = C.create_case(db, user, pid, C.to_utc(visit_date, visit_time), complaint)
                except (ValueError, PermissionError) as exc:
                    st.error(str(exc))
                else:
                    st.success(f"{case['case_id']} 케이스를 등록했습니다.")
                    for f in files or []:
                        try:
                            doc = C.add_image(db, user, case["case_id"], f.getvalue(), f.name)
                            st.write(f"업로드 완료: {f.name}")
                            if doc.get("warning"):
                                st.warning(f"{f.name}: {doc['warning']}")
                        except (ImageFormatError, StorageError,
                                C.TransitionError, C.NotFoundError, C.DuplicateImageError) as exc:
                            st.error(f"{f.name}: {upload_error_message(exc)}")

with tab_view:
    st.caption("업로드한 DICOM 파일을 저장하지 않고 열어보기만 합니다. (load_image·뷰어 시험용)")
    uploaded = st.file_uploader("영상 파일", type=EXTS, key="case_view_upload")
    if uploaded is not None:
        try:
            image, meta = load_image(uploaded.getvalue(), filename=uploaded.name)
        except ImageFormatError as exc:
            st.error(str(exc))
        else:
            st.caption(f"DICOM 정보: {dicom_summary(meta)}")
            show_image(image, key="img_case_view")
            with st.expander("DICOM 메타데이터 전체"):
                st.json(meta)
