# 될집 Dzip

## 문제 정의

공공주택 신청자가 먼저 알아야 할 것은 **내 조건으로 이 공고에 신청할 수 있는지, 언제까지 무엇을 해야 하는지**입니다. 한 공고 안에서도 신청 자격과 순위별 소득 기준, 청약 접수일과 서류 제출일이 서로 다른 표와 주석에 흩어져 있습니다.

서울 청년 매입임대 공고만 해도 2순위는 본인과 부모의 소득을 함께 보고, 3순위는 본인 소득을 봅니다. 청약을 접수하는 날과 대상자가 서류를 제출하는 날도 다릅니다. 신청자는 자신에게 적용되는 기준, 추가로 확인할 조건, 놓치면 안 되는 기한을 원문에서 하나씩 대조해야 합니다.

[카카오톡 1:1 상담](https://pf.kakao.com/_xgFDeX/chat) · [운영 홈페이지](https://dzip.luplin.com/) · [운영 상담 화면](https://dzip.luplin.com/consult) · [로컬 상담 화면](http://127.0.0.1:8766/)

[상담 흐름](#공공주택-상담-흐름) · [사용 모델과 동의](#사용-모델과-동의) · [AutoRAG 검색과 PDF 근거](#autorag-검색과-pdf-근거) · [Windows 실행](#기존-키트-연결과-실행)

## 공공주택 상담 흐름

될집은 웹과 카카오톡에서 선택한 공고의 조건과 일정을 안내하고, 각 답에 근거가 있는 PDF 쪽을 연결합니다. 같은 공고에서 질문을 이어 가며 답과 원문을 대조할 수 있습니다.

1. **공고를 찾습니다.** `서울 청년 매입임대`를 검색해 첫 공고를 선택합니다.
2. **일정을 구분합니다.** `청약 접수 일정과 신청 방법은?`을 물으면 시연 자료 기준 12월 14일 10시부터 16일 16시까지 인터넷·LH청약플러스 앱으로 신청한다는 답이 나옵니다. 이어서 `온라인 서류제출은 언제예요?`를 물으면 12월 21일 10시부터 23일 16시까지인 별도 행을 찾습니다. 두 답의 출처를 열어 PDF 5쪽에서 대조할 수 있습니다. [시연 공고문 5쪽](https://dzip.luplin.com/original/nb641ad68c354/1#page=5)
3. **순위를 몰라도 내 조건부터 확인합니다.** 서울 청년 매입임대 공고에서 `무주택이에요`를 누르면 수급자 가구·지원대상 한부모가족·차상위계층에 해당하는지 묻습니다. `모름`을 누르면 본인과 심사 대상 부모가 모두 몇 명인지 묻고, 본인·부모 합산 소득과 본인 소득을 구분해 확인합니다. 계속 `모름`으로 답한 항목은 마지막에 공고문 3쪽 근거와 함께 모아 보여줍니다. [합성 대화 회귀 테스트](test_dialogue.py)

4. **금액의 단위를 확인합니다.** 월소득을 묻는 질문에 `200`을 보내면 **200만 원**과 **200원** 중 어느 쪽인지 확인한 뒤 기록합니다. 이미 입력한 값은 `본인과 부모 합산 월소득 200만원으로 정정`처럼 대상·금액·단위를 함께 적어 고칠 수 있습니다.

5. **자동차가액을 묻기 전에 차량 보유 여부를 확인합니다.** 서울 청년 매입임대의 2순위에서는 본인과 심사 대상 부모, 3순위에서는 본인 명의의 차량을 확인합니다. **차량 없음**을 고르면 가액 질문을 건너뜁니다. **차량 있음**을 고르면 해당 차량의 가액을 묻고, **모르겠어요**를 고르면 미확인으로 남깁니다. [차량 상담 회귀 테스트](test_vehicle.py)

카카오의 기본 웰컴 메시지는 최초 1회 표시됩니다. 채팅방에 다시 들어오면 **새 상담 시작**을 눌러 인사부터 다시 시작할 수 있습니다. 새 자기소개로 `35세 서울` 또는 `37세 서울`을 보내면 이전 공고와 신청 조건을 비우고 새 나이와 희망 지역으로 공고를 찾습니다. 진행 중인 나이·지역 확인 질문에 이어서 답할 때는 현재 공고의 상담을 계속합니다. 운영 담당자는 12월 10일 16시 19분(한국 시간)에 카카오 v1.6의 **새 상담 시작** 메뉴를 게시했습니다.

시연 키트의 수집일은 **2026년 12월 8일**입니다. 서비스는 현재 한국 시각과 공고 일정을 대조해 접수 상태를 표시합니다. 인수 테스트는 같은 흐름을 재현하도록 12월 8일 정오로 고정합니다.

## 사용 모델과 동의

| 경로 | 모델과 역할 | 실행 조건 |
|---|---|---|
| 기본 검색·상담 | 로컬 `Qwen3-Embedding-0.6B`가 하이브리드 검색용 1,024차원 벡터를 만듭니다. 일정·순위·자격 답변은 검색한 원문 표와 규칙에서 조합합니다. | 준비된 키트와 SDK가 있으면 외부 모델 키 없이 로컬 웹에서 시연할 수 있습니다. 카카오 채널은 HTTPS 연결이 필요합니다. |
| 카카오 AI 답변 | Qwen API의 기본 생성 모델 `qwen4-max`가 AutoRAG에서 찾은 공고문을 읽습니다. | **자세히**를 눌러 전송할 자료를 확인하고 **AI 답변 받기**를 누르면 Qwen에 공고 발췌, 질문 주제와 입력한 신청 조건을 보냅니다. |
| 웹 심층 상담 | Hermes·Codex의 읽기 전용 `gpt-6.2-sol`(`high`) 세션과 Qwen을 사용할 수 있습니다. | 질문별 전송에 동의한 뒤 Sol, Qwen 또는 두 모델 비교를 선택합니다. |

카카오에서 **원문 근거 보기**를 누르면 로컬에서 확인한 답을 바로 볼 수 있습니다. 모델에 요청한 뒤에는 **분석 상태 확인**을 눌러 결과와 출처를 받습니다. 같은 버튼을 두 번 눌러도 한 건으로 처리합니다.

운영 담당자는 실제 Qwen 답변의 접수기간이 공고 원문과 일치함을 확인했습니다. 당시 비교 버튼을 누른 시점부터 응답을 받기까지 걸린 시간은 단건 측정에서 16.411초였습니다. 앞서 OpenAI API로 시도한 생성 요청은 HTTP 400을 반환했습니다.

카카오에서 한 질문의 Qwen 호출 상한(`maxModelCalls`)은 1~5회이며 기본값은 5입니다. 원문을 더 찾거나 잘못된 인용을 수정할 때도 이 한도 안에서 처리합니다.

심층 답변도 인용한 원문 줄, 순위, 금액을 검증합니다. 수정 요청 후에도 검증에 실패하면 판정을 보류합니다. [모델 호출과 인용 검사](models.py) · [웹 동의 처리](server.py) · [카카오 동의 처리](dialogue.py)

## AutoRAG 검색과 PDF 근거

| 단계 | 실제 동작과 구현 |
|---|---|
| 공고와 검색 범위 선택 | `catalog()`는 목록 색인을 조회합니다. 공고를 고르면 `pick_pages()`가 그 공고의 색인에서 질문에 맞는 쪽을 찾습니다. 접수·서류 일정은 MinSync BM25로 빠르게 조회합니다. [engine.py](engine.py) · [retrieval.py](retrieval.py) |
| 하이브리드 검색 호출 | Node 워커는 키트 색인을 만들 때 기록한 SHA-256과 SDK의 `dist/index.js`를 대조합니다. `new AutoRAGAgent(...)`에 공고의 문서·색인 경로를 주고 `retrieveWithDiagnostics(query, { topK: 14 })`를 호출합니다. 하이브리드 검색은 로컬 임베딩과 BM25를 사용합니다. 반환된 파일이 선택한 자료 폴더에 속하는지도 확인합니다. [worker.mjs](worker.mjs) |
| 쪽과 첨부 검증 | `Corpus.page()`는 쪽 매핑, 페이지 텍스트 및 원본 PDF의 해시를 대조하고 첨부 번호와 실제 쪽을 연결합니다. 답변은 검증한 쪽의 표에서 해당 행을 골라 표시합니다. [corpus.py](corpus.py) · [일정과 표 선택](engine.py) |
| 사용자가 원문 대조 | 웹 출처 버튼은 `/original/<공고 ID>/<첨부 번호>#page=<쪽>`을 엽니다. 서버는 그 첨부의 해시를 확인해 PDF를 제공합니다. 인수 테스트는 HTTP로 받은 바이트까지 대조합니다. [PDF 제공](server.py) · [출처 버튼](static/app.js) · [인수 테스트](acceptance.py) |

## 기존 키트 연결과 실행

키트에는 색인을 만들 때 쓴 `@autorag/librarian` **2.16.1** 빌드(`tools/sdk/autorag-librarian-2.16.1.tgz`)와 `kordoc` **4.24.19**를 고정한 npm 잠금 파일이 있습니다. 새 PC에는 제공받은 키트를 먼저 풀고 이 빌드를 사용하세요. 아래 두 검사는 각각 자료·색인 무결성과 SDK의 실제 하이브리드 검색 결과를 확인합니다. GitHub에는 서비스 소스와 검수 사본을 제공하며, 원문 PDF·색인·모델 가중치는 기존 키트에서 읽습니다. 키트와 SDK·모델·공공자료의 이용 조건은 각 제공처의 배포 안내를 확인하세요.

Windows x64, Python 3.11 이상, Node.js 24와 npm을 사용합니다. 검증 환경은 Python 3.11.14, Node.js 24.4.0, npm 11.4.2입니다. 기존 `DzipKit`에 든 공고·법령, PDF, 검색 색인, 로컬 임베딩과 키트용 SDK를 사용합니다. 다음 명령은 체크아웃 루트의 PowerShell에서 실행합니다.

```powershell
$kitPath = Read-Host '기존 DzipKit 폴더 경로'
$env:DZIP_KIT = (Resolve-Path -LiteralPath $kitPath).Path
$env:DZIP_DATA_ROOT = Join-Path $env:DZIP_KIT 'data'
$env:DZIP_PYTHON = (Get-Command python.exe).Source
& $env:DZIP_PYTHON -B -X utf8 (Join-Path $env:DZIP_KIT 'prepare.py')
if ($LASTEXITCODE -ne 0) { throw '키트 검사 실패' }
```

기존 SDK 설치가 있으면 아래에서 `node_modules`의 상위 폴더(예: 키트의 `work` 또는 기존 서비스의 `runtime-sdk`)를 입력합니다. 새로 설치하려면 Enter를 누릅니다. 이 경우 키트의 `tools/sdk`에서 로컬 패키지와 잠금 파일을 복사해 설치합니다.

```powershell
$sdkRoot = Read-Host '기존 SDK 설치 폴더 (새로 설치하려면 Enter)'
if (-not $sdkRoot) {
    $sdkRoot = Join-Path $PWD 'runtime-sdk'
    if (-not (Test-Path -LiteralPath $sdkRoot)) {
        Copy-Item -LiteralPath (Join-Path $env:DZIP_KIT 'tools/sdk') -Destination $sdkRoot -Recurse
    }
}
Push-Location -LiteralPath $sdkRoot
try {
    if (-not (Test-Path -LiteralPath 'node_modules/@autorag/librarian/dist/index.js')) {
        npm.cmd ci --no-audit --no-fund --prefer-offline
        if ($LASTEXITCODE -ne 0) { throw 'SDK 의존성 설치 실패' }
    }
    $env:AUTORAG_CHECKOUT = (Resolve-Path -LiteralPath 'node_modules/@autorag/librarian').Path
    node (Join-Path $env:DZIP_KIT 'tools/verify-sdk.mjs')
    if ($LASTEXITCODE -ne 0) { throw 'SDK 검색 검사 실패' }
} finally {
    Pop-Location
}
.\run.ps1 -DisableSol
```

키트 검사에서 `[4/4] PASS`, SDK 검사에서 `PASS · AutoRAGAgent · minsync-hybrid`와 `N005.md`를 확인할 수 있습니다. 자료 세대에는 공고 20건과 PDF 21개가 있고, 검색은 로컬 Qwen3 임베딩의 1,024차원 벡터를 사용합니다. 키트 세부 안내는 기존 키트 폴더의 `START-HERE.md`에 있습니다.

## 시작과 재시작

같은 PowerShell에서 `.\run.ps1`을 실행하면 서비스 주소가 표시됩니다. 기본 포트 8766이 사용 중이면 빈 포트를 선택합니다. 실제 주소는 출력 또는 `.runtime/listener.json`에서 확인합니다. 서비스 상태는 해당 주소의 `/health`에서 확인할 수 있습니다. 모델 설정을 바꾼 뒤에는 `.\run.ps1 -Restart`를, 로컬 검색 전용으로 재시작할 때는 `.\run.ps1 -Restart -DisableSol`을 실행합니다.

서버가 출력한 주소로 상태를 확인합니다. 키트의 시연 세대라면 `status`는 `ok`, `notices`는 20입니다.

```powershell
$stateDir = if ($env:DZIP_STATE) { $env:DZIP_STATE } else { Join-Path $PWD '.runtime' }
$base = (Get-Content -Raw -LiteralPath (Join-Path $stateDir 'listener.json') | ConvertFrom-Json).url
Invoke-RestMethod "$base/health" | Select-Object status, generation, notices
```

## 모델과 카카오 설정

| 기능 | 설정 이름 | 사용하는 시점 |
|---|---|---|
| 웹 Sol 심층 상담 | `HERMES_AGENT_ROOT`, `DZIP_ENABLE_SOL` | Hermes와 Codex가 설치되고 ChatGPT에 로그인한 Windows 계정으로 실행합니다. 읽기 전용 임시 세션에서 `gpt-6.2-sol`을 `high`로 호출합니다. |
| 별도 심층 API의 OpenAI 모드 | `OPENAI_API_KEY`, `DZIP_OPENAI_MODEL`, `DZIP_OPENAI_REASONING_EFFORT` | `/api/deep`에서 OpenAI를 명시할 때 사용하는 설정입니다. 카카오 AI 답변에는 Qwen 키를 설정합니다. |
| Qwen 단독 또는 비교 | `QWEN_API_KEY`, `DZIP_QWEN_ENDPOINT` 또는 `DZIP_QWEN_BASE_URL`, `DZIP_QWEN_MODEL`, `DZIP_QWEN_THINKING` | 운영자가 지정한 호환 API와 허용 모델을 사용합니다. 기본 비교 모델은 `qwen4-max`입니다. HTTPS 전체 주소는 `/chat/completions`까지 포함합니다. 기본 주소만 지정하면 이 경로를 덧붙입니다. |
| 카카오 스킬 | `DZIP_SKILL_KEY`, `DZIP_BOT_ID` | 챗봇의 스킬 헤더 `X-Dzip-Skill-Key`와 대상 봇 ID로 요청을 인증합니다. 로컬 URL은 노트북용이며 채널 연결에는 외부 HTTPS 주소가 필요합니다. |
| 선택 수집 | `DZIP_DATA_GO_KR_KEY`, `DZIP_LAW_OC` | 관리자가 별도로 LH·마이홈·법령 데이터를 갱신할 때 사용합니다. |
| 자료와 상태 | `DZIP_KIT`, `DZIP_DATA_ROOT`, `AUTORAG_CHECKOUT`, `DZIP_STATE`, `DZIP_PORT` | 별도 데이터 세대, SDK 설치, 세션 DB 또는 수신 포트를 지정할 때 사용합니다. |

Windows 자격 증명 관리자에 저장할 때 아래 명령을 **각 서비스가 실제로 필요한 경우에만** 사용하세요. 값은 실행 후 숨김 입력창에 입력합니다. 환경 변수로 주입한 값이 우선합니다. 웹 심층 상담에서 비교를 선택하면 해당 공고 발췌, 상담 주제, 필요한 조건이 각 모델로 전송됩니다.

```powershell
python -B -X utf8 credentials.py Qwen
python -B -X utf8 credentials.py QwenEndpoint
python -B -X utf8 credentials.py SkillKey
python -B -X utf8 credentials.py PublicDataPortal
python -B -X utf8 credentials.py LawOpen
```

예약 작업에서 별도로 보호한 제공자 키를 읽을 때는 서비스 계정에 `DZIP_PROVIDER_KEYS_DIR`를 설정합니다. 이 디렉터리를 지정하면 환경 변수에 없는 제공자 키는 그 안의 Windows DPAPI 파일에서 읽습니다. Qwen 주소는 환경 변수 또는 위의 `QwenEndpoint` 숨김 입력으로 설정합니다. [키 조회 순서](credentials.py)

## 3분 시연

아래 나이·연봉·거주 조건은 같은 답변 흐름을 재현하기 위한 가상 입력입니다.

| 경과 시간 | 화면에서 할 일 | 눈으로 확인할 것 |
|---|---|---|
| 0:00~0:40 | 서울 청년 매입임대 → 첫 공고 → 청약 접수 일정 → 출처 | 12월 14일 10시~16일 16시, LH청약플러스. PDF 5쪽과 대조합니다. |
| 0:40~1:10 | 같은 공고에 온라인 서류제출은 언제예요? → 3순위는 누구 소득을 봐요? | 12월 21일 10시~23일 16시는 5쪽, 본인의 월평균소득 4,576,036원 이하는 3쪽입니다. |
| 1:10~1:50 | 새 카카오 상담에서 36세 미혼 서울 거주 연봉 5000, 지역 관계없이 추천 → 서울 청년 공고 선택 → 무주택이에요 → 모름 | 입력한 조건을 유지합니다. 복지 자격을 모른다고 답하면 본인과 심사 대상 부모의 인원을 묻습니다. |
| 1:50~2:25 | 하남풍산3단지 국민임대 → 접수 일정과 후순위 조건은? | 12쪽에서 1순위·후순위 접수 날짜, 초과 시 중단 조건과 해당 마감일 17시 이후 공지를 대조합니다. |
| 2:25~3:00 | 아래 검수 결과의 실모델 비교표를 엽니다. 현장 동의가 있으면 웹에서 심층 답변을 요청할 수 있습니다. | 같은 가상 질문에 두 모델이 확인필요로 답한 이유, 실제 원문 쪽, 토큰 수와 모델 응답 시간을 비교합니다. |

## 인수 테스트와 소스

서울 청년 매입임대의 새 조건 상담은 합성 사례로 판정·대화 회귀 26건, HTTP 인수 12건, 검색 적중 점검 8건을 통과했습니다. 격리된 로컬 카카오 스킬에서 합성 세션 6개로 이전 버전의 `순위를 잘 모르겠어요` 버튼과 다음 `모름` 버튼을 차례로 눌렀습니다. 첫 회를 제외한 응답 시간 중앙값은 각각 39.55ms와 52.31ms였고 외부 모델 호출은 0회였습니다. [회귀 결과](reports/2026-12-10-rank-intake/regression.txt) · [HTTP 인수·검색 결과](reports/2026-12-10-rank-intake/acceptance.json) · [버튼별 측정값과 응답](reports/2026-12-10-rank-intake/button-latency.json)

운영 담당자는 12월 10일 15시 55분 19초(한국 시간)에 카카오 상담 엔진을 갱신한 뒤 공개 스킬에서 이전 버전이 발급한 버튼을 확인했습니다. 이번 한 차례의 HTTPS 측정에서 첫 클릭은 1.202초(세 가지 복지 유형과 공고문 3쪽), 이어서 `모름`은 0.631초(1순위 미확인, 본인·부모 심사 인원 질문), `두 명`은 0.500초(2인 월평균소득 기준 6,452,897원과 3·4쪽 근거)였습니다. 중복 클릭은 한 번만 반영됐고, 먼저 입력한 급여·국적 조건 재사용, 미확인 항목 요약, 청약 일정의 5쪽 근거도 확인했습니다.

```powershell
python -B -X utf8 -m unittest -v test_decision test_dialogue
python -B -X utf8 acceptance.py --report-dir (Join-Path $env:TEMP 'dzip-acceptance')
```

테스트는 한국 시간 2026년 12월 8일 정오를 주입하고, 임시 상태 폴더에 별도 HTTP 서버를 띄웁니다. 검색·답변·버튼·서버 재시작·모의 모델 오류를 검증합니다. 위 명령은 임시 폴더의 `dzip-acceptance/acceptance.json`에 이번 결과를 기록합니다. `--report-dir`을 생략하면 상태 폴더의 `reports/acceptance.json`을 사용합니다. 기존 시연 결과는 [검수 결과표](reports/RESULTS.md)와 [공개용 실측 JSON](reports/acceptance.json)에서 확인할 수 있습니다. 12월 10일 합성 사례의 [인수 테스트 12건](reports/2026-12-10-regression/acceptance.json), [판정·대화 회귀 21건](reports/2026-12-10-regression/regression.txt), [보증금 전환이율 응답과 로컬 지연 측정](reports/2026-12-10-regression/conversion-http.json)도 확인할 수 있습니다.

카카오톡에서 **될집 Dzip** 채널의 1:1 채팅을 열어 `36세 미혼, 서울 거주, 지역 관계없이 추천`을 보내세요. 1번 공고를 누른 뒤 `청약 접수 시작과 마감 시각, 신청 방법은?`을 물으면 됩니다. 12월 10일 14시 1~2분에 실제 PC 카카오톡 대화창에서 세 단계의 답과 5쪽 출처를 확인했습니다. 운영·테스트 스킬 주소는 [될집 HTTPS 스킬](https://dzip.luplin.com/kakao/skill)입니다. 이 주소는 카카오가 인증된 POST 요청을 보낼 때 사용합니다.

운영 웹을 390×844 브라우저 뷰포트에서 열어 상담 입력창과 공고 목록에 가로 넘침이 없는지 확인했습니다. 최종 운영 서버에서 예열 후 HTTPS로 같은 접수 질문을 반복한 세 번의 중앙값은 0.599초입니다. [운영 배포·재시작·복구](ops/운영-배포.md) · [운영 지연 측정](ops/skill-benchmark.json)

운영 담당자는 12월 10일 16시 31분(한국 시간)에 차량 보유 여부를 먼저 확인하는 버전을 배포하고, 공개 스킬 응답에서 새 상담 시작·금액 단위 확인·차량 질문을 점검했습니다.

카카오 Qwen 전송 동의와 재입장 동작은 `python -B -X utf8 -m unittest -v test_kakao_models test_profile_restart test_money_dialogue test_money_turns test_dialogue test_vehicle`로 검증합니다. 합성 사례로 이전 버전의 버튼, 중복 클릭, 새 상담의 조건 초기화, 금액 단위 확인·정정, 본인·부모의 차량 심사 범위, 키 누락 시 원문 근거를 확인합니다.

일반매각의 개인 자격 판정은 `python -B -X utf8 -m unittest -v test_decision.py`로 따로 검증할 수 있습니다. 원문의 완전한 개인 신청자격 절과 구조화된 기준일 사실을 함께 대조합니다. 3순위 소득처럼 일부 조건만 묻는 질문은 해당 사실·심사 기준과 후속 확인 질문을 제공합니다.

관리자용 갱신 명령과 별도 개발 세대의 검증 방법을 제공합니다. 오프라인 회귀 검사는 합성 원문 1건을 새로 색인하고 기존 서울 공고를 재사용해 실제 세대 전환을 확인합니다. [공고·법령 갱신](README_UPDATE.md)

| 경로 | 역할 |
|---|---|
| [server.py](server.py), [static/](static/) | 웹, PDF 원본, NDJSON 심층 응답과 카카오 HTTP 진입점 |
| [retrieval.py](retrieval.py), [worker.mjs](worker.mjs) | 상주 Node.js 워커, 로컬 AutoRAG 하이브리드와 MinSync BM25 조회 |
| [corpus.py](corpus.py), [engine.py](engine.py) | 공고·법령판, 무결성 검증, 표·근거·질문 연결 |
| [decision.py](decision.py) | 일반매각 개인 신청자격의 독립적인 조건·출처 검증 |
| [profile.py](profile.py), [dialogue.py](dialogue.py) | 명시된 조건, 공고 선택, 카카오 티켓과 SQLite 만료 |
| [models.py](models.py), [credentials.py](credentials.py) | 모델별 동의·호출, 인용 검증, 자격 증명 읽기 |

## 공개 사이트 · 관리자 콘솔 (`app/`)

Python 표준 라이브러리만 쓰는 서버 하나가 공개 사이트(`/`), 웹 채팅 API, 관리자 콘솔(`/admin`), 카카오 스킬(`/kakao/skill`)을 같은 포트에서 처리합니다. 화면은 빌드 도구 없는 정적 HTML·CSS·ES 모듈입니다.

```bash
python3 -B -X utf8 app/dzip_admin.py --set-password      # 관리자 비밀번호 (private/admin.json, git 제외)
python3 -B -X utf8 app/dzip_site.py --port 8790 --web-sol # http://127.0.0.1:8790 (상담 서버 8766과 별도)
```

```
app/
  dzip_site.py       HTTP 라우팅, 보안 헤더, 출처 검사, 사용량 제한, 카카오 스킬 요청 검증
  dzip_admin.py      관리자 인증 (scrypt, 메모리 토큰 12시간, 실패 제한)
  dzip_library.py    문서 목록·쪽 텍스트 어댑터 (data/active.json → 세대, 없으면 fixtures/)
  dzip_mock.py       목업 대화 엔진 (서버 쪽 Skill 준비 전까지). ‘AI 답변 받기’는 설정한 모델(Qwen)을 실제로 호출
  dzip_config.py     관리자 런타임 설정 (AI 모델·API 키, AutoRAG, 자동 갱신) → private/runtime.json
  dzip_llm.py        OpenAI 호환 Chat Completions 호출 (Qwen compatible-mode), 공고문 근거 프롬프트
  dzip_updater.py    매일 자동 갱신 스케줄러 (update.py refresh/check 실행, 기록은 private/update-log.json)
  dzip-settings.json 채널·봇 정보 (비밀값 없음)
  fixtures/          목업 공고 20건·법령 3건·일부 쪽 텍스트
  site/              index.html, admin.html, assets/, brand/, QR SVG
```

### 관리자 콘솔 설정 메뉴

아래는 사이트 관리자 화면의 설정입니다. 운영 카카오 스킬에서는 Qwen 전송에 동의한 질문만 Qwen으로 보냅니다.

| 메뉴 | 하는 일 |
|---|---|
| AI 모델 | 카카오톡·웹 채널별 응답 모델을 Sol / Qwen / 둘 다 비교 / 끄기 중에서 고릅니다. Qwen(대회 제공 `qwen4-max`)의 Base URL·API 키·모델·생각 모드·temperature·최대 토큰을 넣고 ‘연결 확인’으로 짧은 요청 1회를 보내 봅니다. 테스트 채팅에서도 모델을 골라 답을 비교할 수 있어요. |
| AutoRAG | 검색 방식(하이브리드·BM25·벡터), top-k, 결합 방식(RRF k·CC 가중치), BM25 토크나이저, 리랭커, 프롬프트(fstring), 컨텍스트 쪽 수·글자 수, 생성 temperature·토큰, 평가 지표를 바꿉니다. 저장한 값으로 AutoRAG 0.3 평가 config YAML을 만들어 내려받을 수 있어요. 운영 상담 서버의 색인 검색(worker.mjs)은 색인 지문 때문에 기존 하이브리드 top-14를 그대로 씁니다. |
| 자동 갱신 | 매일 정한 한국 시각에 `update.py refresh`(또는 `check`)를 최근 N일치로 실행합니다. 데이터 루트·인계 ZIP·공공데이터포털 키·법령 OC를 넣고, 실행 기록과 출력 끝부분을 봅니다. 검증을 통과해야만 세대가 바뀝니다. |

**비밀값은 깃에 올리지 않습니다.** 관리자 비밀번호 해시(`private/admin.json`), 공유용 비밀번호 메모(`private/ADMIN-PASSWORD.txt`), API 키가 든 런타임 설정(`private/runtime.json`)은 모두 `.gitignore`의 `private/` 아래에 있고 권한 600으로 저장합니다. 관리자 API는 키의 끝 4자리만 돌려줍니다. 서버를 새로 옮기면 `dzip_admin.py --set-password`로 비밀번호를 다시 정하고, 관리자 › AI 모델에서 키를 다시 넣습니다.

### 서버 쪽 엔진과 연결하는 곳

- **대화 엔진**: `app/dzip_kakao.py`에 `Skill(allow_sol=True)`가 생기면 `dzip_site.default_skill()`이 목업 대신 자동으로 씁니다. 필요한 메서드는 다음과 같습니다.
  - `turn(user, utterance, extra) -> 카카오 스킬 응답 dict`
  - (선택) 관리자 ‘현재 대화’ 화면용: `sessions() -> [{user, title, busy, pages, ageSeconds}]`, `session(user) -> {selected, question, replies[]}`
- **색인 데이터**: `DZIP_DATA_ROOT`(기본 `data/`)에 `active.json`과 `g/<세대>/notices.json`이 생기면 실제 세대를 읽습니다. 쪽 텍스트(`pages/<id>/physical.json`), 쪽 수(`receipts/<id>-pages.json`), 법령(`law/versions.json`)은 형식을 너그럽게 읽게 해 두었으니, 실제 형식이 다르면 `dzip_library.py`의 `_from_generation`, `pages`, `_laws`만 맞추면 됩니다.
- 목업으로 도는 동안 관리자 상단 배지는 주황색 ‘목업 데이터’로 표시됩니다.

## AutoRAG 평가 환경 (uv)

[AutoRAG](https://github.com/Marker-Inc-Korea/AutoRAG) 0.3.x 파이프라인 최적화 실험용입니다. Python 3.12와 [uv](https://docs.astral.sh/uv/)를 씁니다. 위 상담 서버(Python 3.11, Node.js SDK)와는 따로 동작합니다.

### 시작하기

```bash
uv sync                 # .venv 생성 + 의존성 설치 (Python 3.12 자동 사용)
cp .env.example .env    # OPENAI_API_KEY 입력
```

### 폴더 구조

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

### 파이프라인 최적화 실행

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

### 선택 의존성

- PDF 등 문서 파싱: `uv add "autorag[parse]"` (용량 큼)
- GPU 리랭커 등: `uv add "autorag[gpu]"`
- `ko_kkma`, `ko_okt` 토크나이저(konlpy)는 Java(JDK)가 필요합니다. 기본 설정은 Java가 필요 없는 `ko_kiwi`를 사용합니다.
