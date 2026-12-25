"""자료형으로 판정하는 점검.

연산자별 허용 종류와 예외는 github/codeql-coding-standards(MIT)를 참고해 새로 작성했다.
"""
from ..common import LIKELY, REVIEW, SURE, Finding
from ..pyc import c_ast as A
from .sema import CAT_KO

ARITH = {"+", "-", "*", "/", "%", "&", "|", "^", "==", "!=", "<", ">", "<=", ">="}
CHARS = ("char",)
CTYPE = set("isalnum isalpha isblank iscntrl isdigit isgraph islower isprint ispunct isspace isupper "
            "isxdigit tolower toupper".split())
MEM = {"memcpy", "memmove", "memcmp"}


def unwrap(n):
    return n


class TypeRules(object):
    def __init__(self, sm, out):
        self.s, self.out = sm, out
        self.done = set()

    def add(self, id, n, msg="", conf=SURE):
        f, l, sy = self.s.u.loc(n)
        if sy or not l:
            return
        k = (id, f, l, msg)
        if k in self.done:
            return
        self.done.add(k)
        self.out.append(Finding(id, f, l, msg, conf))

    def ns(self, *k):
        for x in k:
            for n in self.s.nodes.get(x, ()):
                yield n

    def run(self):
        self.operands()
        self.assigns()
        self.casts()
        self.conds()
        self.decls()
        self.calls()

    # --- 연산자 ---
    def op1(self, n, c, bad, msg):
        x = self.s.ex(c)
        if x.e.cat in bad:
            self.add("operand-category", c, "%s: %s 값" % (msg, CAT_KO[x.e.cat]))

    def operands(self):
        s = self.s
        num = ("char", "enum", "signed", "unsigned", "float")
        for n in self.ns("ArrayRef"):
            if not isinstance(n.name, A.Constant):
                self.op1(n, n.subscript, ("bool", "char", "float"), "배열 첨자")
        for n in self.ns("UnaryOp"):
            o, c = n.op, n.expr
            if o == "+":
                self.op1(n, c, ("bool", "char", "enum"), "단항 +")
            elif o == "-":
                self.op1(n, c, ("bool", "char", "enum", "unsigned"), "단항 -")
            elif o in ("++", "--", "p++", "p--"):
                self.op1(n, c, ("bool", "enum"), "증감")
                if s.ex(c).e.cplx:
                    self.add("operand-category", c, "복소수에 쓸 수 없는 연산")
            elif o == "~":
                self.op1(n, c, ("bool", "char", "enum", "signed", "float"), "비트 연산 ~")
            elif o == "!":
                self.op1(n, c, num, "논리 연산 !")
                self.ptr_logic(c)
        for n in self.ns("TernaryOp"):
            self.op1(n, n.cond, num, "조건 연산자의 조건")
            self.mixed(n, n.iftrue, n.iffalse, "?:")
            if s.decay(s.ex(n.cond).t).k == "ptr":
                self.add("null-implicit", n.cond)
            for p, q in ((n.iftrue, n.iffalse), (n.iffalse, n.iftrue)):
                if _zero(p) and s.decay(s.ex(q).t).k == "ptr":
                    self.add("null-zero", n)
        for n in self.ns("BinaryOp"):
            self.binop(n, n.op, n.left, n.right)
        for n in self.ns("Assignment"):
            if n.op != "=":
                self.binop(n, n.op[:-1], n.lvalue, n.rvalue)

    def ptr_logic(self, c):
        if self.s.decay(self.s.ex(c).t).k == "ptr":
            self.add("operand-category", c, "논리 연산에 포인터를 바로 썼다")
            self.add("null-implicit", c)

    def binop(self, n, o, l, r):
        s = self.s
        a, b = s.ex(l), s.ex(r)
        for c, x in ((l, a), (r, b)):
            if o in "+-":
                self.op1(n, c, ("bool", "enum"), "덧셈·뺄셈")
            elif o in "*/":
                self.op1(n, c, ("bool", "char", "enum"), "곱셈·나눗셈")
            elif o == "%":
                self.op1(n, c, ("bool", "char", "enum", "float"), "나머지")
            elif o in ("<", ">", "<=", ">="):
                self.op1(n, c, ("bool",), "크기 비교")
            elif o in ("==", "!="):
                if x.e.cat == "float" and not (_zero(l) or _zero(r)) and \
                        "INFINITY" not in self.raw(n) and "HUGE_VAL" not in self.raw(n):
                    self.add("operand-category", n, "실수를 == 또는 !=로 비교한다")
            elif o in ("&&", "||"):
                self.op1(n, c, ("char", "enum", "signed", "unsigned", "float"), "논리 연산")
                self.ptr_logic(c)
            elif o in ("&", "|", "^"):
                self.op1(n, c, ("bool", "char", "enum", "signed", "float"), "비트 연산")
        if o in ("<<", ">>"):
            self.op1(n, l, ("bool", "char", "enum", "signed", "float"), "시프트의 왼쪽")
            if not (b.v is not None and b.v >= 0 and b.e.cat == "signed"):
                self.op1(n, r, ("bool", "char", "enum", "signed", "float"), "시프트의 오른쪽")
            if b.v is not None and a.e.cat in ("signed", "unsigned", "char", "enum", "bool"):
                w = a.t.bits if a.c else a.e.bits
                if b.v < 0 or b.v >= max(a.e.bits, w if a.c and a.t.rank > 3 else 0):
                    self.add("shift-range", n, "왼쪽 값은 %d비트인데 %d만큼 옮긴다. %s" % (
                        a.e.bits, b.v, "먼저 넓은 형으로 바꾼다(상수는 UL)" if 0 <= b.v < max(a.t.bits, s.tg.int)
                        else "실제로 폭을 넘어 결과가 정해지지 않는다"))
            elif b.v is None and a.e.cat and b.e.cat and not _bounded(r, s, a.e.bits):
                self.add("shift-range", n, "시프트 횟수의 범위를 확인할 수 없다", REVIEW)
        if o in ARITH:
            self.mixed(n, l, r, o)
        if o in "+-":
            ca, cb = a.e.cat, b.e.cat
            if "char" in (ca, cb) and isinstance(n, A.BinaryOp):
                if s.ex(n).e.cat != "char" and not (o == "-" and ca == cb == "char"):
                    self.add("char-arithmetic", n)
            pa, pb = s.decay(a.t).k == "ptr", s.decay(b.t).k == "ptr"
            if (pa or pb) and not (o == "-" and pa and pb):
                self.add("pointer-arithmetic", n)
        if o in ("<", ">", "<=", ">=") and s.decay(a.t).k == "ptr" and s.decay(b.t).k == "ptr":
            self.add("pointer-compare", n, "", REVIEW)
        if o in ("+", "-", "*") and isinstance(n, A.BinaryOp) and a.v is not None and b.v is not None:
            x = s.ex(n)
            if x.t.k == "int" and not x.t.signed:
                p, q = s.wrap(a.v, x.t), s.wrap(b.v, x.t)
                if {"+": p + q, "-": p - q, "*": p * q}[o] != x.v:
                    self.add("constant-wrap", n)
        if o in ("==", "!="):
            for c, x, y in ((l, a, b), (r, b, a)):
                if s.decay(y.t).k == "ptr" and _zero(c):
                    self.add("null-zero", n)
                t = y.e
                if x.v == -1 and "EOF" in self.raw(n):
                    d = r if c is l else l
                    while isinstance(d, A.Cast):
                        d = d.expr
                        t = s.ex(d).e
                    if t.k == "char" or (t.k == "int" and t.rank < 3) or self.narrowed(d):
                        self.add("eof-compare", n)

    def narrowed(self, n):
        """좁은 형으로 바꾼 값을 담은 변수인가."""
        y = self.s.res.get(id(n))
        for i in (y.refs if y is not None else ()):
            p = self.s.parent.get(id(i))
            if isinstance(p, A.Assignment) and p.lvalue is i and isinstance(p.rvalue, A.Cast):
                t = self.s.ex(p.rvalue).t
                if t.k == "char" or (t.k == "int" and t.rank < 3):
                    return True
        return False

    def raw(self, n):
        f, l, _ = self.s.u.loc(n)
        return self.s.u.raw_line(f, l)

    def mixed(self, n, l, r, o):
        s = self.s
        a, b = s.ex(l), s.ex(r)
        ca, cb = a.e.cat, b.e.cat
        if not ca or not cb:
            return
        if ca != cb:
            if o == "+" and "char" in (ca, cb) and {ca, cb} & {"signed", "unsigned"}:
                pass
            elif o == "-" and ca == "char" and cb in ("signed", "unsigned"):
                pass
            else:
                self.add("mixed-category", n, "%s / %s" % (CAT_KO[ca], CAT_KO[cb]))
        elif ca == "enum" and a.e.name != b.e.name:
            self.add("mixed-category", n, "서로 다른 열거형")
        for p, q in ((a, b), (b, a)):
            if p.comp and p.e.cat == q.e.cat and p.e.cat in ("signed", "unsigned", "float") and \
                    p.e.bits < q.e.bits:
                self.add("composite-mixed-width", n, "%s 계산식과 %s 값" % (p.e.show(), q.e.show()))

    # --- 대입 ---
    def targets(self):
        """(받는 자료형, 값 노드, 설명)"""
        s = self.s
        for n in self.ns("Assignment"):
            t = s.ex(n.lvalue).t
            if n.op != "=" and (n.op[:-1] in ("<<", ">>") or s.decay(t).k == "ptr"):
                continue
            yield t, n.rvalue, "대입", n
        for n in self.ns("FuncCall"):
            t = s.ex(n.name).t
            t = t.to if t.k == "ptr" else t
            if t.k == "func" and t.params and n.args is not None:
                for (nm, pt, _), a in zip(t.params, n.args.exprs):
                    yield pt, a, "인자", n
        for f in s.funcs:
            for r in f.returns:
                if r.expr is not None:
                    yield f.sym.t.to, r.expr, "반환", r
        for n in self.ns("Decl"):
            if n.init is not None and not isinstance(n.init, A.InitList):
                t = s.cache.get(("init", id(n.init)))
                yield t, n.init, "초기화", n
        for n in self.ns("InitList"):
            for e in n.exprs:
                v = e.expr if isinstance(e, A.NamedInitializer) else e
                if not isinstance(v, A.InitList):
                    yield s.cache.get(("init", id(v))), v, "초기화", n
        for n in self.ns("Switch"):
            t = s.ex(n.cond).e
            for c in _cases(n):
                yield t, c.expr, "case", c

    def assigns(self):
        s = self.s
        for t, v, what, at in self.targets():
            if t is None or t.k == "?":
                continue
            x = s.ex(v)
            tc, vc = t.cat, x.e.cat
            if isinstance(at, A.InitList) and len(at.exprs) == 1 and _zero(v):
                continue            # 전체를 0으로 채우는 {0}
            if tc and vc:
                ok = False
                if tc == vc == "float" and x.e.cplx != t.cplx:
                    if x.e.cplx:
                        self.add("assign-category", v, "%s: 복소수를 실수에 넣는다" % what)
                        continue
                if vc == "signed" and tc == "unsigned" and x.v is not None and \
                        x.e.bits <= s.tg.int and 0 <= x.v < 1 << t.bits:
                    ok = True
                if tc == vc == "enum" and t.name != x.e.name:
                    self.add("assign-category", v, "%s: 서로 다른 열거형" % what)
                elif tc != vc and not ok:
                    self.add("assign-category", v, "%s: %s 값을 %s에 넣는다" % (
                        what, CAT_KO[vc], CAT_KO[tc]))
                elif tc == vc and tc in ("signed", "unsigned", "float") and t.bits < x.e.bits:
                    self.add("assign-category", v, "%s: %d비트 값을 %d비트에 넣는다" % (
                        what, x.e.bits, t.bits))
                if x.comp and tc == vc and tc in ("signed", "unsigned", "float") and t.bits > x.e.bits:
                    self.add("composite-widening", v, "%s로 계산해 %s에 넣는다" % (x.e.show(), t.show()))
            d = s.decay(t)
            if d.k == "ptr":
                if _zero(v) and what != "case":
                    self.add("null-zero", v, "", SURE if what in ("대입", "초기화") else LIKELY)
                elif d.to and d.to.k in ("char", "int") and "const" not in d.to.q and t.k == "ptr" and \
                        _literal(v):
                    self.add("string-literal-nonconst", v)
                else:
                    self.convert(x, t, v, False)
                if isinstance(v, A.FuncCall) and isinstance(v.name, A.ID) and \
                        v.name.name in ("getenv", "setlocale", "strerror", "localeconv", "asctime", "ctime") \
                        and d.to and "const" not in d.to.q and v.name.name in (
                            "getenv", "setlocale", "strerror", "localeconv"):
                    self.add("const-library-pointer", v, v.name.name)
            elif t.k in ("int", "float", "bool", "char", "enum") and s.decay(x.t).k == "ptr":
                self.convert(x, t, v, False)

    # --- 형변환 ---
    def casts(self):
        s = self.s
        for n in self.ns("Cast"):
            t = s.cache.get(("t", id(n.to_type)))
            if t is None or t.k == "?":
                continue
            x = s.ex(n.expr)
            tc, vc = t.cat, x.e.cat
            if t.k == "bool" and s.decay(x.t).k == "ptr":
                self.add("null-implicit", n)
            if tc and vc:
                bad = {"bool": ("char", "enum", "signed", "unsigned", "float"),
                       "char": ("bool", "enum", "float"), "enum": ("bool",),
                       "signed": ("bool", "enum"), "unsigned": ("bool", "enum"),
                       "float": ("bool", "char", "enum")}[vc]
                if tc in bad and not (vc in ("signed", "unsigned") and tc == "bool" and x.v in (0, 1)):
                    self.add("cast-category", n, "%s → %s" % (CAT_KO[vc], CAT_KO[tc]))
                elif tc == vc == "enum" and t.name != x.e.name:
                    self.add("cast-category", n, "서로 다른 열거형")
                if x.comp:
                    if tc != vc:
                        self.add("composite-cast", n, "%s 계산식을 %s로 바꾼다" % (CAT_KO[vc], CAT_KO[tc]))
                    elif tc in ("signed", "unsigned", "float") and t.bits > x.e.bits:
                        self.add("composite-cast", n, "%s 계산식을 %s로 넓힌다" % (x.e.show(), t.show()))
            self.convert(x, t, n, True)

    def convert(self, x, to, n, explicit):
        """포인터가 관련된 변환."""
        s = self.s
        a, b = s.decay(x.t), to if to.k != "arr" else s.decay(to)
        if "?" in (a.k, b.k) or (a.k != "ptr" and b.k != "ptr") or b.k == "void" or a.k == "void":
            return
        if x.v == 0:
            return
        pa, pb = a.k == "ptr", b.k == "ptr"
        if (pa and a.to.k == "?") or (pb and b.to.k == "?"):
            return
        fa, fb = pa and a.to.k == "func", pb and b.to.k == "func"
        if fa or fb:
            if not (fa and fb and same(a.to, b.to)):
                self.add("cast-function-pointer", n)
            return
        va, vb = pa and a.to.k == "void", pb and b.to.k == "void"
        ar = b if pa and not pb else a if pb and not pa else None
        if ar is not None:
            if va or vb:
                self.add("cast-void-arithmetic", n)
            elif ar.cat in ("signed", "unsigned"):
                if incomplete((a if pa else b).to):
                    self.add("cast-incomplete-pointer", n)
                self.add("cast-pointer-integer", n)
            elif ar.cat:
                self.add("cast-pointer-nonint", n)
            return
        lost = {"const", "volatile", "_Atomic"} & (a.to.q - b.to.q)
        if a.to.k == "arr":
            lost |= {"const", "volatile"} & (a.to.to.q - b.to.q) if b.to.k != "arr" else set()
        if lost and not (x.t.k == "arr" and x.t.name == "literal"):
            self.add("cast-drops-qualifier", n, ", ".join(sorted(lost)))
        if va and vb:
            return
        ia, ib = incomplete(a.to), incomplete(b.to)
        if ia or ib:
            if not same(a.to, b.to) and not vb:
                self.add("cast-incomplete-pointer", n)
            return
        if va:
            self.add("cast-void-pointer", n)
            return
        if vb:
            return
        atom = ("_Atomic" in a.to.q) != ("_Atomic" in b.to.q)
        if atom or not same(a.to, b.to):
            if atom or "_Atomic" in b.to.q:
                pass
            elif b.to.k == "char" or (b.to.k == "int" and b.to.rank == 1):
                return
            if x.t.k == "arr" and x.t.name == "literal":
                return
            self.add("cast-object-pointer", n, "%s → %s" % (a.show(), b.show()))

    # --- 조건과 반복 ---
    def conds(self):
        s = self.s
        for n in self.ns("If", "While", "DoWhile", "For"):
            c = n.cond
            if c is None:
                continue
            x = s.ex(c)
            d = s.decay(x.t)
            if d.k == "ptr":
                self.add("condition-not-boolean", c, "포인터를 바로 조건으로 썼다")
                self.add("null-implicit", c)
            elif x.e.cat and x.e.cat != "bool":
                if not (isinstance(n, (A.While, A.DoWhile)) and x.v is not None):
                    self.add("condition-not-boolean", c, "%s 값이다" % CAT_KO[x.e.cat])
                elif isinstance(n, A.While) or x.v != 0:
                    self.add("condition-not-boolean", c, "상수 조건", REVIEW)
            if not isinstance(n, A.If):
                self.floatloop(n, c)
        for n in self.ns("Switch"):
            if s.ex(n.cond).e.cat == "bool":
                self.add("switch-bool", n)

    def floatloop(self, n, c):
        s = self.s
        used = {id(s.res[id(i)]) for i in ids(c) if id(i) in s.res and s.ex(i).e.cat == "float"}
        if not used:
            return
        where = [n.next, n.stmt] if isinstance(n, A.For) else [n.stmt]
        for w in where:
            for m in mods(w):
                y = s.res.get(id(m)) if isinstance(m, A.ID) else None
                if y is not None and id(y) in used:
                    self.add("float-loop-counter", n, y.name)
                    return

    # --- 선언 ---
    def decls(self):
        s = self.s
        for y in s.syms:
            if y.sys or y.node is None:
                continue
            if y.kind in ("var", "param", "typedef", "func"):
                t = y.t.to if y.kind == "func" else y.t
                d, z = 0, t
                while z is not None and z.k in ("ptr", "arr"):
                    d += z.k == "ptr"
                    if z.k == "ptr" and z.td and z is not t:
                        pass
                    z = z.to
                if d > 2:
                    self.add("pointer-nesting", y.node, y.name)
            if y.kind == "var" and y.t.k == "arr":
                z = y.t
                while z is not None and z.k == "arr":
                    if z.var:
                        self.add("variable-length-array", y.node, y.name)
                        break
                    z = z.to
            if y.kind in ("var", "param", "typedef") and y.t.k == "ptr":
                z = y.t.to
                while z is not None and z.k in ("arr", "ptr"):
                    if z.k == "arr" and z.var:
                        self.add("pointer-to-vla", y.node, y.name)
                        break
                    z = z.to
        for n in self.ns("UnaryOp"):
            if n.op == "sizeof" and isinstance(n.expr, A.ID):
                y = s.res.get(id(n.expr))
                if y is not None and y.kind == "param" and y.t.k == "ptr" and y.t.node is not None and \
                        isinstance(y.t.node, A.ArrayDecl):
                    self.add("sizeof-array-param", n, y.name)
            if n.op == "*" and s.ex(n.expr).t.k == "ptr" and s.ex(n.expr).t.to.td == "FILE":
                self.add("file-pointer-deref", n)
        for n in self.ns("StructRef"):
            b = n.name
            t = s.ex(b).t
            if n.type == "->" and t.k == "ptr" and t.to.td == "FILE":
                self.add("file-pointer-deref", n)
            bt = t.to if n.type == "->" and t.k in ("ptr", "arr") else t
            if "_Atomic" in bt.q and bt.k in ("struct", "union") and not self.unevaluated(n):
                self.add("atomic-member-access", n)
            r = b
            while isinstance(r, A.StructRef) and r.type == ".":
                r = r.name
            if n.type == "." and isinstance(r, (A.FuncCall, A.TernaryOp, A.Assignment)):
                if s.ex(n).t.k == "arr":
                    p = s.parent.get(id(n))
                    if self.unevaluated(n) or p is None or \
                            isinstance(p, (A.Compound, A.ExprList)) and not isinstance(
                                s.parent.get(id(p)), A.FuncCall) or \
                            (isinstance(p, A.Cast) and s.ex(p).t.k == "void"):
                        pass
                    elif isinstance(p, A.ArrayRef):
                        q = s.parent.get(id(p))
                        while isinstance(q, (A.StructRef, A.ArrayRef)):
                            p, q = q, s.parent.get(id(q))
                        w = (isinstance(q, A.Assignment) and q.lvalue is p) or \
                            (isinstance(q, A.UnaryOp) and q.op in ("&", "++", "--", "p++", "p--"))
                        if w:
                            self.add("temporary-array", n)
                    elif not isinstance(p, A.StructRef):
                        self.add("temporary-array", n)

    def unevaluated(self, n):
        p = self.s.parent.get(id(n))
        while p is not None and not isinstance(p, A.Compound):
            if isinstance(p, A.UnaryOp) and p.op in ("sizeof", "_Alignof"):
                return True
            p = self.s.parent.get(id(p))
        return False

    # --- 호출 ---
    def calls(self):
        s = self.s
        # newlib의 ctype 매크로는 sizeof(""[인자]) 꼴로 펼쳐진다.
        for n in self.ns("ArrayRef"):
            if isinstance(n.name, A.Constant) and n.name.value == '""':
                r = self.raw(n)
                w = [c for c in CTYPE if c + "(" in r.replace(" ", "")]
                x = s.ex(n.subscript)
                if w and x.v is None and (x.e.cat == "char" or (x.e.cat == "signed" and x.e.rank < 3)):
                    self.add("ctype-argument", n, sorted(w)[-1])
        for n in self.ns("FuncCall"):
            nm = n.name.name if isinstance(n.name, A.ID) else ""
            a = n.args.exprs if n.args is not None else []
            if nm in CTYPE and a:
                x = s.ex(a[0])
                if x.v is None and (x.e.cat == "char" or (x.e.cat == "signed" and x.e.rank < 3)):
                    self.add("ctype-argument", n, nm)
                elif x.v is not None and not (-1 <= x.v < 1 << s.tg.char):
                    self.add("ctype-argument", n, nm)
            if nm in MEM and len(a) >= 2:
                p, q = s.decay(s.ex(_strip(a[0])).t), s.decay(s.ex(_strip(a[1])).t)
                if "FILE" in (p.k == "ptr" and p.to.td, q.k == "ptr" and q.to.td):
                    self.add("file-pointer-deref", n)
                if p.k == q.k == "ptr" and "?" not in (p.to.k, q.to.k):
                    if p.to.k != "void" and q.to.k != "void" and not same(p.to, q.to):
                        self.add("memcpy-type-mismatch", n, "%s, %s" % (p.to.show(), q.to.show()))
                    if nm == "memcmp":
                        for t in (p.to, q.to):
                            while t.k == "arr":
                                t = t.to
                            if t.k in ("struct", "union", "float"):
                                self.add("memcmp-type", n, t.show())
                                break
                            if t.k == "char":
                                self.add("memcmp-type", n, "문자")
                                self.add("memcmp-string", n, "", LIKELY)
                                break
            if nm in ("memset", "memcpy", "memmove", "strncpy", "strncmp", "memcmp") and len(a) >= 3:
                z = a[2]
                if isinstance(z, A.UnaryOp) and z.op == "sizeof" and isinstance(z.expr, A.ID) and \
                        s.ex(z.expr).t.k == "ptr" and any(
                            isinstance(w, A.ID) and w.name == z.expr.name for w in a[:2]):
                    self.add("sizeof-pointer", n, z.expr.name)
            t = s.ex(n.name).t
            t = t.to if t.k == "ptr" else t
            if t.k == "func" and t.params:
                for (_, pt, pn), v in zip(t.params, a):
                    if pt.dim and pt.k == "ptr":
                        x = s.ex(v)
                        if x.t.k == "arr" and x.t.dim and x.t.dim < pt.dim and x.t.name != "literal":
                            self.add("array-arg-size", v, "%d개가 필요한데 %d개다" % (pt.dim, x.t.dim))
                        elif _zero(v) or x.v == 0:
                            self.add("array-arg-size", v, "배열 자리에 NULL을 준다")
                        elif x.t.k == "ptr" and not x.t.dim:
                            self.add("array-arg-size", v, "가리키는 배열의 크기를 알 수 없다", REVIEW)


def _bounded(n, s, bits):
    """마스크나 나머지로 범위를 제한한 시프트 횟수인가."""
    while isinstance(n, A.Cast):
        n = n.expr
    if isinstance(n, A.BinaryOp) and n.op in ("&", "%"):
        v = s.ex(n.right).v if n.op == "%" or s.ex(n.right).v is not None else s.ex(n.left).v
        return v is not None and 0 <= v - (n.op == "%") < bits
    x = s.ex(n)
    return x.e.cat == "unsigned" and 1 << x.e.bits <= bits


def _strip(n):
    while isinstance(n, A.Cast):
        n = n.expr
    return n


def _zero(n):
    if isinstance(n, A.Constant):
        return n.type != "string" and n.value.strip("uUlL") in ("0", "0x0") and "'" not in n.value or \
            n.value in ("0.0", "0.0f", "0.0F")
    if isinstance(n, A.UnaryOp) and n.op == "-":
        return _zero(n.expr)
    return False


def _literal(n):
    if isinstance(n, A.TernaryOp):
        return _literal(n.iftrue) or _literal(n.iffalse)
    return isinstance(n, A.Constant) and n.value.endswith('"')


def _cases(n):
    st = [n.stmt]
    while st:
        x = st.pop()
        if isinstance(x, A.Case):
            yield x
        if x is None or isinstance(x, A.Switch):
            continue
        for _, c in x.children():
            if isinstance(c, (A.Case, A.Default, A.Compound, A.If, A.For, A.While, A.DoWhile, A.Label)):
                st.append(c)


def ids(n):
    st = [n]
    while st:
        x = st.pop()
        if isinstance(x, A.ID):
            yield x
        elif isinstance(x, A.StructRef):
            st.append(x.name)
        elif x is not None:
            st.extend(c for _, c in x.children())


def walk(n):
    st = [n]
    while st:
        x = st.pop()
        if x is None:
            continue
        yield x
        st.extend(c for _, c in x.children())


def mods(n):
    """값이 바뀌는 대상 노드."""
    for x in walk(n):
        if isinstance(x, A.Assignment):
            yield x.lvalue
        elif isinstance(x, A.UnaryOp) and x.op in ("++", "--", "p++", "p--"):
            yield x.expr


def incomplete(t):
    return t.k in ("struct", "union") and t.fields is None


def same(a, b, d=0):
    """수식어를 뺀 호환 여부."""
    if a is b or "?" in (a.k, b.k) or d > 8:
        return True
    if a.k != b.k:
        return False
    if a.k in ("int", "float"):
        return a.rank == b.rank and a.signed == b.signed
    if a.k in ("struct", "union", "enum"):
        if a.node is None or b.node is None:
            return a.name == b.name
        if a.node is b.node:
            return True
        if a.name != b.name and not (a.name.startswith("(") and b.name.startswith("(")):
            return False
        x, y = a.fields or {}, b.fields or {}
        if list(x) != list(y):
            return False
        return a.k == "enum" or all(same(x[i][0], y[i][0], d + 1) and x[i][1] == y[i][1] for i in x)
    if a.k in ("ptr", "arr"):
        if a.k == "arr" and a.dim and b.dim and a.dim != b.dim:
            return False
        return same(a.to, b.to, d + 1)
    if a.k == "func":
        if not same(a.to, b.to, d + 1):
            return False
        if a.params is None or b.params is None:
            return True
        return len(a.params) == len(b.params) and a.var == b.var and \
            all(same(x[1], y[1], d + 1) for x, y in zip(a.params, b.params))
    return True
