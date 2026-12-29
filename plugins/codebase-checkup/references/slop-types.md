# SLOP 유형

점검을 시작할 때 웹에서 최근 사례를 찾아 이 목록을 보강한다. 웹을 쓸 수 없으면 이 목록만 쓰고 그렇게 밝힌다.

|type|무엇인가|찾는 법|SLOP이 아닌 경우|
|---|---|---|---|
|`dead-test`|실패할 수 없는 테스트|구현을 망가뜨려도 통과한다. 모의 객체의 반환값을 그대로 단언, `expect(true)`, 단언 없음, 예외를 삼킴|"예외 없이 끝난다"가 실제 요구인 스모크 테스트|
|`noop-wrapper`|아무 일도 안 하는 래퍼|인자를 그대로 넘기는 함수·클래스, 구현이 하나뿐인 인터페이스|공개 API, 테스트 경계, 프레임워크가 요구하는 모양|
|`echo-comment`|코드를 반복하는 주석|지워도 잃는 정보가 없다|이유, 제약, 링크, 도구용 지시 주석(`eslint-disable`, `type: ignore`), 라이선스|
|`legacy`|아무도 안 쓰는 레거시 지원|호출자가 없는 옛 이름, 항상 켜진 플래그, 지원이 끝난 버전 분기|저장된 옛 데이터나 배포된 옛 앱이 아직 쓰는 경로|
|`impossible`|생길 수 없는 상황 처리|타입이나 앞선 검사가 이미 막은 null 검사, 던지지 않는 코드의 try/catch|외부 입력, 네트워크, 파일, 타입이 보장하지 않는 경계|
|`duplicate`|같은 로직을 여러 번 작성|이름만 다른 도우미, 복사한 검증·포맷 로직. 남길 하나를 빼고 나머지만 센다|우연히 닮았지만 따로 바뀔 코드|
|`dead-code`|쓰이지 않는 코드|이전 시도의 잔재, 도달 불가 분기, 안 쓰는 export|설정·동적 로딩·외부 사용자가 부르는 코드|
|`error-mask`|실패를 감추는 처리|빈 catch, 오류를 로그만 찍고 성공 반환. **대개 실제 버그이므로 bugs에도 적는다**|실패해도 되는 부가 기능이고 이유가 적혀 있음|

## 참고한 글

- [AI Slop Is Becoming a Software Engineering Problem](https://dev.to/heavykenny/ai-slop-is-becoming-a-software-engineering-problem-2n00): 불필요한 래퍼, 삼킨 오류, 의미 없는 주석
- [14 Patterns AI Code Generators Get Wrong](https://dev.to/radpdx/14-patterns-ai-code-generators-get-wrong-and-how-to-catch-them-45l9): 처리한 것처럼 보이는 오류
- [Beware LLMs' Pathological Guardrailing](https://www.lesswrong.com/posts/TsDcAZJB9sdj57KCo/beware-llms-pathological-guardrailing): 과한 방어 코드
- [GitClear 2025 보고서 기사](https://www.devclass.com/ai-ml/2025/02/20/ai-is-eroding-code-quality-states-new-in-depth-report/1626250): 중복 코드 증가
