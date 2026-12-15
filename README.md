# er-discrepancy-pacs

응급실 예비·최종 판독 불일치를 감지하고 재연락까지 추적하는 교육용 웹 PACS (Streamlit · Firebase)

> 교육용 프로토타입입니다. 공개 데이터와 모의 케이스만 사용하며, 분석 결과는 실제 진단이나 임상 성능을 뜻하지 않습니다.

- 서비스 주소: 제출 정보 참고 (JCloud, 로그인 필요. 테스트 계정도 제출 정보 참고)
- 흐름: 케이스 등록(DICOM 업로드) → 영상 강조 보기·ROI·AI 기흉 점수 → 예비 판독 → 최종 판독 → 불일치 자동 판정 → 재연락 → 종료

## 폴더 구조와 파일 주인

| 경로 | 주인 | 내용 |
| --- | --- | --- |
| `app.py`, `assets/` | 채민 | 진입점: 페이지 설정, 역할별 메뉴, 로고 |
| `pages/0_Home.py` | 채민 | 로그인, 로그인 후 작업 목록 |
| `pages/1_Cases.py` | 채민 | 케이스 등록·검색, 영상 보기 |
| `core/` | 채민 | 권한, Firestore, 파일 저장, 영상(DICOM) 읽기, 뷰어, 화면 공통 규칙 |
| `pages/2_Imaging.py`, `imaging/` | 주연 | 강조 보기 알고리즘, ROI, RLE 마스크, 처리 이력, AI 기흉 분류 |
| `pages/3_Reading.py`, `pages/4_Admin.py`, `workflow/` | 예찬 | 상태 전이, 판독, 불일치·재연락, 요약 리포트, 관리자 화면 |
| `scripts/` | 채민·예찬 | 모의 DICOM 만들기, SIIM 실험 샘플 고르기(채민), 검증 실험 케이스 만들기(예찬) |
| `experiments/` | 주연 (실험 8: 예찬) | 알고리즘·AI 비교 실험 (보고서 03장 재료) |
| `firestore.rules` | 예찬 | Firestore 보안 규칙 (브라우저 직접 접근 차단, 아래 "Firebase DB 설정") |
| `docs/` | 각자 | 데이터 구조(채민), 상태 규칙·검증 계획·보고서 틀(예찬) |
| `tests/` | 각자 | 자기 모듈 테스트 |

다른 사람 파일을 고쳐야 하면 직접 고치지 말고 Issue나 PR 리뷰로 요청합니다.
새 화면을 추가하면 `app.py`의 `st.Page(...)`와 `MENU_BY_ROLE`에 등록해야 메뉴에 나타납니다(채민에게 요청).

## 로컬 실행

```bash
# 1. 가상환경 (Python 3.12, 팀원 모두와 JCloud 동일)
python -m venv .venv
# Windows: .venv\Scripts\activate   /  macOS·Linux: source .venv/bin/activate

# 2. 패키지 설치 (버전 고정. PyTorch는 CPU 버전으로 받음, 처음엔 몇 분 걸림)
pip install -r requirements.txt

# 3. 설정 파일 만들기
#    .streamlit/secrets.example.toml 을 복사해 .streamlit/secrets.toml 로 저장하고 값을 채움
#    auth_mode = "fake"   : Firebase 없이 역할만 골라 들어가는 개발용 로그인
#    auth_mode = "firebase": 실제 Firebase 로그인 (값은 팀 개인 메시지로 받음)

# 4. 실행 → 브라우저에서 http://localhost:8501
streamlit run app.py
```

- AI 모델 가중치(약 94MB)는 처음 AI를 쓸 때 `~/.torchxrayvision/`에 자동으로 받아집니다(인터넷 필요).
- **로컬에서 등록한 케이스의 영상 파일은 내 PC에만 저장됩니다.** DB(Firestore)는 팀이 같이 쓰므로, 시연·실험용 케이스는 반드시 JCloud 주소에서 등록합니다.

## Firebase DB 설정 (새 Firebase 프로젝트에서 처음부터 만들 때)

1. [Firebase 콘솔](https://console.firebase.google.com)에서 프로젝트를 만든다.
2. **Authentication** → 로그인 방법 → **이메일/비밀번호** 사용 설정 → 사용자 탭에서 역할별 계정을 만든다(응급의·영상의학과·관리자).
3. **Firestore Database** → 데이터베이스 만들기(프로덕션 모드). 컬렉션은 앱이 처음 쓸 때 자동으로 생긴다: `users`, `cases`(하위 `history`), `images`, `processing`, `readings`, `discrepancies`, `ai_predictions`, `counters`. 복합 색인은 필요 없다.
4. **보안 규칙**: 앱은 서버에서 Admin SDK(서비스 계정)로만 DB에 접근하고, 브라우저가 DB에 직접 접근하지 않는다. Admin SDK는 규칙을 거치지 않으므로 클라이언트 접근은 모두 막는다 → 저장소의 `firestore.rules` 내용을 콘솔 → Firestore → 규칙에 붙여넣고 게시.
5. **역할 문서**: 2번에서 만든 계정마다 Firestore에 `users/{uid}` 문서를 직접 만든다(uid는 Authentication 사용자 탭의 "사용자 UID").

   | 필드 | 값 |
   | --- | --- |
   | `name` | 화면에 보일 이름 (예: 응급의 1) |
   | `role` | `er`(응급의) · `radiologist`(영상의학과) · `admin`(관리자) 중 하나 |

   역할 문서가 없는 계정은 로그인할 때 "등록된 역할이 없는 계정입니다"로 막힌다.
6. **키를 `secrets.toml`에 넣기** (`.streamlit/secrets.example.toml` 참고)
   - 프로젝트 설정 → 일반 → **웹 API 키** → `[firebase] web_api_key`
   - 프로젝트 설정 → 서비스 계정 → **새 비공개 키 생성** → 받은 JSON 값을 `[firebase.service_account]`에 옮겨 적기
   - `[app] auth_mode = "firebase"`
   - 받은 JSON 파일과 `secrets.toml`은 GitHub·메신저·AI 채팅에 올리지 않는다(`.gitignore`에 있음).

## 시연 데이터 준비

시연·교수님 확인용 케이스는 **공개 영상만** 쓰고, 반드시 **JCloud 주소에서** 등록한다(로컬에서 올린 영상은 내 PC에만 저장되기 때문).

| 케이스 | 영상 | 받는 곳 |
| --- | --- | --- |
| `MOCK-0801` (시연 영상의 케이스) | TCIA COVID-19-AR의 DX 흉부 영상 (AI 경고가 뜨는 영상, 보고서 A.6) | [TCIA COVID-19-AR](https://doi.org/10.7937/tcia.2020.py71-5978) → NBIA Data Retriever로 받기 (CC BY 4.0) |
| 기능 확인용 추가 케이스 (`MOCK-0802` 등) | `RG1_UNCR.dcm` | pydicom 설치 시 함께 들어 있음: `python -c "from pydicom.data import get_testdata_file as g; print(g('RG1_UNCR.dcm'))"` |

1. 응급의 계정으로 로그인 → 케이스 → 환자 ID `MOCK-0xxx`, 응급 등급·의뢰 내용 입력 → 영상 파일(.dcm) 업로드
2. 응급의 예비 판독 → 관리자 판독의 배정 → 영상의학과 최종 판독 → (불일치면) 확인 메모·재연락 기록 → 종료 순서로 따라가면 판독 불일치 기능까지 확인할 수 있다. 상태 규칙은 `docs/state_rules.md`.
3. SIIM-ACR 영상은 대회 규칙상 서버·시연에 쓰지 않는다(아래 "어떤 데이터를 어디에 쓰는지").
4. 테스트로 만든 `MOCK-9xxx` 케이스는 `python scripts/cleanup_mock.py`로 확인 후 `--yes`로 지운다(`MOCK-0xxx`는 건드리지 않음).

## 테스트

```bash
pytest -q
```

- 테스트용 영상은 PNG가 아니라 모의 DICOM으로 만듭니다: `from tests.dicom_helpers import dicom_bytes`
- 실제 DB에 테스트 케이스를 만들 때는 환자 ID를 `MOCK-9xxx`로 씁니다(시연용은 `MOCK-0xxx`). `MOCK-9xxx`는 나중에 한 번에 지웁니다.
  - 검증 실험 케이스: `MOCK-9101~9110`(세트 A), `MOCK-9201~9210`(세트 B), 기한 초과 확인 `MOCK-9301` (`scripts/seed_experiment.py`)

## 지원하는 영상 (DICOM 지원 범위)

교수님 조건(2026-12-01)에 따라 **DICOM만** 받습니다. PNG·JPEG는 받지도, 변환해서 쓰지도 않습니다.

| 항목 | 지원 내용 |
| --- | --- |
| 파일 | `.dcm`, `.dicom` 업로드 (웹 화면에서 파일 선택). 케이스 화면 업로드는 서버에 저장, 영상처리 화면의 "파일 올리기"와 케이스 화면의 "영상 열어보기"는 저장하지 않고 보기만 |
| 대상 | 흉부 X-ray: Modality `CR`·`DX`·`RG`, BodyPartExamined가 적혀 있으면 `CHEST`·`THORAX` |
| 픽셀 | 흑백(MONOCHROME1은 반전), 여러 프레임이면 첫 프레임, Rescale Slope/Intercept 적용 |
| 압축 | pydicom이 읽을 수 있는 방식 (비압축, SIIM 영상의 JPEG Baseline을 팀원 PC에서 확인) |
| 밝기 | 헤더의 WindowCenter/Width, 없으면 최솟값~최댓값 → 0~255 |
| 메타데이터 저장 | 장비 종류, 촬영 부위, 촬영 방향(PA/AP), 픽셀 간격(mm), 영상 고유번호(SOPInstanceUID), 압축 방식, 비트 수 → `images` 문서, 케이스 화면에 표시 |
| 중복 | 같은 케이스에 같은 영상(SOPInstanceUID)은 거절, 다른 케이스에 있으면 경고 |
| **하지 않는 것** | 장비·병원 PACS 연동(DICOM 네트워크 C-STORE, DICOMweb), CT·MR 등 다른 검사, 원본 DICOM 수정 |

원본 DICOM은 바꾸지 않고 서버 디스크에 그대로 저장하고, 화면 표시·처리용으로만 흑백 배열로 읽습니다(`core/image_io.py`). 뷰어가 브라우저로 영상을 보낼 때 PNG로 압축하는 것은 전송 방식일 뿐 입력 형식이 아닙니다.

## 비밀키와 데이터

- **이 저장소는 공개(public)입니다.** `.streamlit/secrets.toml`, Firebase 서비스 계정 키, JCloud 접속 키(`.pem`)와 접속 정보, 테스트 계정 비밀번호는 **GitHub·메신저·AI 채팅에 올리지 않습니다**. 값은 팀 개인 메시지와 비공개 노션으로 전달합니다.
- 영상 데이터와 데이터에서 나온 자료(영상 ID 목록, 정답 마스크 면적, 캡처)는 `data/`에만 두고 올리지 않습니다(`.gitignore`에 `data/`, `*.dcm`).
- 환자 ID는 모의 형식(`MOCK-0001`)만 입력할 수 있게 막아 실제 환자 정보가 들어가지 않게 합니다(`core/cases.py`).

### 어떤 데이터를 어디에 쓰는지

SIIM-ACR 대회 규칙(7절 B)은 규칙에 동의하지 않은 사람에게 데이터를 주거나 보여 주는 것을 막습니다. 교수님 답장(2026-12-03)에 따라 아래처럼 나눠 씁니다.

| 어디 | 쓰는 영상 |
| --- | --- |
| JCloud 서버, 시연 영상, 보고서 그림 | 공개 DICOM(pydicom 테스트 영상, TCIA COVID-19-AR), 모의 DICOM만 |
| 팀원 각자 PC | SIIM-ACR (AI 경고 기준·성능, 알고리즘 실험) |
| 보고서 | SIIM은 **숫자 결과만** (AUC, 민감도·특이도, 혼동행렬, 사례별 점수). 영상 캡처는 넣지 않음 |
| GitHub | 영상, 영상 ID 목록, 정답 마스크, 캡처 모두 올리지 않음. 코드와 숫자 결과만 |

### 사용한 데이터

| 용도 | 데이터 | 받는 곳·조건 |
| --- | --- | --- |
| AI·알고리즘 실험 (각자 PC) | SIIM-ACR Pneumothorax Segmentation (흉부 X-ray DICOM 10,712장, `train-rle.csv` 10,675장: 기흉 있음 2,379 / 없음 8,296) | Kaggle 대회 `siim-acr-pneumothorax-segmentation` → Rules 동의 → Data. 팀원 셋 모두 규칙 동의(캡처 보관). **규칙에 동의하지 않은 사람에게 제공·게시 금지** |
| 서버·시연·개발용 공개 영상 | `RG1_UNCR.dcm` (CR · CHEST · PA) | pydicom 테스트 데이터, 받을 것 없음 |
| 서버·시연·보고서 그림용 공개 흉부 영상 | TCIA COVID-19-AR (CR 10장, AI 경고가 뜬 DX 5장). 기흉 정답이 없고 모두 COVID-19 양성 환자라 "기흉 영상"·"정상 영상"이라고 하지 않음 | The Cancer Imaging Archive, CC BY 4.0. 인용: Desai S. et al. (2020) *Scientific Data* 7, 414, 데이터 DOI 10.7937/tcia.2020.py71-5978 |
| 검증 실험 케이스 영상 | 모의 흉부 그림을 DICOM으로 만든 것 (`scripts/mock_dicom.py`) | 실제 환자 영상 아님 |
| AI 모델 가중치 | TorchXRayVision `resnet50-res512-all` | https://github.com/mlmed/torchxrayvision (Apache-2.0) |

### SIIM 실험 샘플 10장 (각자 PC에서만)

AI 사례 분석에 쓰는 10장은 `data/demo_samples.csv`에 영상 ID로 적어 둔 확정 샘플입니다. 이 파일도 대회 데이터에서 나온 자료라 **GitHub에 올리지 않고**, 규칙에 동의한 팀원끼리만 주고받습니다. 파일을 `data/`에 넣고 아래를 실행하면 같은 10장이 `data/samples/`에 만들어집니다. 파일이 없으면 다른 10장을 말없이 고르지 않고 멈춥니다(새로 고르려면 `--repick`).

```bash
python scripts/pick_samples.py --data <압축 푼 SIIM 폴더>
```

| 그룹 | 장수 | 기준 (기흉 면적 = RLE 마스크 합집합 픽셀 수) |
| --- | --- | --- |
| 작은 기흉 | 3 | 기흉 영상 중 면적 하위 5~25% |
| 큰 기흉 | 3 | 상위 10% |
| 정상 | 4 | 기흉 없음 |

## 문서

| 문서 | 내용 |
| --- | --- |
| `docs/data_model.md` | Firestore 컬렉션·필드 (cases, images, readings, discrepancies, processing 등) |
| `docs/state_rules.md` | 상태 전이와 불일치 판정 규칙 |
| `docs/verification_plan.md` | 검증 실험 계획 |
| `docs/report_outline.md` | 보고서 목차·담당·재료 |
| `experiments/README.md` | 알고리즘·AI 비교 실험 방법과 결과 |

## 협업

- main 직접 push 금지. Issue → 브랜치 → PR → 리뷰 승인 → 병합 (공유 파일은 두 명 모두 리뷰)
- 브랜치: `feat/기능`, `fix/오류`, `exp/실험`, `docs/문서`
- 커밋: `[영역] 무엇을 + 왜`, AI 도움을 받았으면 커밋·PR에 적기
- `requirements.txt`가 바뀌면 머지 후 모두 `pip install -r requirements.txt` → `pytest`

## 배포 (JCloud)

| 항목 | 값 |
| --- | --- |
| 서비스 주소 | 제출 정보 참고 (공개 저장소라 적지 않음) |
| 서버 | JCloud Ubuntu 24.04, 2코어, 메모리 1.9GB + Swap 1GB, Python 3.12 (접속 정보는 비공개 메모) |
| 앱 위치 | `/home/ubuntu/er-discrepancy-pacs` (가상환경 `.venv`) |
| 실행 방식 | systemd 서비스 `er-pacs` (계정 `ubuntu`, 꺼지면 자동 재시작, 서버 재부팅 후 자동 시작) |
| 설정 | 서버의 `.streamlit/secrets.toml` (GitHub에 없음, 채민이 관리) |
| 영상 파일 | `secrets.toml`의 `storage_root` 아래 (`originals/`, `results/`) |
| AI 가중치 | `/home/ubuntu/.torchxrayvision/models_data/` (미리 받아 둠) |
| AI 결과 | 영상마다 한 번 계산해 Firestore `ai_predictions`에 저장 (서버에서 처음 한 장 약 11초, 다음부터 바로) |

### 접속 (채민)

SSH 접속 주소·포트·키 파일은 **저장소가 공개라서 README에 적지 않습니다.** 팀 노션(비공개)의 "JCloud 접속" 메모를 봅니다.

### 새 버전 반영 (main에 머지된 뒤)

```bash
cd ~/er-discrepancy-pacs
git pull
.venv/bin/pip install -r requirements.txt   # requirements.txt가 바뀌었을 때만 필요
.venv/bin/python -m pytest -q               # 서버에서도 테스트 통과 확인
sudo systemctl restart er-pacs
systemctl status er-pacs --no-pager         # active (running) 확인
```

### 문제가 생겼을 때

| 증상 | 확인·복구 |
| --- | --- |
| 주소가 안 열림 | `systemctl status er-pacs --no-pager` → 꺼져 있으면 `sudo systemctl restart er-pacs` |
| 오류 원인 보기 | `sudo journalctl -u er-pacs -n 100 --no-pager` (최근 로그 100줄) |
| 새 버전에서 오류 | `git log --oneline -5`로 이전 커밋 확인 → `git checkout <이전 커밋>` → `.venv/bin/pip install -r requirements.txt` → 재시작. 원인을 고친 뒤 `git checkout main && git pull` → 다시 반영 |
| "서버에 파일이 없습니다" | 그 케이스 영상을 로컬 PC에서 등록한 경우. JCloud 주소에서 다시 등록 |
| AI 판정이 느림 | 처음 보는 영상은 서버(2코어)에서 약 11초 걸리는 게 정상. 다음부터는 저장된 결과를 씀 |
| AI 사용 불가 | `.venv/bin/pip show torch torchxrayvision`로 설치 확인, 가중치 폴더 확인 (인터넷 필요) |
| 서버 재부팅 | 서비스가 자동으로 다시 켜짐 (`enabled`) |
