"""파일별 분석을 병렬로 돌리고 결과를 합친다."""
import concurrent.futures as cf
import csv
import fnmatch
import glob
import hashlib
import json
import os
import pickle
import re
import sys

from . import build, external, ti, tools
from .common import LIKELY, REVIEW, SURE, Finding, Target, load_checks
from .pyc import ROOT, VERSION

FORMAT = "1"
RANK = {SURE: 0, LIKELY: 1, REVIEW: 2}
COMPAT = os.path.join(ROOT, "compat", "include")
ALLOW = re.compile(r"c-check:\s*allow\s+([\w,-]+)\s*(.*?)\s*(?:\*/|$)")


def norm(p):
    return os.path.normpath(p).replace("\\", "/")


def read(p):
    with open(p, "rb") as f:
        b = f.read()
    for e in ("utf-8-sig", "cp949"):
        try:
            return b.decode(e)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


class Job(object):
    """작업 프로세스에 넘기는 설정."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def _excluded(p, pats, root):
    q = norm(p).lower()
    r = norm(root).lower().rstrip("/") + "/"
    rel = q[len(r):] if q.startswith(r) else q
    return any(fnmatch.fnmatch(rel, x) or fnmatch.fnmatch(q, x) for x in pats)


def analyze(job, path, flags):
    """파일 하나를 분석한다. 별도 프로세스에서 실행된다."""
    sys.setrecursionlimit(20000)
    res = {"path": norm(path), "findings": [], "facts": None, "files": [], "lost": [], "notes": [],
           "ok": False, "funcs": [], "ran": [], "cached": False, "active": {}}
    fl = flags if any(f.startswith("-std=") for f in flags) else flags + ["-std=c11"]
    fl = fl + ["-I", COMPAT]
    cwd = job.root
    if not job.gcc:
        res["notes"].append("gcc가 없어 전처리 전 원본만 점검했다")
        res["files"] = [res["path"]]
        return res
    if job.ti is not None:
        t = job.ti.get(tuple(ti.split(flags)[0]))
        if not t:
            res["notes"].append("전처리 실패: TI 컴파일러로 준비하지 못했다")
            res["files"] = [res["path"]]
            return res
        cmd = [job.gcc] + ti.pp_flags(job.ticc, t[0], flags, lambda p: _under(job.sysinc, p)) + ["-E", "-dD", path]
        job.target = t[1]
    else:
        cmd = [job.gcc] + job.flags + fl + ["-E", "-dD", path]
    c, pp, err = tools.run(cmd, 120, cwd=cwd)
    if c is None or c != 0:
        m = re.search(r"(?:fatal )?error: (.*)", err)
        res["notes"].append("전처리 실패: " + (m.group(1) if m else err.strip()[:160]))
        res["files"] = [res["path"]]
        if not pp:
            return res
    files, seen = [], {}
    for m in re.finditer(r'^# \d+ "((?:\\.|[^"\\])*)"', pp, re.M):
        f = norm(m.group(1).replace("\\\\", "\\"))
        if f.startswith("<") or f in seen:
            continue
        a = f if os.path.isabs(f) else norm(os.path.join(cwd, f))
        seen[f] = a
        if not is_sys(job, a) and os.path.isfile(a):
            files.append(a)
    res["files"] = files
    h = hashlib.sha256()
    for x in [FORMAT, VERSION, job.key, repr(fl), pp]:
        h.update(x.encode("utf-8", "replace"))
    for f in files:
        with open(f, "rb") as g:
            h.update(g.read())
    cache = os.path.join(job.cache, h.hexdigest()[:40] + ".pkl")
    if job.use_cache and os.path.isfile(cache):
        try:
            with open(cache, "rb") as g:
                r = pickle.load(g)
            r["cached"] = True
            return r
        except (OSError, pickle.PickleError, EOFError, AttributeError, ImportError):
            pass
    _self(job, res, pp, seen, files)
    (_ti_tools if job.ti is not None else _tools)(job, res, path, fl if job.ti is None else flags, cwd)
    # 시간 초과처럼 다시 하면 될 수 있는 실패는 저장하지 않는다.
    fatal = any("전처리 실패" in n or "실행 실패" in n for n in res["notes"])
    if not fatal and job.use_cache:
        try:
            os.makedirs(job.cache, exist_ok=True)
            tmp = cache + ".%d" % os.getpid()
            with open(tmp, "wb") as g:
                pickle.dump(res, g, 4)
            os.replace(tmp, cache)
        except OSError:
            pass
    return res


def _under(dirs, p):
    q = norm(p).lower() + "/"
    return any(q.startswith(x) for x in dirs)


def is_sys(job, p):
    q = norm(p).lower()
    return _under(job.sysinc, p) or q.startswith(norm(COMPAT).lower()) or \
        _excluded(p, job.exclude, job.root)


def _self(job, res, pp, seen, files):
    from .c import ast_rules, front, sema, type_rules, xtu
    lines = {}

    def raw(f, n):
        if f not in lines:
            try:
                lines[f] = read(f).split("\n")
            except OSError:
                lines[f] = []
        return lines[f][n - 1] if 0 < n <= len(lines[f]) else ""

    # 상대 경로를 절대 경로로 바꿔 파일 이름을 하나로 맞춘다.
    def fix(m):
        f = norm(m.group(2).replace("\\\\", "\\"))
        return m.group(1) + '"' + seen.get(f, f) + '"' + m.group(3)
    pp = re.sub(r'^(# \d+ )"((?:\\.|[^"\\])*)"(.*)$', fix, pp, flags=re.M)
    out = []
    try:
        u = front.load(res["path"], pp, lambda p: is_sys(job, p) or p.startswith("<"), raw,
                       job.words)
        s = sema.Sema(u, job.target)
        type_rules.TypeRules(s, out).run()
        mac = {}
        for nm, mf, ml in dict.fromkeys(u.defs):
            mac.setdefault(nm[:63], []).append((nm, mf, ml))
        ast_rules.AstRules(s, out, mac).run()
        res["active"] = {k: sorted(v) for k, v in u.active.items()}
        res["facts"] = xtu.facts(s, job.target)
        for f in s.funcs:
            a = u.loc(f.node)
            b = max([a[1]] + [x[1] for x in (u.loc(n) for n in f.nodes) if x[0] == a[0] and not x[2]])
            res["funcs"].append((a[0], a[1], b, f.name))
        for f, l, w in u.ext:
            out.append(Finding("language-extension", f, l, w))
        res["lost"] = [x for x in u.lost]
        if u.error:
            res["notes"].append("구문 분석 실패: " + u.error)
        res["ok"] = u.ast is not None and not u.error
        res["ran"].append("self")
        res["pp"] = u.text if job.vendor != "gcc" else ""
        res["map"] = [(m[0], m[1]) for m in u.map] if job.vendor != "gcc" else []
    except RecursionError:
        res["notes"].append("구문이 너무 깊어 분석하지 못했다")
    except Exception as e:      # 한 파일의 오류로 전체를 멈추지 않는다
        res["notes"].append("내부 오류: %s: %s" % (type(e).__name__, str(e)[:160]))
        if job.debug:
            raise
    res["findings"] += out


def _converted(job, res, path):
    """확장 문법을 바꾼 전처리 결과를 파일로 쓴다. (파일, 줄마다의 원래 위치)"""
    t = os.path.join(job.cache, hashlib.md5(path.encode("utf-8")).hexdigest() + ".i")
    os.makedirs(job.cache, exist_ok=True)
    last, o = (None, -1), ["typedef int __cc_unknown_t; extern __cc_unknown_t __cc_unknown_v;"]
    at = [(res["path"], 0)]
    for (f, l), x in zip(res["map"], res["pp"].split("\n")):
        if not x.strip():
            continue
        if (f, l) != (last[0], last[1] + 1):
            o.append('# %d "%s"' % (l, f))
            at.append((f, l))
        # 정적 변수의 초깃값에도 쓰이므로 상수로 되돌린다.
        o.append(re.sub(r"\b__cc_(true|false)\b", lambda m: "((_Bool)%d)" % (m.group(1) == "true"), x))
        at.append((f, l))
        last = (f, l)
    with open(t, "w", encoding="utf-8") as g:
        g.write("\n".join(o) + "\n")
    return t, at


def _ti_tools(job, res, path, fl, cwd):
    """TI 컴파일러의 경고를 읽고, gcc와 clang-tidy에는 변환한 코드를 준다."""
    f, bad = ti.compile(job.ticc, fl, path, job.cache, cwd)
    res["ran"].append("ti")
    if res.get("pp"):
        res["pp"] = re.sub(r"\b__int128\b", "long long", res["pp"])
        src, at = _converted(job, res, path)
        mac = job.ti[tuple(ti.split(fl)[0])][2]
        gf = ti.gcc_flags(job.vendor, mac)
        g, b = external.gcc(job.gcc, src, gf, cwd, job.analyzer and not job.fast, True,
                            extra=["-Wno-error=implicit-function-declaration", "-Wno-error=int-conversion",
                                   "-Wno-error=incompatible-pointer-types", "-Wno-builtin-declaration-mismatch"])
        g = [x for x in g if x.id != "implicit-function"]       # TI 컴파일러가 내장 함수까지 알고 판정한다
        small, ran = job.vendor in ti.INT16, ["gcc"]
        if job.analyzer and not job.fast:
            ran.append("analyzer")

        def skipped(b, name):
            """TI로는 컴파일되는데 자료형 크기가 다른 대신 분석에서만 실패했으면 분석 실패가 아니라 건너뜀이다."""
            if small and b and not bad:
                return ["참고: 자료형 크기가 달라 %s로 대신 분석하지 못했다" % name], True
            return b, False
        b, no = skipped(b, "gcc")
        res["ran"] += [] if no else ran
        g = [] if no else g
        if job.tidy and not job.fast:
            cf_ = ["-x", "cpp-output", "-std=gnu11"] + [x for x in gf if x[:2] == "-f" and (
                not small or x.endswith("signed-char"))] + ([] if small else [x for x in gf if x[:2] == "-m"])
            h, b2 = external.tidy(job.tidy, src, cf_, [], cwd, job.checks,
                                  "msp430" if small else "arm-none-eabi", where=at)
            b2, no = skipped(b2, "clang-tidy")
            g += [] if no else h
            b += b2
            res["ran"] += [] if no else ["tidy"]
        if job.vendor in ti.INT16:
            exact = [x for x in g if x.tool.startswith("clang-tidy")] if job.vendor == "ti-msp430" else []
            g = exact + external.substitute([x for x in g if x not in exact])
        f += g
        bad += b
    res.pop("pp", None)
    res.pop("map", None)
    for x in f:
        if x.id in external.NOISY and x.tool.startswith("gcc") and res["ok"] and not res["lost"]:
            continue
        if not is_sys(job, x.file):
            res["findings"].append(x)
    res["notes"] += bad


def _tools(job, res, path, fl, cwd):
    src, pre, at = path, False, None
    if job.vendor != "gcc" and res.get("pp"):
        # 확장 문법을 바꾼 전처리 결과를 gcc에 준다.
        (src, at), pre = _converted(job, res, path), True
    res.pop("pp", None)
    res.pop("map", None)
    f, bad = external.gcc(job.gcc, src, job.flags + fl, cwd, job.analyzer and not job.fast, pre)
    res["ran"].append("gcc")
    if job.analyzer and not job.fast:
        res["ran"].append("analyzer")
    if job.tidy and not job.fast:
        a = job.flags + fl
        if pre:         # 전처리가 끝난 파일이라 헤더와 매크로 옵션은 필요 없다
            a = ["-x", "cpp-output"] + [x for x in a if x.startswith(("-m", "-std", "-f"))]
        g, b = external.tidy(job.tidy, src, a, [] if pre else job.sysdirs, cwd, job.checks, job.triple, where=at)
        f += g
        bad += b
        res["ran"].append("tidy")
    for x in f:
        # 자체 자료형 점검이 끝난 파일에서는 gcc의 변환 경고를 겹쳐 내지 않는다.
        if x.id in external.NOISY and x.tool.startswith("gcc") and res["ok"] and not res["lost"]:
            continue
        if job.vendor != "gcc" and x.id == "implicit-function" and re.search(r"['\u2018]__", x.msg):
            continue                # Keil·IAR의 내장 함수
        if not is_sys(job, x.file):
            res["findings"].append(x)
    res["notes"] += bad


# --- 대응표 ---
def rulepack(path=None):
    """비공개 번호 대응표. 없으면 None."""
    for p in [path, os.environ.get("C_CHECK_RULEPACK"), os.path.join(tools.home(), "rulepack")]:
        if not p:
            continue
        p = os.path.join(p, "map.csv") if os.path.isdir(p) else p
        if os.path.isfile(p):
            with open(p, encoding="utf-8-sig", newline="") as f:
                return {r["check_id"]: r for r in csv.DictReader(f)}, p
    return None, None


def load_config(root, path=None):
    p = path or os.path.join(root, ".c-check.json")
    if not os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8-sig") as f:
        c = json.load(f)
    known = {"edition", "gcc", "flags", "vendor", "include", "define", "sources", "exclude", "isr",
             "entries", "build", "build_target", "ti_cgt", "ti_vars", "disable", "bool_types", "rulepack", "jobs",
             "gate"}
    bad = sorted(set(c) - known - {k for k in c if k.startswith("//")})
    if bad:
        raise ValueError("설정 파일에 모르는 항목이 있다: " + ", ".join(bad))
    return c


class Scan(object):
    def __init__(self, root, config, opts):
        self.root, self.cfg, self.o = os.path.abspath(root), config, opts
        self.checks = load_checks()
        self.notes, self.errors = [], []
        self.findings, self.units, self.files = [], [], []
        self.tool = {}

    # --- 준비 ---
    def sources(self, paths):
        c = self.cfg
        db, vendor = {}, c.get("vendor")
        b = self.o.get("build") or c.get("build")
        if b:
            b = b if os.path.isabs(b) else os.path.join(self.root, b)
        else:
            hit = build.detect(self.root)
            for k in ("compile_commands.json", ".uvprojx", ".ewp", ".cproject"):
                if len(hit[k]) == 1:
                    b = hit[k][0]
                    self.notes.append("빌드 설정을 자동으로 찾았다: " + os.path.relpath(b, self.root))
                    break
                if len(hit[k]) > 1:
                    self.notes.append("빌드 설정이 여럿이라 쓰지 않았다. --build로 고른다: " + ", ".join(
                        os.path.relpath(x, self.root) for x in hit[k][:4]))
                    break
        if b:
            fn = build.keil if b.lower().endswith(".uvprojx") else \
                build.iar if b.lower().endswith(".ewp") else build.compile_commands
            args = (b, c.get("build_target")) if fn is not build.compile_commands else (b,)
            if os.path.basename(b).lower() == ".cproject":
                tv = dict(c.get("ti_vars") or {})
                if c.get("ti_cgt"):
                    tv.setdefault("CG_TOOL_ROOT", c["ti_cgt"])
                fn, args = build.ccs, (b, c.get("build_target"), tv)
            db, v, n = fn(*args)
            vendor = vendor or v
            if getattr(v, "left", None):
                self.errors.append("프로젝트의 경로 변수를 바꾸지 못했다: " + ", ".join(v.left))
            self.notes += n
        self.vendor = vendor or "gcc"
        if self.vendor not in ("gcc", "keil", "iar") and self.vendor not in ti.FAMILY:
            raise ValueError("설정 파일의 vendor를 알 수 없다: %s" % self.vendor)
        self.db = {norm(k).lower(): (k, v) for k, v in db.items()}
        excl = [x.replace("\\", "/").lower() for x in c.get("exclude", [])]
        self.exclude = excl
        res = []
        if paths:
            for p in paths:
                p = os.path.abspath(p)
                if os.path.isdir(p):
                    res += [x for x in glob.glob(os.path.join(p, "**", "*"), recursive=True)
                            if x.lower().endswith((".c", ".h"))]
                elif os.path.isfile(p):
                    res.append(p)
                else:
                    raise ValueError("파일이 없다: " + p)
        elif c.get("sources"):
            for g in c["sources"]:
                res += glob.glob(os.path.join(self.root, g), recursive=True)
        elif db:
            res = list(db)
        else:
            res = [x for x in glob.glob(os.path.join(self.root, "**", "*"), recursive=True)
                   if x.lower().endswith((".c", ".h"))]
        cpp = [x for x in res if x.lower().endswith((".cpp", ".cc", ".cxx", ".hpp"))]
        if cpp:
            self.notes.append("C++ 파일 %d개는 점검하지 않았다" % len(cpp))
        out, seen = [], set()
        for x in res:
            k = norm(x).lower()
            if k in seen or not x.lower().endswith((".c", ".h")) or _excluded(x, excl, self.root) or \
                    "/.c-check/" in k:
                continue
            seen.add(k)
            out.append(os.path.normpath(x))
        self.whole = not paths
        return [x for x in out if x.lower().endswith(".c")], [x for x in out if x.lower().endswith(".h")]

    def prepare(self, srcs):
        c, o = self.cfg, self.o
        istig = self.vendor in ti.FAMILY
        fl = ti.flags(c.get("flags", []), self.root) if istig else list(c.get("flags", []))
        for d in c.get("define", []) + (o.get("define") or []):
            fl.append("-D" + d)
        for d in c.get("include", []) + (o.get("include") or []):
            fl += ["-I", d if os.path.isabs(d) else os.path.join(self.root, d)]
        allf = fl + [x for v in self.db.values() for x in v[1]]
        g = o.get("gcc") or c.get("gcc")
        arm = any(x.startswith(("-mcpu=cortex", "-mthumb", "-march=armv")) for x in allf)
        rv = any(x.startswith("-march=rv") for x in allf)
        if g:
            import shutil
            g = g if os.path.isfile(g) else shutil.which(g)
            if not g:
                raise ValueError("지정한 gcc를 찾을 수 없다")
        elif rv:
            for p in ("riscv-none-elf-", "riscv32-unknown-elf-", "riscv64-unknown-elf-", "riscv64-elf-"):
                g = g or tools.find_gcc(p)
        else:
            g = tools.find_gcc()
            if not g and not arm:
                g = tools.find_gcc("")
                if g:
                    self.notes.append("ARM용 gcc가 없어 PC용 gcc를 썼다. 자료형 크기가 실제 제품과 다를 수 있다")
        self.gcc = g
        self.flags = fl
        mac, inc = {}, []
        probe = [x for x in allf if x.startswith("-m") or build.KEEP_F.match(x)]
        probe = [] if istig else list(dict.fromkeys(probe))
        if g:
            mac, inc, err = tools.gcc_info(g, probe)
            if mac is None:
                self.errors.append("gcc가 옵션을 받아들이지 않는다: " + err.strip()[:200])
                mac = {}
            self.tool["gcc"] = tools.version(g) + " (" + g + ")"
            if not probe and not istig and "arm" in os.path.basename(g):
                self.notes.append("CPU 옵션이 없다. 설정 파일의 flags에 -mcpu를 적으면 결과가 정확해진다")
        else:
            self.errors.append("gcc를 찾을 수 없어 구문·자료형·실행 경로 점검을 하지 못했다")
        self.target = Target(mac)
        tis, ticc = self.prepare_ti(srcs, fl) if istig else (None, None)
        self.tis, self.ticc = tis, ticc
        an = bool(g) and not o.get("fast") and tools.has_analyzer(g)
        if g and not o.get("fast") and not an:
            self.notes.append("이 gcc는 -fanalyzer를 지원하지 않는다")
        td = None if o.get("fast") else tools.find_tidy()
        ck = []
        if td:
            ck = external.tidy_checks(td)
            self.tool["clang-tidy"] = tools.version(td) + " (" + td + ")"
        elif not o.get("fast"):
            self.notes.append("clang-tidy가 없어 해당 점검을 하지 못했다")
        self.analyzer, self.tidy = an, td
        triple = "arm-none-eabi" if g and "arm" in os.path.basename(g) else \
            "riscv32-unknown-elf" if rv else tools.run([g, "-dumpmachine"], 30)[1].strip() if g else ""
        from .c import sema
        extra = c.get("bool_types", [])
        sema.BOOL_NAMES.update(extra)
        key = json.dumps([self.tool, self.flags, self.exclude, ck, bool(an), bool(o.get("fast")), self.vendor,
                          sorted(extra), _code_hash()], sort_keys=True)
        return Job(root=self.root, gcc=g, flags=fl, tidy=td, checks=ck, analyzer=an, fast=bool(o.get("fast")),
                   ti=tis, ticc=ticc, words=(ti.FAMILY[self.vendor][2] + " " + ti.WORDS[self.vendor]).split() if istig else None,
                   sysdirs=inc, sysinc=[norm(x).lower().rstrip("/") + "/" for x in (
                       ti.sdk(ticc, self.root) + [os.path.join(self.root, ".c-check")] if ticc else inc)],
                   exclude=self.exclude, target=self.target, triple=triple, vendor=self.vendor,
                   cache=os.path.join(self.root, ".c-check", "cache"), use_cache=not o.get("no_cache"),
                   key=key, debug=o.get("debug"), bools=extra)

    def prepare_ti(self, srcs, fl):
        """옵션 조합마다 TI 컴파일러의 매크로와 자료형 크기를 읽는다."""
        want = getattr(self.vendor, "want", "")
        exe, v, msg = ti.find(self.vendor, want, self.cfg.get("ti_cgt"))
        if not exe:
            self.errors.append(msg)
            return {}, None
        if msg:
            self.notes.append(msg)
        self.tool["ti"] = "%s %s (%s)" % (ti.FAMILY[self.vendor][1], v, exe)
        self.notes.append("외부 라이브러리로 보고 점검하지 않은 폴더: %s. 준수 평가에서 빼려면 따로 기록한다" % ", ".join(
            ti.sdk(exe, self.root)))
        self.notes.append("구문과 실행 경로는 gcc%s로 대신 분석했다. 정렬, 내장 함수, 최적화의 영향은 확인하지 못한다" % (
            "와 clang-tidy" if not self.o.get("fast") else ""))
        res = {}
        for s in srcs:
            k = self.db.get(norm(s).lower())
            own = tuple(ti.split((k[1] if k else []) + fl)[0])
            if own in res:
                continue
            pre, mac, err = ti.predef(exe, list(own), os.path.join(self.root, ".c-check", "cache"))
            if err:
                self.errors.append(err)
                res[own] = None
                continue
            res[own] = (pre, Target(mac).ti(self.vendor, mac), mac)
        ok = [x for x in res.values() if x]
        if ok:
            self.target = ok[0][1]
        if not any(x.startswith(("-m", "-v", "--silicon")) for own in res for x in own):
            self.notes.append("CPU 옵션이 없다. 설정 파일의 flags에 적으면 결과가 정확해진다")
        return res, exe

    # --- 실행 ---
    def run(self, paths):
        from .c import lex, text_rules, xtu
        srcs, hdrs = self.sources(paths)
        if not srcs and not hdrs:
            raise ValueError("점검할 C 파일이 없다")
        job = self.prepare(srcs)
        n = max(1, min(int(self.o.get("jobs") or self.cfg.get("jobs") or (os.cpu_count() or 2) - 1), 61))
        todo = []
        for s in srcs:
            k = self.db.get(norm(s).lower())
            if self.db and not k:
                self.notes.append("빌드 설정에 없는 파일이라 공통 옵션만 썼다: " + os.path.relpath(s, self.root))
            todo.append((s, (k[1] if k else []) + (job.flags if job.ti is not None else [])))
        if len(todo) > 1 and n > 1:
            with cf.ProcessPoolExecutor(min(n, len(todo)), initializer=_init, initargs=(job.bools,)) as ex:
                fs = [ex.submit(analyze, job, s, f) for s, f in todo]
                self.units = [f.result() for f in fs]
        else:
            self.units = [analyze(job, s, f) for s, f in todo]
        files = {}
        for u in self.units:
            for f in u["files"]:
                files.setdefault(norm(f).lower(), norm(f))
        for h in hdrs:
            files.setdefault(norm(h).lower(), norm(h))
        self.files = sorted(files.values())
        texts, fs = {}, []
        for f in self.files:
            texts[f] = lex.Source(read(f), f)
        act = {}
        for u in self.units:
            for k, v in u["active"].items():
                act.setdefault(k.lower(), set()).update(v)
        for f, t in texts.items():
            if f.lower() in act:
                t.dead = text_rules.dead_ranges(t, act[f.lower()])
        known = {}
        for s in texts.values():
            for m, p, _ in s.macros():
                known[m.text] = p is not None
        for s in texts.values():
            fs += text_rules.run(s, self.target, known)
        x, self.idle_macros, skipped = text_rules.project(
            list(texts.values()), self.whole, self.other_names())
        fs += x
        self.macro_part = bool(skipped)
        if skipped:
            self.notes.append("헤더에서 쓰지 않는 매크로는 전체 점검에서만 확인한다. 이번에는 %d개를 판정하지 않았다" % skipped)
        for u in self.units:
            fs += u["findings"]
        fx = [u["facts"] for u in self.units if u["facts"]]
        whole = self.whole and all(u["ok"] for u in self.units)
        fs += xtu.run(fx, set(self.cfg.get("isr", [])) | self.bios_isr(), set(self.cfg.get("entries", [])), whole)
        self.texts = texts
        self.merge(fs)
        self.complete = all(u["ok"] and not u["lost"] and not any(
            n.startswith(("전처리 실패", "내부 오류", "gcc", "clang-tidy", "TI 컴파일러 실행 실패")) for n in u["notes"])
            for u in self.units) and not self.errors

    def other_names(self):
        """점검하지 않는 어셈블리, C++, 링커 파일에 나온 이름. 매크로를 거기서 쓸 수 있다."""
        res = set()
        if self.whole:
            for d, ds, fs in os.walk(self.root):
                ds[:] = [x for x in ds if x not in (".git", ".c-check", "node_modules")]
                for f in fs:
                    p = os.path.join(d, f)
                    if f.lower().endswith((".s", ".asm", ".sa", ".inc", ".cpp", ".cc", ".cxx", ".hpp", ".ld", ".lds",
                                           ".cmd", ".icf", ".sct")) and os.path.getsize(p) < 4 << 20:
                        # 주석과 문자열에 나온 이름은 쓴 것이 아니다.
                        t = re.sub(r"\\\r?\n", " ", read(p))
                        t = re.sub(r"/\*.*?\*/|//[^\n]*|'(?:\\.|[^'\\\n])'|\"(?:\\.|[^\"\\\n])*\"", " ", t,
                                   flags=re.S)
                        if f.lower().endswith((".s", ".asm", ".sa", ".inc")):
                            # 줄 주석: TI와 Keil·IAR은 ;, GNU ARM은 @. GNU에서 ;는 문장을 나눈다.
                            t = re.sub(r"@[^\n]*" if self.vendor == "gcc" else r";[^\n]*", " ", t)
                        res |= set(re.findall(r"[A-Za-z_]\w*", t))
        return res

    def bios_isr(self):
        """SYS/BIOS 설정 파일(.cfg)에 적힌 인터럽트 함수."""
        res = set()
        if self.vendor in ti.FAMILY:
            for p in glob.glob(os.path.join(self.root, "*.cfg")) + glob.glob(os.path.join(self.root, "*", "*.cfg")):
                res |= set(re.findall(r"\b(?:Hwi|Swi|Timer|Clock)\.create\([^;]*?[\"']&(\w+)[\"']", read(p)))
        return res

    def merge(self, fs):
        by, order = {}, {"H": 0, "M": 1, "L": 2}
        low = {k.lower(): k for k in self.texts}
        dis = set(self.cfg.get("disable", []))
        spans = {}
        for u in self.units:
            for f, a, b, n in u["funcs"]:
                spans.setdefault(f.lower(), set()).add((a, b, n))
        ok = []
        for f in fs:
            k = low.get(norm(f.file).lower())
            if f.id in dis or f.id not in self.checks or k is None:
                continue
            f.file = k
            if any(a < f.line < b for a, b in self.texts[k].dead):
                f.conf = REVIEW
                f.msg = (f.msg + " (이번 설정에서는 꺼진 코드)").strip()
            ok.append(f)
        for f in self.collapse(ok):
            k = f.file
            key = (f.id, k, f.line)
            o = by.get(key)
            if o is None:
                by[key] = f
                continue
            if RANK[f.conf] < RANK[o.conf]:
                o.conf = f.conf
            if f.tool not in o.tool.split(", "):
                o.tool += ", " + f.tool
            o.cwe = sorted(set(o.cwe) | set(f.cwe))
            if f.msg and f.msg != o.msg and f.tool == "self" and len(o.msg) < 160 and f.msg not in o.msg:
                o.msg = (o.msg + "; " + f.msg) if o.msg else f.msg
            elif not o.msg:
                o.msg = f.msg
            o.col = o.col or f.col
            o.n = max(o.n, f.n)
        seen = {}
        self.allowed = []
        res = []
        for f in sorted(by.values(), key=lambda x: (x.file, x.line, x.id)):
            t = self.texts[f.file].lines
            f.text = t[f.line - 1].strip() if 0 < f.line <= len(t) else ""
            for a, b, n in spans.get(f.file.lower(), ()):
                if a <= f.line <= b:
                    f.func = n
            rel = norm(os.path.relpath(f.file, self.root))
            # 허용 주석을 달아도 같은 지적으로 본다.
            code = re.sub(r"/\*\s*c-check:.*?(\*/|$)|//\s*c-check:.*$", "", f.text)
            base = "|".join([f.id, rel, f.func, re.sub(r"\s+", "", code)])
            i = seen[base] = seen.get(base, 0) + 1
            f.fp = hashlib.sha1((base + "|%d" % i).encode("utf-8")).hexdigest()[:16]
            f.cwe = f.cwe or self.checks[f.id].cwe
            a = self.allow(f, t)
            if a is not None:
                f.state = "allowed" if a else "allowed-no-reason"
                self.allowed.append((f, a))
                if a:
                    continue
            res.append(f)
        res.sort(key=lambda x: (RANK[x.conf], order[self.checks[x.id].severity], x.file, x.line))
        self.findings = res

    def collapse(self, fs):
        """매크로 본문의 문제를 쓰는 곳마다 되풀이하지 않고 정의한 곳에 한 번만 낸다."""
        defs, uses, on = {}, {}, {}
        for p, t in self.texts.items():
            for n, _, body in t.macros():
                if body and not any(a < n.line < b for a, b in t.dead):
                    defs.setdefault(n.text, (p, n.line))
        for p, t in self.texts.items():
            for x in t.toks:
                if x.kind == "id" and x.text in defs and not any(a < x.line < b for a, b in t.dead):
                    uses.setdefault(x.text, set()).add((p, x.line))
                    on.setdefault((p, x.line), set()).add(x.text)
        grp = {}
        for f in fs:
            for m in sorted(on.get((f.file, f.line), ())):
                grp.setdefault((m, f.id, f.msg), {})[(f.file, f.line)] = f
        gone, new = set(), []
        for (m, i, msg), at in sorted(
                grp.items(), key=lambda x: (-len(x[1]), x[0])):       # 실행할 때마다 같은 매크로를 고른다
            left = {k: f for k, f in at.items() if id(f) not in gone}
            if len(left) >= 3 and len(at) >= 0.7 * len(uses[m]):
                f = next(iter(left.values()))
                p, l = defs[m]
                g = Finding(i, p, l, ("매크로 %s를 펼친 %d곳에서 나온다. " % (m, len(left)) + msg).strip(),
                            f.conf, 0, f.tool, f.cwe)
                g.n = sum(x.n for x in left.values())
                new.append(g)
                gone.update(id(x) for x in left.values())
        return [f for f in fs if id(f) not in gone] + new

    def allow(self, f, lines):
        for i in (f.line - 1, f.line - 2):
            if 0 <= i < len(lines):
                m = ALLOW.search(lines[i])
                if m and f.id in m.group(1).split(","):
                    if i == f.line - 2 and not re.match(r"\s*(/\*|//)", lines[i]):
                        continue
                    return m.group(2)
        return None

    def coverage(self):
        """점검 ID마다 이번 실행에서 무엇으로 점검했는지."""
        ran = set()
        for u in self.units:
            ran |= set(u["ran"])
        full = {r for r in ran if all(r in u["ran"] for u in self.units)}
        res = {}
        for i, c in self.checks.items():
            by = []
            for m in c.method:
                if m == "text":
                    by.append("원본")
                elif m in ("ast", "type", "xtu", "flow") and "self" in full:
                    by.append("구문·자료형")
                elif m == "gcc" and "gcc" in full:
                    by.append("gcc")
                    if "ti" in full and i in {x[0] for x in ti.DIAG.values()}:
                        by.append("TI 컴파일러")
                elif m == "tidy" and "tidy" in full:
                    by.append("clang-tidy")
            by = list(dict.fromkeys(by))
            # 이 점검에 쓰는 도구 중 실행되지 않은 것. gcc는 실행 경로 분석을 따로 본다.
            lack = [n for m, n in (("gcc", "gcc"), ("tidy", "clang-tidy")) if m in c.method and m not in full]
            if "gcc" in full and "analyzer" not in full and i in external.PATH_IDS:
                lack.append("gcc 실행 경로 분석")
            need = [x for x in ("ai", "human") if x in c.method]
            if i in self.cfg.get("disable", []):
                st = "끔"
            elif by and "ai" in need:
                st = "일부 점검, AI 검토 필요"
            elif i == "unused-macro" and self.macro_part:
                st = "헤더는 전체 점검에서만 확인"
            elif by and lack:
                st = "일부 도구로만 점검"
            elif by:
                st = "점검함"
            elif "ai" in need:
                st = "AI 검토 필요"
            elif "human" in need:
                st = "사람 확인 필요"
            else:
                st = "점검 안 함"
            res[i] = (st, by)
        return res


def _init(bools):
    from .c import sema
    sema.BOOL_NAMES.update(bools)


def _code_hash():
    """점검 결과를 바꿀 수 있는 파일의 해시. 줄바꿈 차이는 무시한다."""
    h = hashlib.sha1()
    ps = [os.path.join(ROOT, "data", "checks.tsv"), os.path.join(ROOT, "scripts", "scan.py")]
    for top in ("checker", "compat"):
        for d, _, fs in sorted(os.walk(os.path.join(ROOT, top))):
            ps += [os.path.join(d, f) for f in sorted(fs) if f.endswith((".py", ".h"))]
    for p in ps:
        with open(p, "rb") as g:
            h.update(g.read().replace(b"\r\n", b"\n"))
    return h.hexdigest()
