"""기호표, 자료형, 상수 값을 계산한다.

기본 자료형 계산 절차는 github/codeql-coding-standards(MIT)의 EssentialTypes.qll을
참고해 Python으로 새로 작성했다. THIRD_PARTY.md를 본다.
"""
from ..pyc import c_ast as A
from .front import UNKNOWN_T, UNKNOWN_V
from .text_rules import int_value

BOOL_NAMES = {"bool", "bool_t", "boolean", "boolean_t", "BOOL", "Bool", "Boolean", "BOOLEAN"}
TRUE_V, FALSE_V = "__cc_true", "__cc_false"
NOQ = frozenset()


class T(object):
    """자료형. k: void bool char int float enum ptr arr struct union func ?"""
    __slots__ = ("k", "bits", "signed", "rank", "name", "q", "to", "params", "dim", "fields",
                 "var", "node", "cplx", "td")

    def __init__(self, k, bits=0, signed=True, rank=0, name="", q=NOQ, to=None):
        self.k, self.bits, self.signed, self.rank = k, bits, signed, rank
        self.name, self.q, self.to = name, q, to
        self.params, self.dim, self.fields = None, None, None
        self.var, self.node, self.cplx, self.td = False, None, False, ""

    def copy(self, **kw):
        n = T(self.k, self.bits, self.signed, self.rank, self.name, self.q, self.to)
        n.params, n.dim, n.fields = self.params, self.dim, self.fields
        n.var, n.node, n.cplx, n.td = self.var, self.node, self.cplx, self.td
        for a in kw:
            setattr(n, a, kw[a])
        return n

    @property
    def cat(self):
        if self.k == "int":
            return "signed" if self.signed else "unsigned"
        return self.k if self.k in ("bool", "char", "float", "enum") else ""

    def show(self):
        if self.td:
            return self.td
        if self.k == "ptr":
            return self.to.show() + " *"
        if self.k == "arr":
            return self.to.show() + "[]"
        if self.k == "int":
            if self.bits == 40:
                return "int40_t" if self.signed else "uint40_t"
            n = {1: "char", 2: "short", 3: "int", 4: "long", 5: "long long"}.get(self.rank, "int")
            return ("signed char" if self.signed and self.rank == 1 else
                    ("" if self.signed else "unsigned ") + n)
        if self.k in ("struct", "union", "enum"):
            return (self.k + " " + self.name).strip()
        if self.k == "float":
            return "double" if self.rank == 7 else {32: "float", 64: "double"}.get(self.bits, "long double")
        return {"func": "함수", "?": "알 수 없음"}.get(self.k, self.k)


UNK = T("?")
VOID = T("void")
CAT_KO = {"bool": "참·거짓", "char": "문자", "signed": "부호 있는 정수", "unsigned": "부호 없는 정수",
          "float": "실수", "enum": "열거형", "": "기타"}


class Sym(object):
    __slots__ = ("name", "kind", "t", "node", "func", "depth", "storage", "loc", "sys", "refs",
                 "isdef", "linkage", "scope", "value", "init", "shadow", "prev")

    def __init__(self, name, kind, t, node, loc):
        self.name, self.kind, self.t, self.node = name, kind, t, node
        self.loc, self.sys = loc[:2], loc[2]
        self.func, self.depth, self.storage = None, 0, []
        self.refs, self.isdef, self.linkage = [], False, ""
        self.scope, self.value, self.init = None, None, None
        self.shadow, self.prev = None, None


class X(object):
    """식 하나의 정보. t: C 표준형, e: 기본 자료형, v: 상수 값, c: 상수식, comp: 복합식"""
    __slots__ = ("t", "e", "v", "c", "comp")

    def __init__(self, t, e=None, v=None, c=False, comp=False):
        self.t, self.e, self.v = t, e or t, v
        self.c, self.comp = c or v is not None, comp


class Func(object):
    __slots__ = ("node", "name", "sym", "params", "locals", "labels", "gotos", "returns", "calls",
                 "nodes", "static", "isr")

    def __init__(self, node):
        self.node, self.name = node, node.decl.name
        self.sym, self.params, self.locals = None, [], []
        self.labels, self.gotos, self.returns, self.calls, self.nodes = {}, [], [], [], []
        self.static = "static" in (node.decl.storage or [])
        self.isr = False


class Sema(object):
    def __init__(self, unit, target):
        self.u, self.tg = unit, target
        self.scopes = [{}]
        self.tags = [{}]
        self.syms, self.funcs = [], []
        self.parent, self.res, self.cache = {}, {}, {}
        self.cur = None
        self.nodes = {}             # 노드 종류 -> [노드] (사용자 코드만)
        self.typedefs, self.taglist = [], []
        tg = target
        self.INT = T("int", tg.int, True, 3)
        self.UINT = T("int", tg.int, False, 3)
        self.CHAR = T("char", tg.char, not tg.char_unsigned, 1)
        self.BOOL = T("bool", tg.char, False, 0)
        self.SIZE = T("int", tg.size, False, 3 if tg.size == tg.int else 4)
        self.ints = [(tg.char, 1), (tg.short, 2), (tg.int, 3), (tg.long, 4), (tg.llong, 5)]
        if unit.ast is not None:
            for e in unit.ast.ext:
                self._top(e)

    # --- 이름 ---
    def look(self, n):
        for s in reversed(self.scopes):
            if n in s:
                return s[n]
        return None

    def declare(self, name, kind, t, node, storage=(), init=None):
        s = Sym(name, kind, t, node, self.u.loc(node))
        s.func, s.depth, s.storage = self.cur, len(self.scopes) - 1, list(storage or [])
        s.scope, s.init = self.scopes[-1], init
        s.prev = self.scopes[-1].get(name) if name else None
        s.shadow = None
        if name:
            for sc in self.scopes[:-1]:
                s.shadow = sc.get(name) or s.shadow
            self.scopes[-1][name] = s
            self.syms.append(s)
        return s

    # --- 자료형 ---
    def base(self, names, node):
        n = [x for x in names if x not in ("const", "volatile", "restrict", "_Atomic")]
        if len(n) == 1 and n[0] not in ("int", "char", "void", "float", "double", "short", "long",
                                        "signed", "unsigned", "_Bool", "_Complex", "__int128"):
            s = self.look(n[0])
            if n[0] == UNKNOWN_T:
                return UNK
            if s and s.kind == "typedef":
                s.refs.append(node)
                self.res[id(node)] = s
                if s.t.k == "?":
                    return UNK
                if n[0] in BOOL_NAMES and s.t.k in ("int", "enum", "char"):
                    return self.BOOL.copy(td=n[0], bits=s.t.bits or self.tg.char)
                return s.t.copy(td=n[0])
            return UNK
        if "_Bool" in n:
            return self.BOOL
        if "void" in n:
            return VOID
        cx = "_Complex" in n
        if "float" in n or "double" in n:
            b = self.tg.float if "float" in n else \
                self.tg.ldouble if "long" in n else self.tg.double
            t = T("float", b, True, 6 + ("double" in n) + ("long" in n))
            t.cplx = cx
            return t
        un = "unsigned" in n
        if "char" in n:
            return T("int", self.tg.char, not un, 1) if un or "signed" in n else self.CHAR
        if "short" in n:
            return T("int", self.tg.short, not un, 2)
        if n.count("long") >= 2:
            return T("int", self.tg.llong, not un, 5)
        if "long" in n:
            return T("int", self.tg.long, not un, 4)
        if "__int128" in n:
            return T("int", self.tg.wide, not un, 5)
        return T("int", self.tg.int, not un, 3)

    def typ(self, n):
        if n is None:
            return UNK
        k = type(n).__name__
        if k in ("Typename", "Decl", "Typedef"):
            t = self.typ(n.type)
            return t
        if k == "TypeDecl":
            t = self.typ(n.type)
            q = frozenset(n.quals or [])
            return t.copy(q=t.q | q) if q - t.q else t
        if k == "IdentifierType":
            return self.base(n.names, n)
        if k == "PtrDecl":
            return T("ptr", self.tg.ptr, False, q=frozenset(n.quals or []), to=self.typ(n.type))
        if k == "ArrayDecl":
            e = self.typ(n.type)
            t = T("arr", to=e)
            if n.dim is not None:
                self._expr(n.dim)
                x = self.ex(n.dim)
                t.dim = x.v
                t.var = x.v is None and not x.c
            t.node = n
            t.bits = (t.dim or 0) * store(e.bits)
            return t
        if k == "FuncDecl":
            t = T("func", to=self.typ(n.type))
            t.node = n
            if n.args is not None:
                ps = []
                for p in n.args.params:
                    if isinstance(p, A.EllipsisParam):
                        t.var = True
                    elif isinstance(p, A.ID):
                        ps.append((p.name, self.INT, p))
                    else:
                        pt = self.typ(p.type)
                        if pt.k == "arr":
                            pt = T("ptr", self.tg.ptr, False, to=pt.to).copy(node=pt.node, dim=pt.dim)
                        elif pt.k == "func":
                            pt = T("ptr", self.tg.ptr, False, to=pt)
                        ps.append((getattr(p, "name", None), pt, p))
                if len(ps) == 1 and ps[0][1].k == "void":
                    ps = []
                t.params = ps
            return t
        if k in ("Struct", "Union"):
            return self._record(n, k.lower())
        if k == "Enum":
            return self._enum(n)
        if k == "Alignas":
            return UNK
        return UNK

    def _tag(self, name):
        for s in reversed(self.tags):
            if name in s:
                return s[name]
        return None

    def _record(self, n, k):
        if id(n) in self.cache:
            return self.cache[id(n)]
        if n.decls is None:
            s = self._tag(n.name)
            if s:
                s.refs.append(n)
                return s.t
            t = T(k, name=n.name)
            s = Sym(n.name, "tag", t, n, self.u.loc(n))
            s.scope = self.tags[-1]
            self.tags[-1][n.name] = s
            return t
        old = self.tags[-1].get(n.name) if n.name else None
        t = old.t if old and old.t.fields is None else T(k, name=n.name or "")
        t.node = n
        s = old if old else Sym(n.name, "tag", t, n, self.u.loc(n))
        if n.name:
            s.node, s.loc, s.sys = n, self.u.loc(n)[:2], self.u.loc(n)[2]
            s.isdef, s.scope, s.func = True, self.tags[-1], self.cur
            self.tags[-1][n.name] = s
            if not old or s not in self.taglist:
                self.taglist.append(s)
        self.cache[id(n)] = t
        f, bits, mx = {}, 0, self.tg.char
        for d in n.decls:
            if not isinstance(d, A.Decl):
                continue
            self._reg(d, n)
            ft = self.typ(d.type)
            w = None
            if d.bitsize is not None:
                self._expr(d.bitsize)
                w = self.ex(d.bitsize).v
            if d.name is None:
                if ft.fields and w is None:
                    f.update(ft.fields)
            else:
                f[d.name] = (ft, w, d)
            a = self.align(ft)
            mx = max(mx, a)
            if k == "union":
                bits = max(bits, store(ft.bits))
            elif w is None:
                bits = (bits + a - 1) // a * a + store(ft.bits)
            else:
                bits += w
        t.fields = f
        t.bits = (bits + mx - 1) // mx * mx
        return t

    def align(self, t):
        if t.k == "arr":
            return self.align(t.to)
        if t.k in ("struct", "union"):
            return max([self.tg.char] + [self.align(x[0]) for x in (t.fields or {}).values()])
        return max(self.tg.char, min(store(t.bits), self.tg.max_align))

    def _enum(self, n):
        if id(n) in self.cache:
            return self.cache[id(n)]
        if n.values is None:
            s = self._tag(n.name)
            if s:
                s.refs.append(n)
                return s.t
            return T("enum", self.tg.int, True, 3, n.name)
        t = T("enum", self.tg.int, True, 3, n.name or "")
        t.node = n
        self.cache[id(n)] = t
        if n.name:
            s = Sym(n.name, "tag", t, n, self.u.loc(n))
            s.isdef, s.scope, s.func = True, self.tags[-1], self.cur
            self.tags[-1][n.name] = s
            self.taglist.append(s)
        v = -1
        t.fields = {}
        for e in n.values.enumerators:
            self._reg(e, n)
            if e.value is not None:
                self._expr(e.value)
                v = self.ex(e.value).v
            elif v is not None:
                v += 1
            c = self.declare(e.name, "enumc", t, e)
            c.value = v
            t.fields[e.name] = (t, None, e)
        return t

    # --- 순회 ---
    def _reg(self, n, parent):
        self.parent[id(n)] = parent
        if not self.u.loc(n)[2]:
            self.nodes.setdefault(type(n).__name__, []).append(n)
            if self.cur is not None:
                self.cur.nodes.append(n)

    def _top(self, n):
        self._reg(n, None)
        if isinstance(n, A.FuncDef):
            self._func(n)
        elif isinstance(n, (A.Decl, A.Typedef)):
            self._decl(n)

    def _decl(self, d):
        if isinstance(d, A.Typedef):
            s = self.declare(d.name, "typedef", UNK, d, d.storage)
            t = self.typ(d.type)
            s.t = t
            if t.k == "enum" and not t.name:
                t.name = d.name
            self.typedefs.append(s)
            return
        t = self.typ(d.type)
        for al in getattr(d, "align", None) or []:
            if isinstance(al, A.Alignas) and not isinstance(al.alignment, A.Typename):
                self._reg(al.alignment, d)
                self._expr(al.alignment)
        if d.name is None:
            return
        if t.k == "enum" and not t.name:
            t.name = "(%s)" % d.name
        st = d.storage or []
        kind = "func" if t.k == "func" else "var"
        prev = self.look(d.name)
        s = self.declare(d.name, kind, t, d, st, d.init)
        if len(self.scopes) == 1:
            s.linkage = "int" if "static" in st or (
                prev and prev.linkage == "int" and (kind == "func" or "extern" in st)) else "ext"
            s.isdef = kind == "var" and ("extern" not in st or d.init is not None)
        elif "extern" in st or kind == "func":
            s.linkage = prev.linkage if prev and prev.linkage else "ext"
        else:
            s.isdef = True
            if self.cur is not None:
                self.cur.locals.append(s)
        if d.init is not None:
            self._reg(d.init, d)
            self._init(d.init, t)
            if t.k == "arr" and t.dim is None:
                if isinstance(d.init, A.InitList):
                    t.dim = len(d.init.exprs)
                    t.bits = t.dim * store(t.to.bits)

    def _init(self, n, t):
        if isinstance(n, A.InitList):
            fs = [x[0] for x in (t.fields or {}).values()] if t.k in ("struct", "union") else None
            i = 0
            for e in n.exprs:
                self._reg(e, n)
                et = t.to if t.k == "arr" else fs[i] if fs and i < len(fs) else UNK
                v = e
                if isinstance(e, A.NamedInitializer):
                    for nm in e.name:
                        if isinstance(nm, A.ID) and et is not None:
                            f = (t.fields or {}).get(nm.name)
                            if f:
                                et = f[0]
                                i = list(t.fields).index(nm.name)
                        elif not isinstance(nm, A.ID):
                            self._reg(nm, e)
                            self._expr(nm)
                    v = e.expr
                    self._reg(v, e)
                self._init(v, et)
                i += 1
            self.cache[("init", id(n))] = t
        else:
            self._expr(n)
            self.cache[("init", id(n))] = t

    def _func(self, n):
        t = self.typ(n.decl.type)
        prev = self.look(n.decl.name)
        st = n.decl.storage or []
        s = self.declare(n.decl.name, "func", t, n.decl, st)
        self.parent[id(n.decl)] = n
        s.isdef = True
        s.linkage = "int" if "static" in st or (prev and prev.linkage == "int") else "ext"
        f = Func(n)
        f.sym = s
        a = self.u.attrs.get(f.name, ())
        f.isr = "interrupt" in a
        user = not self.u.loc(n)[2]
        if user:
            self.funcs.append(f)
        old, self.cur = self.cur, f
        self.scopes.append({})
        self.tags.append({})
        for nm, pt, pn in t.params or []:
            if nm:
                for kd in n.param_decls or []:
                    if kd.name == nm:
                        pt = self.typ(kd.type)
                p = self.declare(nm, "param", pt, pn)
                p.isdef = True
                f.params.append(p)
        self._reg(n.body, n)
        for x in n.body.block_items or []:
            self._reg(x, n.body)
            self._stmt(x)
        self.scopes.pop()
        self.tags.pop()
        self.cur = old

    def _stmt(self, n):
        k = type(n).__name__
        if k in ("Decl", "Typedef"):
            self._decl(n)
        elif k == "DeclList":
            for d in n.decls:
                self._reg(d, n)
                self._decl(d)
        elif k == "Compound":
            self.scopes.append({})
            self.tags.append({})
            for x in n.block_items or []:
                self._reg(x, n)
                self._stmt(x)
            self.scopes.pop()
            self.tags.pop()
        elif k == "For":
            self.scopes.append({})
            self.tags.append({})
            for x in (n.init, n.cond, n.next, n.stmt):
                if x is not None:
                    self._reg(x, n)
                    self._stmt(x)
            self.scopes.pop()
            self.tags.pop()
        elif k in ("If", "While", "DoWhile", "Switch", "Case", "Default", "Label", "Return", "Goto",
                   "Break", "Continue", "EmptyStatement", "Pragma", "StaticAssert"):
            if k == "Label":
                self.cur.labels[n.name] = n
            elif k == "Goto":
                self.cur.gotos.append(n)
            elif k == "Return":
                self.cur.returns.append(n)
            for _, c in n.children():
                self._reg(c, n)
                self._stmt(c)
        else:
            self._expr(n)

    def _expr(self, n):
        k = type(n).__name__
        if k == "ID":
            s = self.look(n.name)
            if s:
                s.refs.append(n)
                self.res[id(n)] = s
            return
        if k == "StructRef":
            self._reg(n.name, n)
            self._expr(n.name)
            return
        if k in ("Typename", "TypeDecl", "PtrDecl", "ArrayDecl", "FuncDecl"):
            self.cache[("t", id(n))] = self.typ(n)
            return
        if k == "Cast":
            self.cache[("t", id(n.to_type))] = self.typ(n.to_type)
            self._reg(n.expr, n)
            self._expr(n.expr)
            return
        if k == "CompoundLiteral":
            t = self.typ(n.type)
            self.cache[("t", id(n.type))] = t
            self._reg(n.init, n)
            self._init(n.init, t)
            return
        if k == "FuncCall":
            self._reg(n.name, n)
            self._expr(n.name)
            if n.args is not None:
                self._reg(n.args, n)
                for a in n.args.exprs:
                    self._reg(a, n)
                    self._expr(a)
            if self.cur is not None:
                self.cur.calls.append(n)
            return
        if k == "InitList":
            self._init(n, UNK)
            return
        for _, c in n.children():
            self._reg(c, n)
            self._expr(c)

    # --- 식의 자료형과 값 ---
    def ex(self, n):
        i = id(n)
        x = self.cache.get(("x", i))
        if x is None:
            try:
                x = self._ex(n)
            except RecursionError:
                x = X(UNK)
            self.cache[("x", i)] = x
        return x

    def fit(self, v, signed):
        """값을 담을 수 있는 가장 작은 정수형."""
        for b, r in self.ints:
            lo, hi = (-(1 << (b - 1)), (1 << (b - 1)) - 1) if signed else (0, (1 << b) - 1)
            if lo <= v <= hi:
                return T("int", b, signed, r)
        return T("int", self.tg.llong, signed, 5)

    def wrap(self, v, t):
        if v is None or t.k not in ("int", "char", "bool", "enum") or not t.bits:
            return v
        if t.k == "bool":
            return int(bool(v))
        v &= (1 << t.bits) - 1
        if t.signed and v >> (t.bits - 1):
            v -= 1 << t.bits
        return v

    def promote(self, t):
        if t.k in ("bool", "char", "enum") or (t.k == "int" and t.rank < 3):
            if not t.signed and t.bits >= self.tg.int and t.k != "bool":
                return self.UINT
            return self.INT
        return t

    def usual(self, a, b):
        if a.k == "?" or b.k == "?":
            return UNK
        if a.k == "float" or b.k == "float":
            if a.k == b.k:
                return a if a.rank >= b.rank else b
            return a if a.k == "float" else b
        a, b = self.promote(a), self.promote(b)
        if a.k != "int" or b.k != "int":
            return UNK
        if a.signed == b.signed:
            return a if a.rank >= b.rank else b
        u, s = (a, b) if not a.signed else (b, a)
        if u.rank >= s.rank:
            return u
        if s.bits > u.bits:
            return s
        return s.copy(signed=False)

    def decay(self, t):
        if t.k == "arr":
            return T("ptr", self.tg.ptr, False, to=t.to)
        if t.k == "func":
            return T("ptr", self.tg.ptr, False, to=t)
        return t

    def member(self, n):
        """StructRef의 (자료형, 비트 폭) 또는 None."""
        t = self.ex(n.name).t
        if n.type == "->" and t.k in ("ptr", "arr"):
            t = t.to
        f = (t.fields or {}).get(n.field.name)
        if not f:
            return None
        ft = f[0]
        q = t.q & {"const", "volatile"}
        return (ft.copy(q=ft.q | q) if q - ft.q else ft), f[1]

    def _ex(self, n):
        k = type(n).__name__
        if k == "Constant":
            return self._const(n)
        if k == "ID":
            if n.name == TRUE_V or n.name == FALSE_V:
                return X(self.INT, self.BOOL, int(n.name == TRUE_V))
            s = self.res.get(id(n))
            if not s or n.name == UNKNOWN_V:
                return X(UNK)
            if s.kind == "enumc":
                e = s.t if s.t.name else (self.fit(s.value, True) if s.value is not None else self.INT)
                return X(self.INT, e, s.value, True)
            return X(s.t)
        if k == "StructRef":
            m = self.member(n)
            if not m:
                return X(UNK)
            t, w = m
            if w and t.k == "int":
                b = [(x, r) for x, r in self.ints if x >= w][:1] or [(t.bits, t.rank)]
                return X(t, T("int", b[0][0], t.signed, b[0][1]))
            return X(t)
        if k == "ArrayRef":
            t = self.ex(n.name).t
            if t.k not in ("ptr", "arr"):
                t = self.ex(n.subscript).t
            return X(t.to if t.k in ("ptr", "arr") else UNK)
        if k == "FuncCall":
            t = self.ex(n.name).t
            if t.k == "ptr":
                t = t.to
            return X(t.to if t.k == "func" else UNK)
        if k == "Cast":
            t = self.cache.get(("t", id(n.to_type)), UNK)
            x = self.ex(n.expr)
            v = self.wrap(x.v, t) if t.k in ("int", "char", "bool", "enum") else \
                (x.v if t.k == "ptr" else None)
            return X(t, t, v, x.c)
        if k == "CompoundLiteral":
            return X(self.cache.get(("t", id(n.type)), UNK))
        if k == "Assignment":
            return X(self.ex(n.lvalue).t)
        if k == "ExprList":
            return self.ex(n.exprs[-1]) if n.exprs else X(UNK)
        if k == "TernaryOp":
            return self._tern(n)
        if k == "UnaryOp":
            return self._unary(n)
        if k == "BinaryOp":
            return self._binary(n)
        if k in ("InitList", "NamedInitializer"):
            return X(UNK)
        if k in ("Typename", "TypeDecl"):
            return X(self.cache.get(("t", id(n)), UNK))
        return X(UNK)

    def _const(self, n):
        if n.type == "string" or n.value.endswith('"'):
            t = T("arr", to=self.CHAR)
            t.dim = max(1, len(n.value) - 1)
            t.name = "literal"
            return X(t, c=True)
        if "char" == n.type or n.value.endswith("'"):
            return X(self.INT, self.CHAR if n.value[0] == "'" else self.UINT, _char(n.value))
        if n.type in ("float", "double", "long double") or not int_value(n.value):
            s = n.value.lower()
            hx = s.startswith("0x")
            b = (self.tg.float, 6) if s.endswith("f") and not hx else \
                (self.tg.ldouble, 8) if s.endswith("l") else (self.tg.double, 7)
            return X(T("float", b[0], True, b[1]), c=True)
        v, base, suf = int_value(n.value)
        rs = [x for x in self.ints if x[1] >= 3 + suf.count("l")]
        for b, r in rs:
            if "u" not in suf and v < 1 << (b - 1):
                t = T("int", b, True, r)
                break
            if ("u" in suf or base != 10) and v < 1 << b:
                t = T("int", b, False, r)
                break
        else:
            t = T("int", self.tg.llong, "u" not in suf, 5)
        e = self.fit(v, t.signed) if t.rank == 3 else t
        return X(t, e, v)

    def _tern(self, n):
        a, b = self.ex(n.iftrue), self.ex(n.iffalse)
        c = self.ex(n.cond)
        v = None
        if c.v is not None:
            v = a.v if c.v else b.v
        at, bt = self.decay(a.t), self.decay(b.t)
        t = at if at.k == bt.k and at.k in ("ptr", "struct", "union", "void") else \
            at if at.k == "ptr" else bt if bt.k == "ptr" else self.usual(at, bt)
        e = t
        if a.e.cat and a.e.cat == b.e.cat:
            if a.e.cat in ("signed", "unsigned"):
                e = a.e if a.e.bits > b.e.bits else b.e
            elif a.e.cat == "enum":
                e = a.e if a.e.name == b.e.name else t
            elif a.e.cat != "float":
                e = a.e
        cst = a.c and b.c and c.c
        return X(t, e, v if cst else None, cst, (a.comp or b.comp) and not cst)

    def _unary(self, n):
        o = n.op
        if o in ("sizeof", "_Alignof"):
            t = self.cache.get(("t", id(n.expr))) or self.ex(n.expr).t
            v = store(t.bits) // self.tg.char if t.bits and t.k not in ("?", "func") else None
            if o == "_Alignof":
                v = self.align(t) // self.tg.char
            return X(self.SIZE, self.SIZE, v, not t.var)
        x = self.ex(n.expr)
        if o == "&":
            return X(T("ptr", self.tg.ptr, False, to=x.t), c=False)
        if o == "*":
            t = x.t
            if t.k == "func":
                return X(t)
            return X(t.to if t.k in ("ptr", "arr") else UNK)
        if o == "!":
            return X(self.INT, self.BOOL, None if x.v is None else int(not x.v), x.c)
        if o in ("++", "--", "p++", "p--"):
            return X(x.t, x.e)
        if x.t.k == "?":
            return X(UNK)
        t = self.promote(x.t)
        if o == "+":
            return X(t, x.e if x.e.k == "int" else t, x.v, x.c)
        if o == "-":
            v = None if x.v is None else self.wrap(-x.v, t)
            e = (self.fit(v, True) if v is not None else x.e) if x.e.cat == "signed" else t
            return X(t, e, v, x.c)
        if o == "~":
            v = None if x.v is None else self.wrap(~x.v, t)
            e = t
            if x.e.cat == "unsigned":
                e = self.fit(v, False) if v is not None and v >= 0 else x.e
            return X(t, e, v, x.c, not x.c)
        return X(UNK)

    def _binary(self, n):
        o = n.op
        a, b = self.ex(n.left), self.ex(n.right)
        c = a.c and b.c
        if o in ("&&", "||", "==", "!=", "<", ">", "<=", ">="):
            v = None
            if a.v is not None and b.v is not None:
                ct = self.usual(a.t, b.t)
                p, q = (a.v, b.v) if o in ("&&", "||") or ct.k != "int" else \
                    (self.wrap(a.v, ct), self.wrap(b.v, ct))
                v = int({"&&": p and q, "||": p or q, "==": p == q, "!=": p != q, "<": p < q,
                         ">": p > q, "<=": p <= q, ">=": p >= q}[o] and 1 or 0)
            return X(self.INT, self.BOOL, v, c)
        at, bt = self.decay(a.t), self.decay(b.t)
        if at.k == "ptr" or bt.k == "ptr":
            if o == "-" and at.k == bt.k:
                return X(self.INT if self.tg.ptr == self.tg.int else T("int", self.tg.ptr, True, 4))
            return X(at if at.k == "ptr" else bt)
        if at.k == "?" or bt.k == "?":
            return X(UNK)
        t = self.promote(at) if o in ("<<", ">>") else self.usual(at, bt)
        v = None
        if a.v is not None and b.v is not None and t.k == "int":
            p, q = (a.v, b.v) if o in ("<<", ">>") else (self.wrap(a.v, t), self.wrap(b.v, t))
            try:
                v = {"+": lambda: p + q, "-": lambda: p - q, "*": lambda: p * q,
                     "/": lambda: abs(p) // abs(q) * (1 if (p < 0) == (q < 0) else -1),
                     "%": lambda: abs(p) % abs(q) * (1 if p >= 0 else -1),
                     "&": lambda: p & q, "|": lambda: p | q, "^": lambda: p ^ q,
                     "<<": lambda: p << q if 0 <= q < 128 else None,
                     ">>": lambda: p >> q if 0 <= q < 128 else None}[o]()
            except (ZeroDivisionError, KeyError):
                v = None
            v = self.wrap(v, t)
        ac, bc = a.e.cat, b.e.cat
        e = t
        if o in ("<<", ">>"):
            if ac == "unsigned":
                e = self.fit(v, False) if v is not None and v >= 0 else a.e
        elif o in "+-" and ac == "char" and bc in ("signed", "unsigned") and b.e.bits <= self.tg.int:
            e = self.CHAR
        elif o == "+" and bc == "char" and ac in ("signed", "unsigned") and a.e.bits <= self.tg.int:
            e = self.CHAR
        elif ac == bc and ac in ("signed", "unsigned"):
            if v is not None:
                e = self.fit(v, ac == "signed")
            else:
                e = a.e if a.e.bits > b.e.bits else b.e
        return X(t, e, v, c, not c)


def store(bits):
    """메모리에서 차지하는 크기. 40비트 정수는 64비트를 쓴다."""
    return 64 if bits == 40 else bits


def _char(s):
    b = s[s.index("'") + 1:-1]
    if len(b) == 1:
        return ord(b)
    if b.startswith("\\"):
        m = {"n": 10, "t": 9, "r": 13, "0": 0, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92,
             "'": 39, '"': 34, "?": 63}
        try:
            if b[1] == "x":
                return int(b[2:], 16)
            if b[1] in "01234567":
                return int(b[1:], 8)
        except ValueError:
            return None
        return m.get(b[1:])
    return None
