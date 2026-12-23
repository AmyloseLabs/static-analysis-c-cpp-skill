# 함께 배포하거나 참고한 자료

## pycparser 2.23, 3.11, 3.12

`vendor/`에 원본 그대로 들어 있다. BSD-3-Clause. 저작권 표시와 조건은 `vendor/pycparser-*/LICENSE`에 있다.
2.23에 든 PLY도 BSD 라이선스이며 각 파일의 머리에 표시가 있다.
https://github.com/eliben/pycparser

## CodeQL Coding Standards

`checker/c/sema.py`의 기본 자료형 계산 절차와 `checker/c/type_rules.py`의 연산자별 조건은 이 프로젝트의 `EssentialTypes.qll`과 관련 쿼리를 참고해 Python으로 새로 작성했다. 규칙 문구와 시험 코드는 포함하지 않는다.
https://github.com/github/codeql-coding-standards

```
MIT License

Copyright (c) 2022 GitHub

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.```

## CWE

`data/cwe-658.tsv`의 번호와 이름은 CWE-658 (CWE 5.1)에서 가져왔다.
Copyright (c) 2006-2026, The MITRE Corporation. CWE is a trademark of The MITRE Corporation.
https://cwe.mitre.org/about/termsofuse.html

> CWE(TM) is free to use by any organization or individual for any research, development, and/or commercial purposes, per these CWE Terms of Use. Accordingly, The MITRE Corporation hereby grants you a non-exclusive, royalty-free license to use CWE for research, development, and commercial purposes. Any copy you make for such purposes is authorized on the condition that you reproduce MITRE's copyright designation and this license in any such copy. CWE is a trademark of The MITRE Corporation.

## 설치할 때 받는 도구

저장소에는 들어 있지 않다. 각 배포처에서 받으며 라이선스는 각 도구를 따른다.

| 도구 | 라이선스 |
|---|---|
| Python | PSF License |
| xPack GNU Arm Embedded GCC | GPLv3 + GCC Runtime Library Exception 등 |
| clang-tidy | Apache-2.0 WITH LLVM-exception |
