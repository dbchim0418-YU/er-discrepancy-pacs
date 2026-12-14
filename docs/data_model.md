# 데이터 구조 (Firestore)

- 담당: 채민 (`core/db.py`, `cases`·`images`·`counters`)
- 상태: 초안. 예찬 `docs/state_rules.md`(PR #7)의 제안 항목과 함께 팀 회의에서 확정
- 다른 컬렉션(`readings`, `discrepancies`, `processing`)의 세부 필드는 각 담당자가 정한다. 이 문서는 **공통 규칙과 케이스·영상 구조**를 정한다.

---

## 1. 공통 규칙

| 규칙 | 내용 |
| --- | --- |
| 필드 이름 | snake_case (`patient_id`, `created_at`) |
| 시간 | 모두 **UTC**로 저장, 화면에 보여줄 때만 한국 시간으로 변환 |
| 케이스 ID | `C-0001` 형식, 카운터로 발급 (3절) |
| 환자 ID | `MOCK-0001` 형식의 모의 ID만 사용. 실제 환자 정보(이름·주민번호 등)는 저장하지 않음 |
| 연결 | 케이스에 딸린 문서는 모두 **`case_id` 필드**를 가진다 |
| 작성자 기록 | 새 문서에는 `created_by`(Firebase UID)와 `created_at`을 넣는다 |
| 사용자 | `users/{uid}`의 문서 ID = Firebase Authentication UID |
| 권한 | Firestore 규칙이 아니라 파이썬 코드(`core/auth.py`의 `require_role`)에서 검사. 관리자 SDK는 규칙을 우회하기 때문 |

---

## 2. 컬렉션 한눈에 보기

```
users/{uid}                         채민  역할 정보
cases/{case_id}                     채민  케이스
  └ history/{자동ID}                 예찬  상태 변경 이력
images/{image_id}                   채민  영상 파일 정보 (파일은 서버 디스크)
processing/{processing_id}          주연  강조 보기 처리 이력
ai_predictions/{모델-버전-영상해시}   주연  AI 기흉 판정 결과 (영상마다 한 번 계산해 재사용)
readings/{case_id}_{prelim|final}  예찬  예비·최종 소견 (케이스마다 하나씩)
discrepancies/{자동ID}               예찬  불일치 판정 기록 (판정할 때마다 새 문서)
counters/cases                      채민  케이스 번호 카운터
```

---

## 3. 컬렉션별 필드

### `users/{uid}`

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `name` | string | 응급의1 | 화면에 보이는 이름 |
| `role` | string | `er` | `er` / `radiologist` / `admin` |

### `cases/{case_id}`

| 필드 | 타입 | 예시 | 쓰는 사람 | 설명 |
| --- | --- | --- | --- | --- |
| `case_id` | string | `C-0001` | 채민 | 문서 ID와 같은 값 |
| `patient_id` | string | `MOCK-0001` | 채민 | 모의 환자 ID |
| `visit_at` | timestamp | 2026-11-23T18:10Z | 채민 | 내원 일시 |
| `chief_complaint` | string | 흉통 | 채민 | 주증상 짧은 메모 |
| `state` | string | `RECEIVED` | 채민(생성), 예찬(변경) | `workflow/state.py`의 상태 값 |
| `image_count` | number | 2 | 채민 | 등록된 영상 수. 영상 저장과 **같은 트랜잭션**에서 +1. 예비 판독 완료 조건(영상 1장 이상)에 사용 (PR #14 리뷰) |
| `assigned_radiologist_uid` | string \| null | `y2ba31…` | 채민(관리자 배정) | 담당 판독의 (11/30 확정) |
| `discrepancy_grade` | string \| null | `major` | 예찬 | `discrepancies`의 최신 등급 **요약 복사** (4절) |
| `callback_due_at` | timestamp \| null | 판정 + 24시간 | 예찬 | 재연락 기한. 중대 불일치일 때만 (11/30 확정, `CALLBACK_HOURS = 24`) |
| `latest_discrepancy_id` | string \| null | `aB3xK9…` | 예찬 | 최신 판정 기록 문서 ID. 일치면 null. 복합 색인 없이 최신 판정을 바로 찾기 위해 (PR #24 리뷰) |
| `created_by` | string | UID | 채민 | 등록한 응급의 |
| `created_at` | timestamp | | 채민 | |
| `updated_at` | timestamp | | 바꾸는 사람 모두 | 문서를 고칠 때마다 갱신 |

### `cases/{case_id}/history/{자동ID}`

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `from_state` | string \| null | 이전 상태 (처음 등록이면 null) |
| `to_state` | string | 다음 상태 |
| `by_uid` | string \| null | 실행한 사람 UID. 시스템 전환(불일치 판정 결과)이면 **null**, 화면에는 "시스템"으로 표시 (PR #21 리뷰에서 확정) |
| `at` | timestamp | |
| `reason` | string | 예: "중대 불일치 판정" |

### `images/{image_id}`

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `image_id` | string | 자동 ID | 문서 ID와 같은 값 |
| `case_id` | string | `C-0001` | 연결된 케이스 |
| `path` | string | `originals/C-0001/{image_id}.dcm` | 서버 저장소 기준 상대 경로 (`core/storage.py`). 원본 DICOM을 바꾸지 않고 그대로 저장 |
| `filename` | string | `sample_01.dcm` | 업로드한 원래 파일 이름 |
| `format` | string | `dicom` | 항상 `dicom` (2026-12-01 교수님 조건: DICOM만 사용, PNG·JPEG 사용·변환 금지) |
| `width`, `height` | number | 1024 | 픽셀 크기 |
| `modality` | string | `CR` | DICOM Modality. `CR`·`DX`·`RG`만 받는다 (`check_chest_xray`) |
| `body_part` | string | `CHEST` | BodyPartExamined. 적혀 있으면 `CHEST`·`THORAX`만, 비어 있으면 `""` |
| `view_position` | string | `PA` | ViewPosition (`PA`·`AP` 등). 응급실은 누워서 찍는 `AP`가 많아 판독 조건이 다름 |
| `pixel_spacing` | array | `[0.143, 0.143]` | mm/픽셀 (PixelSpacing, 없으면 ImagerPixelSpacing). 없으면 null. 화면·리포트 표시용 (ROI는 픽셀 단위, mm 변환 안 함). 헤더 값이 0이면 화면에 "정보 없음" |
| `photometric` | string | `MONOCHROME2` | `MONOCHROME1`이면 읽을 때 반전 |
| `sop_instance_uid` | string | `1.2.276...` | 영상 고유번호. 같은 값이 이미 있으면 업로드 거절 (중복 방지) |
| `transfer_syntax` | string | `JPEG Baseline (Process 1)` | 압축 방식 |
| `bits_stored` | number | 12 | 픽셀 비트 수 |
| `uploaded_by` | string | UID | |
| `uploaded_at` | timestamp | | |

> 영상 파일 자체는 Firestore가 아니라 **서버 디스크**(`storage_root`)에 저장한다. Firebase Storage는 무료 요금제에서 쓰기 어려워 사용하지 않는다. 저장 순서는 "파일 저장 → DB 기록, DB 실패 시 파일 삭제"(`save_with_record`).

### `counters/cases`

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `last_number` | number | 마지막으로 발급한 케이스 번호 |

### `readings/{case_id}_prelim`, `readings/{case_id}_final` (예찬)

케이스마다 예비·최종 소견이 하나씩이라 **문서 ID를 정해 둔다**(`C-0001_prelim`). 같은 요청을 다시 보내도 덮어써서 중복이 생기지 않고, 색인 없이 바로 찾는다. 코드: `workflow/readings.py`, `workflow/actions.py`

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `case_id` | string | `C-0001` | 연결된 케이스 |
| `kind` | string | `prelim` | `prelim`(예비, 응급의) / `final`(최종, 판독의) |
| `finding` | string | `present` | `absent` / `suspected` / `present` |
| `side` | string | `left` | `left` / `right` / `both` / `none` (없음이면 `none`) |
| `size` | string \| null | `small` | `small` / `large`. 있음일 때만, 그 외 null |
| `memo` | string | | 자유 메모 (최대 500자) |
| `author_uid`, `created_at` | string, timestamp | | 처음 작성한 사람·시각 |
| `updated_by`, `updated_at` | string, timestamp | | 마지막으로 고친 사람·시각 |
| `revisions` | array | | 수정 이력. 한 줄 = 바뀌기 전 버전 `{finding, side, size, memo, by_uid, at}`. 지우지 않는다 |
| `ai_check` | map (예비만, 없을 수 있음) | `{score: 0.31, flag: true, warned: true, ...}` | 예비 소견을 저장할 때의 AI 보조 확인 (`workflow/ai_check.py`). `available`, `flag`, `score`, `threshold`, `model`, `version`, `image_id`(가장 높은 점수 영상), `warned`("없음"일 때 경고를 보여 줬는지, 경고 뒤 소견을 바꿔도 true), `error`, `checked_at`. AI를 돌리지 않고 수정하면 이전 값 유지 |

### `discrepancies/{자동ID}` (예찬)

판정할 때마다 **새 문서**를 만들고 이전 판정은 지우지 않는다. 케이스의 최신 판정은 `cases.latest_discrepancy_id`로 찾는다. 일치면 문서를 만들지 않는다. 코드: `workflow/discrepancy.py`, `workflow/actions.py`

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `case_id` | string | `C-0001` | 연결된 케이스 |
| `grade` | string | `major` | `major`(중대) / `minor`(경미) |
| `fields` | array | `["side", "size"]` | 다른 항목: `finding` / `side` / `size` |
| `prelim`, `final` | map | `{finding, side, size}` | 이 판정에 쓴 예비·최종 소견. 나중에 최종 판독이 수정돼도 판정 근거가 남는다 |
| `callback_status` | string \| null | `pending` | 중대만: `pending`(재연락 필요) / `done`(완료). 경미는 null |
| `callback_attempts` | array | | 재연락 시도. 한 줄 = `{result, note, by_uid, at}`. `result`는 `reached` / `no_answer` / `revisit` |
| `callback_result` | string \| null | `reached` | 완료된 결과 (`reached` 또는 `revisit`) |
| `due_at` | timestamp \| null | | 중대만: 판정 + 24시간 |
| `review_memo` | string \| null | | 경미만: 응급의 확인 메모 |
| `resolved_by`, `resolved_at` | string, timestamp \| null | | 재연락 완료 또는 확인 메모를 남긴 사람·시각 |
| `created_at` | timestamp | | 판정 시각 |

- 재연락·확인 메모는 **트랜잭션 안에서 판정 문서를 다시 읽고** 저장한다. 두 사람이 동시에 기록해도 사라지지 않고, 이미 완료된 판정에는 더 쌓이지 않는다 (PR #24 리뷰)
- 판정 문서에는 작성자가 없다. 판정은 시스템이 하고, 실행 기록은 `history`(`by_uid = null`)에 남는다

### `processing/{processing_id}` (주연, `imaging/history.py`)

강조 보기를 어느 영상에, 어떤 설정으로, 누가, 언제 적용했는지 남긴다. 저장은 영상처리 화면의 "처리 이력 저장" 버튼(케이스 영상일 때만).

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `processing_id` | string | 자동 ID | 문서 ID와 같은 값 |
| `case_id` | string | `C-0004` | 어느 케이스 (공통 규칙) |
| `image_id` | string | 자동 ID | 어느 영상. 저장할 때 이 영상이 그 케이스 것인지 확인 |
| `steps` | array of map | `[{"algorithm": "clahe", "clip_limit": 2.0, "tile_size": 8, "version": "1"}, ...]` | 단계별 **실제 적용 값**(기본값까지 채움) + 알고리즘 버전. 순서대로 적용 (최대 3단계) |
| `roi` | map \| null | `{"x": 805, "y": 862, "w": 230, "h": 230}` | ROI(픽셀, 왼쪽 위 기준). ROI를 끄면 null |
| `stats` | map \| null | `{"before": {...}, "after": {...}, "diff": {...}}` | ROI 통계 요약. 각 칸에 `mean`·`std`·`median`·`min`·`max`. 히스토그램(256칸)은 무거워서 저장 안 함 |
| `image_shape` | array | `[1955, 1841]` | [높이, 너비]. ROI가 영상의 어느 부분인지 알려고 |
| `window` | array \| null | `[0.0, 30000.0]` | DICOM 표시 범위. 통계가 이 window 적용 후 밝기(0~255) 기준이라 재현에 필요 |
| `result_path` | string | `results/{image_id}/{processing_id}.png` | 처리 결과 PNG (서버 저장소 기준) |
| `record_key` | string | 16자리 | 영상·설정·ROI로 만든 값. 같은 사람이 같은 설정을 60초 안에 다시 저장하면 새로 만들지 않음 |
| `created_by` | string | UID | 저장한 사람 (공통 규칙) |
| `created_at` | timestamp | | UTC (공통 규칙) |

- 조회: `get_processing_history(db, image_id)` → 최신순. `image_id` 한 조건으로만 거르고 정렬은 파이썬에서 해서 복합 색인이 필요 없다.
- 저장 순서: 결과 파일 → DB 기록. DB 기록이 실패하면 파일을 지운다(`save_with_record`).
- 예찬 요약 리포트(`workflow/report.py`)가 `steps`·`roi`·`stats`·`created_by`·`created_at`을 읽어 처리 이력 칸을 채운다.

### `ai_predictions/{model}-v{version}-{image_hash 앞 32자}` (주연, `imaging/ai_store.py`)

AI 기흉 판정 결과를 영상마다 **한 번만** 계산해 저장하고 재사용한다. JCloud(2코어)에서 ResNet50-512 한 장이 약 10.8초라서, 영상처리 화면과 판독 화면 경고가 같은 결과를 바로 쓰게 한다.

| 필드 | 타입 | 예시 | 설명 |
| --- | --- | --- | --- |
| `score` | number | `0.0803` | 기흉 점수 0~1 (`predict_pneumothorax()` 결과) |
| `flag` | bool | `true` | `score >= threshold` → "기흉 의심, 다시 확인" |
| `threshold` | number | `0.05` | 경고 기준 (`experiments/ai_threshold.py`) |
| `model` | string | `resnet50-res512-all` | 가중치 이름 |
| `version` | string | `"1"` | `imaging/ai.py`의 `VERSION`. 모델·전처리·기준이 바뀌면 올림 → 문서 ID가 바뀌어 옛 결과를 안 씀 |
| `source` | string | `https://github.com/mlmed/torchxrayvision (Apache-2.0)` | 모델 출처 |
| `image_hash` | string | 64자리 | `load_image()` 결과 픽셀의 SHA-256. 같은 영상이면 같은 값 |
| `image_shape` | array | `[1024, 1024]` | [높이, 너비] |
| `created_at` | timestamp | | 처음 계산한 시각, UTC (공통 규칙) |

- `image_id`가 아니라 **픽셀 해시**로 찾는다 → 케이스 영상이든 직접 올린 파일이든 같은 방식이고, 함수 모양 `predictor(image)`를 그대로 쓸 수 있다.
- 쓰는 곳: `get_or_predict(db, image)` (영상처리 화면), `stored_predictor(db)` (예찬 `workflow/ai_check.py`의 `check_images(images, predictor)`에 넣음)
- DB 읽기·쓰기가 실패해도 판정은 계산해서 보여 준다(느려질 뿐). 사람이 쓰는 기록이 아니라서 `created_by`는 없다.

---

## 4. 결정 사항

### ① 케이스 번호: 카운터 방식

- 등록할 때 **트랜잭션** 안에서 `counters/cases.last_number`를 읽고 1 올린 뒤, 그 번호로 `C-0001` 형식의 ID를 만들어 케이스를 저장한다.
- 두 사람이 동시에 등록해도 번호가 겹치지 않는다.
- 자동 ID(`aB3xK9…`)보다 화면·시연·보고서에서 읽기 쉽다.

### ② 불일치 등급을 케이스에 복사

- 원본은 `discrepancies`에 있고, `cases.discrepancy_grade`는 **목록 표시와 필터용 요약**이다.
- 예찬이 판정 결과를 저장할 때 같은 트랜잭션에서 이 필드도 갱신한다. 재비교로 등급이 바뀌면 다시 갱신한다.

### ③ 검색: 최근 케이스를 불러와 파이썬으로 거르기

- `created_at` 기준으로 최근 케이스(예: 200개)를 불러온 뒤, 아래 조건을 파이썬으로 거른다.
  - 환자 ID (부분 일치)
  - 상태
  - 불일치 등급
  - 내원 날짜 범위
- 시연용 케이스는 수십 개라 충분하고, 조건 조합마다 Firestore 색인을 만들 필요가 없다.
- 한계와 확장: 케이스가 많아지면 Firestore 쿼리 + 복합 색인 방식으로 바꾼다. (보고서에 기록)

### ④ 상태 변경: 화면이 보던 상태와 비교 (PR #14 리뷰)

- 상태는 DB 함수 하나로만 바꾼다 (`core/cases.py`, PR #22):

  ```python
  update_case_state(db, case_id, expected_state, new_state, by_uid, reason,
                    check=None, extra_fields=None)
  ```

  | 인자 | 뜻 |
  | --- | --- |
  | `expected_state` | 화면이 보고 있던 상태. DB 상태와 다르면 `ConflictError` |
  | `by_uid` | 실행한 사람 UID. 시스템 전환이면 `None` |
  | `check` | 트랜잭션 안에서 **방금 읽은** 케이스로 규칙을 검사하는 함수. 막으면 이유 문구 → `TransitionError`. **사람이 하는 변경(`by_uid` 있음)은 필수**, 빠뜨리면 `ValueError`. 충돌 시 여러 번 불릴 수 있으니 DB 쓰기·알림 없이 판단만 할 것. 예: `check=lambda case: check_transition(case, new_state, user, payload)` |
  | `extra_fields` | 상태와 함께 바꿀 필드. 예: 판정 결과 `{"discrepancy_grade": "major", "callback_due_at": ...}` (`state`, `case_id`, `created_by`, `created_at`, `image_count`, `assigned_radiologist_uid`는 바꿀 수 없음) |

- 트랜잭션 안에서 케이스를 다시 읽는다.
- DB의 현재 상태가 `expected_state`(화면이 보고 있던 상태)와 다르면 "이미 처리됐거나 다른 사용자가 상태를 바꿨습니다. 새로고침해 주세요"로 거절한다.
- 버튼 두 번 클릭, 두 사람이 동시에 처리하는 경우, 시스템이 바로 다음 상태로 넘긴 경우를 모두 같은 방식으로 막는다.
- 상태 변경과 `history` 기록은 같은 트랜잭션에서 저장한다.

---

## 5. 팀 확인이 필요한 것

1. ~~`assigned_radiologist_uid`, `callback_due_at`, `history` 하위 컬렉션~~ → **확정** (11/30, `docs/state_rules.md` 9절)
2. ~~시스템 전환의 `by_uid` 값~~ → **null로 확정** (PR #21 리뷰)
3. ~~`readings`·`discrepancies` 세부 필드~~ → 3절에 추가 (예찬). ~~`processing` 세부 필드~~ → 3절에 추가 (주연)
