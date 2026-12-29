---
name: full
description: 자원 병목, 느린 도구 호출, 반복 실패, SLOP, 비용과 성능을 한 번에 점검해 통합 보고서를 만든다. 코드는 바꾸지 않는다.
argument-hint: "[경로]"
disable-model-invocation: true
---

# 전체 점검

대상: $ARGUMENTS

`${CLAUDE_PLUGIN_ROOT}/references/common.md`를 먼저 읽고 따른다. 여러 스토어나 미니앱이 있으면 프로젝트마다 전부 돌린다.

아래 스킬 파일을 차례로 읽고 그 절차를 실행한다. 이 점검에서는 **보고까지만** 한다.

1. `${CLAUDE_PLUGIN_ROOT}/skills/resources/SKILL.md`: 전부
2. `${CLAUDE_PLUGIN_ROOT}/skills/latency/SKILL.md`: 전부
3. `${CLAUDE_PLUGIN_ROOT}/skills/failure-evals/SKILL.md`: 1단계(모으기)만
4. `${CLAUDE_PLUGIN_ROOT}/skills/slop/SKILL.md`: 전부
5. `${CLAUDE_PLUGIN_ROOT}/skills/cost/SKILL.md`: 1~3단계만. PR은 만들지 않는다

한 단계가 막히면 이유를 적고 다음으로 넘어간다.

`.checkup/REPORT.md`에 하나로 모은다.

1. 먼저 고칠 5가지
2. 실제 버그
3. 전체 순위표(중복 항목은 합친다)
4. 한 번만 하면 되는 공통 설정
5. 프로젝트마다 해야 하는 일. 여러 개면 프로젝트별 표
6. 못 본 것과 확인이 필요한 질문

끝나면 다음에 쓸 명령을 알린다: 실패 재현과 개선은 `/codebase-checkup:failure-evals`, 개선 PR은 `/codebase-checkup:cost`.
