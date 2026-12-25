---
name: static-analysis-c-cpp-skill
description: 임베디드 C 코드를 작성하는 동안 정적분석으로 점검하고 고친 뒤 다시 점검한다. MISRA C, CWE 관점의 사전 점검, 코딩 규칙 위반 확인, 위반 수정, 규칙에 맞는 C 코드 작성, 인터럽트 공유 변수 점검, 검증받은 유료 정적분석 도구에 넣기 전 정리를 요청할 때 사용한다. gcc, Keil, IAR, TI CCS(C6000, C2000, MSP430, ARM) 프로젝트를 읽는다. 현재는 C만 지원하고 C++ 파일은 점검하지 않는다. Static analysis pre-check for embedded C - use when asked to check, lint, review or fix C code for MISRA C or CWE style issues, to write compliant C, to check ISR-shared variables, or to clean up code before running a qualified commercial analyzer. Supports gcc, Keil, IAR and TI Code Composer Studio (C6000, C2000, MSP430, ARM) projects. C only for now.
license: MIT
compatibility: Windows, Python 3.8+, arm-none-eabi-gcc. clang-tidy is recommended. Run scripts/setup.ps1 check first.
---

# 임베디드 C 사전 점검

목적은 **코드를 짜는 동안 위반을 미리 없애는 것**이다. 이 스킬은 검증받은 도구가 아니다. 최종 판정은 **실제 검증받은 유료 정적분석 도구**로 한다.

`<skill>`은 이 파일이 있는 폴더의 절대 경로다. 명령은 점검할 프로젝트 폴더에서 실행한다.

## 반드시 지킬 것

- **"표준을 지켰다"고 말하지 않는다.** "이번 점검에서 찾은 위반은 n건"이라고 말한다.
- **종료 코드 2는 위반 없음이 아니라 분석 실패다.** 원인을 먼저 해결한다.
- 도구가 찾은 지적을 말없이 빼지 않는다. 오탐이라고 판단하면 근거를 적는다.
- 경고를 없애려고 형변환이나 허용 주석만 덧붙이지 않는다. 값이 잘리는지, 부호가 바뀌는지 먼저 확인한다.
- 사용자가 점검만 요청했으면 코드를 고치지 않는다.
- 도구 설치는 목록을 보여 주고 승인받은 뒤에 한다.
- MISRA 규칙의 원문이나 번호를 기억으로 지어내지 않는다. 번호는 결과의 `rule` 칸에 있을 때만 쓴다. MISRA 문서 파일은 프로젝트에 있어도 열지 않는다.

## 처음 한 번

```
powershell -NoProfile -ExecutionPolicy Bypass -File <skill>\scripts\setup.ps1 check
```

없는 도구가 있으면 [INSTALL.md](INSTALL.md)를 따른다. 스크립트 실행이 막혀 있으면 우회하지 말고 INSTALL.md의 수동 절차를 안내한다.

프로젝트에 `.c-check.json`이 없으면 [references/config.md](references/config.md)를 보고 만든다. Keil(`.uvprojx`), IAR(`.ewp`), TI CCS(`.cproject`), `compile_commands.json`은 자동으로 찾는다. TI 프로젝트는 그 컴파일러가 설치되어 있어야 분석된다. CPU 옵션(`-mcpu`)과 헤더 경로를 알 수 없으면 사용자에게 묻는다.

아래에서 `python`이 없으면 setup.ps1이 알려 준 Python 경로를 쓴다.

## 코드를 새로 쓸 때

쓰기 전에 [references/coding-guide.md](references/coding-guide.md)를 읽는다. 쓴 뒤에는 바로 아래 순서로 점검한다.

## 점검하고 고치는 순서

1. **점검한다.**

   | 상황 | 명령 |
   |---|---|
   | 바뀐 파일만 빠르게 | `python <skill>\scripts\scan.py --changed --fast` |
   | 바뀐 파일을 자세히 | `python <skill>\scripts\scan.py --changed` |
   | 전체 | `python <skill>\scripts\scan.py` |
   | 특정 파일 | `python <skill>\scripts\scan.py src\uart.c` |
   | 전체를 점검하고 이력으로 저장 | `python <skill>\scripts\scan.py --record` |
   | 특정 점검만 | `--only mixed-category,assign-category` 추가 |

2. **결과를 읽는다.** 화면에는 일부만 나온다. 전체는 `.c-check\report.md`(사람용)와 `.c-check\result.json`(도구용)에 있다. 많으면 파일이나 점검 ID별로 나눠 읽는다.

   | 구분 | 뜻 | 할 일 |
   |---|---|---|
   | 위반 (`sure`) | 도구가 확실하다고 본 것 | 고친다 |
   | 의심 (`likely`) | 틀릴 수 있는 것 | 코드를 읽고 판단한다 |
   | 검토 필요 (`review`) | 후보만 찾은 것 | 사람이나 AI가 판단한다 |

3. **고친다.** 한 번에 한 종류씩 고친다. 심각도 높음부터 한다. 동작이 바뀔 수 있는 수정은 이유를 사용자에게 알린다. 매크로에서 나온 지적은 매크로 정의를 고친다.
4. **다시 점검한다.** 빌드가 되는지, 지적이 사라졌는지, 새 지적이 생기지 않았는지 확인한다. 유닛테스트가 있으면 실행한다.
5. 위반이 없어질 때까지 1~4를 반복한다. 같은 지적이 두 번 고쳐도 남으면 멈추고 사용자에게 상황을 설명한다.

기존 코드에 지적이 많으면 `--save-baseline`으로 지금 상태를 저장하고, 이후에는 `--new`로 새로 생긴 것만 본다. 기준선을 저장하기 전에 사용자에게 확인한다.

### 고치지 않고 허용할 때
사용자가 허용하기로 정한 경우에만 그 줄이나 바로 윗줄에 이유를 적는다. 이유가 없으면 허용되지 않는다.

```c
/* c-check: allow cast-pointer-integer 레지스터 주소, 데이터시트 3.2절 */
```

## AI가 직접 검토할 것

도구로 판정할 수 없는 항목은 [references/ai-review.md](references/ai-review.md)를 따라 검토한다. 다음 경우에 한다.

- 사용자가 자세한 검토를 요청했을 때
- 검증받은 유료 도구에 넣기 전 마지막 점검
- 인터럽트, DMA, 여러 태스크가 함께 쓰는 데이터를 고쳤을 때

## 검증받은 유료 도구에 넣기 전

1. `python <skill>\scripts\scan.py`로 전체를 점검한다(`--fast`를 쓰지 않는다).
2. 위반을 모두 고치거나 허용 사유를 적는다.
3. 의심과 검토 필요 항목을 판단한다.
4. AI 검토를 한다.
5. `scan.py --record`로 저장하고 `python <skill>\scripts\trend.py`로 넘겨도 되는지 판정한다.
6. 남은 것과 **점검하지 못한 것**을 보고한다.

### 추이와 회귀

`trend.py`는 고친 것, 허용한 것, 범위에서 뺀 것, 새로 생긴 것, **다시 생긴 것(회귀)** 을 나눠 보여 준다. 종료 코드는 0(전환 가능), 1(아직 아님), 2(판정 불가)다.

- 판정을 통과시키려고 `exclude`, `disable`, `gate`를 바꾸거나 허용 주석을 늘리지 않는다. 사용자가 정한 것만 적는다.
- "전환 가능"을 "표준을 지켰다"로 바꿔 말하지 않는다.
- 스킬 버전이 바뀌어 비교하지 못하면 references/config.md의 "이력"을 따른다.

## 보고할 내용

- 점검한 파일 수, 위반·의심·검토 필요 수, 허용한 수
- 고친 것과 고치지 않은 것, 그 이유
- 분석하지 못한 파일이나 구간
- 도구로 점검할 수 없어 AI나 사람이 확인해야 하는 항목

## 번호 대응표

`%LOCALAPPDATA%\static-analysis-c-cpp-skill\rulepack\map.csv`가 있으면 결과에 표준의 번호가 함께 나온다. `--edition 2012`, `2023`, `2025` 중에서 고른다. 없으면 자체 점검 ID로 나오며 점검 자체는 같다. 대응표 파일 전체를 열어 읽을 필요는 없다.

문제가 생기면 [references/troubleshooting.md](references/troubleshooting.md)를 본다. 점검 ID의 뜻은 `python <skill>\scripts\checks.py show <ID>`로 확인한다.
