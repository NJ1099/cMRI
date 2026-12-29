---
name: slop
description: 모든 소스와 테스트 파일을 하위 에이전트로 빠짐없이 읽어 LLM이 남긴 쓰레기 코드(실패할 수 없는 테스트, 빈 래퍼, 반복 주석, 불필요한 레거시, 불가능한 상황 처리, 중복 로직)와 실제 버그를 찾는다. 코드는 바꾸지 않는다. "슬롭", "SLOP AUDIT", "쓰레기 코드", "AI가 짠 코드 정리", "dead code" 같은 요청에 사용.
argument-hint: "[경로]"
---

# SLOP 감사

대상: $ARGUMENTS

`${CLAUDE_PLUGIN_ROOT}/references/common.md`를 먼저 읽고 따른다. **소스는 한 줄도 바꾸지 않는다.** 쓰는 곳은 `.cmri/slop/`뿐이다.

1. **목록**: `${CLAUDE_PLUGIN_ROOT}/references/slop-types.md`를 읽고, 웹에서 실제 사례를 찾아 보강해 `.cmri/slop/types.md`에 출처와 함께 저장한다. 이 프로젝트의 언어와 프레임워크에서 나오는 모양을 우선한다.

2. **배정**: `plan.json`이 이미 있고 `commit`이 지금 `git rev-parse HEAD`와 같으며 소스에 커밋 안 한 변경이 없으면 끊긴 점검이다. 다시 배정하지 말고 6단계의 `merge`를 돌려 빠졌다고 나온 것만 이어서 맡긴다. 커밋이 다르거나 커밋 안 한 변경이 있으면 `.cmri/slop/read`와 `verdict`에 날짜를 붙여 옮기고 새로 배정한다.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/slop_ledger.py" plan --root . --out .cmri/slop
   ```

   `plan.json`의 제외 목록을 훑어 직접 쓴 코드가 빠졌으면 별도 묶음으로 `batches`에 추가한다.

3. **읽기**: 묶음마다 `cmri:slop-reader` 에이전트를 하나씩 띄운다. 한 번에 3~5개씩 돌리고, 끝나는 대로 다음 묶음을 준다. 각자에게 묶음 번호, 파일 목록과 줄 수, `types.md` 경로, 결과 경로 `.cmri/slop/read/<묶음 번호>.json`을 준다.

4. **중복 찾기**: 묶음을 넘는 중복은 읽는 에이전트가 볼 수 없다. 전체 발견과 함수 이름을 모아 여러 묶음에 걸친 같은 로직을 직접 찾고, `.cmri/slop/read/cross.json`에 같은 형식으로 `findings`만 추가한다.

5. **반증**: 발견을 20개 안팎씩 나눠 `cmri:code-defender`에게 넘긴다. 결과 경로는 `.cmri/slop/verdict/<번호>.json`. 읽은 에이전트가 자기 발견을 판정하게 하지 않는다.

6. **합산**: 누락 파일, 덜 읽은 파일, 판정 없는 발견이 있으면 실패한다. 나온 항목을 다시 맡기고 통과할 때까지 반복한다.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/slop_ledger.py" merge --out .cmri/slop
   ```

   줄 수는 `summary.json`의 값만 쓴다. 겹친 줄은 한 번만 세어져 있다.

7. **버그 확인**: `bugs`는 해당 코드를 직접 읽어 재현 조건이 맞는지 확인하고, 확인된 것과 의심되는 것을 나눈다.

`.cmri/slop.md`에 쓴다: 유형별 표(발견 수, 없앨 수 있는 줄, 위험도, 위치), 확인된 버그, `unsure` 항목과 확인할 것, `keep` 판정 수, 읽은 파일 수와 제외한 파일. 채팅에는 없앨 수 있는 줄, 큰 유형 3개, 실제 버그를 알린다. 정리는 사용자가 따로 요청할 때 한다.
