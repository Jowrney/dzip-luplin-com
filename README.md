# dzip-luplin-com

AutoRAG 해커톤 프로젝트. [AutoRAG](https://github.com/Marker-Inc-Korea/AutoRAG) 0.3.x, Python 3.12, [uv](https://docs.astral.sh/uv/) 기반.

## 시작하기

```bash
uv sync                 # .venv 생성 + 의존성 설치 (Python 3.12 자동 사용)
cp .env.example .env    # OPENAI_API_KEY 입력
```

## 폴더 구조

```
config/default.yaml   AutoRAG 파이프라인 설정 (BM25 ko_kiwi + Chroma + Hybrid, gpt-4o-mini)
data/raw/             원본 문서 (PDF 등)
data/parsed/          파싱 결과 parquet
data/corpus/          corpus.parquet (청킹 결과)
data/qa/              qa.parquet (평가용 QA)
notebooks/            실험용 노트북
projects/             AutoRAG trial 결과 (git 제외)
```

`data/` 안의 파일과 `projects/`, `resources/`, `.env`는 git에 올라가지 않습니다.

## 파이프라인 최적화 실행

```bash
uv run autorag evaluate \
  --config config/default.yaml \
  --qa_data_path data/qa/qa.parquet \
  --corpus_data_path data/corpus/corpus.parquet \
  --project_dir projects
```

결과 확인:

```bash
uv run autorag dashboard --trial_dir projects/0
```

## 공개 사이트 · 관리자 콘솔 (`app/`)

Python 표준 라이브러리만 쓰는 서버 하나가 공개 사이트(`/`), 웹 채팅 API, 관리자 콘솔(`/admin`), 카카오 스킬(`/kakao/skill`)을 같은 포트에서 처리합니다. 화면은 빌드 도구 없는 정적 HTML·CSS·ES 모듈입니다.

```bash
python3 -B -X utf8 app/dzip_admin.py --set-password      # 관리자 비밀번호 (private/admin.json, git 제외)
python3 -B -X utf8 app/dzip_site.py --port 8790 --web-sol # http://127.0.0.1:8790
```

```
app/
  dzip_site.py       HTTP 라우팅, 보안 헤더, 출처 검사, 사용량 제한, 카카오 스킬 요청 검증
  dzip_admin.py      관리자 인증 (scrypt, 메모리 토큰 12시간, 실패 제한)
  dzip_library.py    문서 목록·쪽 텍스트 어댑터 (data/active.json → 세대, 없으면 fixtures/)
  dzip_mock.py       목업 대화 엔진 (서버 쪽 Skill 준비 전까지)
  dzip-settings.json 채널·봇 정보 (비밀값 없음)
  fixtures/          목업 공고 20건·법령 3건·일부 쪽 텍스트
  site/              index.html, admin.html, assets/, brand/, QR SVG
```

### 서버 쪽 엔진과 연결하는 곳

- **대화 엔진**: `app/dzip_kakao.py`에 `Skill(allow_sol=True)`가 생기면 `dzip_site.default_skill()`이 목업 대신 자동으로 씁니다. 필요한 메서드는 다음과 같습니다.
  - `turn(user, utterance, extra) -> 카카오 스킬 응답 dict`
  - (선택) 관리자 ‘현재 대화’ 화면용: `sessions() -> [{user, title, busy, pages, ageSeconds}]`, `session(user) -> {selected, question, replies[]}`
- **색인 데이터**: `DZIP_DATA_ROOT`(기본 `data/`)에 `active.json`과 `g/<세대>/notices.json`이 생기면 실제 세대를 읽습니다. 쪽 텍스트(`pages/<id>/physical.json`), 쪽 수(`receipts/<id>-pages.json`), 법령(`law/versions.json`)은 형식을 너그럽게 읽게 해 두었으니, 실제 형식이 다르면 `dzip_library.py`의 `_from_generation`, `pages`, `_laws`만 맞추면 됩니다.
- 목업으로 도는 동안 관리자 상단 배지는 주황색 ‘목업 데이터’로 표시됩니다.

## 선택 의존성

- PDF 등 문서 파싱: `uv add "autorag[parse]"` (용량 큼)
- GPU 리랭커 등: `uv add "autorag[gpu]"`
- `ko_kkma`, `ko_okt` 토크나이저(konlpy)는 Java(JDK)가 필요합니다. 기본 설정은 Java가 필요 없는 `ko_kiwi`를 사용합니다.
