# 설치

AI에게 이렇게 요청한다.

> https://github.com/AmyloseLabs/static-analysis-c-cpp-skill 의 INSTALL.md를 읽고 그대로 설치해 줘.

아래는 AI가 따를 절차다. **각 단계의 결과를 확인한 뒤 다음으로 넘어간다.**

## 1. 스킬 받기

받는 위치는 임시 폴더나 사용자가 정한 폴더다.

```
git clone https://github.com/AmyloseLabs/static-analysis-c-cpp-skill.git
```

Git이 없으면 GitHub의 **Code → Download ZIP**으로 받아 푼다. Git은 필수가 아니다.

## 2. 상태 점검 (아무것도 바꾸지 않음)

```
powershell -NoProfile -ExecutionPolicy Bypass -File <받은 폴더>\scripts\setup.ps1 check
```

| 종료 코드 | 뜻 |
|---|---|
| 0 | 필수 도구가 모두 있다. clang-tidy가 `없음`이면 3단계로, 아니면 4단계로 간다 |
| 3 | 필수 도구가 없다. 3단계로 간다 |
| 1, 2 | 오류가 났다. 메시지를 보고 원인을 해결한 뒤 다시 실행한다 |

## 3. 없는 도구 설치

**출력된 표(이름, 버전, 용량, 라이선스, 받는 곳, 설치 위치)를 사용자에게 보여 주고 승인받는다.** 승인받기 전에는 `--yes`를 쓰지 않는다.

```
powershell -NoProfile -ExecutionPolicy Bypass -File <받은 폴더>\scripts\setup.ps1 install --yes
```

- `%LOCALAPPDATA%\static-analysis-c-cpp-skill\tools`에만 설치한다. 관리자 권한이 필요 없고 PATH와 시스템 설정은 바꾸지 않는다.
- 받은 파일은 SHA-256을 확인한다. 다르면 설치하지 않는다.
- 이미 있는 도구는 다시 설치하지 않는다.
- gcc는 약 336MB라 몇 분 걸릴 수 있다. 명령 제한 시간을 넉넉히 둔다.
- 이미 있는 gcc가 실행 경로 분석을 지원하지 않는다고 나오면, 새 gcc를 따로 설치할지 사용자에게 묻고 `install --yes --only gcc`를 실행한다. 기존 gcc와 빌드에는 영향이 없다.

TI 프로젝트를 점검하려면 그 프로젝트의 TI 컴파일러가 이미 설치되어 있어야 한다. 이 스킬은 TI 컴파일러를 설치하지 않는다. 2단계의 표에 `cl6x`, `cl2000`, `cl430`, `armcl` 중 필요한 것이 보이는지 확인한다.

`pycparser`는 스킬에 들어 있다. Python 버전에 맞는 것을 자동으로 고른다.

| Python | pycparser |
|---|---|
| 3.11 이상 | 3.12 |
| 3.10 | 3.11 |
| 3.8, 3.9 | 2.23 |
| 3.7 이하 또는 없음 | 휴대용 Python 3.12를 설치하고 3.12를 쓴다 |

## 4. 스킬 설치

모든 프로젝트에서 쓰려면:

```
powershell -NoProfile -ExecutionPolicy Bypass -File <받은 폴더>\scripts\setup.ps1 install-skill --scope user
```

`%USERPROFILE%\.copilot\skills\static-analysis-c-cpp-skill`에 복사된다. 한 프로젝트에서만 쓰려면 `--scope project --project <프로젝트 폴더>`를 쓴다(`.github\skills`에 복사). Claude Code에서 쓰려면 폴더 전체를 `%USERPROFILE%\.claude\skills\`에 복사한다. 폴더 이름은 바꾸지 않는다.

## 5. 동작 확인

```
powershell -NoProfile -ExecutionPolicy Bypass -File <받은 폴더>\scripts\setup.ps1 verify
```

결함을 넣은 예제를 실제로 점검한다. 모든 줄이 `정상`이어야 한다. `없음: clang-tidy (권장 항목)`은 clang-tidy 없이 나머지가 정상이라는 뜻이다. `실패`가 있으면 종료 코드가 2이며, 원인을 해결하기 전에는 설치가 끝났다고 말하지 않는다.

그다음 VS Code에서 **새 채팅**을 열고 `/`를 입력해 `static-analysis-c-cpp-skill`이 보이는지 확인한다. VS Code 1.109.3 이상이 필요하다. 보이지 않으면:

1. VS Code 버전과 `chat.useAgentSkills` 설정을 확인한다.
2. 명령 팔레트에서 `Developer: Policy Diagnostics`를 실행해 조직 정책(`ChatStrictPluginOnlyCustomization` 등)이 스킬을 막는지 본다.
3. 정책이 막고 있으면 우회하지 않고 관리자에게 문의하도록 안내한다.

## 6. 번호 대응표 (있는 경우)

직접 준비한 `rulepack` 폴더가 있으면 `%LOCALAPPDATA%\static-analysis-c-cpp-skill\rulepack`에 복사한다. 공개 저장소에는 들어 있지 않다. 없어도 점검은 된다.

**MISRA 문서(PDF 등)는 AI가 읽는 폴더에 두지 않는다.** 온라인 판매 약관이 문서 내용을 AI가 처리하는 것을 금지한다.

## 스크립트 실행이 막혀 있을 때

PC 정책으로 PowerShell 스크립트를 실행할 수 없으면 우회하지 않는다. Python이 있으면 `python <받은 폴더>\scripts\setup.py check`처럼 같은 명령을 쓸 수 있다. Python도 없으면 사용자나 관리자가 [data/tools.json](data/tools.json)의 주소에서 직접 받아 설치한다.

## 갱신과 제거

- 갱신: 새로 받은 뒤 4단계를 다시 실행한다. 설정과 대응표는 스킬 폴더 밖에 있어 유지된다.
- 제거: `setup.ps1 uninstall`로 지울 목록을 보여 주고, 승인받은 뒤 `--yes`를 붙인다. 스킬 폴더는 직접 지운다.
