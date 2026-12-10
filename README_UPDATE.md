# 공고·법령 갱신

운영자가 선택한 기간의 LH 공고와 마이홈 임대·분양 공고를 가져오는 독립 명령이다. 개발용 데이터 루트에 공고별 원문과 최신·과거 법령판을 준비한다. 해당 Windows 사용자로 Dzip 소스 폴더에서 실행한다.

## 접속 점검

공공데이터포털에서 LH와 마이홈의 활용 승인을 각각 받고, 국가법령정보 공동활용에서 등록한 송신 IP에 대해 법령·행정규칙 목록과 본문 접근이 필요하다. 다음 설정은 수집 명령에서만 읽는다. [LH 조회 서비스](https://www.data.go.kr/data/15058530/openapi.do) · [마이홈 공공주택 조회](https://www.data.go.kr/data/15108420/openapi.do) · [국가법령정보 공동활용](https://open.law.go.kr/LSO/main.do)

| 서비스 | 환경 변수 | 환경 변수 미설정 시 Windows 자격 증명 관리자 |
|---|---|---|
| LH · 마이홈 임대·분양 | `DZIP_DATA_GO_KR_KEY` | `Dzip/PublicDataPortal` |
| 국가법령정보 | `DZIP_LAW_OC` | `Dzip/LawOpen` |

공공데이터포털 일반인증키는 **Decoding 값**을 사용한다. 다음 명령은 보안 입력 창에서 값을 받아 해당 Windows 계정에 저장한다.

```powershell
python -B -X utf8 credentials.py PublicDataPortal
python -B -X utf8 credentials.py LawOpen
```

기간을 입력하면 LH·마이홈 임대·분양을 각각 한 행 샘플링하고, 법령 3종의 목록과 본문 접근을 따로 검증한다. 결과에는 호출 기간·서비스·전체 건수·표본 건수 또는 실패 사유가 표시된다.

```powershell
python -B -X utf8 update.py check --since 2026-12-01 --until 2026-12-08
```

## 개발 데이터 세대 만들기

다음 예는 체크아웃 옆의 `DzipDataDev`를 개발용 출력 폴더로 사용한다. `--handoff`에는 전달받은 개발자 인계 ZIP을 지정한다. 기본 위치는 체크아웃의 상위 폴더이며 기본 파일명은 `Dzip-developer-handoff-2026-12-08.zip`이다. `DZIP_KIT`와 `AUTORAG_CHECKOUT`은 서비스 실행 때와 같은 위치를 사용한다. 인계 ZIP에서 공공 원문 파서와 색인 작성 도구를 가져오며, SHA-256을 확인한 뒤 해당 명령의 임시 폴더에서만 로드한다.

```powershell
$devData = Join-Path (Split-Path -Parent $PWD.Path) 'DzipDataDev'
python -B -X utf8 update.py refresh --since 2026-12-01 --until 2026-12-08 --data-root "$devData"
```

첫 갱신은 키트의 활성 세대를, 이후 갱신은 개발 루트의 활성 세대를 참조한다. 지정 기간에 포함된 공고는 수집 결과를 반영하고, 기간 밖의 공고는 기존 원문과 함께 유지한다. 서로 다른 정정·회차는 제목과 게시일·기관 식별자로 추적한다. 같은 제목 공고의 단지별 마이홈 행도 함께 저장한다.

기존 문서는 SDK·추출기·MinSync 빌드 지문, PDF·쪽 해시, 색인 영수증과 1,024차원 임베딩을 확인한다. 같은 원문이면 기존 색인을 새 세대로 복사하고 두 경로 메타데이터 파일을 새 위치에 연결한다. 신규·변경 원문과 새 목록 색인을 빌드하며, 모든 공고의 벡터 단독 검색 결과와 실제 원본·물리 쪽을 다시 검증한다. 법령판은 시행일과 공식 원문·별표 해시로 확인한다.

검증이 끝난 뒤에만 `active.json`을 원자적으로 교체한다. 빌드마다 고유한 경로를 먼저 부여해 워커가 저장한 절대 경로가 유지된다. 실패한 미활성 세대는 그 경로에 남고, 재시도는 새 세대를 만든다. PDF 물리 쪽을 확인할 수 없는 첨부, 권한 오류 또는 합계 변동이 있으면 활성 전환을 중단한다. 별도 스냅샷과 전체 하이브리드 색인을 저장할 여유 공간이 필요하다.

갱신한 자료는 같은 셸에서 `DZIP_DATA_ROOT`를 지정해 개발용 서버로 열 수 있다.

```powershell
$env:DZIP_DATA_ROOT=$devData
python -B -X utf8 server.py --port 8767
```

## 오프라인 회귀 검수

```powershell
python -B -X utf8 update_test.py
```

통합 테스트 2건은 위의 기본 위치에서 인계 ZIP을 읽는다. 해당 파일이 없으면 두 테스트가 건너뛰기로 표시된다. 테스트는 합성 API 응답과 키트 캡처를 사용한다. 공개 API 자격 증명 없이 요청 인자, 합계 변동·반복·누락, 목록·본문 권한, 외부 호스트 리디렉션, 세대 전환 실패, 원문 색인 이동과 실제 SDK 검색을 검사한다. 키 발급 후 제공기관의 실응답 검수는 위 `check` 명령으로 별도 수행한다.
