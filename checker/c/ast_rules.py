"""구문 트리로 판정하는 점검(파일 하나)."""
import re

from ..common import LIKELY, REVIEW, SURE, Finding
from ..pyc import c_ast as A
from .sema import CAT_KO  # noqa: F401
from .text_rules import is_header
from .type_rules import incomplete, mods, walk

LOOPS = (A.For, A.While, A.DoWhile)
JUMPS = (A.Return, A.Break, A.Continue, A.Goto)
BANNED = {}
for _id, _names in {
    "heap-used": "malloc calloc realloc free aligned_alloc",
    "heap-used-any": "malloc calloc realloc free aligned_alloc pvPortMalloc vPortFree strdup strndup "
                     "alloca",
    "atoi-used": "atof atoi atol atoll",
    "exit-used": "abort exit _Exit quick_exit getenv",
    "bsearch-qsort-used": "bsearch qsort",
    "system-used": "system popen",
    "rand-used": "rand srand",
    "stdio-used": "printf fprintf sprintf snprintf scanf fscanf sscanf vprintf vfprintf vsprintf "
                  "vsnprintf vscanf vfscanf vsscanf puts putchar putc fputs fputc gets fgets getchar "
                  "getc fgetc ungetc fopen fclose freopen fflush fread fwrite fseek ftell rewind "
                  "fgetpos fsetpos feof ferror clearerr perror remove rename tmpfile tmpnam setbuf "
                  "setvbuf fwide fwprintf fwscanf wprintf wscanf fgetwc fgetws fputwc fputws getwc "
                  "getwchar putwc putwchar ungetwc vfwprintf vfwscanf vwprintf vwscanf",
    "time-used": "clock time difftime mktime ctime asctime gmtime localtime strftime wcsftime "
                 "timespec_get",
    "signal-used": "signal raise", "setjmp-used": "setjmp longjmp _setjmp",
    "fenv-exception-used": "feclearexcept fegetexceptflag feraiseexcept fesetexceptflag "
                           "fetestexcept fesetenv feupdateenv fesetround",
    "unsafe-string-function": "gets strcpy strcat sprintf vsprintf stpcpy wcscpy wcscat",
    "obsolescent-feature": "gets ungetc realloc",
}.items():
    for _n in _names.split():
        BANNED.setdefault(_n, []).append(_id)
FORMAT = {"printf": 0, "fprintf": 1, "sprintf": 1, "snprintf": 2, "scanf": 0, "fscanf": 1, "sscanf": 1,
          "vprintf": 0, "vfprintf": 1, "vsprintf": 1, "vsnprintf": 2, "syslog": 1}
STDLIB = set("abs labs malloc free calloc realloc memcpy memmove memset memcmp strlen strcpy strncpy "
             "strcat strncat strcmp strncmp strchr strrchr strstr strtok printf sprintf snprintf puts "
             "putchar getchar exit abort atoi atol atof strtol strtoul strtod rand srand qsort bsearch "
             "time clock sin cos tan sqrt pow exp log floor ceil fabs fmod errno isalpha isdigit "
             "isspace toupper tolower signal raise setjmp longjmp fopen fclose fread fwrite div ldiv "
             "remove rename system getenv index".split())
ERRNO_FN = set("ftell fgetpos fsetpos fgetwc fputwc strtoimax strtoumax strtol strtoul strtoll "
               "strtoull strtof strtod strtold wcstoimax wcstoumax wcstol wcstoul wcstoll wcstoull "
               "wcstof wcstod wcstold wcrtomb wcsrtombs mbrtowc".split())
ERR_FN = set("fopen freopen tmpfile malloc calloc realloc aligned_alloc pvPortMalloc strtol strtoul "
             "strtoll strtoull fgets fread fwrite fseek ftell fclose fflush fputs snprintf scanf sscanf "
             "fscanf setlocale getenv signal mtx_init mtx_lock thrd_create cnd_init tss_create "
             "xQueueCreate xSemaphoreCreateBinary xSemaphoreCreateMutex xTaskCreate xTimerCreate "
             "xQueueGenericCreate xQueueCreateMutex xEventGroupCreate osThreadNew osMutexNew "
             "osSemaphoreNew osMessageQueueNew".split())
THREAD_T = {"thrd_t", "mtx_t", "cnd_t", "tss_t"}


class AstRules(object):
    def __init__(self, sm, out, macros=None):
        """macros: 이름의 앞 63자 -> [(이름, 파일, 줄)]"""
        self.s, self.out, self.macros = sm, out, macros or {}
        self.done, self.pure, self.asmf = set(), {}, {}

    def add(self, id, n, msg="", conf=SURE):
        f, l, sy = self.s.u.loc(n)
        if sy or not l:
            return
        k = (id, f, l, msg)
        if k not in self.done:
            self.done.add(k)
            self.out.append(Finding(id, f, l, msg, conf))

    def ns(self, *k):
        for x in k:
            for n in self.s.nodes.get(x, ()):
                yield n

    def up(self, n):
        return self.s.parent.get(id(n))

    def run(self):
        for f in self.s.funcs:
            self.func(f)
        self.statements()
        self.switches()
        self.effects()
        self.names()
        self.decls()
        self.inits()
        self.calls()

    # --- 부작용 ---
    def effect(self, n, calls=True):
        """'sure'(대입·증감·volatile), 'maybe'(모르는 함수 호출), None"""
        r = None
        for x in walk(n):
            if isinstance(x, A.Assignment) or \
                    (isinstance(x, A.UnaryOp) and x.op in ("++", "--", "p++", "p--")):
                return "sure"
            if isinstance(x, A.ID):
                y = self.s.res.get(id(x))
                t = y.t if y is not None else None
                while t is not None and t.k == "arr":
                    t = t.to
                if t is not None and y.kind in ("var", "param") and "volatile" in t.q:
                    return "sure"
            if calls and isinstance(x, A.FuncCall):
                p = self.is_pure(x)
                if p is False:
                    return "sure"
                if p is None:
                    r = "maybe"
        return r

    def is_pure(self, call):
        """True 부작용 없음, False 있음, None 모름"""
        nm = call.name.name if isinstance(call.name, A.ID) else None
        if nm in ("strlen", "strcmp", "strncmp", "memcmp", "abs", "labs", "fabs", "sqrt", "isdigit",
                  "isalpha", "strchr", "strstr"):
            return True
        for f in self.s.funcs:
            if f.name == nm:
                if nm not in self.pure:
                    self.pure[nm] = True
                    self.pure[nm] = self._pure(f)
                return self.pure[nm]
        return None

    def _pure(self, f):
        if f.name in self.s.u.asm_funcs or self.asm_lines(f):
            return False
        loc = {id(y) for y in f.locals + f.params}
        for m in (m for x in [f.node.body] for m in mods(x)):
            if isinstance(m, A.ID):
                y = self.s.res.get(id(m))
                if y is not None and id(y) in loc and "static" not in y.storage:
                    continue
            return False
        res = True
        for x in walk(f.node.body):
            if isinstance(x, A.ID):
                y = self.s.res.get(id(x))
                if y is not None and "volatile" in y.t.q:
                    return False
            if isinstance(x, A.FuncCall):
                p = self.is_pure(x)
                if p is False:
                    return False
                if p is None:
                    res = None
        return res

    # --- 함수 단위 ---
    def func(self, f):
        s = self.s
        body = f.node.body
        items = body.block_items or []
        if f.name in s.u.asm_funcs:
            return
        self.block(body, f)
        ps = {id(p) for p in f.params}
        for p in f.params:
            asm = p.name in (self.asm_in(f) or ())
            if not p.refs and p.name and (not asm or self.crowded(f)):
                self.add("unused-parameter", p.node, p.name + (
                    ": 같은 줄의 어셈블리에서 쓰는지 확인한다" if asm else
                    ": unused 속성은 컴파일러 경고만 끈다" if "unused" in s.u.attrs.get(p.name, ()) else ""),
                    LIKELY if asm else SURE)
        for m in mods(body):
            y = s.res.get(id(m)) if isinstance(m, A.ID) else None
            if y is not None and id(y) in ps:
                self.add("parameter-modified", m, y.name)
        for y in f.locals:
            asm = y.name in (self.asm_in(f) or ())
            if y.sys or (asm and not self.crowded(f)):
                continue
            if not y.refs:
                self.add("unused-object", y.node, y.name, LIKELY if asm else SURE)
        used = {g.name for g in f.gotos} | s.u.label_addr
        for nm, l in f.labels.items():
            if nm not in used:
                self.add("unused-label", l, nm)
        order = {}
        for i, x in enumerate(_order(body)):
            order[id(x)] = i
        for g in f.gotos:
            self.add("goto-used", g, g.name)
            l = f.labels.get(g.name)
            if l is None:
                continue
            if order.get(id(l), 0) < order.get(id(g), 0):
                self.add("goto-backward", g, g.name)
            lp = self.blk(l)
            a = self.blk(g)
            chain = []
            while a is not None:
                chain.append(id(a))
                a = self.blk(a)
            if lp is not None and id(lp) not in chain:
                self.add("goto-into-block", g, g.name)
        if f.returns:
            last = items[-1] if items else None
            for r in f.returns:
                if r is not last:
                    self.add("multiple-return", r)
        nr = "_Noreturn" in (f.node.decl.funcspec or []) or "noreturn" in s.u.attrs.get(f.name, ())
        if nr:
            for r in f.returns:
                self.add("noreturn-returns", r)
            if not f.returns and _falls(body, s):
                self.add("noreturn-returns", f.node, "끝까지 실행되면 돌아온다", LIKELY)
            if f.sym.t.to.k != "void":
                self.add("noreturn-nonvoid", f.node, f.name)
        elif f.sym.t.to.k == "void" and not f.returns and items and f.name != "main" and not f.isr and \
                not _falls(body, s):
            self.add("could-be-noreturn", f.node, f.name, LIKELY)
        self.asm_mix(f)
        self.unions(f)
        self.unchecked(f)
        self.const_params(f)
        self.errno(body)

    def unions(self, f):
        """한 블록 안에서 마지막에 쓴 멤버와 다른 공용체 멤버를 읽는 곳."""
        s = self.s
        for b in [f.node.body] + [x for x in f.nodes if isinstance(x, A.Compound)]:
            last = {}
            for st in b.block_items or []:
                refs = [x for x in walk(st) if isinstance(x, A.StructRef) and isinstance(x.name, A.ID)]
                wr = []
                for x in refs:
                    t = s.ex(x.name).t
                    t = t.to if x.type == "->" and t.k == "ptr" else t
                    y = s.res.get(id(x.name))
                    if t.k != "union" or y is None:
                        continue
                    p, c = self.up(x), x
                    while isinstance(p, (A.ArrayRef, A.StructRef)) and p.name is c:
                        c, p = p, self.up(p)
                    if isinstance(p, A.Assignment) and p.lvalue is c:
                        wr.append((id(y), x.field.name))
                    elif isinstance(p, A.UnaryOp) and p.op == "&":
                        last.pop(id(y), None)
                    elif id(y) in last and last[id(y)] != x.field.name:
                        self.add("union-unset-member", x, "%s에 쓰고 %s를 읽는다" % (
                            last[id(y)], x.field.name), LIKELY)
                if isinstance(st, (A.If, A.Switch) + LOOPS) and wr:
                    for k, _ in wr:
                        last.pop(k, None)
                else:
                    last.update(wr)

    def unchecked(self, f):
        """오류를 알리는 함수의 결과를 확인하기 전에 쓰는 곳."""
        s = self.s
        order = {id(x): i for i, x in enumerate(_order(f.node.body))}
        for c in f.calls:
            nm = c.name.name if isinstance(c.name, A.ID) else ""
            if nm not in ERR_FN and not nm.startswith("HAL_"):
                continue
            p = self.up(c)
            while isinstance(p, A.Cast):
                p = self.up(p)
            y = None
            if isinstance(p, A.Decl):
                y = next((z for z in f.locals if z.node is p), None)
            elif isinstance(p, A.Assignment) and isinstance(p.lvalue, A.ID):
                y = s.res.get(id(p.lvalue))
            if y is None or y.t.k == "void":
                continue
            at = order.get(id(c), 0)
            later = sorted((order[id(r)], r) for r in y.refs if order.get(id(r), 0) > at
                           ) if len({order.get(id(r)) for r in y.refs}) == len(y.refs) else []
            if not later:
                if not any(order.get(id(r), 0) > at for r in y.refs):
                    self.add("error-return-unchecked", c, "%s의 결과를 확인하지 않는다" % nm, LIKELY)
                continue
            q = self.up(later[0][1])
            while isinstance(q, (A.Cast, A.UnaryOp, A.BinaryOp)) and not (
                    isinstance(q, A.UnaryOp) and q.op == "*"):
                if isinstance(q, A.BinaryOp) and q.op in ("==", "!=", "<", ">", "<=", ">=", "&&", "||") or \
                        isinstance(q, A.UnaryOp) and q.op == "!":
                    break
                q = self.up(q)
            if not isinstance(q, (A.BinaryOp, A.UnaryOp, A.If, A.While, A.TernaryOp, A.Return, A.Switch,
                                  A.For, A.DoWhile)) or (isinstance(q, A.UnaryOp) and q.op == "*"):
                self.add("error-return-unchecked", c, "%s의 결과를 확인하기 전에 쓴다" % nm, LIKELY)

    def blk(self, n):
        """가장 가까운 바깥 블록. switch의 절도 블록으로 본다."""
        p = self.up(n)
        while p is not None and not isinstance(p, (A.Compound, A.Case, A.Default)):
            p = self.up(p)
        return p

    def asm_lines(self, f):
        """함수 안의 어셈블리 줄."""
        a, b = self.s.u.loc(f.node)[1], 0
        fl = self.s.u.loc(f.node)[0]
        for n in f.nodes:
            x = self.s.u.loc(n)
            if x[0] == fl:
                b = max(b, x[1])
        return {l for g, l, w in self.s.u.ext if w == "asm" and g == fl and a <= l <= max(a, b) + 1}

    def asm_mix(self, f):
        fl, a = self.s.u.loc(f.node)[:2]
        ls = self.asm_lines(f)
        st = [x for x in (f.node.body.block_items or []) if not isinstance(x, A.Return)]
        if ls and len(st) > len(ls):
            for l in sorted(ls):
                self.out.append(Finding("inline-asm-mixed", fl, l, "", SURE))

    def const_params(self, f):
        s = self.s
        for p in f.params + [y for y in f.locals if y.t.k == "ptr"]:
            t = p.t
            if t.k != "ptr" or t.to is None or "const" in t.to.q or t.to.k in ("func", "?") or p.sys:
                continue
            if t.to.k == "void" and p.kind != "param":
                continue
            if not p.name or (not p.refs and p.kind != "param"):
                continue
            if all(self.readonly(r, 0) for r in p.refs if not (
                    isinstance(self.up(r), A.Cast) and s.ex(self.up(r)).t.k == "void")):
                if self.asm_in(f) is not None:    # 어셈블리가 내용을 바꾸는지는 알 수 없다
                    self.add("pointer-could-be-const", p.node, p.name + ": 어셈블리에서 내용을 바꾸는지 확인한다", REVIEW)
                else:
                    self.add("pointer-could-be-const", p.node, p.name, SURE if p.kind == "param" else LIKELY)

    def asm_in(self, f):
        """이 함수 안의 어셈블리에서 쓴 이름. 어셈블리가 없으면 None"""
        u = self.s.u
        if not u.asm_at:
            return None
        if id(f) not in self.asmf:
            p, a, b = self.span(f)
            w = [x[2] for x in u.asm_at if x[0] == p and a <= x[1] <= b]
            self.asmf[id(f)] = set().union(*w) if w else None
        return self.asmf[id(f)]

    def span(self, f):
        a = self.s.u.loc(f.node)
        return a[0], a[1], max([a[1]] + [x[1] for x in (self.s.u.loc(n) for n in f.nodes) if x[0] == a[0] and not x[2]])

    def crowded(self, f):
        """다른 함수와 같은 줄에 있어 어셈블리가 어느 함수의 것인지 알 수 없는가."""
        p, a, b = self.span(f)
        return any(g is not f and q == p and a <= d and c <= b for g in self.s.funcs for q, c, d in [self.span(g)])

    def readonly(self, n, d):
        """이 참조로 가리키는 내용이 바뀌지 않는가."""
        s = self.s
        p = self.up(n)
        if p is None or d > 12:
            return False
        if isinstance(p, A.ArrayRef):
            if p.subscript is n:
                return True
            return self.rvalue(p)
        if isinstance(p, A.StructRef):
            return self.rvalue(p)
        if isinstance(p, A.UnaryOp):
            if p.op == "*":
                return self.rvalue(p)
            if p.op in ("++", "--", "p++", "p--"):
                return self.readonly(p, d + 1) if not self.stmt(p) else True
            return p.op in ("!", "sizeof")
        if isinstance(p, A.BinaryOp):
            if p.op in ("+", "-") and s.ex(p).t.k == "ptr":
                return self.readonly(p, d + 1)
            return True
        if isinstance(p, A.Assignment):
            if p.lvalue is n:
                return True
            t = s.ex(p.lvalue).t
            return t.k == "ptr" and "const" in t.to.q
        if isinstance(p, A.Decl):
            t = s.cache.get(("init", id(n)))
            return t is not None and t.k == "ptr" and "const" in t.to.q
        if isinstance(p, A.ExprList) and isinstance(self.up(p), A.FuncCall):
            c = self.up(p)
            t = s.ex(c.name).t
            t = t.to if t.k == "ptr" else t
            i = [id(x) for x in p.exprs].index(id(n))
            if t.k == "func" and t.params and i < len(t.params):
                q = t.params[i][1]
                return q.k == "ptr" and "const" in q.to.q
            return False
        if isinstance(p, (A.If, A.While, A.DoWhile, A.For, A.Compound)):
            return True
        if isinstance(p, A.Cast):
            t = s.ex(p).t
            return t.k in ("void", "int", "bool") or (t.k == "ptr" and "const" in t.to.q)
        if isinstance(p, A.TernaryOp):
            return p.cond is n
        return False

    def rvalue(self, n):
        """n(대상 객체)이 읽히기만 하는가."""
        p = self.up(n)
        while isinstance(p, (A.StructRef, A.ArrayRef)) and (
                isinstance(p, A.ArrayRef) and p.name is n or
                isinstance(p, A.StructRef) and p.type == "."):
            n, p = p, self.up(p)
        if isinstance(p, A.Assignment) and p.lvalue is n:
            return False
        if isinstance(p, A.UnaryOp) and p.op in ("&", "++", "--", "p++", "p--"):
            return False
        t = self.s.ex(n).t
        if t.k == "arr":
            return isinstance(p, A.UnaryOp) and p.op == "sizeof"
        return True

    def stmt(self, n):
        """식이 문장 자리에 있는가."""
        p = self.up(n)
        if p is None or isinstance(p, (A.Compound, A.Case, A.Default, A.Label)):
            return not (isinstance(p, A.Case) and p.expr is n)
        if isinstance(p, A.For):
            return n is not p.cond
        if isinstance(p, A.If):
            return n is not p.cond
        if isinstance(p, (A.While, A.DoWhile)):
            return n is not p.cond
        if isinstance(p, A.ExprList) and not isinstance(self.up(p), A.FuncCall):
            return self.stmt(p)
        return False

    # --- 블록 ---
    def block(self, b, f):
        """실행되지 않는 문장을 찾는다."""
        for n in [b] + [x for x in f.nodes if isinstance(x, (A.Compound, A.Case, A.Default))]:
            items = (n.block_items if isinstance(n, A.Compound) else n.stmts) or []
            dead = False
            for x in items:
                if dead and not isinstance(x, (A.Label, A.Case, A.Default, A.EmptyStatement, A.Pragma)):
                    if not (isinstance(x, A.Break)):
                        self.add("unreachable-code", x)
                        break
                if isinstance(x, (A.Label, A.Case, A.Default)):
                    dead = False
                if not _falls(x, self.s) and not isinstance(x, (A.Case, A.Default)):
                    dead = True

    def statements(self):
        s = self.s
        for n in self.ns("If"):
            for b in (n.iftrue, n.iffalse):
                if b is not None and not isinstance(b, A.Compound) and not (
                        b is n.iffalse and isinstance(b, A.If)):
                    self.add("missing-braces", b if not isinstance(b, A.EmptyStatement) else n)
            p = self.up(n)
            if isinstance(p, A.If) and p.iffalse is n and n.iffalse is None:
                self.add("else-if-no-else", n)
            for x in walk(n.cond):
                if isinstance(x, A.Assignment):
                    self.add("assign-in-condition", n)
        for n in self.ns("For", "While", "DoWhile"):
            if not isinstance(n.stmt, A.Compound):
                self.add("missing-braces", n)
            if n.cond is not None:
                for x in walk(n.cond):
                    if isinstance(x, A.Assignment):
                        self.add("assign-in-condition", n)
            self.exits(n)
            self.wait(n)
        for n in self.ns("Switch"):
            if not isinstance(n.stmt, A.Compound):
                self.add("missing-braces", n)
        for n in self.ns("If", "While", "DoWhile", "For", "TernaryOp"):
            c = n.cond
            if c is None:
                continue
            x = s.ex(c)
            if x.v is not None and x.c:
                if isinstance(n, A.DoWhile) and x.v == 0:
                    if x.e.cat != "bool":
                        self.add("invariant-condition", c, "do-while의 0이 참·거짓 상수가 아니다. false를 쓴다", LIKELY)
                    continue
                if isinstance(n, A.While) and x.v != 0:
                    continue
                self.add("invariant-condition", c, "항상 %s이다" % ("참" if x.v else "거짓"))
            elif isinstance(c, A.BinaryOp) and c.op in ("&&", "||"):
                for h in (c.left, c.right):
                    v = s.ex(h)
                    if v.c and v.v is not None:
                        self.add("invariant-condition", c, "일부가 항상 %s이다" % ("참" if v.v else "거짓"))
        for n in self.ns("While"):
            x = s.ex(n.cond)
            if x.c and x.v and not isinstance(n.cond, (A.Constant, A.ID)):
                self.add("invariant-condition", n.cond, "상수끼리 비교한다", LIKELY)
        for n in self.ns("BinaryOp"):
            self.limits(n)
        for n in self.ns("For"):
            self.forloop(n)

    def limits(self, n):
        s = self.s
        o = n.op
        if o not in ("<", ">", "<=", ">=", "==", "!="):
            return
        for x, y, op in ((n.left, n.right, o), (n.right, n.left, {"<": ">", ">": "<", "<=": ">=",
                                                                  ">=": "<="}.get(o, o))):
            a, b = s.ex(x), s.ex(y)
            t = a.e
            if a.c or b.v is None or t.k != "int" or not t.bits or b.t.k != "int":
                continue
            lo, hi = (-(1 << (t.bits - 1)), (1 << (t.bits - 1)) - 1) if t.signed else (0, (1 << t.bits) - 1)
            v = b.v
            r = None
            if op == "<":
                r = False if v <= lo else True if v > hi else None
            elif op == ">=":
                r = True if v <= lo else False if v > hi else None
            elif op == ">":
                r = False if v >= hi else True if v < lo else None
            elif op == "<=":
                r = True if v >= hi else False if v < lo else None
            elif not lo <= v <= hi:
                r = op == "!="
            if r is not None:
                self.add("invariant-condition", n, "%s의 범위 때문에 항상 %s이다" % (
                    t.show(), "참" if r else "거짓"))
                return

    def exits(self, n):
        """반복문을 끝내는 break·goto의 수."""
        c = []
        inside = {id(x) for x in walk(n.stmt)}
        labels = {x.name for x in walk(n.stmt) if isinstance(x, A.Label)}

        def go(x, top):
            if x is None:
                return
            if isinstance(x, A.Break) and top:
                c.append(x)
            elif isinstance(x, A.Goto) and x.name not in labels:
                c.append(x)
            for _, y in x.children():
                go(y, top and not isinstance(x, LOOPS + (A.Switch,)))
        go(n.stmt, True)
        if len(c) > 1 and inside:
            self.add("loop-multiple-exit", n, "%d곳에서 끝난다" % len(c))

    def wait(self, n):
        """조건이 하드웨어나 다른 실행 흐름에만 달린 대기 반복."""
        if isinstance(n, A.For):
            return
        x = self.s.ex(n.cond)
        if x.v is not None:
            return
        body = n.stmt
        empty = isinstance(body, A.EmptyStatement) or (isinstance(body, A.Compound) and all(
            isinstance(i, (A.EmptyStatement, A.Pragma)) or
            (isinstance(i, A.Cast) and isinstance(i.expr, A.Constant)) for i in body.block_items or []))
        if any(True for _ in mods(n.cond)):
            return
        if empty and self.elapsed(n.cond):
            self.add("unbounded-wait", n, "지난 시간을 재는 반복으로 보인다. 시계가 멈추면 끝나지 않는다", REVIEW)
        elif empty and self.effect(n.cond) is not None:
            self.add("unbounded-wait", n, "", LIKELY)
        elif (empty and self.register(n.cond)) or self.polled(n):
            self.add("unbounded-wait", n, "레지스터 값만 기다린다", LIKELY)

    def elapsed(self, n):
        """(지금 시각 - 시작) < 한계 형태인가. 시작은 volatile이 아닌 변수여야 한다."""
        while isinstance(n, A.Cast):
            n = n.expr
        if not isinstance(n, A.BinaryOp):
            return False
        if n.op == "&&":
            return self.elapsed(n.left) or self.elapsed(n.right)
        if n.op not in ("<", "<=", ">", ">="):
            return False
        d = n.left if n.op in ("<", "<=") else n.right
        while isinstance(d, A.Cast):
            d = d.expr
        if not (isinstance(d, A.BinaryOp) and d.op == "-"):
            return False
        a = d.right
        while isinstance(a, A.Cast):
            a = a.expr
        return self.effect(d.left) is not None and isinstance(a, A.ID) and self.effect(a) is None

    def register(self, n):
        """포인터나 구조체로 volatile 값을 읽고, 시간 비교처럼 끝이 있는 조건이 아닌가."""
        hit = False
        for x in walk(n):
            if isinstance(x, A.FuncCall) or (isinstance(x, A.BinaryOp) and x.op in ("<", ">", "<=", ">=")):
                return False
            if isinstance(x, (A.StructRef, A.ArrayRef)) or (isinstance(x, A.UnaryOp) and x.op == "*"):
                hit = hit or "volatile" in self.s.ex(x).t.q
        return hit

    def polled(self, n):
        """본문이 레지스터를 변수에 읽는 일만 하고, 조건은 그 변수만 보는 반복."""
        body = n.stmt.block_items if isinstance(n.stmt, A.Compound) else [n.stmt]
        names = set()
        for i in body or []:
            if not (isinstance(i, A.Assignment) and i.op == "=" and isinstance(i.lvalue, A.ID) and
                    self.register(i.rvalue)) or any(True for _ in mods(i.rvalue)):
                return False
            names.add(i.lvalue.name)
        if any(isinstance(x, A.BinaryOp) and x.op in ("<", ">", "<=", ">=") for x in walk(n.cond)):
            return False
        used = {x.name for x in walk(n.cond) if isinstance(x, A.ID)}
        return bool(used) and used <= names

    def forloop(self, n):
        s = self.s
        cnt = {}
        if n.next is not None:
            for m in mods(n.next):
                y = s.res.get(id(m)) if isinstance(m, A.ID) else None
                cnt[id(y) if y is not None else id(m)] = y
            if len(cnt) != 1 or any(isinstance(x, A.FuncCall) and self.is_pure(x) is not True
                                    for x in walk(n.next)):
                self.add("for-loop-form", n, "세 번째 부분은 카운터 하나만 바꿔야 한다")
                return
        if n.init is None and n.cond is None and n.next is None:
            return
        if n.next is None:
            self.add("for-loop-form", n, "세 번째 부분이 비어 있다")
            return
        c = list(cnt.values())[0]
        if c is None:
            self.add("for-loop-form", n, "카운터가 단순 변수가 아니다", LIKELY)
            return
        if n.init is not None:
            ok = False
            if isinstance(n.init, A.DeclList):
                ok = len(n.init.decls) == 1 and n.init.decls[0].name == c.name
            elif isinstance(n.init, A.Assignment):
                ok = isinstance(n.init.lvalue, A.ID) and s.res.get(id(n.init.lvalue)) is c
            if not ok:
                self.add("for-loop-form", n, "첫 부분은 카운터만 정해야 한다")
        if n.cond is not None:
            if self.effect(n.cond) == "sure":
                self.add("for-loop-form", n, "조건에 부작용이 있다")
            used = [y for y in (s.res.get(id(i)) for i in walk(n.cond) if isinstance(i, A.ID))
                    if y is not None and y.kind in ("var", "param")]
            if c not in used:
                self.add("for-loop-form", n, "조건에서 카운터를 쓰지 않는다")
            body = {id(s.res.get(id(m))) for m in mods(n.stmt) if isinstance(m, A.ID)}
            for y in used:
                if y is not c and id(y) in body and y.t.k != "bool":
                    self.add("for-loop-form", n, "반복 안에서 조건의 값 %s를 바꾼다" % y.name)
                    break
        for m in mods(n.stmt):
            if isinstance(m, A.ID) and s.res.get(id(m)) is c:
                self.add("for-loop-form", n, "반복 안에서 카운터를 바꾼다")
                break
        for x in walk(n.stmt):
            if isinstance(x, A.UnaryOp) and x.op == "&" and isinstance(x.expr, A.ID) and \
                    s.res.get(id(x.expr)) is c:
                self.add("for-loop-form", n, "카운터의 주소를 넘긴다", LIKELY)
                break
        if c.t.k == "float":
            self.add("for-loop-form", n, "카운터가 실수다")
        i = n.init.decls[0].init if isinstance(n.init, A.DeclList) and n.init.decls else \
            n.init.rvalue if isinstance(n.init, A.Assignment) else None
        q = n.cond
        if i is not None and isinstance(q, A.BinaryOp) and q.op in ("<", ">", "<=", ">=") and \
                isinstance(q.left, A.ID) and s.res.get(id(q.left)) is c:
            a, b = s.ex(i).v, s.ex(q.right).v
            if a is not None and b is not None and \
                    not {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[q.op]:
                self.add("invariant-condition", n, "한 번도 실행되지 않는다")

    # --- switch ---
    def switches(self):
        s = self.s
        for n in self.ns("Switch"):
            b = n.stmt
            if not isinstance(b, A.Compound):
                self.add("switch-malformed", n)
                continue
            items = b.block_items or []
            cl = []
            for x in items:
                if isinstance(x, (A.Case, A.Default)):
                    cl.append([x])
                    y = x
                    while y.stmts and isinstance(y.stmts[0], (A.Case, A.Default)):
                        y = y.stmts[0]
                        cl[-1].append(y)
                elif not cl:
                    self.add("switch-malformed", x, "첫 case 앞에 문장이 있다")
                else:
                    self.add("switch-malformed", x)
            # 이름표만 이어지는 절을 합친다.
            groups, pend = [], []
            for c in cl:
                pend += c
                if c[-1].stmts:
                    groups.append((pend, c[-1].stmts))
                    pend = []
            if pend:
                groups.append((pend, []))
            allc = [x for g, _ in groups for x in g]
            top = {id(x) for x in allc}
            for x in walk(b):
                if isinstance(x, (A.Case, A.Default)) and id(x) not in top:
                    p = self.up(x)
                    while p is not None and not isinstance(p, A.Switch):
                        p = self.up(p)
                    if p is n:
                        self.add("switch-nested-label", x)
                        self.add("switch-malformed", x)
            df = [x for x in allc if isinstance(x, A.Default)]
            if not df:
                self.add("switch-no-default", n)
            else:
                g = [i for i, (h, _) in enumerate(groups) if df[0] in h][0]
                st = groups[g][1]
                while len(st) == 1 and isinstance(st[0], A.Compound):
                    st = st[0].block_items or []
                if all(isinstance(x, (A.Break, A.EmptyStatement)) for x in st):
                    ln = self.s.u.loc(df[0])
                    e = self.s.u.loc(st[-1])[1] if st else ln[1]
                    raw = [self.s.u.raw_line(ln[0], k) for k in range(ln[1], max(e, ln[1]) + 1)]
                    if not any("/*" in r or "//" in r for r in raw):
                        self.add("switch-no-default", df[0], "default에 처리나 설명이 없다", LIKELY)
                h = groups[g][0]
                if not ((g == 0 and h[0] is df[0]) or (g == len(groups) - 1 and h[-1] is df[0]) or
                        (g == 0 and len(h) == 1) or (g == len(groups) - 1 and len(h) == 1)):
                    self.add("switch-default-position", df[0])
            if len(groups) < 2:
                self.add("switch-few-cases", n)
            for i, (h, st) in enumerate(groups):
                if not st:
                    if i < len(groups) - 1 or True:
                        self.add("switch-fallthrough", h[-1])
                    continue
                e = st[-1]
                while isinstance(e, A.Compound) and e.block_items:
                    e = e.block_items[-1]
                if not isinstance(e, A.Break) and _falls_list(st, s, True):
                    self.add("switch-fallthrough", h[-1])
                elif not isinstance(e, (A.Break,)) and not _falls_list(st, s, True):
                    self.add("switch-fallthrough", h[-1], "break가 아닌 문장으로 끝난다", LIKELY)
                for x in st[:-1]:
                    if isinstance(x, A.Decl):
                        self.add("switch-malformed", x, "case 바로 아래에 선언이 있다", REVIEW)

    # --- 식의 부작용 ---
    def effects(self):
        s = self.s
        for n in self.ns("Assignment"):
            if not self.stmt(n):
                self.add("assignment-as-value", n)
        for n in self.ns("ExprList"):
            p = self.up(n)
            if not isinstance(p, A.FuncCall):
                self.add("comma-operator", n)
        for n in self.ns("DeclList"):
            pass
        for n in self.ns("BinaryOp"):
            if n.op in ("&&", "||"):
                e = self.effect(n.right)
                if e:
                    self.add("logical-rhs-side-effect", n, "", SURE if e == "sure" else LIKELY)
        for n in self.ns("UnaryOp"):
            if n.op == "sizeof" and not isinstance(n.expr, A.Typename):
                x = n.expr
                plain = isinstance(x, (A.ID, A.StructRef)) and not s.ex(x).t.var
                if not plain and self.effect(x):
                    self.add("sizeof-side-effect", n)
            if n.op in ("++", "--", "p++", "p--"):
                self.incr(n)
        for n in self.ns("InitList"):
            for e in n.exprs:
                v = e.expr if isinstance(e, A.NamedInitializer) else e
                if isinstance(v, A.InitList):
                    continue
                k = self.effect(v)
                if k:
                    self.add("init-list-side-effect", v, "", SURE if k == "sure" else LIKELY)
        for n in self.ns("BinaryOp", "UnaryOp", "ID", "ArrayRef", "StructRef", "TernaryOp", "Constant"):
            p = self.up(n)
            if isinstance(p, (A.Compound, A.Case, A.Default, A.Label)) and self.stmt(n) or \
                    (isinstance(p, A.For) and (n is p.init or n is p.next)):
                if isinstance(n, A.UnaryOp) and n.op in ("++", "--", "p++", "p--"):
                    continue
                if isinstance(n, A.ID) and n.name == "__cc_unknown_v":
                    continue
                if isinstance(n, A.BinaryOp) and n.op in ("==", "!="):
                    self.add("compare-as-statement", n)
                if self.effect(n) is None:
                    self.add("dead-code", n, "결과를 쓰지 않는 계산")
        for n in self.ns("FuncCall"):
            if self.stmt(n) and self.is_pure(n) is True and isinstance(n.name, A.ID):
                self.add("dead-code", n, "부작용이 없는 함수의 결과를 쓰지 않는다: " + n.name.name)
        for n in self.ns("Cast"):
            if self.stmt(n) and s.ex(n).t.k not in ("void", "?"):
                self.add("dead-code", n, "형변환한 결과를 쓰지 않는다")
        for f in s.funcs:
            for y in f.locals:
                if y.sys or not y.refs or y.name in (self.asm_in(f) or ()) or y.t.k in ("arr", "struct", "union") or "volatile" in y.t.q or \
                        "static" in y.storage:
                    continue
                w = [self.up(r) for r in y.refs]
                if all(isinstance(p, A.Assignment) and p.lvalue is r and self.stmt(p)
                       for p, r in zip(w, y.refs)):
                    for p in w:
                        self.add("dead-code", p, "넣은 값을 읽지 않는다: " + y.name)
        for n in self.ns("Assignment"):
            if n.op == "=" and isinstance(n.lvalue, A.ID) and isinstance(n.rvalue, A.ID) and \
                    n.lvalue.name == n.rvalue.name:
                self.add("dead-code", n, "자신에게 대입한다")

    def incr(self, n):
        top, p = n, self.up(n)
        while p is not None and isinstance(p, (A.BinaryOp, A.UnaryOp, A.Assignment, A.ArrayRef,
                                               A.StructRef, A.FuncCall, A.ExprList, A.TernaryOp, A.Cast)):
            top, p = p, self.up(p)
        if top is n:
            return
        for x in walk(top):
            if x is n:
                continue
            if isinstance(x, (A.Assignment, A.FuncCall)) or \
                    (isinstance(x, A.UnaryOp) and x.op in ("++", "--", "p++", "p--")):
                self.add("increment-mixed", n)
                return

    # --- 이름 ---
    def names(self):
        s = self.s
        scopes = {}
        for y in s.syms:
            if y.sys or y.node is None:
                continue
            nm = y.name
            if y.kind in ("var", "param", "typedef", "enumc", "func"):
                h = y.shadow
                if h is not None and y.linkage != "ext" and not (y.kind == "param" and y.func is None):
                    self.add("shadowed-name", y.node, nm, SURE if not h.sys else LIKELY)
                for m, mf, ml in self.macros.get(nm[:63], ()):
                    self.add("identifier-macro-clash", y.node, "%s, 매크로 %s" % (nm, m))
                    self.out.append(Finding("identifier-macro-clash", mf, ml, "%s, 매크로 %s" % (nm, m)))
                if (nm.startswith("_") and (len(nm) > 1) and (nm[1] == "_" or nm[1].isupper() or
                                                              y.depth == 0)) or \
                        (nm in STDLIB and y.depth == 0 and y.kind in ("func", "var", "typedef")):
                    if not nm.startswith("__cc_"):
                        self.add("reserved-identifier", y.node, nm)
                scopes.setdefault(id(y.scope), []).append(y)
        for ys in scopes.values():
            seen = {}
            for y in ys:
                o = seen.setdefault(y.name[:63], y)
                if o.name != y.name:
                    for z in (o, y):
                        self.add("scope-name-clash", z.node, "%s, %s" % (o.name, y.name))
            sim = {}
            for y in ys:
                k = y.name.lower().replace("_", "")
                for a, b in (("rn", "m"), ("0", "o"), ("1", "l"), ("i", "l"), ("5", "s"), ("2", "z"),
                             ("8", "b")):
                    k = k.replace(a, b)
                o = sim.setdefault(k, y.name)
                if o != y.name:
                    self.add("similar-names", y.node, "%s, %s" % (o, y.name), REVIEW)

    # --- 선언 ---
    def decls(self):
        s = self.s
        for n in self.ns("Union"):
            if n.decls is not None:
                self.add("union-used", n)
        for n in self.ns("Struct", "Union"):
            pass
        for t in [x for k, x in s.cache.items() if not isinstance(k, tuple) and x.k in ("struct", "union")]:
            r = t.node
            if r is None or s.u.loc(r)[2]:
                continue
            if t.k == "union" and r.decls:
                self.add("union-used", r)
            ds = [d for d in r.decls or [] if isinstance(d, A.Decl)]
            for i, d in enumerate(ds):
                if d.bitsize is not None:
                    self.bitfield(d, t)
                elif d.name and isinstance(d.type, A.ArrayDecl) and d.type.dim is None:
                    self.add("flexible-array", d, d.name)
                self.basic(d)
                self.aligned(d)
        for y in s.syms:
            if y.sys or y.node is None:
                continue
            n = y.node
            if y.kind in ("var", "func", "param"):
                self.basic(n)
            if y.kind == "func":
                self.funcdecl(y)
            if y.kind in ("var", "func") and y.depth == 0:
                self.linkage(y)
            if y.kind == "typedef":
                self.qualfunc(n, y)
                self.sizedname(n, y)
            if y.kind == "func":
                self.qualfunc(n, y)
            if _has(n, "restrict"):
                self.add("restrict-used", n, y.name)
            self.aligned(n)
            if y.kind == "var" and y.depth and "extern" not in y.storage:
                if "_Atomic" in y.t.q and y.init is None and not y.storage and not any(
                        isinstance(self.up(self.up(r)) if self.up(r) is not None else None, A.ExprList) or
                        isinstance(self.up(r), A.UnaryOp) and self.up(r).op == "&" for r in y.refs):
                    self.add("atomic-uninitialized", n, y.name)
            if y.kind == "var" and _holds(y.t):
                if (y.depth and "static" not in y.storage and "extern" not in y.storage) or \
                        "_Thread_local" in y.storage:
                    self.add("thread-object-storage", n, y.name)
        for t in [x for k, x in s.cache.items() if not isinstance(k, tuple) and x.k == "enum"]:
            self.enum(t)
        for n in self.ns("ID"):
            y = s.res.get(id(n))
            if y is None:
                continue
            p = self.up(n)
            if y.kind == "func":
                if not (isinstance(p, A.FuncCall) and p.name is n) and \
                        not (isinstance(p, A.UnaryOp) and p.op == "&"):
                    self.add("function-address", n, n.name)
            if y.kind == "enumc" and n.name.startswith("memory_order_") and \
                    n.name != "memory_order_seq_cst":
                self.add("memory-order", n, n.name)
            if y.t.td in THREAD_T and y.kind in ("var", "param"):
                if isinstance(p, (A.Assignment, A.BinaryOp)) or \
                        (isinstance(p, A.UnaryOp) and p.op not in ("&", "sizeof")):
                    self.add("thread-object-direct", n, n.name)
        # 한 함수에서만 쓰는 파일 범위 변수
        for y in s.syms:
            if y.kind == "var" and y.depth == 0 and not y.sys and "static" in y.storage and y.refs:
                fs = set()
                for r in y.refs:
                    p = r
                    while p is not None and not isinstance(p, A.FuncDef):
                        p = self.up(p)
                    fs.add(id(p))
                if len(fs) == 1 and None not in fs:
                    self.add("could-be-block-scope", y.node, y.name, LIKELY)
            if y.kind == "var" and y.depth == 0 and not y.sys and not y.refs and "static" in y.storage:
                at = s.u.attrs.get(y.name, set()) & {"used", "section", "unused"}
                self.add("unused-object", y.node, y.name + (": 속성을 붙여도 코드에서 쓰는 곳은 없다" if at else ""),
                         LIKELY if at else SURE)
            if y.kind == "func" and "static" in y.storage and not y.sys and y.isdef and not y.refs and \
                    "inline" not in (y.node.funcspec or []):
                if not (y.prev and y.prev.refs) and not s.u.attrs.get(y.name, set()) & {
                        "used", "section", "unused", "interrupt"}:
                    self.add("unreachable-code", y.node, "부르는 곳이 없는 static 함수: " + y.name, LIKELY)

    def aligned(self, n):
        al = getattr(n, "align", None) or []
        if len(al) > 1:
            self.add("alignment-multiple", n, n.name or "")
        for a in al:
            e = getattr(a, "alignment", None)
            if e is not None and not isinstance(e, A.Typename) and self.s.ex(e).v == 0:
                self.add("alignment-zero", n, n.name or "")

    def bitfield(self, d, t):
        s = self.s
        b = d.type
        nm = b.type.names if isinstance(b, A.TypeDecl) and isinstance(b.type, A.IdentifierType) else []
        bt = s.typ(d.type)
        if bt.k == "bool":
            pass
        elif bt.k != "int" or bt.rank != 3:
            self.add("bitfield-type", d, "%s 형" % bt.show())
        elif "int" in nm and "signed" not in nm and "unsigned" not in nm:
            self.add("bitfield-type", d, "부호를 적지 않은 int")
        elif nm and nm[0] not in ("signed", "unsigned", "int", "const", "volatile") and bt.signed:
            y = s.look(nm[0])
            z = y.node.type if y is not None and y.node is not None else None
            while isinstance(z, (A.TypeDecl,)):
                z = z.type
            if isinstance(z, A.IdentifierType) and "signed" not in z.names:
                self.add("bitfield-type", d, "부호를 적지 않은 int의 다른 이름이다")
        w = s.ex(d.bitsize).v
        if w == 1 and bt.k == "int" and bt.signed and d.name:
            self.add("bitfield-signed-single", d, d.name)
        if t.k == "union":
            self.add("bitfield-in-union", d, d.name or "")

    def basic(self, n):
        t = n.type
        if getattr(n, "bitsize", None) is not None:
            return
        while isinstance(t, (A.PtrDecl, A.ArrayDecl, A.TypeDecl, A.FuncDecl)):
            t = t.type
        if isinstance(t, A.IdentifierType):
            b = {"int", "short", "long", "float", "double", "signed", "unsigned"} & set(t.names)
            if b:
                f, l, sy = self.s.u.loc(t)
                if not sy and not (getattr(n, "name", "") == "main"):
                    self.add("basic-type-used", n, " ".join(t.names))

    def sizedname(self, n, y):
        """크기를 이름에 담은 typedef는 기본형을 써도 된다. 이름과 실제 크기가 맞는지 본다."""
        t = n.type
        if not (isinstance(t, A.TypeDecl) and isinstance(t.type, A.IdentifierType)):
            return
        if not {"int", "short", "long", "float", "double", "signed", "unsigned"} & set(t.type.names):
            return
        m = re.search(r"(?<!\d)(8|16|32|64|128)(?!\d)", y.name)
        if m is None or (y.t.bits and int(m.group(1)) != y.t.bits * (1 + y.t.cplx) and
                         not (y.t.k == "float" and y.t.rank == 8)):
            self.add("basic-type-used", n, "이름에 크기가 없거나 실제 크기와 다르다: " + y.name)

    def enum(self, t):
        n = t.node
        if n is None or self.s.u.loc(n)[2] or n.values is None:
            return
        by = {}
        for e in n.values.enumerators:
            y = [c for c in self.s.syms if c.node is e]
            if y and y[0].value is not None:
                by.setdefault(y[0].value, []).append(e)
        for es in by.values():
            if len(es) > 1:
                for e in es:
                    if e.value is None:
                        self.add("enum-duplicate-value", e, e.name)

    def funcdecl(self, y):
        n, s = y.node, self.s
        fd = n.type
        while fd is not None and not isinstance(fd, A.FuncDecl):
            fd = getattr(fd, "type", None)
        if fd is None:
            return
        if y.depth and y.func is not None:
            pass
        if fd.args is None:
            self.add("prototype-form", n, "빈 괄호다. 인자가 없으면 void를 쓴다")
            self.add("obsolescent-feature", n, "매개변수 형을 적지 않은 함수 선언")
        else:
            for p in fd.args.params:
                if isinstance(p, A.ID):
                    self.add("prototype-form", n, "옛 방식의 함수 정의다")
                    self.add("obsolescent-feature", n, "옛 방식의 함수 정의")
                    break
                if isinstance(p, A.Typename) and s.typ(p.type).k != "void":
                    self.add("prototype-form", n, "매개변수 이름이 없다")
                    break
        for p in walk(fd):
            if isinstance(p, A.ArrayDecl) and "static" in (p.dim_quals or []):
                self.add("array-static-param", n, y.name)
        if not y.isdef and y.t.to.k != "void" and (
                "_Noreturn" in (n.funcspec or []) or "noreturn" in s.u.attrs.get(y.name, ())):
            self.add("noreturn-nonvoid", n, y.name)
        if "inline" in (n.funcspec or []) and "static" not in y.storage:
            self.add("inline-not-static", n, y.name)

    def linkage(self, y):
        n, s = y.node, self.s
        file = y.loc[0]
        hdr = is_header(file)
        if y.linkage == "int" and "static" not in y.storage and y.prev is not None:
            self.add("missing-static", n, y.name)
        if y.isdef and y.linkage == "ext" and not hdr and y.name != "main":
            p = y.prev
            if p is None or (p.isdef and "extern" not in p.storage and p.kind != "func"):
                self.add("no-prior-declaration", n, y.name)
            elif p is not None:
                from .type_rules import same
                if not same(p.t, y.t):
                    self.add("no-prior-declaration", n, "앞의 선언과 형이 다르다: " + y.name)
        if y.kind == "var" and "extern" in y.storage and y.t.k == "arr" and y.t.dim is None and \
                y.init is None and not y.t.var:
            self.add("extern-array-size", n, y.name)
        if hdr and y.isdef and y.linkage == "ext":
            if y.kind == "var" or "inline" not in (n.funcspec or []):
                self.add("definition-in-header", n, y.name)
        if not hdr and not y.isdef and y.linkage == "ext":
            self.add("extern-in-source", n, y.name)

    def qualfunc(self, n, y):
        t = n.type
        while isinstance(t, (A.PtrDecl, A.ArrayDecl, A.TypeDecl)):
            if isinstance(t, A.TypeDecl) and isinstance(t.type, A.IdentifierType):
                z = self.s.look(t.type.names[0]) if len(t.type.names) == 1 else None
                if z is not None and z.kind == "typedef" and z.t.k == "func" and t.quals:
                    self.add("qualified-function-type", n, y.name)
            t = t.type

    # --- 초기화 ---
    def inits(self):
        s = self.s
        for n in self.ns("InitList"):
            t = s.cache.get(("init", id(n)))
            if t is None:
                continue
            es = n.exprs or []
            nm = [isinstance(e, A.NamedInitializer) for e in es]
            zero = len(es) == 1 and isinstance(es[0], A.Constant) and es[0].value.strip("uUlL") in ("0", "0x0")
            if t.k == "arr" and isinstance(self.up(n), A.Decl):
                d = self.up(n)
                td = d.type
                if any(nm) and isinstance(td, A.ArrayDecl) and td.dim is None:
                    self.add("init-designated-size", d, d.name)
            if any(nm) and not all(nm):
                self.add("init-designated-mixed", n)
            if t.k == "arr" and t.dim and not zero and not all(nm) and es:
                if len(es) < t.dim and t.to.k not in ("arr",) and not self.flat(t, es):
                    self.add("init-partial-array", n, "%d개 중 %d개만 적었다" % (t.dim, len(es)))
                elif len(es) < t.dim and t.to.k == "arr" and all(isinstance(e, A.InitList) for e in es):
                    self.add("init-partial-array", n, "%d개 중 %d개만 적었다" % (t.dim, len(es)))
            if t.k in ("arr", "struct") and not zero:
                subs = [t.to] * len(es) if t.k == "arr" else [x[0] for x in (t.fields or {}).values()]
                for e, x in zip(es, subs):
                    v = e.expr if isinstance(e, A.NamedInitializer) else e
                    if isinstance(e, A.NamedInitializer):
                        continue
                    if x.k in ("arr", "struct", "union") and not isinstance(v, A.InitList):
                        if isinstance(v, A.Constant) and v.value.endswith('"'):
                            continue
                        vt = s.ex(v).t
                        if vt.k in ("struct", "union", "?"):
                            continue
                        self.add("init-braces", n)
                        break
            seen = set()
            i = 0
            flds = list((t.fields or {}).keys())
            for e in es:
                k = None
                if isinstance(e, A.NamedInitializer) and len(e.name) > 1:
                    k = tuple(q.name if isinstance(q, A.ID) else s.ex(q).v for q in e.name)
                    k = None if None in k else k
                elif isinstance(e, A.NamedInitializer):
                    q = e.name[0]
                    if isinstance(q, A.ID) and q.name in flds:
                        i = flds.index(q.name)
                    elif not isinstance(q, A.ID):
                        v = s.ex(q).v
                        i = v if v is not None else i
                    k = i
                elif not isinstance(e, A.NamedInitializer):
                    k = i
                if k is not None:
                    if k in seen:
                        self.add("init-duplicate", e, "두 번 초기화한다")
                    seen.add(k)
                i += 1

    def flat(self, t, es):
        return False

    # --- 호출 ---
    def calls(self):
        s = self.s
        for n in self.ns("FuncCall"):
            nm = n.name.name if isinstance(n.name, A.ID) else ""
            y = s.res.get(id(n.name))
            a = n.args.exprs if n.args is not None else []
            lib = y is None or y.sys or not any(f.name == nm for f in s.funcs)
            if lib and nm in BANNED:
                for i in BANNED[nm]:
                    self.add(i, n, nm)
            if nm.startswith("atomic_") and (nm.endswith("_explicit") or nm.endswith("_fence")):
                for v in a[1:] if nm.endswith("_explicit") else a:
                    y = s.res.get(id(v)) if isinstance(v, A.ID) else None
                    if y is not None and y.kind == "var" and nm.count("_") and \
                            v in a[-2 if "compare" in nm else -1:]:
                        self.add("memory-order", n, "순서를 변수로 준다: " + v.name, REVIEW)
            if nm in ("memcpy", "memmove", "memset"):
                for v in a[:2]:
                    t = s.decay(s.ex(v).t)
                    if t.k == "ptr" and t.to.td in THREAD_T:
                        self.add("thread-object-direct", n, nm)
            if lib and nm in FORMAT and len(a) > FORMAT[nm]:
                f = a[FORMAT[nm]]
                while isinstance(f, A.Cast):
                    f = f.expr
                if not (isinstance(f, A.Constant) or isinstance(f, A.TernaryOp)):
                    self.add("format-string-variable", n, nm, LIKELY)
            if self.stmt(n) and not isinstance(self.up(n), A.ExprList):
                t = s.ex(n).t
                if t.k not in ("void", "?"):
                    self.add("unused-return-value", n, nm)
            elif isinstance(self.up(n), A.ExprList) and self.stmt(n):
                if s.ex(n).t.k not in ("void", "?"):
                    self.add("unused-return-value", n, nm)
            if nm == "thrd_create":
                p = n
                while p is not None and not isinstance(p, A.FuncDef):
                    p = self.up(p)
                if p is not None and p.decl.name != "main":
                    self.add("dynamic-thread", n, "", LIKELY)
        for y in s.syms:
            if y.kind == "func" and not y.sys and y.t.var:
                self.add("stdarg-used", y.node, "가변 인자 함수: " + y.name)

    def errno(self, body):
        """errno를 쓰는 순서를 블록 안에서 확인한다."""
        s = self.s

        def is_errno(n):
            f, l, _ = s.u.loc(n)
            return (isinstance(n, A.UnaryOp) and n.op == "*" and isinstance(n.expr, A.FuncCall) and
                    isinstance(n.expr.name, A.ID) and "errno" in n.expr.name.name) or \
                (isinstance(n, A.ID) and n.name == "errno")

        for b in [body] + [x for x in walk(body) if isinstance(x, A.Compound)]:
            cleared, setter = False, None
            for x in b.block_items or []:
                if isinstance(x, A.Assignment) and is_errno(x.lvalue):
                    cleared = s.ex(x.rvalue).v == 0
                    setter = None
                    continue
                calls = [c for c in walk(x) if isinstance(c, A.FuncCall) and isinstance(c.name, A.ID)
                         and "errno" not in c.name.name and not isinstance(x, (A.For, A.While, A.DoWhile))]
                tests = any(is_errno(c) for c in walk(x))
                cs = [c for c in calls if c.name.name in ERRNO_FN]
                if tests and not cs:
                    if setter is None:
                        self.add("errno-wrong-test", x, "", LIKELY)
                    setter = None
                    cleared = False
                if setter is not None and calls:
                    self.add("errno-not-tested", setter, setter.name.name)
                    setter = None
                if cs:
                    if not cleared:
                        self.add("errno-not-cleared", cs[0], cs[0].name.name)
                    if not tests:
                        setter = cs[-1]
                    cleared = False
                elif calls:
                    cleared = False
            if setter is not None:
                self.add("errno-not-tested", setter, setter.name.name)


def _order(n):
    yield n
    for _, c in n.children():
        for x in _order(c):
            yield x


def _holds(t, d=0):
    """스레드·뮤텍스 객체를 담고 있는가."""
    if t.td in THREAD_T:
        return True
    if t.k == "arr":
        return _holds(t.to, d + 1)
    return d < 4 and t.k in ("struct", "union") and any(
        _holds(x[0], d + 1) for x in (t.fields or {}).values())


def _has(n, w):
    return any(w in (getattr(x, "quals", None) or []) for x in walk(n)
               if isinstance(x, (A.TypeDecl, A.PtrDecl, A.Decl)))


def _falls_list(st, s, sw=False):
    for x in st:
        if not _falls(x, s, sw):
            return False
    return True


def _falls(n, s, sw=False):
    """n을 실행한 뒤 다음 문장으로 이어질 수 있는가. sw: break도 끝으로 본다."""
    if n is None:
        return True
    if isinstance(n, (A.Return, A.Goto, A.Continue, A.Break)):
        return False
    if isinstance(n, A.Compound):
        live = True
        for x in n.block_items or []:
            if isinstance(x, (A.Label, A.Case, A.Default)):
                live = True
            if live and not _falls(x, s, sw):
                live = False
        return live
    if isinstance(n, A.Label):
        return _falls(n.stmt, s, sw)
    if isinstance(n, A.If):
        if n.iffalse is None:
            return True
        return _falls(n.iftrue, s, sw) or _falls(n.iffalse, s, sw)
    if isinstance(n, (A.While, A.DoWhile, A.For)):
        c = n.cond
        inf = c is None or (s.ex(c).v not in (None, 0))
        if isinstance(n, A.DoWhile) and not inf:
            return _falls(n.stmt, s) or _breaks(n.stmt)
        return not inf or _breaks(n.stmt)
    if isinstance(n, A.Switch):
        cs = [x for x in walk(n.stmt) if isinstance(x, A.Default)]
        if not cs or _breaks(n.stmt):
            return True
        last = (n.stmt.block_items or [None])[-1] if isinstance(n.stmt, A.Compound) else None
        return last is None or _falls_list(getattr(last, "stmts", None) or [], s)
    if isinstance(n, A.FuncCall) and isinstance(n.name, A.ID):
        if n.name.name in ("exit", "abort", "_Exit", "quick_exit", "longjmp", "thrd_exit"):
            return False
        y = s.res.get(id(n.name))
        if "noreturn" in s.u.attrs.get(n.name.name, ()):
            return False
        if y is not None and "_Noreturn" in (getattr(y.node, "funcspec", None) or []):
            return False
    return True


def _breaks(n):
    """이 반복문이나 switch를 끝내는 break·goto가 있는가."""
    if isinstance(n, (A.Break, A.Goto)):
        return True
    if n is None or isinstance(n, LOOPS + (A.Switch,)):
        return n is not None and any(isinstance(x, A.Goto) for x in walk(n))
    return any(_breaks(c) for _, c in n.children())
