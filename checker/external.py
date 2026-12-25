"""gcc와 clang-tidy의 경고를 자체 점검 ID로 바꾼다."""
import os
import re

from .common import LIKELY, REVIEW, SURE, Finding
from .tools import run

GCC = {}
for _i, _c, _w in [
    ("undefined-macro-in-if", SURE, "undef"), ("implicit-int", SURE, "implicit-int"),
    ("implicit-function", SURE, "implicit-function-declaration"),
    ("missing-return-value", SURE, "return-type return-mismatch"),
    ("uninitialized-read", SURE, "uninitialized analyzer-use-of-uninitialized-value"),
    ("uninitialized-read", LIKELY, "maybe-uninitialized"),
    ("unsequenced-side-effect", SURE, "sequence-point"),
    ("invariant-condition", SURE, "type-limits tautological-compare bool-compare logical-op "
                                  "duplicated-cond"),
    ("invariant-condition", LIKELY, "duplicated-branches"),
    ("overlapping-copy", SURE, "restrict analyzer-overlapping-buffers"),
    ("pointer-out-of-bounds", SURE, "array-bounds analyzer-out-of-bounds zero-length-bounds"),
    ("string-bounds", SURE, "stringop-overflow stringop-overread format-overflow memset-elt-size"),
    ("string-bounds", LIKELY, "stringop-truncation format-truncation"),
    ("string-size-argument", LIKELY, "analyzer-allocation-size alloc-size-larger-than"),
    ("stack-address-escape", SURE, "return-local-addr dangling-pointer "
                                   "analyzer-use-of-pointer-in-stale-stack-frame"),
    ("resource-leak", SURE, "analyzer-malloc-leak analyzer-file-leak analyzer-fd-leak"),
    ("bad-free", SURE, "analyzer-double-free analyzer-free-of-non-heap free-nonheap-object "
                       "analyzer-mismatching-deallocation mismatched-dealloc"),
    ("use-after-free", SURE, "analyzer-use-after-free use-after-free"),
    ("undefined-behavior", SURE, "analyzer-null-dereference analyzer-null-argument nonnull div-by-zero "
                                 "analyzer-div-by-zero strict-aliasing format format-extra-args "
                                 "aggressive-loop-optimizations analyzer-write-to-const "
                                 "analyzer-write-to-string-literal"),
    ("undefined-behavior", LIKELY, "analyzer-possible-null-dereference analyzer-possible-null-argument "
                                   "analyzer-deref-before-check null-dereference strict-overflow "
                                   "analyzer-undefined-behavior-strtok"),
    ("shift-range", SURE, "shift-count-negative shift-count-overflow shift-negative-value "
                          "shift-overflow analyzer-shift-count-negative analyzer-shift-count-overflow"),
    ("pointer-subtract", SURE, "analyzer-undefined-behavior-ptrdiff"),
    ("recursion", SURE, "infinite-recursion analyzer-infinite-recursion"),
    ("unbounded-wait", LIKELY, "analyzer-infinite-loop"),
    ("format-string-variable", SURE, "format-security analyzer-tainted-format-string"),
    ("format-string-variable", LIKELY, "format-nonliteral"),
    ("cast-function-pointer", SURE, "cast-function-type"),
    ("cast-drops-qualifier", SURE, "discarded-qualifiers"),
    ("cast-object-pointer", SURE, "incompatible-pointer-types cast-align"),
    ("cast-pointer-integer", SURE, "int-conversion int-to-pointer-cast pointer-to-int-cast"),
    ("string-literal-nonconst", SURE, "write-strings"),
    ("could-be-noreturn", SURE, "suggest-attribute=noreturn"),
    ("noreturn-returns", SURE, "invalid-noreturn"),
    ("language-extension", SURE, "pedantic long-long vla-extension pointer-arith variadic-macros "
                                 "overlength-strings"),
    ("constant-wrap", LIKELY, "overflow"), ("sizeof-pointer", SURE, "sizeof-pointer-memaccess "
                                                                    "sizeof-pointer-div"),
    ("sizeof-array-param", SURE, "sizeof-array-argument"),
    ("array-arg-size", SURE, "array-parameter analyzer-null-array"),
    ("dead-code", SURE, "unused-value unused-but-set-variable unused-but-set-parameter"),
    ("unused-return-value", SURE, "unused-result"), ("bad-directive", SURE, "unknown-pragmas-off"),
    ("init-duplicate", SURE, "override-init"), ("init-braces", SURE, "missing-braces"),
    ("missing-braces", LIKELY, "misleading-indentation dangling-else empty-body"),
    ("prototype-form", SURE, "strict-prototypes old-style-definition"),
    ("obsolescent-feature", SURE, "deprecated-declarations old-style-declaration"),
    ("external-input", LIKELY, "analyzer-tainted-array-index analyzer-tainted-size "
                               "analyzer-tainted-offset analyzer-tainted-divisor "
                               "analyzer-tainted-allocation-size analyzer-tainted-assertion"),
    ("resource-call-order", SURE, "analyzer-fd-use-without-check analyzer-fd-phase-mismatch "
                                  "analyzer-va-list-leak analyzer-va-list-use-after-va-end "
                                  "analyzer-va-list-exhausted analyzer-va-arg-type-mismatch"),
    ("file-write-readonly", SURE, "analyzer-fd-access-mode-mismatch"),
    ("file-after-close", SURE, "analyzer-fd-use-after-close analyzer-fd-double-close "
                               "analyzer-double-fclose"),
    ("isr-blocking-call", SURE, "analyzer-unsafe-call-within-signal-handler"),
    ("assign-category", LIKELY, "conversion float-conversion sign-conversion"),
    ("compare-as-statement", SURE, "unused-comparison"),
    ("switch-fallthrough", SURE, "implicit-fallthrough"),
]:
    for _x in _w.split():
        GCC[_x] = (_i, _c)

WARN = ("-Wall -Wextra -Wpedantic -Wundef -Wconversion -Wsign-conversion -Wwrite-strings -Wlogical-op "
        "-Wduplicated-cond -Wnull-dereference -Wcast-align -Wstrict-prototypes -Wold-style-definition "
        "-Wpointer-arith -Wuninitialized -Wmaybe-uninitialized -Wformat=2 -Wsuggest-attribute=noreturn "
        "-Wvla -Wshift-overflow=2 -Wstringop-overflow=4 -Wunused-macros -Wstrict-overflow=2 "
        "-Wno-unused-parameter -Wno-sign-compare -Wno-unknown-pragmas").split()

TIDY = {
    "bugprone-macro-parentheses": ("macro-param-paren", LIKELY),
    "bugprone-sizeof-expression": ("sizeof-pointer", LIKELY),
    "bugprone-suspicious-memset-usage": ("string-size-argument", LIKELY),
    "bugprone-suspicious-string-compare": ("condition-not-boolean", LIKELY),
    "bugprone-suspicious-semicolon": ("semicolon-body", SURE),
    "bugprone-infinite-loop": ("unbounded-wait", LIKELY),
    "bugprone-integer-division": ("assign-category", LIKELY),
    "bugprone-misplaced-widening-cast": ("composite-cast", LIKELY),
    "bugprone-implicit-widening-of-multiplication-result": ("composite-widening", LIKELY),
    "bugprone-not-null-terminated-result": ("string-bounds", LIKELY),
    "bugprone-redundant-branch-condition": ("invariant-condition", SURE),
    "bugprone-signed-char-misuse": ("assign-category", LIKELY),
    "bugprone-too-small-loop-variable": ("mixed-category", LIKELY),
    "bugprone-misleading-setter-of-reference": None,
    "misc-redundant-expression": ("invariant-condition", LIKELY),
    "clang-analyzer-core.uninitialized.Assign": ("uninitialized-read", SURE),
    "clang-analyzer-core.uninitialized.Branch": ("uninitialized-read", SURE),
    "clang-analyzer-core.uninitialized.ArraySubscript": ("uninitialized-read", SURE),
    "clang-analyzer-core.uninitialized.UndefReturn": ("uninitialized-read", SURE),
    "clang-analyzer-core.UndefinedBinaryOperatorResult": ("uninitialized-read", SURE),
    "clang-analyzer-core.CallAndMessage": ("uninitialized-read", SURE),
    "clang-analyzer-core.NullDereference": ("undefined-behavior", LIKELY),
    "clang-analyzer-core.NonNullParamChecker": ("undefined-behavior", SURE),
    "clang-analyzer-core.DivideZero": ("undefined-behavior", SURE),
    "clang-analyzer-core.BitwiseShift": ("shift-range", SURE),
    "clang-analyzer-core.VLASize": ("variable-length-array", SURE),
    "clang-analyzer-core.StackAddressEscape": ("stack-address-escape", SURE),
    "clang-analyzer-core.NoReturnFunctionCall": None,
    "clang-analyzer-deadcode.DeadStores": ("dead-code", SURE),
    "clang-analyzer-unix.Malloc": ("bad-free", SURE),
    "clang-analyzer-unix.MismatchedDeallocator": ("bad-free", SURE),
    "clang-analyzer-unix.MallocSizeof": ("string-size-argument", LIKELY),
    "clang-analyzer-unix.cstring.BadSizeArg": ("string-size-argument", SURE),
    "clang-analyzer-unix.cstring.NullArg": ("undefined-behavior", SURE),
    "clang-analyzer-unix.Stream": ("file-after-close", SURE),
    "clang-analyzer-unix.Errno": ("errno-not-tested", SURE),
    "clang-analyzer-unix.StdCLibraryFunctions": ("library-argument-check", SURE),
    "clang-analyzer-security.ArrayBound": ("pointer-out-of-bounds", SURE),
    "clang-analyzer-security.PointerSub": ("pointer-subtract", SURE),
    "clang-analyzer-security.FloatLoopCounter": ("float-loop-counter", SURE),
    "clang-analyzer-security.cert.env.InvalidPtr": ("stale-library-pointer", SURE),
}
NOISY = {"assign-category"}


def parse(text, cwd, files):
    """gcc·clang 형식의 진단을 읽는다."""
    for ln in text.split("\n"):
        m = re.match(r"^(.+?):(\d+):(?:(\d+):)? (warning|error|fatal error): (.*)$", ln)
        if not m:
            continue
        msg = m.group(5)
        o = re.search(r"\[(-W[^\]]+|[a-zA-Z][\w.,-]+)\]\s*$", msg)
        cwe = re.findall(r"\[(CWE-\d+)\]", msg)
        name = o.group(1) if o else ""
        body = re.sub(r"\s*\[(?:CWE-\d+|-W[^\]]+|[a-zA-Z][\w.,-]+)\]", "", msg)
        p = m.group(1)
        p = os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p)).replace("\\", "/")
        yield p, int(m.group(2)), int(m.group(3) or 0), m.group(4), body, name, cwe


# gcc 실행 경로 분석이 필요한 점검
PATH_IDS = {h[0] for k, h in GCC.items() if k.startswith("analyzer")}


# char나 int의 크기가 다른 gcc로 대신 분석할 때도 믿을 수 있는 경고. 확실하지 않으므로 "의심"으로 낮춘다.
SIZELESS = set("implicit-int return-type return-mismatch uninitialized maybe-uninitialized sequence-point "
               "bool-compare logical-op duplicated-cond duplicated-branches misleading-indentation dangling-else "
               "empty-body strict-prototypes old-style-definition old-style-declaration implicit-fallthrough "
               "div-by-zero return-local-addr dangling-pointer unused-comparison undef".split())


def substitute(fs):
    """크기가 다른 컴파일러의 결과에서 크기에 좌우되지 않는 것만 남긴다."""
    out = []
    for f in fs:
        k = re.sub(r"^gcc -W(?:error=)?|=\d*$|=$", "", f.tool)
        if f.id in ("compile-error", "syntax-error"):
            continue
        if not f.tool.startswith("clang-tidy") and k not in SIZELESS and not (
                k.startswith("analyzer-") and not re.search("bounds|size|overlap|allocation|offset", k)):
            continue
        f.conf = LIKELY if f.conf == SURE else f.conf
        out.append(f)
    return out


def gcc(exe, src, flags, cwd, analyzer, pre=False, timeout=180, extra=()):
    """(지적 목록, 실패 설명 목록)"""
    out, bad = [], []
    # 프로젝트의 경고 억제·오류 전환 옵션이 점검 결과를 바꾸지 않게 한다.
    flags = [f for f in flags if f != "-w" and not f.startswith(("-Werror", "-Wno-", "-pedantic-errors"))]
    base = [exe] + ([] if pre else flags) + (
        [f for f in flags if f.startswith(("-m", "-std", "-f"))] if pre else []) + \
        ["-fno-diagnostics-show-caret", "-fdiagnostics-color=never"]
    base += list(extra) + (["-x", "cpp-output"] if pre else [])
    runs = [("gcc", base + ["-O2"] + WARN)]
    if analyzer:
        runs.append(("gcc -fanalyzer", base + ["-O0", "-w", "-fanalyzer", "-fdiagnostics-path-format=none"]))
    for nm, cmd in runs:
        if nm != "gcc":
            cmd = [x for x in cmd if x != "-w"] + ["-Wno-attributes"]
        c, _, e = run(cmd + ["-c", src, "-o", os.devnull], timeout, cwd=cwd)
        if c is None:
            bad.append("%s 실행 실패: %s" % (nm, e[:120]))
            continue
        err = False
        ds = list(parse(e, cwd, None))
        if c != 0 and not any("error" in d[3] for d in ds):
            bad.append("%s 실행 실패: 종료 코드 %d %s" % (nm, c, e.strip()[-120:]))
        for p, l, col, kind, msg, opt, cwe in ds:
            if "error" in kind and not opt:
                if not err:
                    bad.append("%s: %s:%d: %s" % (nm, os.path.basename(p), l, msg[:120]))
                err = True
                if nm == "gcc" and "No such file" not in msg:
                    out.append(Finding("compile-error", p, l, msg, SURE, col, nm))
                    out.append(Finding("syntax-error", p, l, msg, SURE, col, nm))
                continue
            k = re.sub(r"^-W(?:error=)?|=\d*$|=$", "", opt)
            if nm != "gcc" and not k.startswith("analyzer"):
                continue
            h = GCC.get(k)
            if h:
                out.append(Finding(h[0], p, l, msg, h[1], col, "gcc " + opt, cwe))
    return out, bad


def tidy_checks(exe):
    c, o, _ = run([exe, "--list-checks", "-checks=*"], 60)
    have = {x.strip() for x in o.split("\n")}
    return [k for k in TIDY if TIDY[k] and k in have]


def _line(text, p, l):
    if p not in text:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text[p] = f.read().split("\n")
        except OSError:
            text[p] = []
    return text[p][l - 1] if 0 < l <= len(text[p]) else ""


def _operands(text, p, l, col):
    """양쪽이 같은 연산자의 종류. 비교·논리는 cond, 나머지 계산은 value, 매크로 안이면 macro."""
    s = _line(text, p, l)
    if s.lstrip().startswith("#"):
        return "macro"
    m = re.match(r"==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%&|^<>]", s[max(0, col - 1):])
    if not m:
        return "macro"
    return "cond" if m.group() in ("==", "!=", "<=", ">=", "&&", "||", "<", ">") else "value"


def _visible(text, where, l, col):
    """변환한 줄의 연산자 주변이 원본 줄에도 그대로 있는가. 없으면 매크로에서 나온 것이다."""
    if not 0 < l <= len(where):
        return False
    s = next((t for p, t in text.items() if p.endswith(".i")), [])
    a = s[l - 1][max(0, col - 6):col + 5] if 0 < l <= len(s) else ""
    return re.sub(r"\s", "", a) in re.sub(r"\s", "", _line(text, *where[l - 1]))


def tidy(exe, src, flags, sysinc, cwd, checks, triple, timeout=240, where=None):
    """where: 변환한 파일을 줄 때, 그 파일의 줄 번호를 원래 (파일, 줄)로 바꾸는 목록."""
    if not checks:
        return [], ["clang-tidy에서 쓸 수 있는 검사가 없다"]
    fl = [f for f in flags if not re.match(r"^-m(?:thumb-interwork|no-|tune|specs|abi=aapcs|slow)|^-specs", f)]
    cmd = [exe, src, "-checks=-*," + ",".join(checks), "-quiet", "--", "--target=" + triple] + fl
    for d in sysinc:
        cmd += ["-isystem", d]
    cmd += ["-Wno-everything", "-ferror-limit=0"]
    c, o, e = run(cmd, timeout, cwd=cwd)
    if c is None:
        return [], ["clang-tidy 실행 실패: " + e[:120]]
    out, bad = [], []
    ds = list(parse(o, cwd, None))
    if c != 0 and not any("error" in d[3] for d in ds):
        bad.append("clang-tidy 실행 실패: 종료 코드 %d %s" % (c, e.strip()[-120:]))
    text = {}
    for p, l, col, kind, msg, name, cwe in ds:
        same = _operands(text, p, l, col) if msg == "both sides of operator are equivalent" else ""
        if where is not None:
            if same and same != "macro" and not _visible(text, where, l, col):
                same = "macro"
            p, l = where[l - 1] if 0 < l <= len(where) else (p, l)
            col = 0
        if name.startswith("clang-diagnostic") or "error" in kind:
            if not bad:
                bad.append("clang-tidy: %s:%d: %s" % (os.path.basename(p), l, msg[:120]))
            continue
        for n in name.split(","):
            h = TIDY.get(n)
            if not h:
                continue
            i, conf = h
            if same in ("value", "macro"):      # 조건이 아니라 계산이다
                i, conf = "identical-operands", LIKELY if same == "value" else REVIEW
            if n == "clang-analyzer-unix.Malloc":
                i = "resource-leak" if "leak" in msg.lower() else \
                    "use-after-free" if "after it is" in msg else "bad-free"
            if n == "clang-analyzer-unix.Stream" and "leak" in msg.lower():
                i = "resource-leak"
            out.append(Finding(i, p, l, msg, conf, col, "clang-tidy " + n))
            break
    return out, bad
