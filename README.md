# Codebase Checkup

작업 기록과 코드 전체를 점검하는 Claude Code 플러그인입니다. 느려진 원인, 반복된 실패, 쓰레기 코드, 새는 비용을 찾아 효과와 위험도 순으로 보고합니다.

*A Claude Code plugin that audits your session history and codebase: resource bottlenecks, slow tool calls, recurring failures (as runnable evals), AI slop, and cost. Instructions are in Korean; reports follow your language.*

## 설치

터미널에서:

```bash
claude plugin marketplace add NJ1099/codebase-checkup
claude plugin install codebase-checkup@nj1099-tools
```

Claude Code 안에서는 `/plugin marketplace add NJ1099/codebase-checkup` 다음 `/plugin install codebase-checkup@nj1099-tools`를 실행합니다. Python 3.9 이상과 Git이 필요합니다.

## 명령

점검할 프로젝트 폴더에서 Claude Code를 열고 실행합니다.

|명령|하는 일|바꾸는 것|
|---|---|---|
|`/codebase-checkup:full`|다섯 가지를 모두 점검해 보고서 하나로|없음|
|`/codebase-checkup:resources`|CPU·RAM·디스크 때문에 막힌 지점|없음|
|`/codebase-checkup:latency`|무엇을 얼마나 기다렸는지, 10배 빨라질 곳|없음|
|`/codebase-checkup:failure-evals`|반복된 실패를 평가 세트로 만들고 지침 개선|`evals/` 추가, 지침은 승인 후 수정|
|`/codebase-checkup:slop`|모든 파일을 읽어 쓰레기 코드와 버그 찾기|없음|
|`/codebase-checkup:cost`|비용·성능 개선을 하나당 PR 하나로|브랜치와 PR|

처음이라면 `latency`부터 써 보세요. 가장 가볍습니다. 결과는 프로젝트의 `.checkup/`에 저장되고 커밋되지 않습니다.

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
