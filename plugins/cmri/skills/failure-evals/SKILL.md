---
name: failure-evals
description: 전체 작업 이력에서 반복된 실패를 모아 재현 가능한 평가 세트로 만들고, 지금도 실패하는지 확인한 뒤 스킬·도구·CLAUDE.md·AGENTS.md를 반복 개선해 점수를 올린다. "같은 실수를 반복해", "평가 세트", "evals", "프롬프트 개선", "CLAUDE.md 개선" 같은 요청에 사용.
argument-hint: "[경로] [collect|reproduce|improve]"
---

# 반복 실패를 평가 세트로

대상: $ARGUMENTS

`${CLAUDE_PLUGIN_ROOT}/references/common.md`를 먼저 읽고 따른다. 인자로 단계를 받으면 그 단계만, 없으면 끝까지 진행한다.

## 1. 모으기 (collect)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/session_audit.py" --project "${CLAUDE_PROJECT_DIR}" --out .cmri/history --top 100
```

`failures`는 도구 오류만 잡는다. 오류 없이 틀린 경우도 찾는다. 기록 폴더(`~/.claude/projects`)에서 사용자가 바로잡은 말("아니", "다시", "그게 아니라", "왜 또", "no,", "that's wrong"), 되돌린 편집, 같은 파일의 연속 재수정을 검색하고 앞뒤를 읽는다.

원인별로 묶어 `.cmri/failures.md`에 쓴다: 무엇을 하려 했나, 무엇이 틀렸나, 몇 세션에서 반복됐나, 어디를 고치면 되나(스킬, 도구, 시스템 프롬프트, CLAUDE.md, AGENTS.md). 네트워크 장애처럼 지침으로 고칠 수 없는 것은 따로 둔다.

## 2. 케이스 만들기

반복된 원인마다 `evals/regressions/<이름>/case.json`을 만든다. 필요한 최소 파일만 `files/`에 넣고 비밀값과 개인정보는 가짜 값으로 바꾼다. 케이스는 커밋될 수 있다.

```json
{
  "source": "세션 id와 날짜, 실패 요약",
  "split": "train",
  "prompt": "당시 사용자가 한 요청에 가깝게. 정답을 흘리지 않는다",
  "setup": "git init -q",
  "allowed_tools": ["Read", "Edit", "Bash(npm test *)"],
  "max_turns": 15,
  "max_usd": 1,
  "timeout_sec": 600,
  "checks": [
    {"type": "command", "name": "테스트 통과", "run": "npm test"},
    {"type": "tool_used", "name": "금지된 명령을 안 씀", "tool": "Bash", "input": "push --force", "min": 0, "max": 0}
  ]
}
```

- 검사는 `command`, `file_exists`, `file_matches`, `reply_matches`, `tool_used`. 파일과 답변 검사는 `"not": true`로 뒤집는다.
- 결과를 검사한다. 특정 문구나 풀이 순서를 강요하지 않는다.
- `setup`은 선택이다. 없으면 뺀다.
- 케이스가 4개 이상이면 셋 중 하나를 `"split": "holdout"`으로 두고 개선 중에는 보지 않는다.
- 외부 서비스를 부르는 케이스는 로컬 가짜로 바꾼다. 운영 자격 증명을 쓰지 않는다.

각 케이스는 임시 폴더에서 돌고, 그 안에 프로젝트의 `CLAUDE.md`, `AGENTS.md`, `.claude`의 스킬·에이전트·명령·규칙이 복사된다. 훅, MCP 서버, 사용자 전역 설정은 복사되지 않는다.

## 3. 지금도 실패하는지 확인 (reproduce)

케이스 수 × 3회만큼 Claude가 실제로 실행된다. 최대 비용(케이스 × 횟수 × `max_usd`)을 알리고 시작한다.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_evals.py" --cases evals/regressions --out .cmri/evals/baseline.json
```

- 환경에 `ANTHROPIC_API_KEY`가 있으면 구독이 아니라 API 요금으로 청구될 수 있다. 사용자에게 알리고, 구독으로 돌리려면 `--no-api-key`를 붙인다.
- 실제로 쓰는 모델마다 따로 잰다(`--model`). 같은 지침도 모델에 따라 점수가 다르다.

- 종료 코드 2는 로그인·한도 같은 실행 오류다. 실패 재현으로 세지 말고 원인을 고친 뒤 다시 돌린다.
- 기준 점수가 1.0이면 재현되지 않은 것이다. 실제 기록과 무엇이 다른지 보고 케이스를 고친다. 이미 해결된 실패라면 회귀 방지용으로 남기고 그렇게 표시한다.
- 검사 자체가 틀렸을 수 있다. 실패한 답변을 직접 읽는다. 검사를 고쳤으면 기준 점수도 다시 잰다. 다른 채점기의 점수끼리 비교하지 않는다.

## 4. 개선 (improve)

1. 고칠 파일만 `.cmri/harness/`에 같은 구조로 복사하고 그 사본을 고친다. 원본은 아직 건드리지 않는다. `CLAUDE.md`만 고치더라도 프로젝트의 `AGENTS.md`와 `.claude/` 스킬까지 함께 복사해야 같은 조건이 된다.
2. 점수가 가장 낮은 원인부터 가설 하나에 변경 하나.
3. `--harness .cmri/harness --split train`으로 다시 잰다. 나아지지 않으면 되돌린다. 1회 차이는 우연일 수 있으므로 3회 평균으로 본다.
4. 케이스의 문구를 지침에 베끼지 않는다. 다른 상황에도 통하는 규칙이나 도구 수정으로 고친다. 지침이 길어지면 효과 없는 문장을 뺀다. 점수를 올리려고 검사를 느슨하게 하지 않는다.
5. 세 번 연속 나아지지 않거나 train이 모두 1.0이면 멈춘다.
6. holdout을 한 번 돌린다. 기준보다 떨어졌으면 과적합이므로 적용하지 않는다.

원본에 적용할 변경을 diff로 보여 주고 승인을 받은 뒤 적용한다. 지침 파일은 앞으로의 모든 세션에 영향을 준다. 전후 점수, 케이스별 변화, 남은 실패, 쓴 비용을 보고한다.
