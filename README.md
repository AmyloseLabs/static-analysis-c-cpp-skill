# static-analysis-c-cpp-skill

임베디드 C 코드를 **작성하는 동안** 정적분석으로 점검하고, 고치고, 다시 점검하는 AI 에이전트 스킬입니다. VS Code의 GitHub Copilot에서 쓰도록 만들었고 Claude Code, Codex에서도 같은 형식으로 읽힙니다.

실제 검증받은 유료 정적분석 도구에 넣기 전에 위반을 최대한 줄이는 것이 목적입니다. 이 스킬은 그런 검증을 받지 않은 사전 점검 도구이며, 검증받은 유료 도구를 대신하지 않습니다.

> **현재는 C만 지원합니다.** 이름에 `cpp`가 있지만 C++ 파일은 점검하지 않습니다.

## 특징

- **무료 도구만 사용합니다.** 자체 Python 점검기, gcc, clang-tidy를 함께 씁니다.
- **점검 200여 종.** 원본 글자, 구문, 자료형, 파일 간 관계, 실행 경로를 봅니다.
- **임베디드 결함을 봅니다.** 인터럽트와 함께 쓰는 변수, 인터럽트 안의 대기, 끝나지 않는 대기 반복을 찾습니다.
- **gcc, Keil, IAR 프로젝트를 읽습니다.** `compile_commands.json`, `.uvprojx`, `.ewp`를 읽고 확장 문법을 바꿔 분석합니다.
- **개발 중에 반복해서 쓸 수 있습니다.** 바뀐 파일만 점검하고, 바뀌지 않은 결과는 다시 씁니다.
- **점검하지 못한 것을 숨기지 않습니다.** 분석에 실패한 파일과 점검하지 못한 항목을 보고서에 적습니다.
- 스크립트 점검은 인터넷 없이 실행되고 코드를 밖으로 보내지 않습니다. AI 검토는 사용하는 AI 서비스의 정책을 따릅니다.

## 설치

Copilot에게 이렇게 요청합니다.

> https://github.com/AmyloseLabs/static-analysis-c-cpp-skill 의 INSTALL.md를 읽고 그대로 설치해 줘.

필요한 도구가 없으면 목록을 보여 주고 승인받은 뒤 설치합니다. 관리자 권한은 필요 없습니다. 자세한 내용은 [INSTALL.md](INSTALL.md)에 있습니다.

| 필요한 것 | 비고 |
|---|---|
| Windows, VS Code 1.109.3 이상 | Copilot에서 스킬을 `/`로 부를 때 |
| Python 3.8 이상 | 없으면 휴대용으로 설치 |
| arm-none-eabi-gcc | 없으면 xPack 배포판 설치 |
| clang-tidy | 권장. 없으면 설치 |

## 사용

Copilot 채팅에서 말로 요청합니다.

- "바뀐 파일을 정적분석하고 위반을 고쳐 줘"
- "UART 수신 드라이버를 규칙에 맞게 작성하고 점검해 줘"
- "검증받은 유료 도구에 넣기 전에 전체를 점검해 줘"

직접 실행할 수도 있습니다.

```
python scripts\scan.py --root C:\firmware
python scripts\scan.py --changed --fast
python scripts\checks.py show mixed-category
```

결과는 프로젝트의 `.c-check` 폴더에 `report.md`, `result.csv`, `result.json`, `result.sarif`로 저장됩니다. 종료 코드는 0(위반 없음), 1(위반 있음), 2(분석 실패)입니다.

## 정확도

공개 시험 자료로 측정한 값입니다. 측정 방법과 한계는 [references/accuracy.md](references/accuracy.md)에 있습니다.

## 코딩 표준과의 관계

이 저장소에는 코딩 표준의 번호 대응표, 등급, 원문이 없습니다. 결과는 자체 점검 ID와 CWE 번호로 나옵니다. 직접 준비한 대응표를 연결하면 번호가 함께 나옵니다. 형식은 [references/rulepack.md](references/rulepack.md)에 있습니다.

MISRA는 The MISRA Consortium Limited의 등록 상표입니다. 이 프로젝트는 MISRA와 관계가 없고 승인이나 보증을 받지 않았습니다. 이 도구의 결과는 표준 준수의 근거가 되지 않습니다.

## 라이선스

[MIT](LICENSE). 함께 배포하는 자료의 라이선스는 [THIRD_PARTY.md](THIRD_PARTY.md)에 있습니다.
