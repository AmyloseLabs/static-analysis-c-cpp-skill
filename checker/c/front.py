"""전처리 결과를 pycparser가 읽을 수 있게 바꾸고 구문 트리를 만든다.

확장 문법(GNU, Keil, IAR)은 지우기 전에 의미를 따로 기록한다. 줄 수는 바꾸지 않는다.
"""
import os
import re

from ..pyc import c_ast, new_parser

MACRO = 2       # 사용자 파일이지만 시스템 매크로가 펼쳐진 자리
UNKNOWN_T = "__cc_unknown_t"
UNKNOWN_V = "__cc_unknown_v"
PRELUDE = ("typedef int __cc_unknown_t; extern __cc_unknown_t __cc_unknown_v; "
           "extern _Bool __cc_true, __cc_false; typedef char *__builtin_va_list; typedef double _Float32; typedef double _Float64; "
           "typedef long double _Float128; typedef double _Float32x; typedef double _Float64x; "
           "typedef float _Float16; typedef float __fp16; typedef float __bf16;")

RENAME = {
    "__inline": "inline", "__inline__": "inline", "__forceinline": "inline",
    "__const": "const", "__const__": "const", "__volatile": "volatile",
    "__volatile__": "volatile", "__signed": "signed", "__signed__": "signed",
    "__restrict": "restrict", "__restrict__": "restrict", "__alignof": "_Alignof",
    "__alignof__": "_Alignof", "__thread": "_Thread_local", "__complex__": "_Complex",
    "__auto_type": UNKNOWN_T, "__noreturn": "_Noreturn", "__int8": "char", "__int16": "short",
    "__int32": "int", "__int64": "long long", "__float128": "_Float128",
}
# 뜻을 기록하고 지우는 단어
DROP = {
    "__extension__": None, "__packed": "packed", "__irq": "interrupt", "__fiq": "interrupt",
    "__interrupt": "interrupt", "__weak": "weak", "__no_init": "noinit", "__root": "used",
    "__ramfunc": "ramfunc", "__pure": None, "__softfp": None, "__value_in_regs": None,
    "__task": None, "__nested": None, "__monitor": None, "__intrinsic": None, "__arm": None,
    "__thumb": None, "__interwork": None, "__big_endian": None, "__little_endian": None,
    "__cdecl": None, "__stdcall": None, "__spec_string": None, "__absolute": None,
}
# 뒤에 괄호가 붙는 단어
DROP_CALL = {"__attribute__": "attr", "__attribute": "attr", "__declspec": "attr",
             "__align": None, "__at": "section", "__svc": None, "__swi": None,
             "__svc_indirect": None}
TO_UNKNOWN = {"__builtin_va_arg", "__builtin_offsetof", "__builtin_choose_expr", "_Generic",
              "__builtin_convertvector", "__real__", "__imag__"}
# TI 컴파일러에서만 예약어인 단어. 다른 컴파일러에서는 평범한 이름이므로 바꾸지 않는다.
TI_DROP = {"far": None, "near": None, "cregister": None, "ioport": None, "interrupt": "interrupt",
           "__far": None, "__near": None, "__cregister": None, "__ioport": None, "__interrupt": "interrupt"}
TI_PRAGMA = {"INTERRUPT": "interrupt", "DATA_SECTION": "section", "LOCATION": "section", "RETAIN": "used",
             "SYMBOL_RETAIN": "used", "FUNC_EXT_CALLED": "used", "NOINIT": "noinit", "PERSISTENT": "noinit",
             "FUNC_NEVER_RETURNS": "noreturn", "WEAK": "weak"}
ASM_LOCK = re.compile(r"(?i)\bsetc\s+[^\"]*INTM|\bDINT\b|\bcpsid\b")
ATTR_WORDS = {"interrupt": "interrupt", "isr": "interrupt", "signal": "interrupt",
              "weak": "weak", "used": "used", "noreturn": "noreturn", "packed": "packed",
              "section": "section", "constructor": "used", "naked": "asm", "alias": "used",
              "unused": "unused", "maybe_unused": "unused", "warn_unused_result": "wur",
              "at": "section", "noinit": "noinit", "retain": "used"}

_T = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|[A-Za-z_$][\w$]*|\.?\d(?:[eEpP][+-]|[\w.])*'
                r'|\.\.\.|[^\sA-Za-z_$0-9]')
_LM = re.compile(r'^#(?:line)?[ \t]+(\d+)[ \t]+"((?:\\.|[^"\\])*)"([ \t\d]*)$')


class Unit(object):
    """번역 단위 하나."""

    def __init__(self, path):
        self.path = path
        self.ast = None
        self.map = []           # 전처리 줄 -> (파일, 줄, 시스템 여부)
        self.attrs = {}         # 이름 -> {속성}
        self.packed = False
        self.pragmas = []       # (파일, 줄, 내용)
        self.ext = []           # (파일, 줄, 확장 이름)
        self.lost = []          # (파일, 줄, 이유) 분석하지 못한 구간
        self.error = None
        self.asm_funcs = set()
        self.label_addr = set()
        self.locks = []         # (파일, 줄) 어셈블리로 인터럽트를 막은 곳
        self.asm_ids = set()    # 어셈블리 안에서 쓴 이름
        self.asm_at = []        # (파일, 줄, 그 어셈블리에서 쓴 이름)
        self.defs = []          # 이번 설정에서 실제로 정의된 매크로 (이름, 파일, 줄)
        self.active = {}        # 파일 -> 전처리 뒤에도 남은 줄
        self.text = ""

    def loc(self, node_or_line, depth=0):
        """(파일, 줄, 제외 여부). 위치가 없거나 시스템 매크로 안이면 자식 노드에서 찾는다."""
        ln = node_or_line
        if isinstance(ln, int):
            r = self.map[ln - 1] if 0 < ln <= len(self.map) else (self.path, 0, True)
            return (r[0], r[1], bool(r[2]))
        c = getattr(ln, "coord", None)
        r = self.map[c.line - 1] if c and 0 < c.line <= len(self.map) else None
        if r is not None and r[2] is not None and not r[2]:
            return r
        if (r is None or r[2] == MACRO) and depth < 4:
            for _, k in ln.children():
                q = self.loc(k, depth + 1)
                if not q[2]:
                    return q
        return (r[0], r[1], True) if r is not None else (self.path, 0, True)


def norm(p):
    return os.path.normpath(p).replace("\\", "/")


def load(path, pp_text, is_system, raw_line=None, ti=None):
    """pp_text: gcc -E 결과. ti: TI 컴파일러에서 예약어인 단어 목록."""
    u = Unit(norm(path))
    out, cur, line, sysf = [], u.path, 1, False
    cache = {}
    for raw in pp_text.split("\n"):
        raw = raw.rstrip("\r")
        m = _LM.match(raw)
        if m:
            f = m.group(2).replace("\\\\", "\\")
            line, cur = int(m.group(1)), norm(f)
            if cur not in cache:
                cache[cur] = cur.startswith("<") or is_system(cur)
            sysf = 1 if cache[cur] else MACRO if "3" in m.group(3).split() else 0
            out.append("")
            u.map.append((cur, line, sysf))
            continue
        s = raw.lstrip()
        u.map.append((cur, line, sysf))
        if s.startswith("#"):
            if not sysf:
                if s.startswith("#pragma"):
                    u.pragmas.append((cur, line, s[7:].strip()))
                elif s.startswith("#define "):
                    u.defs.append((re.split(r"[ (]", s[8:], maxsplit=1)[0], cur, line))
                u.active.setdefault(cur, set()).add(line)
            out.append("")
        else:
            if sysf != 1 and s:
                u.active.setdefault(cur, set()).add(line)
            out.append(raw)
        line += 1
    # 앞에 붙이는 선언은 0번째 줄에 넣어 줄 번호를 유지한다.
    u.raw_line = raw_line or (lambda f, n: "")
    text = _sanitize("\n".join(out), u, ti)
    if ti is not None:
        for f, l, p in u.pragmas:
            m = re.match(r"(\w+)\s*\(\s*(\w+)", p)
            if m and m.group(1) in TI_PRAGMA:
                u.attrs.setdefault(m.group(2), set()).add(TI_PRAGMA[m.group(1)])
    _parse(text, u)
    return u


def _pair(ts, i):
    o = ts[i][0]
    c = {"(": ")", "{": "}", "[": "]"}[o]
    d = 0
    for j in range(i, len(ts)):
        if ts[j][0] == o:
            d += 1
        elif ts[j][0] == c:
            d -= 1
            if d == 0:
                return j
    return len(ts) - 1


def _sanitize(text, u, ti=None):
    drop, rename = DROP, RENAME
    if ti is not None:
        drop = dict(DROP, **{k: TI_DROP[k] for k in ti})
        rename = dict(RENAME, __int40_t="__int128")
    ts = [(m.group(), m.start(), m.end()) for m in _T.finditer(text)]
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    import bisect

    def ln(i):
        return bisect.bisect_right(starts, ts[i][1])

    edits = []      # (시작, 끝, 대체)
    words = {}
    skip_to = -1

    def note(i, name):
        f, l, s = u.loc(ln(i))
        if not s:
            u.ext.append((f, l, name))

    def owner(i, j):
        """속성이 붙은 선언의 이름을 찾는다. i..j는 속성 구간."""
        k = j + 1
        prev = None
        depth = 0
        while k < len(ts) and k < j + 60:
            t = ts[k][0]
            if t in DROP_CALL and k + 1 < len(ts) and ts[k + 1][0] == "(":
                k = _pair(ts, k + 1) + 1
                continue
            if t == "(" and prev:
                return prev
            if t in ";,={" and depth == 0:
                if prev:
                    return prev
                break
            if re.match(r"[A-Za-z_]", t) and t not in drop and t not in rename:
                prev = t
            k += 1
        k = i - 1
        while k >= 0 and k > i - 60:
            t = ts[k][0]
            if t == ")":
                d = 0
                while k >= 0:
                    d += (ts[k][0] == ")") - (ts[k][0] == "(")
                    if d == 0:
                        break
                    k -= 1
                k -= 1
                continue
            if t == "]":
                while k >= 0 and ts[k][0] != "[":
                    k -= 1
                k -= 1
                continue
            if re.match(r"[A-Za-z_]", t):
                return t
            if t in ";}":
                break
            k -= 1
        return None

    def mark(i, j, word):
        if word == "packed":
            u.packed = True
        n = owner(i, j)
        if n and word:
            u.attrs.setdefault(n, set()).add(word)

    def asm(i, j):
        if ti is not None and ASM_LOCK.search(text[ts[i][1]:ts[j][2]]):
            u.locks.append(u.loc(ln(i))[:2])
        w = {t[0] for t in ts[i:j + 1] if re.match(r"[A-Za-z_]", t[0])}
        u.asm_ids |= w
        u.asm_at.append(u.loc(ln(i))[:2] + (w,))

    n = len(ts)
    for i in range(n):
        if i < skip_to:
            continue
        t, a, b = ts[i]
        nx = ts[i + 1][0] if i + 1 < n else ""
        if t in ("0", "1"):
            # stdbool.h의 true와 false는 전처리 뒤 1과 0이 되므로 원본 줄을 보고 되살린다.
            f, l, s = u.loc(ln(i))
            if s and ti is not None and "NULL" in u.raw_line(f, l):
                # TI의 NULL은 0이다. 같은 줄의 false와 섞이지 않게 나온 순서로 맞춘다.
                if (f, l) not in words:
                    words[f, l] = re.findall(r"\b(true|false|NULL)\b", re.sub(r"//.*|/\*.*?\*/", "", u.raw_line(f, l)))
                q = words[f, l]
                while q and (q[0] == "true") != (t == "1"):
                    q.pop(0)
                w = q.pop(0) if q else ""
                if w:
                    edits.append((a, b, {"true": "__cc_true", "false": "__cc_false", "NULL": "((void *)0)"}[w]))
            elif s and re.search(r"\b(true|false)\b", u.raw_line(f, l)):
                edits.append((a, b, "__cc_true" if t == "1" else "__cc_false"))
        elif re.match(r"^[\d.].*[ij][fFlL]?$", t) and not t.lower().startswith("0x"):
            edits.append((a, b, re.sub("[ij]", "", t)))
        elif t in rename:
            edits.append((a, b, rename[t]))
        elif t in drop:
            if t != "__extension__":
                note(i, t)
                if drop[t]:
                    mark(i, i, drop[t])
            edits.append((a, b, ""))
        elif t in DROP_CALL and nx == "(":
            j = _pair(ts, i + 1)
            for k in range(i + 1, j):
                w = ts[k][0].strip("_")
                if w in ATTR_WORDS:
                    mark(i, j, ATTR_WORDS[w])
            if t == "__at":
                mark(i, j, "section")
            note(i, t)
            edits.append((a, ts[j][2], ""))
            skip_to = j + 1
        elif t == "@":              # IAR 주소 지정
            j = i + 1
            if nx == "(":
                j = _pair(ts, i + 1)
            note(i, "@")
            mark(i, j, "section")
            edits.append((a, ts[j][2], ""))
            skip_to = j + 1
        elif t in ("asm", "__asm", "__asm__"):
            j = i + 1
            while j < n and ts[j][0] in ("volatile", "__volatile__", "__volatile", "goto", "inline",
                                         "__inline__", "__inline"):
                j += 1
            if j < n and ts[j][0] == "(":
                e = _pair(ts, j)
                prev = ts[i - 1][0] if i else ";"
                stmt = prev in ";{}:)" or prev == "else"
                if prev == ")":     # f() asm("이름") 형태의 선언
                    stmt = e + 1 < n and ts[e + 1][0] == ";" and _in_body(ts, i)
                note(i, "asm")
                asm(j, e)
                edits.append((a, ts[e][2], "((void)0)" if stmt else ""))
                skip_to = e + 1
            elif j < n and ts[j][0] == "{":
                e = _pair(ts, j)
                note(i, "asm")
                asm(j, e)
                edits.append((a, ts[e][2], ";"))
                skip_to = e + 1
            else:                   # Keil의 어셈블리 함수
                k = j
                while k < n and ts[k][0] not in "{;":
                    k += 1
                note(i, "asm")
                edits.append((a, ts[j - 1][2], ""))
                if k < n and ts[k][0] == "{":
                    e = _pair(ts, k)
                    for q in range(j, k):
                        if ts[q][0] == "(":
                            u.asm_funcs.add(ts[q - 1][0])
                            break
                    edits.append((ts[k][2], ts[e][1], ""))
                    skip_to = e
        elif t in ("typeof", "__typeof__", "__typeof") and nx == "(":
            j = _pair(ts, i + 1)
            note(i, "typeof")
            edits.append((a, ts[j][2], UNKNOWN_T))
            skip_to = j + 1
        elif t == "&" and nx == "&" and b == ts[i + 1][1] and i + 2 < n and \
                re.match(r"[A-Za-z_]", ts[i + 2][0]) and i and \
                ts[i - 1][0] in ("=", "(", ",", "{", "return", "?", ":"):
            note(i, "&&이름표")
            u.label_addr.add(ts[i + 2][0])
            edits.append((a, ts[i + 2][2], UNKNOWN_V))
            skip_to = i + 3
        elif t == "(" and nx == "{":
            j = _pair(ts, i)
            note(i, "statement expression")
            f, l, s = u.loc(ln(i))
            if not s:
                u.lost.append((f, l, "GNU 문장 식의 내부는 분석하지 않음"))
            edits.append((a, ts[j][2], UNKNOWN_V))
            skip_to = j + 1
        elif t in TO_UNKNOWN and nx == "(":
            j = _pair(ts, i + 1)
            edits.append((a, ts[j][2], UNKNOWN_V))
            skip_to = j + 1
        elif t == "__builtin_types_compatible_p" and nx == "(":
            j = _pair(ts, i + 1)
            edits.append((a, ts[j][2], "0"))
            skip_to = j + 1
        elif t == "__label__":
            j = i
            while j < n and ts[j][0] != ";":
                j += 1
            edits.append((a, ts[j][1], ""))
            skip_to = j
        elif t == "..." and i and ts[i - 1][0] not in ",(" and nx not in ")":
            j = i + 1
            while j < n and ts[j][0] not in (":", "]"):
                j += 1
            note(i, "case range")
            edits.append((a, ts[j][1], ""))
            skip_to = j
        elif t == "{" and nx == "}" and i and ts[i - 1][0] in ("=", ")") and not _func_open(ts, i):
            edits.append((b, b, "0"))
    res, last = [], 0
    for a, b, r in edits:
        old = text[a:b]
        res.append(text[last:a])
        res.append(r + "\n" * old.count("\n") if "\n" in old else (r if r else " "))
        last = b
    res.append(text[last:])
    return "".join(res)


def _in_body(ts, i):
    d = 0
    for k in range(i - 1, max(-1, i - 4000), -1):
        d += (ts[k][0] == "}") - (ts[k][0] == "{")
        if d < 0:
            return True
    return False


def _func_open(ts, i):
    """ts[i]=='{'가 함수 본문이나 블록의 시작인가. ')' 뒤의 '{}'가 복합 상수인지 구분한다."""
    if ts[i - 1][0] == "=":
        return False
    k, d = i - 1, 0
    while k >= 0:
        d += (ts[k][0] == ")") - (ts[k][0] == "(")
        if d == 0:
            break
        k -= 1
    p = ts[k - 1][0] if k > 0 else ";"
    return bool(re.match(r"[A-Za-z_)]", p)) and p != "return"


def _chunks(text):
    """최상위 선언 단위의 (시작, 본문 시작 또는 None, 끝)."""
    ts = [(m.group(), m.start(), m.end()) for m in _T.finditer(text)]
    i, n, res = 0, len(ts), []
    while i < n:
        st, body = ts[i][1], None
        while i < n:
            t = ts[i][0]
            if t in "([":
                i = _pair(ts, i)
            elif t == "{":
                j = _pair(ts, i)
                fn = i and ts[i - 1][0] in (")", ";")
                if fn:
                    body = ts[i][1]
                    i = j
                    break
                i = j
            elif t == ";":
                break
            i += 1
        i = min(i, n - 1)
        res.append((st, body, ts[i][2]))
        i += 1
    return res


def _blank(s):
    return "\n" * s.count("\n")


def _parse(text, u):
    tried = {}
    for _ in range(60):
        try:
            u.ast = new_parser().parse(PRELUDE + " " + text, "pp")
            u.text = text
            return
        except RecursionError:
            u.error = "식이 너무 깊어 구문 분석을 끝내지 못함"
            return
        except Exception as e:      # pycparser 버전마다 예외 종류가 다르다
            msg = str(e)
            m = re.search(r":(\d+)(?::\d+)?:", msg)
            if not m:
                u.error = msg[:200]
                return
            ln = int(m.group(1))
        pos = 0
        for _i in range(ln - 1):
            pos = text.find("\n", pos) + 1
        end = text.find("\n", pos)
        end = len(text) if end < 0 else end
        hit = None
        for st, body, en in _chunks(text):
            if en > pos and st <= end:
                hit = (st, body, en)
                break
        if not hit:
            u.error = msg[:200]
            return
        st, body, en = hit
        f, l, s = u.loc(ln)
        key = (u.loc(text.count("\n", 0, st) + 1)[:2])
        if not s:
            u.lost.append((f, l, "구문 분석 실패로 건너뜀: " + msg.split(":", 3)[-1].strip()[:80]))
        if body is not None and key not in tried:
            tried[key] = 1
            text = text[:body] + "{" + _blank(text[body:en]) + "}" + text[en:]
        else:
            text = text[:st] + _blank(text[st:en]) + text[en:]
    u.error = "구문 오류가 너무 많음"
