"""TI 컴파일러(C6000, ARM, C2000, MSP430)를 찾아 쓴다.

TI 컴파일러에서 미리 정의된 매크로를 읽어 gcc 전처리기에 TI 헤더와 함께 준다. gcc의 전처리 결과에는
시스템 매크로에서 나온 자리가 표시되어 NULL이나 true를 사용자 코드로 잘못 보지 않는다.
실제 TI 컴파일도 한 번 해서 헤더와 옵션이 맞는지 확인하고 경고를 읽는다.
"""
import glob
import hashlib
import os
import re
import shutil

from .common import LIKELY, SURE, Finding
from .tools import NT, run

# 계열: (폴더 이름, 실행 파일, 옵션 없이도 예약어인 단어)
FAMILY = {
    "ti-c6000": ("c6000", "cl6x", "far near cregister interrupt"),
    "ti-c2000": ("c2000", "cl2000", "far near cregister interrupt ioport"),
    "ti-arm": ("arm", "armcl", "interrupt"),
    "ti-msp430": ("msp430", "cl430", "interrupt"),
}
EXES = {v[1]: k for k, v in FAMILY.items()}
WORDS = {"ti-c6000": "__far __near __cregister __interrupt", "ti-c2000": "__far __near __cregister __interrupt __ioport",
         "ti-arm": "__interrupt", "ti-msp430": "__interrupt"}
MARK = "ti:"            # 옵션 목록에서 TI 컴파일러에만 주는 옵션의 표시
INT16 = ("ti-c2000", "ti-msp430")
_KEEP = re.compile(r"^(-m\w+\+?(=\w+)?|-v[\w.]+|-p[rs]|--(abi|float_support|code_state|code_model|data_model|near_data|"
                   r"plain_char|enum_type|wchar_t|cla_support|tmu_support|vcu_support|fp_mode|silicon_version|"
                   r"opt_level|mem_model:const|mem_model:data|idiv_support)=[\w.]+|"
                   r"--(c89|c99|c11|gcc|small_enum|signed_chars|unsigned_chars|big_endian|little_endian|"
                   r"strict_ansi|relaxed_ansi|large_memory_model|unified_memory|multibyte_chars|kr_compatible)|"
                   r"--cmd_file=.+)$")
_PATH = {"--include_path": "-I", "-I": "-I", "-i": "-I", "--preinclude": "-include"}
_NAME = {"--define": "-D", "-D": "-D", "-d": "-D", "--undefine": "-U", "-U": "-U", "-u": "-U"}

# 예제 코드로 뜻을 확인한 진단 번호만 쓴다.
DIAG = {
    "225": ("implicit-function", SURE), "994": ("missing-return-value", SURE),
    "551": ("uninitialized-read", SURE), "188": ("invariant-condition", SURE),
    "64": ("shift-range", SURE), "40": ("undefined-behavior", SURE),
    "177": ("pointer-out-of-bounds", LIKELY),
}
SKIP = {"__DATE__", "__TIME__", "__FILE__", "__LINE__", "__STDC__", "__STDC_HOSTED__"}


def ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or ""))


def roots(family):
    """설치된 컴파일러 폴더. [(버전, 폴더)]"""
    d, exe, _ = FAMILY[family]
    x = exe + (".exe" if NT else "")
    base = [r"C:\ti", r"D:\ti", os.path.expanduser("~/ti")] if NT else ["/opt/ti", os.path.expanduser("~/ti")]
    pats = []
    for b in base:
        for sub in ("", os.path.join("ccs*", "ccs", "tools", "compiler"), os.path.join("ccs*", "tools", "compiler")):
            pats.append(os.path.join(b, sub, "ti-cgt-%s_*" % d, "bin", x))
    hit = [p for q in pats for p in glob.glob(q)]
    w = shutil.which(exe)
    if w:
        hit.append(w)
    res = {}
    for p in hit:
        r = os.path.dirname(os.path.dirname(os.path.abspath(p)))
        if os.path.isdir(os.path.join(r, "include")):
            m = re.search(r"_(\d[\w.]*)$", os.path.basename(r))
            res[os.path.normcase(r)] = (m.group(1) if m else "", r)
    return sorted(res.values(), key=lambda v: ver(v[0]), reverse=True)


def find(family, want="", given=None):
    """(실행 파일, 버전, 안내). 없으면 (None, "", 이유)"""
    exe = FAMILY[family][1] + (".exe" if NT else "")
    if given:
        p = os.path.join(given, "bin", exe)
        if not os.path.isfile(p):
            raise ValueError("ti_cgt에 %s이(가) 없다: %s" % (exe, given))
        return p, version(p), ""
    rs = roots(family)
    if not rs:
        return None, "", "TI 컴파일러(%s)를 찾을 수 없다. 설치한 폴더를 설정 파일의 ti_cgt에 적는다" % exe
    w = ver(want)

    def near(r):
        v, n = ver(r[0]), 0
        while n < min(len(v), len(w)) and v[n] == w[n]:
            n += 1
        return n, v
    v, r = max(rs, key=near)
    msg = "" if not w or ver(v)[:len(w)] == w else \
        "프로젝트가 지정한 TI 컴파일러 %s이(가) 없어 %s을(를) 썼다" % (want, v)
    return os.path.join(r, "bin", exe), v or version(os.path.join(r, "bin", exe)), msg


def version(exe):
    m = re.search(r"\d+\.\d+[\w.]*", run([exe, "--compiler_revision"], 30)[1])
    return m.group() if m else "?"


def home(exe):
    return os.path.dirname(os.path.dirname(exe))


def sdk(exe, root):
    """TI가 배포한 헤더로 볼 폴더. 프로젝트가 그 안에 있으면 컴파일러 헤더만 뺀다."""
    r = os.path.abspath(home(exe))
    m = re.match(r"(?i)^(.*?[\\/]ti)[\\/]", r + os.sep)
    res = [os.path.join(r, "include")]
    if m and not os.path.normcase(os.path.abspath(root) + os.sep).startswith(os.path.normcase(m.group(1) + os.sep)):
        res.append(m.group(1))
    return res


def flags(args, base):
    """TI 옵션을 공통 형식으로 바꾼다. 경로와 매크로는 gcc 형식, 나머지는 MARK를 붙인다."""
    out, i = [], 0
    while i < len(args):
        a, hit = args[i], None
        i += 1
        for t in (_PATH, _NAME):
            for k, g in t.items():
                v = None
                if k.startswith("--"):
                    if a.startswith(k + "="):
                        v = a[len(k) + 1:]
                    elif a == k and i < len(args):
                        v = args[i]
                        i += 1
                elif a == k and i < len(args):
                    v = args[i]
                    i += 1
                elif a.startswith(k) and not a.startswith("--") and len(a) > 2:
                    v = a[2:]
                if v is not None:
                    hit = (t, g, v)
                    break
            if hit:
                break
        if hit:
            t, g, v = hit
            if t is _NAME:
                out.append(g + v)
            else:
                v = v.strip('"')
                out += [g, os.path.normpath(v if os.path.isabs(v) else os.path.join(base, v))]
        elif _KEEP.match(a):
            out.append(MARK + a)
    return out


def split(fl):
    """(TI 옵션, gcc 형식의 경로·매크로 옵션)"""
    return [x[len(MARK):] for x in fl if x.startswith(MARK)], [x for x in fl if not x.startswith(MARK)]


def native(fl):
    """공통 형식을 TI 컴파일러에 줄 옵션으로 바꾼다."""
    own, rest = split(fl)
    out, i = list(own), 0
    while i < len(rest):
        a = rest[i]
        if a in ("-I", "-isystem", "-iquote", "-include") and i + 1 < len(rest):
            out.append(("--preinclude=" if a == "-include" else "--include_path=") + rest[i + 1])
            i += 1
        elif a.startswith(("-D", "-U")):
            out.append(a)
        i += 1
    return out


def bad_option(text):
    """TI 컴파일러는 모르는 옵션을 받아도 경고만 내고 0으로 끝난다."""
    m = re.search(r"invalid compiler option (.*?) ?\(ignored\)", text)
    return m.group(1) if m else None


def _dir(cache, *key):
    d = os.path.join(cache, "ti", hashlib.md5("|".join(key).encode("utf-8")).hexdigest()[:16])
    os.makedirs(d, exist_ok=True)
    return d


def predef(exe, own, cache):
    """미리 정의된 매크로. (gcc에 줄 파일, 매크로 사전, 오류)"""
    d = _dir(cache, exe, *own)
    src, pp, out = (os.path.join(d, x) for x in ("empty.c", "empty.pp", "predef.h"))
    if os.path.isfile(pp):
        os.remove(pp)
    with open(src, "w") as f:
        f.write("\n")
    c, o, e = run([exe] + own + ["--preproc_macros", "--pp_directory=" + d, src], 60)
    b = bad_option(o + e)
    if c != 0 or b or not os.path.isfile(pp):
        return None, {}, "TI 컴파일러가 모르는 옵션: " + b if b else (o + e).strip()[:200] or "결과 파일이 없다"
    mac, t = {}, []
    with open(pp, encoding="utf-8", errors="replace") as f:
        for ln in f:
            m = re.match(r"#define (\w+)(\([^)]*\))?(.*?)(?:\t/\* .* \*/)?\s*$", ln)
            if m and m.group(1) not in SKIP:
                mac[m.group(1)] = m.group(3).strip()
                t.append("#undef %s\n#define %s%s%s\n" % (m.group(1), m.group(1), m.group(2) or "", m.group(3)))
    if "__CHAR_BIT__" not in mac or "__SIZEOF_INT__" not in mac:
        return None, {}, "이 TI 컴파일러는 자료형 크기를 알려 주지 않는다. 더 새 버전이 필요하다"
    text = "".join(t)
    if not os.path.isfile(out) or open(out, encoding="utf-8").read() != text:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
    return out, mac, ""


def pp_flags(exe, pre, fl, is_sdk):
    """gcc 전처리기에 줄 옵션."""
    rest = split(fl)[1]
    out, late, i = [], [], 0
    while i < len(rest):
        a = rest[i]
        if a in ("-I", "-isystem", "-iquote", "-include") and i + 1 < len(rest):
            (late if a != "-include" and is_sdk(rest[i + 1] + os.sep) else out).extend(
                ["-isystem" if a != "-include" and is_sdk(rest[i + 1] + os.sep) else a, rest[i + 1]])
            i += 1
        elif a.startswith(("-D", "-U")):
            out.append(a)
        i += 1
    return ["-undef", "-nostdinc", "-std=gnu11", "-w", "-imacros", pre] + out + late + \
        ["-isystem", os.path.join(home(exe), "include")]


def gcc_flags(family, mac):
    """대신 분석할 gcc의 옵션. 자료형이 되도록 같아지게 한다."""
    return ["-std=gnu11", "-mcpu=cortex-m4", "-mthumb", "-fno-short-enums",
            "-funsigned-char" if "__unsigned_chars__" in mac else "-fsigned-char"] + \
        (["-fshort-wchar"] if mac.get("__SIZEOF_WCHAR_T__") in ("1", "2") else [])


def compile(exe, fl, src, cache, cwd):
    """실제로 컴파일해 경고를 읽는다. (지적, 실패 설명)"""
    d = _dir(cache, "obj", src)
    obj = os.path.join(d, os.path.splitext(os.path.basename(src))[0] + ".obj")
    if os.path.isfile(obj):
        os.remove(obj)
    c, o, e = run([exe] + native(fl) + ["--include_path=" + os.path.join(home(exe), "include"),
                                        "--display_error_number", "--diag_wrap=off", "--obj_directory=" + d,
                                        "--asm_directory=" + d, "--temp_directory=" + d,
                                        "--output_file=" + obj, "-c", src], 180, cwd=cwd)
    if c is None:
        return [], ["TI 컴파일러 실행 실패: " + e[:120]]
    out, bad = [], []
    b = bad_option(o + e)
    if b:
        bad.append("TI 컴파일러 실행 실패: 모르는 옵션 " + b)
    for ln in (o + "\n" + e).split("\n"):
        m = re.match(r'^"(.+?)", line (\d+): (?:fatal |catastrophic )?(warning|error|remark)(?: #(\d+)(?:-D)?)?: (.*)$',
                     ln.strip())
        if not m:
            continue
        p = m.group(1)
        p = os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p)).replace("\\", "/")
        l, kind, no, msg = int(m.group(2)), m.group(3), m.group(4), m.group(5)
        if kind == "error" and no not in DIAG:
            if not bad:
                bad.append("TI 컴파일러 실행 실패: %s:%d: %s" % (os.path.basename(p), l, msg[:120]))
            out.append(Finding("compile-error", p, l, msg, SURE, 0, "ti"))
            continue
        h = DIAG.get(no)
        if h:
            out.append(Finding(h[0], p, l, msg, h[1], 0, "ti #" + no))
    if not bad and (c != 0 or not os.path.isfile(obj)):
        bad.append("TI 컴파일러 실행 실패: 종료 코드 %d %s" % (c, (o + e).strip()[-120:]))
    return out, bad
