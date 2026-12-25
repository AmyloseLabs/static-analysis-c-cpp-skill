<div align="center">

# static-analysis-c-cpp-skill

**임베디드 C 코드를 짜는 동안 AI가 점검하고, 고치고, 다시 점검합니다.**

![license](https://img.shields.io/badge/license-MIT-blue)
![language](https://img.shields.io/badge/language-C-00599C)
![python](https://img.shields.io/badge/python-3.8%2B-3776AB)
![platform](https://img.shields.io/badge/platform-Windows-0078D6)

[빠른 시작](#빠른-시작) · [지원 환경](#지원-환경) · [무엇을 점검하나](#무엇을-점검하나) · [정확도](#정확도) · [자주 묻는 질문](#자주-묻는-질문)

</div>

> **English** — An agent skill for GitHub Copilot, Claude Code and Codex that checks embedded C while you write it, fixes the findings and checks again. It combines its own Python checker with gcc and clang-tidy, reads gcc, Keil, IAR and TI Code Composer Studio projects, and reports MISRA C / CWE style issues before you run a qualified commercial analyzer. C only for now. The documentation is in Korean.

<div align="center">
<img src="docs/demo.svg" alt="예제 코드를 점검한 결과 화면" width="760">
</div>

위 화면은 [examples/demo/before](examples/demo/before)를 실제로 점검한 결과입니다.

## 왜 쓰나요

실제 검증받은 유료 정적분석 도구는 보통 코드를 다 짠 뒤에 돌립니다. 그때 위반이 수백 건 나오면 고치기도, 다시 시험하기도 어렵습니다. 이 스킬은 **짜는 동안** 위반을 줄여, 검증받은 유료 도구는 마지막 확인에 쓰게 합니다.

```mermaid
flowchart LR
    A[코드 작성] --> B[점검]
    B --> C{지적이 있나}
    C -- 있음 --> D[AI가 판단하고 수정]
    D --> B
    C -- 없음 --> E[검증받은 유료 도구로 최종 확인]
```

- **무료 도구만 씁니다.** 자체 Python 점검기, gcc, clang-tidy를 함께 돌립니다.
- **임베디드에서 생기는 결함을 봅니다.** 인터럽트와 함께 쓰는 변수, 인터럽트 안의 대기, 나눠서 읽는 값을 찾습니다.
- **실제 빌드 설정으로 분석합니다.** 프로젝트 파일에서 CPU, 매크로, 헤더 경로를 읽습니다.
- **못 본 것을 숨기지 않습니다.** 분석하지 못한 파일이 있으면 "위반 없음"이 아니라 실패로 끝납니다.
- **점검 스크립트는 코드를 밖으로 보내지 않습니다.** AI가 읽는 코드는 사용하는 AI 서비스의 정책을 따릅니다.

> [!IMPORTANT]
> 이 스킬은 검증받은 도구가 아니라 사전 점검 도구입니다. 결과를 표준 준수의 근거로 쓸 수 없습니다.

## 빠른 시작

**1. 설치** — AI에게 이렇게 요청합니다. 없는 도구는 목록을 보여 주고 승인받은 뒤 설치하며, 관리자 권한은 필요 없습니다.

> https://github.com/AmyloseLabs/static-analysis-c-cpp-skill 의 INSTALL.md를 읽고 그대로 설치해 줘.

**2. 점검** — 프로젝트를 열고 말로 요청합니다.

> 바뀐 파일을 정적분석하고 위반을 고쳐 줘

**3. 반복** — 코드를 쓸 때마다 같은 요청을 합니다. 바뀐 파일만 다시 분석합니다.

이런 요청도 됩니다.

- "UART 수신 드라이버를 규칙에 맞게 작성하고 점검해 줘"
- "점검만 하고 코드는 고치지 마"
- "검증받은 유료 도구에 넣기 전에 전체를 점검해 줘"

## 고치기 전과 후

<table>
<tr><th>전: 위반 5건, 의심 3건</th><th>후: 위반 0건, 의심 2건, 허용 1건</th></tr>
<tr><td valign="top">

```c
static uint8_t  rx_buf[RX_SIZE];
static uint32_t rx_count;

bool uart_read(int16_t index, uint8_t *out)
{
    bool ok;

    if (index < rx_count)
    {
        *out = rx_buf[index];
        rx_count--;
        ok = true;
    }
    return ok;
}
```

</td><td valign="top">

```c
static volatile uint8_t  rx_buf[RX_SIZE];
static volatile uint32_t rx_head;
static volatile uint32_t rx_tail;

bool uart_read(uint8_t *out)
{
    bool     ok = false;
    uint32_t tail = rx_tail;

    if (tail != rx_head)
    {
        *out = rx_buf[tail];
        rx_tail = (tail + 1U) % RX_SIZE;
        ok = true;
    }
    return ok;
}
```

</td></tr>
</table>

- `rx_count`를 줄이는 사이에 인터럽트가 들어오면 값이 틀어집니다. 인터럽트와 읽는 쪽이 서로 다른 변수만 바꾸게 했습니다.
- 받은 데이터가 없으면 `ok`에 값이 들어가지 않은 채 돌려줍니다.
- 부호 있는 `index`가 음수이면 큰 양수로 바뀌어 비교됩니다.

전체 코드는 [examples/demo](examples/demo)에 있습니다. 남은 의심 2건은 예제에 `uart_read`를 부르는 코드가 없고, 인터럽트 함수가 벡터 표에서만 쓰이는 것으로 보인다는 안내입니다. 허용 1건은 레지스터 주소를 쓰는 줄이며 이유를 주석으로 적었습니다.

## 지원 환경

| 컴파일러 | 읽는 프로젝트 파일 | 확인한 범위 |
|---|---|---|
| gcc (ARM) | `compile_commands.json` | 예제 시험, FreeRTOS-Kernel |
| Keil MDK | `.uvprojx` | 프로젝트 읽기와 문법 변환을 예제로 시험 |
| IAR | `.ewp` | 프로젝트 읽기와 문법 변환을 예제로 시험 |
| TI C6000 | `.cproject`, `compile_commands.json` | 실제 컴파일러 8.3으로 예제 시험, 실제 프로젝트 2개 |
| TI C2000 | 〃 | 실제 컴파일러 18.12로 예제 시험. 16비트 `char` 지원 |
| TI MSP430 | 〃 | 실제 컴파일러 18.12로 예제 시험 |
| TI ARM (`armcl`) | 〃 | 실제 컴파일러 18.12로 예제 시험 |
| TI `tiarmclang` | 〃 | 옵션을 읽는 것만 확인. **미시험** |

- **C만 지원합니다.** 이름에 `cpp`가 있지만 C++ 파일은 점검하지 않고, 점검하지 않았다고 알립니다.
- TI 프로젝트를 점검하려면 해당 TI 컴파일러가 설치되어 있어야 합니다.
- 프로젝트 파일이 없으면 `.c-check.json`에 옵션을 적습니다. [설정 방법](references/config.md)

| 필요한 것 | 비고 |
|---|---|
| Windows | 설치 도구가 Windows용입니다 |
| Python 3.8 이상, arm-none-eabi-gcc | 없으면 설치해 줍니다 |
| clang-tidy | 권장. 없으면 설치해 줍니다 |
| VS Code 1.109.3 이상 | Copilot에서 스킬을 `/`로 부를 때 |

## 무엇을 점검하나

점검 항목은 238종입니다. 214종은 도구가 자동으로 찾고, 24종은 AI나 사람이 확인할 목록으로 냅니다.

| 분야 | 점검 예 |
|---|---|
| 인터럽트 | `isr-shared-not-volatile`, `isr-nonatomic-access`, `isr-blocking-call` |
| 자료형 | `mixed-category`, `assign-category`, `composite-widening`, `shift-range` |
| 포인터와 메모리 | `pointer-out-of-bounds`, `use-after-free`, `bad-free`, `cast-pointer-integer` |
| 값과 흐름 | `uninitialized-read`, `missing-return-value`, `unreachable-code`, `invariant-condition` |
| 구문 | `goto-used`, `switch-fallthrough`, `missing-braces`, `assign-in-condition` |
| 파일 사이 | `declaration-mismatch`, `definition-count`, `could-be-static` |

지적은 확실한 정도에 따라 **위반**, **의심**, **검토 필요**로 나눕니다. 각 항목의 뜻과 고치는 방법은 `python scripts\checks.py show <ID>`로 봅니다.

## 정확도

[CodeQL Coding Standards](https://github.com/github/codeql-coding-standards)의 C 시험 코드로 쟀습니다.

| 범위 | 위반 줄 중 찾은 비율 | 정상 줄인데 지적한 비율 |
|---|---|---|
| 자동 점검 수단이 있는 규칙 132개 | **88%** (1174 / 1337) | 3.7% (67 / 1796) |
| 위반 표시가 있는 규칙 150개 전체 | **64%** (1174 / 1845) | 3.0% (67 / 2258) |

표시된 줄에서 위아래 1줄까지를 맞은 것으로 셌습니다. 같은 줄만 세면 84%와 61%입니다.

> [!WARNING]
> 점검기를 만들면서 같은 시험 코드를 보고 고쳤기 때문에 처음 보는 코드에서는 더 낮을 수 있습니다.

실제 프로젝트는 TI C6000 부트로더 하나로 쟀습니다. 무작위로 고른 지적 40건 중 37건이 사실이었고, 실제 오동작으로 이어지는 것은 3건이었습니다. **규칙 위반을 미리 줄이는 도구이지 버그를 찾아 주는 도구가 아닙니다.**

스레드와 뮤텍스, 태스크 사이의 데이터 경쟁, 라이브러리 함수에 주는 크기는 거의 찾지 못합니다. 이런 항목은 AI나 사람이 봐야 합니다. 측정 방법과 약한 분야는 [references/accuracy.md](references/accuracy.md)에 있습니다.

## 직접 실행하기

```
python scripts\scan.py --root C:\firmware          전체 점검
python scripts\scan.py --changed --fast            바뀐 파일만 빠르게
python scripts\scan.py --save-baseline             지금 상태를 기준선으로 저장
python scripts\scan.py --new                       기준선 뒤에 새로 생긴 것만
python scripts\scan.py --record                    전체 점검 결과를 이력으로 저장
python scripts\trend.py                            추이를 보고 유료 도구로 넘길지 판정
```

결과는 프로젝트의 `.c-check` 폴더에 저장됩니다: `report.md`(사람용), `result.csv`, `result.json`, `result.sarif`, `unused-macros.csv`(헤더의 쓰지 않는 매크로 목록).

| 종료 코드 | 뜻 |
|---|---|
| 0 | 위반 없음 |
| 1 | 위반 있음 |
| 2 | **분석 실패.** 위반 없음으로 보면 안 됩니다 |

빌드 서버에서는 종료 코드가 0이 아니면 실패로 처리하면 됩니다.

## 언제 유료 도구로 넘기나

점검할 때마다 `--record`로 이력을 남기면 `trend.py`가 줄어든 정도와 **다시 생긴 지적**을 보여 주고, 넘겨도 되는지 판정합니다.

- **위반**은 0건이거나 허용 사유가 있어야 합니다.
- **의심**은 처음보다 80% 이상 줄거나, 남은 것에 모두 근거 있는 판정이 있어야 합니다. 기준은 바꿀 수 있습니다.
- 스킬 버전, 도구 버전, 분석 설정이 다르면 비교하지 않습니다. 점검 범위(`exclude`, `disable`, `sources`)만 다르면 비교하되, 범위에서 빠진 것은 줄어든 것으로 세지 않습니다.

자세한 내용은 [이력과 전환 판정](references/config.md#이력)에 있습니다.

## 자주 묻는 질문

**기존 코드에서 지적이 너무 많이 나옵니다.**
`--save-baseline`으로 지금 상태를 저장하고 `--new`로 새로 생긴 것만 봅니다. 외부 라이브러리는 설정 파일의 `exclude`에 적습니다.

**지적을 일부러 허용하고 싶습니다.**
그 줄이나 바로 윗줄에 이유와 함께 적습니다. 이유가 없으면 허용되지 않습니다.
`/* c-check: allow cast-pointer-integer 레지스터 주소, 데이터시트 3.2절 */`

**MISRA 규칙 번호가 나오나요?**
이 저장소에는 코딩 표준의 번호 대응표, 등급, 원문이 없습니다. 결과는 자체 점검 ID와 CWE 번호로 나옵니다. 직접 준비한 대응표를 연결하면 번호가 함께 나옵니다. [대응표 형식](references/rulepack.md)

**분석이 실패합니다.**
대부분 헤더 경로나 CPU 옵션이 빠진 경우입니다. [문제 해결](references/troubleshooting.md)을 봅니다.

## 문서

| 문서 | 내용 |
|---|---|
| [INSTALL.md](INSTALL.md) | 설치, 갱신, 제거 |
| [SKILL.md](SKILL.md) | AI가 따르는 작업 순서 |
| [references/config.md](references/config.md) | 설정 파일 |
| [references/coding-guide.md](references/coding-guide.md) | 위반이 적은 코드를 쓰는 지침 |
| [references/ai-review.md](references/ai-review.md) | 도구가 못 보는 것을 AI가 검토하는 절차 |
| [CHANGELOG.md](CHANGELOG.md) | 바뀐 내용 |

## 라이선스

[MIT](LICENSE). 함께 배포하는 자료의 라이선스는 [THIRD_PARTY.md](THIRD_PARTY.md)에 있습니다.

MISRA는 The MISRA Consortium Limited의 등록 상표입니다. 이 프로젝트는 MISRA와 관계가 없고 승인이나 보증을 받지 않았습니다.
