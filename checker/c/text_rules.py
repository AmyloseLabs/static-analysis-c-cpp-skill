"""전처리 전 원본으로 판정하는 점검."""
import re

from ..common import LIKELY, REVIEW, SURE, Finding
from .lex import KEYWORDS, TYPE_WORDS, match

BANNED_HEADERS = {
    "stdarg.h": "stdarg-used", "setjmp.h": "setjmp-used", "signal.h": "signal-used",
    "stdio.h": "stdio-used", "wchar.h": None, "time.h": "time-used", "tgmath.h": "tgmath-used",
}
DIRECTIVES = {"define", "undef", "include", "if", "ifdef", "ifndef", "elif", "else", "endif",
              "line", "error", "pragma"}
EXT_DIRECTIVES = {"warning", "include_next", "ident", "import", "sccs", "assert", "unassert"}
STD_MACROS = set("NULL EOF errno assert offsetof va_start va_arg va_end va_copy bool true false "
                 "INT_MAX INT_MIN UINT_MAX CHAR_BIT EXIT_SUCCESS EXIT_FAILURE RAND_MAX BUFSIZ "
                 "SEEK_SET SEEK_CUR SEEK_END stdin stdout stderr setjmp defined".split())
INT_MACRO = re.compile(r"^U?INT(?:_LEAST|_FAST)?(8|16|32|64)_C$|^U?INTMAX_C$")

_BIN = {"*": 12, "/": 12, "%": 12, "+": 11, "-": 11, "<<": 10, ">>": 10, "<": 9, ">": 9, "<=": 9,
        ">=": 9, "==": 8, "!=": 8, "&": 7, "^": 6, "|": 5, "&&": 4, "||": 3, "?": 2, ":": 2}
_ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="}


def int_value(t):
    m = re.match(r"^(0[xX][0-9a-fA-F]+|0[bB][01]+|0[0-7]*|[1-9]\d*)([uUlL]*)$", t)
    if not m:
        return None
    s = m.group(1)
    base = 16 if s[:2] in ("0x", "0X") else 2 if s[:2] in ("0b", "0B") else \
        8 if len(s) > 1 and s[0] == "0" else 10
    return int(s, base), base, m.group(2).lower()


def is_header(path):
    return path.lower().endswith((".h", ".hh", ".hpp", ".inc"))


def run(src, target, known_macros=None):
    out = []
    path = src.path

    def add(id, t, msg="", conf=SURE):
        line, col = (t.line, t.col) if hasattr(t, "line") else t
        out.append(Finding(id, path, line, msg, conf, col))

    _comments(src, add)
    every = list(src.toks)
    for d in src.directives:
        every += d[2:] if len(d) > 1 and d[1].text not in ("include", "error", "warning", "pragma") else []
    for t in every:
        if t.kind in ("str", "chr"):
            for m in re.finditer(r"\\(?:x[0-9a-fA-F]+|[0-7]{1,3}|.)", t.text, re.S):
                e = m.group()
                if e[1] == "x" or e[1] in "01234567":
                    nx = t.text[m.end():m.end() + 1]
                    if nx not in ("\\", '"' if t.kind == "str" else "'"):
                        add("escape-unterminated", t, "%s 뒤에 글자가 바로 이어진다" % e)
                        break
        elif t.kind == "num":
            v = int_value(t.text)
            if v:
                val, base, suf = v
                if base == 8:
                    add("octal-constant", t, "%s의 실제 값은 %d이다" % (t.text, val))
                if "u" not in suf and base != 10 and _unsigned(val, suf, target):
                    add("unsigned-suffix", t, "%s는 이 CPU에서 부호 없는 형이다" % t.text)
            if re.search(r"(?<![lL])l|(?<=L)l", re.sub(r"^0[xX][0-9a-fA-F]+|^[\d.]+(?:[eE][+-]?\d+)?", "", t.text)):
                add("lowercase-l-suffix", t, t.text)
    for m in re.finditer(r"\?\?[=/'()!<>-]", src.raw):
        ln = src.raw.count("\n", 0, m.start()) + 1
        add("trigraph", (ln, m.start() - src.raw.rfind("\n", 0, m.start())), m.group())
    _directives(src, add, known_macros or {})
    _macros(src, add)
    _tokens(src, add, known_macros or {}, target)
    return out


def _unsigned(v, suf, t):
    ranks = [t.int, t.long, t.llong] if "l" not in suf else \
        [t.long, t.llong] if suf.count("l") == 1 else [t.llong]
    for b in ranks:
        if v < 1 << (b - 1):
            return False
        if v < 1 << b:
            return True
    return False


def _comments(src, add):
    for c in src.comments:
        body = c.text[2:-2] if c.text.startswith("/*") and c.text.endswith("*/") else c.text[2:]
        if c.text.startswith("/*"):
            if "/*" in body or re.search(r"(?<!:)//", body):
                add("comment-nested", c)
        else:
            if "/*" in body:
                add("comment-nested", c)
            end = c.pos + len(c.text)
            if src.where(end - 1)[0] != c.line and end > c.pos + 2:
                add("comment-line-splice", c)
            elif src.lines[c.line - 1].rstrip().endswith("\\"):
                add("comment-line-splice", c)
        if c.text.startswith(("/**", "/*!")):       # 설명 주석에서 예제로 표시한 부분은 막아 둔 코드가 아니다
            body = re.sub(r"[@\\]code\b.*?[@\\]endcode\b", " ", body, flags=re.S)
        code = [x for x in body.split("\n")
                if re.search(r"^[\s*]*(?:[A-Za-z_][\w\s*.>\[\]-]*?\s*(?:[-+*/|&^]|<<|>>)?=[^=].*;|"
                             r"[A-Za-z_][\w.>-]*\s*\(.*\)\s*;|(?:if|for|while|switch)\s*\(.*\)\s*\{?|"
                             r"(?:return|break|goto)\b.*;|#\s*(?:include|define|if)\b.*)\s*$", x)]
        if code:
            doc = c.text.startswith(("/**", "/*!", "///"))
            add("commented-out-code", c, code[0].strip()[:60] + (" (설명 주석의 예제면 그대로 둔다)" if doc else ""), REVIEW)


def dead_ranges(src, active):
    """이번 설정에서 꺼진 조건부 구간. active: 전처리 뒤에도 남은 줄."""
    res, st = [], []

    def close(a, b):
        used = [t.line for t in src.toks if a < t.line < b] + \
            [d[0].line for d in src.directives if a < d[0].line < b and len(d) > 1 and
             d[1].text in ("define", "undef")]
        if used and not any(x in active for x in range(a + 1, b)):
            res.append((a, b))
    for d in src.directives:
        k = d[1].text if len(d) > 1 else ""
        if k in ("if", "ifdef", "ifndef"):
            st.append(d[0].line)
        elif k in ("elif", "else", "endif") and st:
            close(st[-1], d[0].line)
            if k == "endif":
                st.pop()
            else:
                st[-1] = d[0].line
    return res


def _directives(src, add, known):
    stack = []
    live = [t for t in src.toks if not any(a < t.line < b for a, b in src.dead)]
    first_code = live[0].pos if live else None
    opened_c = [t.pos for i, t in enumerate(src.toks) if t.text == '"C"']
    values = {}
    for n, p, b in src.macros():
        if p is None:
            values[n.text] = b
    for d in src.directives:
        if len(d) == 1:
            continue
        h, name = d[0], d[1].text
        if name not in DIRECTIVES:
            if name in EXT_DIRECTIVES:
                add("language-extension", h, "#" + name)
            elif d[1].kind == "num":
                add("bad-directive", h, "#" + name)
            else:
                add("bad-directive", h, "#" + name)
            continue
        if name in ("if", "ifdef", "ifndef"):
            stack.append(h)
        elif name == "endif":
            if stack:
                stack.pop()
            else:
                add("conditional-split-file", h, "#endif의 짝이 이 파일에 없다")
        elif name in ("else", "elif") and not stack:
            add("conditional-split-file", h, "#%s의 짝이 이 파일에 없다" % name)
        if name == "include":
            _include(src, d, add, first_code, opened_c)
        elif name == "undef":
            add("undef-used", h, d[2].text if len(d) > 2 else "")
        if name in ("define", "undef") and len(d) > 2:
            n = d[2]
            if n.text in ("bool", "true", "false"):
                add("obsolescent-feature", n, n.text + "를 다시 정의하거나 지운다")
            if n.text in KEYWORDS and name == "define":
                add("macro-keyword-name", n, n.text)
            elif n.text.startswith("_") or n.text in STD_MACROS:
                if n.text == "__STDC_WANT_LIB_EXT1__":
                    add("optional-library-ext", n, n.text)
                else:
                    add("reserved-macro", n, n.text)
        if name in ("if", "elif"):
            _if_value(d, add, values)
    for h in stack:
        add("conditional-split-file", h, "#endif가 이 파일에 없다")
    # 매크로 인자 안의 지시문
    fl = {n.text for n, p, _ in src.macros() if p is not None}
    fl |= {k for k, v in known.items() if v}
    st, di = [], 0
    ds = sorted((d[0].pos, d) for d in src.directives)
    for i, t in enumerate(src.toks):
        while di < len(ds) and ds[di][0] < t.pos:
            if any(st):
                add("directive-in-macro-arg", ds[di][1][0])
            di += 1
        if t.text == "(":
            st.append(i > 0 and src.toks[i - 1].text in fl)
        elif t.text == ")" and st:
            st.pop()


def _include(src, d, add, first_code, opened_c):
    h = d[0]
    text = src.clean[d[1].pos + len(d[1].text):].split("\n", 1)[0].strip()
    text = re.sub(r"/\*.*?\*/\s*$|//.*$", "", text).strip() if not text.startswith("<") else text
    m = re.match(r'^(?:<([^>\n]*)>|"([^"\n]*)")\s*(?:/[/*].*)?$', text)
    if not m:
        if not re.match(r"^[A-Za-z_]\w*(?:\s*\(.*\))?$", text):
            add("include-form", h, text[:60])
    else:
        n = m.group(1) if m.group(1) is not None else m.group(2)
        if re.search(r"['\\]|//|/\*", n) or (m.group(1) is not None and '"' in n):
            add("include-bad-char", h, n)
        base = n.split("/")[-1]
        if BANNED_HEADERS.get(base):
            add(BANNED_HEADERS[base], h, base)
    if first_code is not None and h.pos > first_code and not opened_c:
        add("include-after-code", h, text[:60])


def _if_value(d, add, values):
    e = d[2:]
    if not e:
        return
    try:
        v = _pp_eval(e, values, 0)
    except (ValueError, IndexError, ZeroDivisionError, OverflowError):
        return
    if v not in (0, 1):
        add("if-directive-value", e[0], "값이 %d이다" % v)


def _pp_eval(ts, values, depth):
    """if 지시문의 값을 계산한다. 모르는 함수형 매크로가 있으면 ValueError."""
    if depth > 20:
        raise ValueError
    pos = [0]

    def peek():
        return ts[pos[0]].text if pos[0] < len(ts) else ""

    def prim():
        t = ts[pos[0]]
        pos[0] += 1
        x = t.text
        if x == "(":
            v = expr(0)
            pos[0] += 1
            return v
        if x == "!":
            return int(not prim())
        if x == "-":
            return -prim()
        if x == "+":
            return prim()
        if x == "~":
            return ~prim()
        if x == "defined":
            if peek() == "(":
                n = ts[pos[0] + 1].text
                pos[0] += 3
            else:
                n = ts[pos[0]].text
                pos[0] += 1
            return int(n in values)
        if t.kind == "num":
            v = int_value(x)
            if not v:
                raise ValueError
            return v[0]
        if t.kind == "id":
            if peek() == "(":
                raise ValueError
            return _pp_eval(values[x], values, depth + 1) if values.get(x) else 0
        raise ValueError

    def expr(lv):
        a = prim()
        while peek() in _BIN and _BIN[peek()] >= max(lv, 2) and peek() not in ("?", ":"):
            o = peek()
            pos[0] += 1
            b = expr(_BIN[o] + 1)
            a = {"*": lambda: a * b, "/": lambda: a // b, "%": lambda: a % b, "+": lambda: a + b,
                 "-": lambda: a - b, "<<": lambda: a << min(b, 64), ">>": lambda: a >> b,
                 "<": lambda: a < b, ">": lambda: a > b, "<=": lambda: a <= b,
                 ">=": lambda: a >= b, "==": lambda: a == b, "!=": lambda: a != b,
                 "&": lambda: a & b, "^": lambda: a ^ b, "|": lambda: a | b,
                 "&&": lambda: bool(a) and bool(b), "||": lambda: bool(a) or bool(b)}[o]()
        if peek() == "?":
            pos[0] += 1
            x = expr(0)
            pos[0] += 1
            y = expr(0)
            return x if a else y
        return int(a)

    return expr(0)


def _macros(src, add):
    names = {}
    for n, params, body in src.macros():
        texts = [t.text for t in body]
        if n.text in names and names[n.text] != texts:
            pass
        names[n.text] = texts
        if params and n.text in params:
            add("macro-name-clash", n, "매크로와 매개변수의 이름이 같다: " + n.text)
        for i, t in enumerate(body):
            if t.text in ("#", "##"):
                if t.text == "##" or params is not None:
                    add("hash-operator", n, n.text)
                    break
        if params is None:
            _generic(body, n, add, None)
            continue
        ps = set(params) - {"..."}
        hashed, plain = set(), set()
        for i, t in enumerate(body):
            pv = texts[i - 1] if i else ""
            nx = texts[i + 1] if i + 1 < len(texts) else ""
            if t.text == "#" and nx in ps and i + 2 < len(texts) and texts[i + 2] == "##":
                add("hash-then-paste", n, n.text)
            if t.text not in ps or t.kind != "id":
                continue
            if pv in ("#", "##") or nx == "##":
                hashed.add(t.text)
                continue
            if pv in (".", "->"):
                continue
            plain.add(t.text)
            if (pv in ("(", ",", "[", "{") and nx in (")", ",", "]", "}")) or \
                    (pv in ("struct", "union", "enum")):
                continue
            if nx == "*" and i + 2 < len(texts) and texts[i + 2] in (")", ",", "*"):
                continue            # 형 이름
            if pv == "*" and i > 1 and (texts[i - 2] in TYPE_WORDS or (
                    body[i - 2].kind == "id" and nx in (")", ","))):
                continue            # 선언의 포인터
            nk = body[i + 1].kind if i + 1 < len(body) else ""
            if nk == "id" and nx not in KEYWORDS:
                continue            # 선언의 형 이름
            if pv in TYPE_WORDS or (pv and i and body[i - 1].kind == "id" and pv not in KEYWORDS):
                continue            # 선언의 이름
            opl = pv in _BIN or pv in ("!", "~", "++", "--")
            opr = nx in _BIN or nx in (".", "->", "[", "++", "--", "(")
            if opl or opr:
                add("macro-param-paren", n, "%s의 매개변수 %s" % (n.text, t.text))
                break
        for p in hashed & plain:
            add("hash-param-mixed", n, "%s의 매개변수 %s" % (n.text, p), LIKELY)
        if body and not hashed and "#" not in texts and "{" not in texts and "do" not in texts and \
                not set(texts) & {"__FILE__", "__LINE__", "sizeof", "_Generic", "typeof"}:
            add("function-like-macro", n, n.text, REVIEW)
        _generic(body, n, add, ps)


def _generic(toks, at, add, params):
    for i, t in enumerate(toks):
        if t.text != "_Generic" or i + 1 >= len(toks) or toks[i + 1].text != "(":
            continue
        e = match(toks, i + 1)
        parts, cur, d = [], [], 0
        for x in toks[i + 2:e]:
            d += (x.text in "([{") - (x.text in ")]}")
            if x.text == "," and d == 0:
                parts.append(cur)
                cur = []
            else:
                cur.append(x)
        parts.append(cur)
        ctl, assoc = parts[0], parts[1:]
        ct = [x.text for x in ctl]
        if params is not None and any(x in ("++", "--") or x in _ASSIGN for x in ct):
            add("generic-side-effect", at)
        if params is None or not set(ct) & params:
            add("generic-not-macro", t if params is None else at)
        df = [k for k, a in enumerate(assoc) if a and a[0].text == "default"]
        if df and len(assoc) == 1:
            add("generic-only-default", t if params is None else at)
        if df and df[0] not in (0, len(assoc) - 1):
            add("generic-default-position", t if params is None else at)


def _tokens(src, add, known, target):
    ts = src.toks
    n = len(ts)
    _generic(ts, None, lambda i, t, *a: add(i, t, *a), None)
    do_while = set()
    st = []
    for i, t in enumerate(ts):
        x = t.text
        nx = ts[i + 1].text if i + 1 < n else ""
        if x in ("asm", "__asm", "__asm__") and (i == 0 or ts[i - 1].text != ")"):
            add("inline-asm-doc", t, "", REVIEW)
        if x == "do":
            st.append(i)
        m = INT_MACRO.match(x)
        if m and nx == "(":
            e = match(ts, i + 1)
            arg = ts[i + 2:e]
            neg = bool(arg) and arg[0].text == "-"
            arg = arg[1:] if neg else arg
            if m.group(1) in ("8", "16") and int(m.group(1)) < target.int:
                add("small-int-constant-macro", t, x)
            v = int_value(arg[0].text) if len(arg) == 1 and arg[0].kind == "num" else None
            if not v or v[2]:
                add("int-constant-macro-arg", t, "인자는 접미사 없는 정수 상수여야 한다")
            else:
                bits = int(m.group(1) or 64) - (0 if x.startswith("U") else 1)
                if v[0] >= (1 << bits) + neg or (neg and v[0] and x.startswith("U")):
                    add("int-constant-macro-arg", t, "값이 범위를 넘는다")
        if x in ("if", "for") and nx == "(":
            e = match(ts, i + 1)
            if e + 1 < n and ts[e + 1].text == ";" and ts[e + 1].line == ts[e].line and x == "if":
                add("semicolon-body", ts[e + 1], "%s 바로 뒤의 세미콜론" % x)
        if x in ("va_list", "va_start", "va_arg", "va_end", "va_copy"):
            add("stdarg-used", t, x)
        if x == "ATOMIC_VAR_INIT":
            add("obsolescent-feature", t, x)
        if x in ("extern", "static", "typedef", "register") and i and \
                (ts[i - 1].text in TYPE_WORDS or ts[i - 1].text == "inline"):
            add("obsolescent-feature", t, "저장 부류를 선언의 맨 앞에 쓰지 않았다")
        if x == "assert" and nx == "(":
            e = match(ts, i + 1)
            if any(z.text in ("++", "--") or z.text in _ASSIGN for z in ts[i + 2:e]):
                add("use-of-assert-side-effect", t)
        if x == "sizeof" and nx != "(":
            add("implicit-precedence", t, "sizeof의 대상에 괄호가 없다", LIKELY)
    _precedence(ts, add)


def _precedence(ts, add):
    """같은 괄호 안에서 우선순위가 다른 이항 연산자를 섞은 곳을 찾는다."""
    stack = [[]]

    def close(seg):
        lv = {p for p, _ in seg}
        if len(lv) > 1:
            add("implicit-precedence", seg[0][1], " ".join(t.text for _, t in seg[:4]))

    ternary = [0]
    for i, t in enumerate(ts):
        x = t.text
        if t.kind != "op":
            if x in ("return", "case"):
                stack[-1] = []
            continue
        if x in "([{":
            stack.append([])
            ternary.append(0)
        elif x in ")]}":
            close(stack.pop() if len(stack) > 1 else stack[0])
            if len(ternary) > 1:
                ternary.pop()
            if not stack:
                stack = [[]]
            if x == "}":
                stack[-1] = []
        elif x in (";", ",") or x in _ASSIGN:
            close(stack[-1])
            stack[-1] = []
            ternary[-1] = 0
        elif x in _BIN:
            if x == "?":
                ternary[-1] += 1
            elif x == ":":
                if not ternary[-1]:
                    stack[-1] = []
                    continue
                ternary[-1] -= 1
            if x in "*&+-" and _unary(ts, i):
                continue
            if x == "*" and _decl_star(ts, i):
                continue
            stack[-1].append((_BIN[x], t))


def _unary(ts, i):
    if i == 0:
        return True
    p = ts[i - 1]
    if p.kind in ("num", "str", "chr"):
        return False
    if p.kind == "id":
        return p.text in KEYWORDS and p.text != "sizeof"
    if p.text == ")":
        # 형변환 뒤의 단항 연산자인지 본다.
        d, k = 0, i - 1
        while k >= 0:
            d += (ts[k].text == ")") - (ts[k].text == "(")
            if d == 0:
                break
            k -= 1
        inner = [x.text for x in ts[k + 1:i - 1]]
        if not inner:
            return False
        if k and ts[k - 1].text in ("if", "while", "for", "switch"):
            return True
        if k and (ts[k - 1].kind == "id" and ts[k - 1].text not in KEYWORDS):
            return False
        return bool(set(inner) & TYPE_WORDS) or inner[-1] == "*" or \
            (len(inner) == 1 and bool(re.match(r"^\w+_t$|^u?int\d+$|^[US]\d+$", inner[0])))
    return p.text not in ("]", "++", "--")


def _decl_star(ts, i):
    """'형 *이름' 선언의 별표인지 본다."""
    p = ts[i - 1]
    if p.kind != "id" and p.text != "*":
        return False
    k = i - 1
    while k >= 0 and (ts[k].text == "*" or ts[k].kind == "id"):
        k -= 1
    before = ts[k].text if k >= 0 else ";"
    seq = [x.text for x in ts[k + 1:i]]
    if set(seq) & TYPE_WORDS or len([s for s in seq if s != "*"]) >= 2 and seq[0] not in ("return", "case"):
        return True
    return before in (";", "{", "}") and len(seq) >= 1 and seq[0] not in ("return", "case", "else")


GROUP = 10          # 한 헤더에서 쓰지 않는 매크로가 이만큼이면 한 건으로 묶는다


def project(sources, whole=True, others=()):
    """여러 파일을 함께 봐야 하는 전처리기 점검. (지적, 묶은 매크로, 판정하지 않은 헤더 매크로 수)

    whole이 아니면 점검하지 않은 파일에서 쓸 수 있으므로 헤더의 매크로는 판정하지 않는다.
    others: 점검하지 않는 어셈블리·C++·링커 파일에 나온 이름.
    """
    out, uses, defs, guards = [], {}, [], {}
    idle, total, skipped = {}, {}, 0
    for s in sources:
        g = guard_name(s)
        if is_header(s.path):
            if g is None:
                out.append(Finding("include-guard", s.path, 1, "", SURE))
            elif g != "#once":
                if g in guards:
                    out.append(Finding("include-guard", s.path, 1, "%s의 이름과 같다: %s" % (guards[g], g)))
                guards.setdefault(g, s.path)
        for t in s.toks:
            if t.kind == "id":
                uses[t.text] = uses.get(t.text, 0) + 1
        for d in s.directives:
            if len(d) < 2:
                continue
            for t in (d[3:] if d[1].text == "define" else d[2:]):
                if t.kind == "id":
                    uses[t.text] = uses.get(t.text, 0) + 1
        for n, p, b in s.macros():
            if n.text != g:
                defs.append((s, n, p))
    seen = {}
    for s, n, p in defs:
        total[s.path] = total.get(s.path, 0) + 1
        if n.text not in uses and not (is_header(s.path) and n.text in others):
            if not is_header(s.path):
                out.append(Finding("unused-macro", s.path, n.line, n.text, SURE, n.col))
            elif whole:
                idle.setdefault(s.path, []).append((s, n))
            else:
                skipped += 1
        k = n.text[:63]
        o = seen.setdefault(k, n.text)
        if o != n.text:
            out.append(Finding("macro-name-clash", s.path, n.line, "%s, %s" % (o, n.text), SURE, n.col))
    listed = []
    for p, v in idle.items():
        if len(v) < GROUP:
            out += [Finding("unused-macro", p, n.line, n.text, SURE, n.col) for _, n in v]
            continue
        # 매크로가 늘거나 줄어도 같은 지적으로 보이도록 파일의 첫 지시문에 붙인다.
        out.append(Finding("unused-macro", p, v[0][0].directives[0][0].line,
                           "쓰지 않는 매크로 %d개 (전체 %d개). 이름은 unused-macros.csv에 있다" % (len(v), total[p]), SURE))
        out[-1].n = len(v)
        listed += [(p, n.line, n.text) for _, n in v]
    return out, listed, skipped


def macro_index(sources):
    """이름의 앞 63자 -> [(이름, 파일, 줄)]"""
    r = {}
    for s in sources:
        for n, p, _ in s.macros():
            r.setdefault(n.text[:63], []).append((n.text, s.path, n.line))
    return r


def guard_name(s):
    """중복 포함 방지 이름. '#once'는 pragma once, None은 없음."""
    ds = [d for d in s.directives if len(d) > 1]
    for d in ds:
        if d[1].text == "pragma" and len(d) > 2 and d[2].text == "once":
            return "#once"
    if len(ds) < 3:
        return None
    a, b, z = ds[0], ds[1], ds[-1]
    n = None
    if a[1].text == "ifndef" and len(a) > 2:
        n = a[2].text
    elif a[1].text == "if" and [t.text for t in a[2:4]] == ["!", "defined"]:
        n = [t.text for t in a[4:] if t.kind == "id"][:1]
        n = n[0] if n else None
    if not n or b[1].text != "define" or len(b) < 3 or b[2].text != n or z[1].text != "endif":
        return None
    if s.toks and (s.toks[0].pos < a[0].pos or s.toks[-1].pos > z[0].pos):
        return None
    d = 0
    for x in ds:
        d += (x[1].text in ("if", "ifdef", "ifndef")) - (x[1].text == "endif")
        if d == 0 and x is not z:
            return None
    return n
