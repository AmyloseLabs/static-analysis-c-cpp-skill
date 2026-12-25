"""여러 파일을 함께 봐야 하는 점검.

facts()가 파일마다 필요한 사실만 뽑아 단순한 자료로 만들고, run()이 합쳐서 판정한다.
그래서 파일별 분석을 병렬로 돌리고 결과를 저장해 다시 쓸 수 있다.
"""
import re

from ..common import LIKELY, REVIEW, SURE, Finding
from ..pyc import c_ast as A
from ..pyc import c_generator
from .text_rules import is_header

ISR_BLOCK = set("printf sprintf snprintf vprintf puts malloc calloc realloc free HAL_Delay osDelay "
                "vTaskDelay vTaskDelayUntil xQueueSend xQueueSendToBack xQueueSendToFront xQueueReceive "
                "xQueuePeek xSemaphoreTake xSemaphoreGive xTaskNotify xTaskNotifyGive ulTaskNotifyTake "
                "xEventGroupWaitBits xEventGroupSetBits xStreamBufferSend xStreamBufferReceive "
                "xTimerStart xTimerStop k_sleep k_msleep tx_thread_sleep "
                "osMutexAcquire osSemaphoreAcquire delay_ms delay_us "
                # 매크로가 펼쳐진 뒤의 이름
                "xQueueGenericSend xQueueSemaphoreTake vPortEnterCritical xTaskGenericNotify "
                "xTimerGenericCommand".split())
# 인터럽트를 막는 함수. 스케줄러 정지, 뮤텍스, 세마포어는 인터럽트를 막지 않으므로 넣지 않는다.
LOCK = set("__disable_irq __set_PRIMASK irq_lock ENTER_CRITICAL CRITICAL_SECTION_BEGIN "
           "NVIC_DisableIRQ __NVIC_DisableIRQ HAL_NVIC_DisableIRQ __disable_interrupt "
           # TI
           "_disable_interrupts _disable_interrupt __disable_interrupts _disable_IRQ _disable_FIQ "
           "Hwi_disable HWI_disable IntMasterDisable Interrupt_disableMaster Interrupt_disableGlobal".split())
# 우선순위가 정한 값보다 높은 인터럽트는 막지 못하는 함수
PARTIAL = set("__set_BASEPRI taskENTER_CRITICAL portENTER_CRITICAL vPortEnterCritical vPortRaiseBASEPRI "
              "ulPortRaiseBASEPRI _set_interrupt_priority".split())
# SYS/BIOS 함수는 매크로가 펼쳐져 긴 이름이 된다.
BIOS_LOCK = re.compile(r"^(ti_sysbios|xdc_runtime)_\w*?Hwi_disable\w*$|"
                       r"^(ti_sysbios_\w*|)Gate(Hwi|All)_enter\w*$")
BIOS_BLOCK = re.compile(r"^(ti_sysbios_knl_)?Task_sleep\w*$|^TSK_sleep$|^DEVICE_DELAY_US$|^F28x_usDelay$|^SysCtl_delay$")
# 인터럽트 처리 함수를 인자로 받는 함수
REGISTER = re.compile(r"^(ti_sysbios_\w*?|)(Hwi|Swi|Timer|Clock)_(create|construct|plug|setFunc)\w*$|"
                      r"^(HWI_dispatchPlug|IntRegister|Interrupt_register\w*|IntSRegister|\w+IntRegister|IRQ_plug|"
                      r"intcRegister|CSL_intcHookIsr)$")
ENTRY = ("_Handler", "_IRQHandler", "_ISR", "_isr", "_irq")


# --- 파일별 사실 ---
def tkey(t, d=0):
    """자료형을 비교할 수 있는 단순한 값으로 바꾼다."""
    if t is None or t.k == "?" or d > 6:
        return ("?",)
    if t.k in ("int", "float"):
        return (t.k, t.rank, t.signed)
    if t.k in ("struct", "union", "enum"):
        nm = "" if t.name.startswith("(") else t.name
        if t.fields is None:
            return (t.k, nm, None)
        if d > 3 and nm:
            return (t.k, nm, None)
        if t.k == "enum":
            return (t.k, nm, tuple(t.fields))
        return (t.k, nm, tuple((n, tkey(x[0], d + 1), x[1]) for n, x in t.fields.items()))
    if t.k == "ptr":
        return ("ptr", tkey(t.to, d + 1))
    if t.k == "arr":
        return ("arr", t.dim, tkey(t.to, d + 1))
    if t.k == "func":
        return ("func", tkey(t.to, d + 1),
                None if t.params is None else tuple(tkey(p[1], d + 1) for p in t.params), t.var)
    return (t.k,)


def eq(a, b):
    if a == b or a[0] == "?" or b[0] == "?":
        return True
    if a[0] != b[0] or len(a) != len(b):
        return False
    if a[0] in ("struct", "union", "enum"):
        if a[1] != b[1]:
            return False
        if a[2] is None or b[2] is None:
            return True
        if a[0] == "enum":
            return a[2] == b[2]
        return len(a[2]) == len(b[2]) and all(
            x[0] == y[0] and x[2] == y[2] and eq(x[1], y[1]) for x, y in zip(a[2], b[2]))
    if a[0] == "ptr":
        return eq(a[1], b[1])
    if a[0] == "arr":
        return (a[1] is None or b[1] is None or a[1] == b[1]) and eq(a[2], b[2])
    if a[0] == "func":
        if not eq(a[1], b[1]):
            return False
        if a[2] is None or b[2] is None:
            return True
        return a[3] == b[3] and len(a[2]) == len(b[2]) and all(eq(x, y) for x, y in zip(a[2], b[2]))
    return False


def _quals(t):
    if t.k == "func":
        return tuple(tuple(sorted(p[1].to.q)) if p[1].k == "ptr" else () for p in t.params or [])
    if t.k in ("ptr", "arr"):
        return (tuple(sorted(t.q)), tuple(sorted(t.to.q)))
    return tuple(sorted(t.q))


def _names(t):
    if t.k == "func":
        return (_names(t.to),) + tuple(_names(p[1]) for p in t.params or [])
    while t.k in ("ptr", "arr") and t.to is not None:
        t = t.to
    return t.td


def _uses(t, x):
    while t is not None and t.k in ("ptr", "arr", "func"):
        t = t.to
    return t is x


def _write(s, n):
    p = s.parent.get(id(n))
    while isinstance(p, (A.ArrayRef, A.StructRef)) and p.name is n:
        n, p = p, s.parent.get(id(p))
    if isinstance(p, A.Assignment) and p.lvalue is n:
        return "rmw" if p.op != "=" else "w"
    if isinstance(p, A.UnaryOp):
        if p.op in ("++", "--", "p++", "p--"):
            return "rmw"
        if p.op == "&":
            return "addr"
    return ""


def _asm_lock(s, f):
    if not s.u.locks:
        return False
    at = [x for x in (s.u.loc(n) for n in f.nodes) if not x[2]]
    a = s.u.loc(f.node)
    b = max([a[1]] + [x[1] for x in at if x[0] == a[0]])
    return any(x[0] == a[0] and a[1] <= x[1] <= b for x in s.u.locks)


def _isvol(t):
    while t.k == "arr" and t.to is not None:
        t = t.to
    return "volatile" in t.q


def _some_volatile(t, d=0):
    """멤버 중 하나라도 volatile인가. 안쪽 구조체도 본다."""
    while t is not None and t.k == "arr":
        t = t.to
    if t is None or d > 6 or t.k not in ("struct", "union") or not t.fields:
        return False
    return any(_isvol(z[0]) or _some_volatile(z[0], d + 1) for z in t.fields.values())


def _member(s, n):
    """변수에서 실제로 쓰는 멤버. ('안쪽.멤버', volatile인가). 전체를 쓰면 빈 문자열"""
    path, vol, r = [], False, n
    while True:
        p = s.parent.get(id(r))
        if isinstance(p, A.ArrayRef) and p.name is r:
            r = p
        elif isinstance(p, A.StructRef) and p.name is r and p.type == ".":
            path.append(p.field.name)
            vol = vol or _isvol(s.ex(p).t)
            r = p
        else:
            return ".".join(path), vol


def _both(p, q):
    """두 쪽이 함께 쓰는 멤버. 한쪽이 바깥 구조체 전체를 쓰면 안쪽 멤버도 함께 쓰는 것이다."""
    return sorted({a if len(a) >= len(b) else b for a in p for b in q
                   if a and b and (a == b or a.startswith(b + ".") or b.startswith(a + "."))})


def _handlers(s, f):
    """인터럽트로 등록하는 함수. 등록 함수의 인자와 벡터 표에 넣는 값에서 찾는다."""
    res = set()

    def name(n):
        while isinstance(n, (A.Cast, A.UnaryOp)):
            n = n.expr
        if isinstance(n, A.ID):
            y = s.res.get(id(n))
            if y is not None and y.kind == "func":
                res.add(n.name)
    for c in f.calls:
        if isinstance(c.name, A.ID) and REGISTER.match(c.name.name) and c.args is not None:
            for x in c.args.exprs:
                name(x)
    for n in f.nodes:
        if isinstance(n, A.Assignment) and n.op == "=" and isinstance(n.lvalue, A.StructRef):
            b = n.lvalue.name
            if isinstance(b, A.ID) and b.name == "PieVectTable":
                name(n.rvalue)
    return res


def facts(s, target):
    g = c_generator.CGenerator()
    syms = []
    for y in s.syms:
        if y.sys or y.node is None or not y.name or y.name.startswith("__cc_"):
            continue
        r = {"n": y.name, "k": y.kind, "loc": y.loc, "link": y.linkage, "def": y.isdef,
             "refs": len(y.refs), "depth": y.depth}
        if y.kind in ("var", "func") and y.linkage == "ext":
            r.update(t=tkey(y.t), q=_quals(y.t), td=_names(y.t),
                     ps=[p[0] for p in y.t.params or []] if y.t.k == "func" else [],
                     al=[g.visit(a) for a in getattr(y.node, "align", None) or []],
                     ext="extern" in y.storage, init=y.init is not None)
        if y.kind == "typedef":
            r["tn"] = s.u.loc(y.t.node)[:2] if y.t.node is not None and y.t.k in (
                "struct", "union", "enum") else None
        syms.append(r)
    tags = []
    for y in s.taglist:
        if y.sys or not y.name:
            continue
        direct = any(z.kind in ("var", "param", "func") and not z.sys and z.loc == y.loc and
                     _uses(z.t, y.t) for z in s.syms)
        tags.append({"n": y.name, "loc": y.loc, "refs": len(y.refs) + direct})
    funcs, hand = [], set()
    for f in s.funcs:
        calls, acc = [], []
        hand |= _handlers(s, f)
        for c in f.calls:
            if isinstance(c.name, A.ID):
                y = s.res.get(id(c.name))
                if y is None or y.kind == "func":
                    x = s.u.loc(c)
                    calls.append((c.name.name, x[0], x[1], x[2]))
        for n in f.nodes:
            if not isinstance(n, A.ID):
                continue
            y = s.res.get(id(n))
            if y is None or y.kind != "var" or y.sys or not (y.depth == 0 or "static" in y.storage):
                continue
            t = y.t
            while t.k == "arr":
                t = t.to
            fl = t.fields if t.k in ("struct", "union") else None
            vol = "volatile" in t.q or "_Atomic" in t.q or bool(
                fl and all(_isvol(z[0]) for z in fl.values()))
            x = s.u.loc(n)
            path, mv = _member(s, n) if fl else ("", False)
            acc.append({"m": path, "mv": mv, "n": y.name, "key": (y.name,) if y.linkage == "ext" else (y.name,) + tuple(y.loc),
                        "loc": y.loc, "def": y.isdef, "at": x, "w": _write(s, n), "vol": vol,
                        "pvol": _some_volatile(t),
                        "atomic": "_Atomic" in t.q, "const": "const" in t.q, "ptr": y.t.k == "ptr",
                        "big": t.k in ("int", "float", "ptr") and t.bits > target.word, "bits": t.bits})
        funcs.append({"n": f.name, "static": f.static, "isr": f.isr, "calls": calls, "acc": acc,
                      "locked": any(c[0] in LOCK or BIOS_LOCK.match(c[0]) for c in calls) or _asm_lock(s, f),
                      "partial": any(c[0] in PARTIAL for c in calls)})
    return {"path": s.u.path, "syms": syms, "tags": tags, "funcs": funcs, "handlers": sorted(hand),
            "attrs": {k: sorted(v) for k, v in s.u.attrs.items()},
            "ext_refs": sorted({y.name for y in s.syms if y.linkage == "ext" and y.refs})}


# --- 합쳐서 판정 ---
def is_isr(f, extra=()):
    return f["isr"] or f["n"].endswith(ENTRY) or f["n"].startswith(("ISR_", "isr_")) or f["n"] in extra


def run(units, isr_names=(), entries=(), whole=True):
    """whole: 프로젝트의 모든 소스를 분석했는가. 아니면 '쓰지 않는다'류의 판정을 낮춘다."""
    out, done = [], set()

    def add(id, y, msg="", conf=SURE, loc=None):
        f, l = loc or y["loc"]
        k = (id, f, l, msg)
        if l and k not in done:
            done.add(k)
            out.append(Finding(id, f, l, msg, conf))

    full = SURE if whole and len(units) > 1 else LIKELY
    ext, stat, tds, tags, allsym, refs_in, attrs = {}, {}, {}, {}, {}, {}, {}
    for i, u in enumerate(units):
        for nm in u["ext_refs"]:
            refs_in.setdefault(nm, set()).add(i)
        for nm, a in u["attrs"].items():
            attrs.setdefault(nm, set()).update(a)
        for y in u["syms"]:
            allsym.setdefault(y["n"], {}).setdefault((tuple(y["loc"]), y["k"]), y)
            if y["k"] in ("var", "func") and y["link"] == "ext":
                ext.setdefault(y["n"], []).append((i, y))
            elif y["k"] in ("var", "func") and y["link"] == "int":
                stat.setdefault(y["n"], {}).setdefault(tuple(y["loc"]), y)
            elif y["k"] == "typedef":
                tds.setdefault(y["n"], {}).setdefault(tuple(y["loc"]), []).append(y)
        for y in u["tags"]:
            tags.setdefault(y["n"], {}).setdefault(tuple(y["loc"]), []).append(y)

    for nm, us in ext.items():
        locs = {}
        for i, y in us:
            o = locs.setdefault(tuple(y["loc"]), y)
            if y["def"] and not o["def"]:
                locs[tuple(y["loc"])] = y
        ls = list(locs.values())
        first = ls[0]
        decl, defs = [y for y in ls if not y["def"]], [y for y in ls if y["def"]]
        for y in ls[1:]:
            if y["k"] != first["k"]:
                continue
            if not eq(first["t"], y["t"]) or first["q"] != y["q"] or first["td"] != y["td"]:
                add("declaration-mismatch", y, nm)
                add("declaration-mismatch", first, nm)
            elif any(p and q and p != q for p, q in zip(first["ps"], y["ps"])):
                add("declaration-mismatch", y, "매개변수 이름이 다르다: " + nm)
                add("declaration-mismatch", first, "매개변수 이름이 다르다: " + nm)
        if len(decl) > 1:
            for y in decl:
                add("multiple-declaration", y, nm)
        if len({tuple(y["al"]) for y in ls}) > 1:
            for y in ls:
                add("alignment-mismatch", y, nm)
        weak = "weak" in attrs.get(nm, ())
        if len(defs) > 1:
            for y in defs:
                add("definition-count", y, "정의가 %d곳에 있다: %s" % (len(defs), nm),
                    LIKELY if weak else SURE)
        at = attrs.get(nm, set())
        if defs and first["k"] == "var" and nm not in refs_in:
            add("unused-object", defs[0], nm, LIKELY if at & {"used", "section"} else full)
        if not defs and whole and len(units) > 1 and nm in refs_in:
            add("definition-count", first, "정의가 보이지 않는다: " + nm, REVIEW)
        if defs and nm != "main" and nm not in entries:
            vector = nm.endswith(ENTRY) or "interrupt" in at
            home = {i for i, y in us if y["def"]}
            if not refs_in.get(nm, set()) - home and not is_header(defs[0]["loc"][0]):
                add("could-be-static", defs[0], nm if refs_in.get(nm) else
                    nm + ": 벡터 표에서만 쓰는 인터럽트 함수로 보인다. static으로 바꾸면 연결되지 않을 수 있으니 "
                    "허용 사유를 적는 방법도 있다" if vector else
                    nm + ": 점검한 범위에 쓰는 곳이 없다. 다른 곳에서 쓰는지 확인한다", full if refs_in.get(nm) else LIKELY)

    for nm, m in tds.items():
        ls = list(m.values())
        if len(ls) > 1:
            for v in ls:
                add("typedef-name-reuse", v[0], nm)
        for (loc, k), y in allsym.get(nm, {}).items():
            if k != "typedef":
                add("typedef-name-reuse", y, nm)
                add("typedef-name-reuse", ls[0][0], nm)
        for loc, v in tags.get(nm, {}).items():
            if ls[0][0]["tn"] is None or tuple(ls[0][0]["tn"]) != loc:
                add("typedef-name-reuse", v[0], nm)
        if not any(y["refs"] for v in ls for y in v):
            add("unused-type", ls[0][0], nm, SURE if whole else LIKELY)
    for nm, m in tags.items():
        ls = list(m.values())
        if len(ls) > 1:
            for v in ls:
                add("tag-name-reuse", v[0], nm)
        for (loc, k), y in allsym.get(nm, {}).items():
            if k != "typedef" and loc not in m:
                add("tag-name-reuse", y, nm)
                add("tag-name-reuse", ls[0][0], nm)
        if not any(z["refs"] for v in ls for z in v):
            add("unused-tag", ls[0][0], nm, SURE if whole else LIKELY)
    for nm, us in ext.items():
        hit = [y for (loc, k), y in allsym.get(nm, {}).items() if y["link"] != "ext" and k != "typedef"]
        for y in hit:
            add("external-name-reuse", y, nm)
        if hit:
            for _, y in us:
                add("external-name-reuse", y, nm)
    for nm, m in stat.items():
        fs = {}
        for loc, y in m.items():
            if not is_header(loc[0]):
                fs.setdefault(loc[0], y)
        others = [y for (loc, k), y in allsym.get(nm, {}).items() if not y["link"]]
        if len(fs) > 1 or (fs and others):
            for y in list(fs.values()) + others:
                add("internal-name-reuse", y, nm)
    pre = {}
    for nm, us in ext.items():
        pre.setdefault(nm[:31], []).append(us[0][1])
    for ys in pre.values():
        if len(ys) > 1:
            for y in ys:
                add("external-name-clash", y, ", ".join(z["n"] for z in ys[:3]))

    graph, where = _calls(units)
    _recursion(graph, add)
    _isr(graph, where, add, set(isr_names) | {h for u in units for h in u.get("handlers", ())})
    return out


def _calls(units):
    g, where = {}, {}
    for u in units:
        stat = {f["n"] for f in u["funcs"] if f["static"]}
        for f in u["funcs"]:
            k = (u["path"] if f["static"] else "", f["n"])
            where.setdefault(k, f)
            e = g.setdefault(k, {})
            for c in f["calls"]:
                e.setdefault((u["path"] if c[0] in stat else "", c[0]), c)
    return g, where


def _recursion(g, add):
    """강하게 연결된 성분을 반복문으로 찾는다(Tarjan)."""
    idx, low, on, st, n, comps = {}, {}, set(), [], 0, []
    for r in g:
        if r in idx:
            continue
        work = [(r, iter(g[r]))]
        idx[r] = low[r] = n
        n += 1
        st.append(r)
        on.add(r)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in g:
                    continue
                if w not in idx:
                    idx[w] = low[w] = n
                    n += 1
                    st.append(w)
                    on.add(w)
                    work.append((w, iter(g[w])))
                    break
                if w in on:
                    low[v] = min(low[v], idx[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == idx[v]:
                    c = []
                    while True:
                        w = st.pop()
                        on.discard(w)
                        c.append(w)
                        if w == v:
                            break
                    comps.append(c)
    for c in comps:
        if len(c) > 1 or c[0] in g[c[0]]:
            m = ", ".join(sorted(x[1] for x in c))
            for k in c:
                for t, call in g[k].items():
                    if t in c and not call[3]:
                        add("recursion", None, "서로 부르는 함수: " + m, loc=(call[1], call[2]))


def _reach(g, start, stop=()):
    seen, st = set(), list(start)
    while st:
        k = st.pop()
        if k not in seen:
            seen.add(k)
            st.extend(x for x in g.get(k, ()) if x in g and x not in stop)
    return seen


def _isr(g, where, add, names):
    """인터럽트에서 닿는 함수와 나머지 함수가 함께 쓰는 변수를 찾는다."""
    roots = [k for k, f in where.items() if is_isr(f, names)]
    if not roots:
        return
    reach = _reach(g, roots)
    main = _reach(g, [k for k in g if k not in reach], roots)
    acc = {}
    for k, f in where.items():
        for x in f["acc"]:
            a = acc.setdefault(x["key"], {"y": x, "isr": [], "main": []})
            if x["def"] and not a["y"]["def"]:
                a["y"] = x
            if k in reach:
                a["isr"].append((f, x))
            if k in main:
                a["main"].append((f, x))
        if k in reach:
            for c in f["calls"]:
                if (c[0] in ISR_BLOCK or BIOS_BLOCK.match(c[0])) and not c[3]:
                    add("isr-blocking-call", None, "%s (인터럽트에서 닿는 %s 안)" % (c[0], f["n"]),
                        loc=(c[1], c[2]))
    for a in acc.values():
        y = a["y"]
        if not a["isr"] or not a["main"] or y["const"]:
            continue
        iw = any(x["w"] for _, x in a["isr"])
        if not iw and not any(x["w"] for _, x in a["main"]):
            continue
        if not y["vol"]:
            conf, more = LIKELY if y["ptr"] else SURE, ""
            if y["pvol"]:           # 어느 멤버를 함께 쓰는지 본다
                p, q = ({x["m"] for _, x in a[k] if not x["mv"]} for k in ("isr", "main"))
                both = _both(p, q)
                if both:
                    more = "; volatile이 없는 멤버: " + ", ".join(both)
                elif p or q:        # 공용체나 비트 필드는 이름이 달라도 같은 메모리일 수 있다
                    conf, more = LIKELY, "; 일부 멤버에만 volatile이 있다. 같은 메모리를 함께 쓰는지 확인한다"
                else:
                    conf = None     # 양쪽 모두 volatile 멤버만 쓴다
            if conf:
                add("isr-shared-not-volatile", y, "%s: 인터럽트 쪽 %s와 %s에서 함께 쓴다%s" % (
                    y["n"], a["isr"][0][0]["n"], a["main"][0][0]["n"], more), conf)
        for f, x in a["main"]:
            if f["locked"] or x["at"][2] or x["atomic"]:
                continue
            weak = "; 막은 우선순위보다 높은 인터럽트에서 쓰는지 확인한다" if f["partial"] else ""
            if x["w"] == "rmw" and iw:
                add("isr-nonatomic-access", None, "%s를 읽고 바꾸는 사이에 인터럽트가 들어올 수 있다%s" % (x["n"], weak),
                    REVIEW if weak else LIKELY, x["at"][:2])
            elif x["big"] and (x["w"] or iw):
                add("isr-nonatomic-access", None, "%s는 %d비트라 나눠서 읽고 쓴다%s" % (x["n"], x["bits"], weak),
                    REVIEW if weak else LIKELY, x["at"][:2])
