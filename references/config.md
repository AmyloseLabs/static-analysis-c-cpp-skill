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
| `build` | `compile_commands.json`, `.uvprojx`, `.ewp` 중 하나. 여럿일 때 고른다 |
| `build_target` | Keil 타깃이나 IAR 구성의 이름 |
| `vendor` | `gcc`, `keil`, `iar`. 빌드 설정 없이 Keil·IAR 코드를 점검할 때 적는다 |
| `gcc` | 쓸 gcc의 경로 |
| `isr` | 이름으로 알 수 없는 인터럽트 함수. 콜백도 적는다 |
| `entries` | 다른 곳(어셈블리, 링커 스크립트)에서 부르는 함수 |
| `bool_types` | 참·거짓으로 쓰는 typedef 이름. `bool`, `bool_t`, `boolean`, `BOOL`은 이미 안다 |
| `disable` | 끌 점검 ID. 사용자가 정한 것만 적는다. 보고서에 "끔"으로 남는다 |
| `rulepack` | 번호 대응표 폴더 |

## 값을 알아내는 방법

- **STM32CubeIDE, Makefile**: 빌드 로그의 컴파일 명령에서 `-mcpu`, `-D`, `-I`를 옮긴다.
- **CMake**: `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`으로 만든 `compile_commands.json`을 쓴다.
- **Keil**: `.uvprojx`를 읽는다. 팩(RTE)의 헤더 경로는 프로젝트 파일에 없으므로 `include`에 추가한다.
- **IAR**: `.ewp`를 읽는다. CPU는 읽지 못하므로 `flags`에 `-mcpu`를 적는다.

`-mcpu`를 모르면 사용자에게 묻는다. 자료형 크기가 달라지면 결과도 달라진다.

## 저장소에 넣을 것

`.c-check.json`은 저장소에 넣는다. `.c-check/` 폴더는 `.gitignore`에 추가한다. 팀이 기준선을 함께 쓰려면 `.c-check/baseline.json`만 넣는다.
