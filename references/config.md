# 설정 파일 `.c-check.json`

프로젝트 폴더에 둔다. 모든 항목은 선택이다.

```json
{
  "edition": "2012",
  "flags": ["-mcpu=cortex-m4", "-mthumb", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard"],
  "include": ["Core/Inc", "Drivers/CMSIS/Include"],
  "define": ["STM32F407xx", "USE_HAL_DRIVER"],
  "sources": ["Core/Src/**/*.c", "Core/Inc/**/*.h"],
  "exclude": ["Drivers/*", "Middlewares/*"],
  "isr": ["DMA_Complete_Callback"]
}
```

| 항목 | 뜻 |
|---|---|
| `edition` | 번호 대응표에서 쓸 판본. `2012`, `2023`, `2025` |
| `flags` | gcc에 줄 CPU·자료형 옵션. 실제 빌드와 같아야 한다 |
| `include`, `define` | 헤더 폴더와 매크로 |
| `sources` | 점검할 파일. 없으면 빌드 설정의 파일이나 모든 `.c`, `.h` |
| `exclude` | 점검하지 않을 파일. 외부 라이브러리를 적는다. 이 폴더의 헤더는 자료형을 아는 데만 쓴다 |
| `build` | `compile_commands.json`, `.uvprojx`, `.ewp`, `.cproject` 중 하나. 여럿일 때 고른다 |
| `build_target` | Keil 타깃이나 IAR·CCS 구성의 이름 |
| `vendor` | `gcc`, `keil`, `iar`, `ti-c6000`, `ti-c2000`, `ti-msp430`, `ti-arm`. 빌드 설정 없이 점검할 때 적는다 |
| `ti_cgt` | TI 컴파일러 폴더. `bin`과 `include`가 있는 곳이다. 자동으로 찾지 못할 때 적는다 |
| `ti_vars` | CCS 작업 공간에만 있는 경로 변수의 값. 예: `{"C2000WARE_ROOT": "C:/ti/c2000/C2000Ware"}` |
| `gcc` | 쓸 gcc의 경로 |
| `isr` | 이름으로 알 수 없는 인터럽트 함수. 콜백도 적는다 |
| `entries` | 다른 곳(어셈블리, 링커 스크립트)에서 부르는 함수 |
| `bool_types` | 참·거짓으로 쓰는 typedef 이름. `bool`, `bool_t`, `boolean`, `BOOL`은 이미 안다 |
| `disable` | 끌 점검 ID. 사용자가 정한 것만 적는다. 보고서에 "끔"으로 남는다 |
| `rulepack` | 번호 대응표 폴더 |
| `gate` | 유료 도구로 넘길 기준. `{"likely_reduction": 80}`은 "의심"이 처음보다 80% 줄어야 한다는 뜻이다 |

## 값을 알아내는 방법

- **STM32CubeIDE, Makefile**: 빌드 로그의 컴파일 명령에서 `-mcpu`, `-D`, `-I`를 옮긴다.
- **CMake**: `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`으로 만든 `compile_commands.json`을 쓴다.
- **Keil**: `.uvprojx`를 읽는다. 팩(RTE)의 헤더 경로는 프로젝트 파일에 없으므로 `include`에 추가한다.
- **IAR**: `.ewp`를 읽는다. CPU는 읽지 못하므로 `flags`에 `-mcpu`를 적는다.
- **TI CCS**: `.cproject`와 `.project`를 읽는다. 구성이 여럿이면 첫 번째를 쓰므로 `build_target`으로 고른다.

`-mcpu`를 모르면 사용자에게 묻는다. 자료형 크기가 달라지면 결과도 달라진다.

## TI 프로젝트

- `flags`에는 TI 컴파일러의 옵션을 그대로 적는다. 예: `["-v28", "--abi=eabi", "--float_support=fpu32"]`
- 프로젝트가 지정한 버전의 컴파일러가 없으면 가장 가까운 버전을 쓰고 보고서에 적는다.
- `C:\ti` 아래의 헤더는 외부 라이브러리로 보고 점검하지 않는다.
- SYS/BIOS의 헤더 경로는 빌드할 때 만들어지는 `compiler.opt`에서 읽는다. 없으면 CCS에서 한 번 빌드하거나 `include`, `define`에 적는다.
- `Hwi_create`, `Interrupt_register`, `PieVectTable`에 등록한 함수와 `.cfg`의 `Hwi.create`에 적은 함수는 인터럽트로 본다. 다른 방법으로 등록하면 `isr`에 적는다.

## 이력

`scan.py --record`로 전체 점검 결과를 `.c-check/history/`에 저장하고 `trend.py`로 비교한다.

- 끝까지 분석된 전체 점검만 저장한다. `--fast`, `--changed`, 파일 지정으로는 저장하지 않는다.
- 이력에는 파일 이름, 줄 번호, 점검 ID, 허용 사유가 들어간다. 코드 내용과 PC 경로는 넣지 않는다.
- 점검 범위(`exclude`, `disable`, `sources`)만 다르면 비교하고, 내용이 그대로인 파일에서 없어진 지적은 "점검 범위에서 빠짐"으로 센다.
- **스킬 버전, 도구 버전, 그 밖의 설정(`flags`, `define` 등)이 다르면 건수를 비교하지 않는다.** 규칙이 바뀌어 생긴 차이를 코드가 좋아진 것으로 잘못 볼 수 있기 때문이다. 스킬을 갱신했으면 비교할 이전 커밋을 다시 점검해 저장한다.

  ```
  git worktree add ..\old <이전 커밋>
  python <skill>\scripts\scan.py --root ..\old --config .c-check.json --record --history .c-check\history
  git worktree remove --force ..\old
  ```

  이력은 저장한 순서가 아니라 커밋한 시각 순서로 정렬한다. 커밋하지 않은 변경이 있으면 저장한 시각을 쓴다.
- 지적이 있는 줄의 내용을 바꾸면 이전 지적은 "고침", 바뀐 줄의 지적은 "새로 생김"으로 나온다.

### 전환 판정

| 조건 | 기준 |
|---|---|
| 위반 | 0건. 남기려면 허용 사유를 적는다 |
| 의심 | 처음보다 `likely_reduction`% 이상 줄거나, 남은 것이 모두 근거 있는 오탐으로 판정됨(`.c-check/review.json`) |
| 분석 | 끝까지 됨. 이력을 남긴 뒤 코드나 스킬이 바뀌지 않음 |

`exclude`나 `disable`로 빠진 의심은 줄어든 것으로 세지 않는다. 80%는 측정으로 정한 값이 아니라 시작값이다. 유료 도구의 결과를 얻으면 놓친 규칙을 보고 다시 정한다.

## 저장소에 넣을 것

`.c-check.json`은 저장소에 넣는다. `.c-check/` 폴더는 `.gitignore`에 추가한다. 팀이 기준선이나 이력을 함께 쓰려면 `.gitignore`에 이렇게 적는다.

```
.c-check/*
!.c-check/baseline.json
!.c-check/history/
```
