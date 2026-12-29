# cMRI

**Codebase MRI. 코드베이스를 정밀 촬영하듯 속까지 들여다봅니다.**

AI와 함께 개발하다 보면 빌드는 점점 느려지고, 같은 실수가 되풀이되고, 아무도 안 쓰는 코드가 쌓입니다. cMRI는 Claude Code의 **작업 기록**과 **코드 전체**를 함께 읽어 원인을 찾고, 무엇부터 고칠지 효과와 위험도 순으로 알려주는 플러그인입니다.

*cMRI is a Claude Code plugin that audits your session history and your whole codebase: resource bottlenecks, slow tool calls, recurring failures (as runnable evals), AI slop, and cost. Findings are ranked by impact and risk. Instructions are in Korean; reports follow your language.*

## 무엇을 찾아주나

|촬영 부위|이런 질문에 답합니다|
|---|---|
|**자원** `resources`|왜 메모리가 부족했나? 어떤 작업이 컴퓨터를 붙잡고 있나?|
|**속도** `latency`|Claude가 무엇을 기다리느라 시간을 썼나? 10배 빨라질 곳은?|
|**반복 실패** `failure-evals`|왜 같은 실수를 또 하나? 지침을 고치면 정말 나아지나?|
|**SLOP** `slop`|실패할 수 없는 테스트, 빈 래퍼, 중복 로직이 어디에 몇 줄 있나?|
|**비용** `cost`|돈이 새거나 사용자가 기다리는 코드는 어디인가?|

## 어떻게 다른가

- **기록에서 출발합니다.** 코드만 보고 짐작하지 않고, 실제로 오래 걸리고 실패한 순간을 작업 기록에서 집계합니다.
- **빠뜨린 파일을 잡아냅니다.** `slop`은 모든 소스와 테스트 파일을 나눠 맡기고, 읽지 않았거나 덜 읽었다고 기록된 파일이 있으면 합산을 멈춥니다.
- **반대편이 검증합니다.** 한 에이전트가 문제를 찾으면 다른 에이전트가 "그 코드는 필요하다", "그 아이디어는 틀렸다"를 입증하려고 시도합니다. 이 검증을 통과한 것만 제안합니다.
- **같은 줄을 두 번 세지 않습니다.** 여러 문제가 겹쳐도 없앨 수 있는 줄은 한 번만 셉니다.
- **공통 설정과 프로젝트별 작업을 나눕니다.** 한 번 설정하면 다른 프로젝트에도 도움이 되는 것과 각각 해야 하는 것을 따로 정리합니다.

## 결과 예시

형식을 보여 주는 예시이며 수치는 가상입니다.

|순위|개선|지금|예상 효과|효과|위험도|적용 범위|
|--:|---|---|---|---|---|---|
|1|전체 테스트 대신 관련 테스트만 실행|회당 94초|회당 약 8초|높음|낮음|프로젝트별|
|2|자주 쓰는 읽기 명령을 허용 목록에 추가|승인 대기 추정 40분|대부분 제거|높음|낮음|공통|
|3|목록 화면의 반복 DB 조회 합치기|쿼리 51회|쿼리 2회|높음|중간|프로젝트별|

## 설치

터미널에서:

```bash
claude plugin marketplace add NJ1099/cmri
claude plugin install cmri@nj1099-tools
```

Claude Code 안에서는 `/plugin marketplace add NJ1099/cmri` 다음 `/plugin install cmri@nj1099-tools`를 실행합니다. Python 3.9 이상과 Git이 필요합니다.

## 명령

점검할 프로젝트 폴더에서 Claude Code를 열고 실행합니다.

|명령|하는 일|바꾸는 것|
|---|---|---|
|`/cmri:full`|다섯 가지를 모두 점검해 보고서 하나로|없음|
|`/cmri:resources`|CPU·RAM·디스크 때문에 막힌 지점|없음|
|`/cmri:latency`|무엇을 얼마나 기다렸는지, 10배 빨라질 곳|없음|
|`/cmri:failure-evals`|반복된 실패를 평가 세트로 만들고 지침 개선|`evals/` 추가, 지침은 승인 후 수정|
|`/cmri:slop`|모든 파일을 읽어 쓰레기 코드와 버그 찾기|없음|
|`/cmri:cost`|비용·성능 개선을 하나당 PR 하나로|브랜치와 PR|

처음이라면 `latency`부터 써 보세요. 가장 가볍습니다. 결과는 프로젝트의 `.cmri/`에 저장되고 커밋되지 않습니다.

## 알아둘 점

- **사용량**: `full`, `slop`, `cost`는 하위 에이전트를 많이 씁니다. `failure-evals`는 케이스마다 Claude를 여러 번 실행합니다.
- **머지**: `cost`는 기본으로 PR을 열어 두기만 합니다. `--auto-merge`를 붙이면 위험이 낮고 CI를 통과한 PR만 직접 머지합니다. 결제, 인증, 마이그레이션, 데이터 삭제는 항상 승인을 기다리도록 지시되어 있습니다. 확실히 막으려면 브랜치 보호 규칙도 켜세요.
- **개인정보**: 스크립트는 `~/.claude/projects`의 작업 기록을 읽기만 하고 외부로 보내지 않습니다. 다만 Claude가 읽은 내용은 평소 대화처럼 처리됩니다. 키를 가리는 처리는 완벽하지 않으니 보고서를 공유하기 전에 확인하세요.
- **대기 시간**: 기록에는 권한 승인을 기다린 시간이 섞여 있을 수 있습니다. CPU·RAM 사용량은 기록에 없어서 따로 잽니다.
- **평가 케이스**: `case.json`의 `setup`과 `command`는 내 컴퓨터에서 실행됩니다. 믿을 수 있는 케이스만 돌리세요.

## 개발

```bash
python -m unittest discover -s tests
claude plugin validate .
```

MIT License
