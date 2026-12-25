"""빌드 설정(compile_commands.json, Keil, IAR, TI CCS)에서 파일별 옵션을 읽는다."""
import fnmatch
import glob
import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote

from . import ti

KEEP2 = ("-I", "-isystem", "-iquote", "-D", "-U", "-include", "-imacros")
KEEP_F = re.compile(r"^-f(?:no-)?(?:short-enums|unsigned-char|signed-char|unsigned-bitfields|"
                    r"signed-bitfields|short-wchar|pack-struct.*|ms-extensions|plan9-extensions)$")


def split_cmd(s):
    """Windows 경로의 역슬래시를 보존하며 명령을 나눈다."""
    out, cur, q, has = [], "", None, False
    i = 0
    while i < len(s):
        c = s[i]
        if q:
            if c == "\\" and i + 1 < len(s) and s[i + 1] == q:
                cur += q
                i += 1
            elif c == q:
                q = None
            else:
                cur += c
        elif c == "\\" and i + 1 < len(s) and s[i + 1] in "\"'":
            cur += s[i + 1]
            i += 1
        elif c in "\"'":
            q, has = c, True
        elif c.isspace():
            if cur or has:
                out.append(cur)
            cur, has = "", False
        else:
            cur += c
        i += 1
    if cur or has:
        out.append(cur)
    return out


def _rsp(args, base, d=0):
    out = []
    for a in args:
        p = os.path.join(base, a[1:])
        if a.startswith("@") and d < 5 and os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                out += _rsp(split_cmd(f.read()), base, d + 1)
        else:
            out.append(a)
    return out


def flags(args, base):
    """분석에 필요한 옵션만 남기고 경로를 절대 경로로 바꾼다."""
    out, i = [], 0
    args = _rsp(args, base)
    while i < len(args):
        a = args[i]
        for k in KEEP2:
            if a == k and i + 1 < len(args):
                v = args[i + 1]
                i += 1
                break
            if a.startswith(k) and len(a) > len(k) and not (k in ("-I", "-D", "-U") and a[1] != k[1]):
                if k == "-I" or k in ("-D", "-U") or a[len(k)] != "-":
                    v = a[len(k):]
                    break
        else:
            if a.startswith(("-std=", "-m")) and not a.startswith("-mllvm") or KEEP_F.match(a):
                out.append(a)
            i += 1
            continue
        if k in ("-D", "-U"):
            out.append(k + v)
        else:
            p = v if os.path.isabs(v) else os.path.join(base, v)
            out += [k, os.path.normpath(p)]
        i += 1
    return out


def compile_commands(path):
    with open(path, encoding="utf-8") as f:
        db = json.load(f)
    res, fam, notes = {}, {}, []
    root = os.path.dirname(os.path.abspath(path))
    for e in db:
        base = e.get("directory") or root
        base = base if os.path.isabs(base) else os.path.join(root, base)
        a = e.get("arguments") or split_cmd(e.get("command", ""))
        p = e["file"] if os.path.isabs(e["file"]) else os.path.join(base, e["file"])
        if p.lower().endswith(".c"):
            x = os.path.splitext(os.path.basename(a[0].replace("\\", "/")))[0].lower() if a else ""
            v = ti.EXES.get(x, "gcc")
            fam.setdefault(v, a[0] if a else "")
            res.setdefault(os.path.normpath(p), ti.flags(_rsp(a[1:], base), base) if v != "gcc" else
                           flags(a[1:], base))
            if x == "tiarmclang" and not notes:
                notes.append(TICLANG)
    if len(fam) > 1:
        raise ValueError("compile_commands.json에 여러 컴파일러가 섞여 있다: " + ", ".join(sorted(fam)))
    v = next(iter(fam), "gcc")
    if v != "gcc":
        m = re.search(r"ti-cgt-\w+_(\d[\w.]*)", fam[v])
        return res, Vendor(v, m.group(1) if m else ""), notes
    return res, "gcc", notes


TICLANG = "tiarmclang 프로젝트는 옵션만 읽어 gcc로 분석한다. 실제 컴파일러로 시험하지 않은 기능이다"


class Vendor(str):
    """컴파일러 종류. 프로젝트가 지정한 버전을 함께 갖는다."""

    def __new__(cls, name, want=""):
        v = str.__new__(cls, name)
        v.want = want
        return v


CPU = {"cortex-m0": "cortex-m0", "cortex-m0+": "cortex-m0plus", "cortex-m1": "cortex-m1",
       "cortex-m3": "cortex-m3", "cortex-m4": "cortex-m4", "cortex-m4.fp": "cortex-m4",
       "cortex-m7": "cortex-m7", "cortex-m7.fp": "cortex-m7", "cortex-m23": "cortex-m23",
       "cortex-m33": "cortex-m33", "cortex-m55": "cortex-m55", "cortex-m85": "cortex-m85"}


def _txt(n, path):
    x = n.find(path) if n is not None else None
    return (x.text or "").strip() if x is not None else ""


def _defs(s):
    """쉼표나 공백으로 나뉜 매크로 목록. 따옴표 안은 나누지 않는다."""
    return ["-D" + x for x in re.findall(r'(?:[^\s,"]|"(?:\\.|[^"\\])*")+', s or "")]


def keil(path, target=None):
    base = os.path.dirname(os.path.abspath(path))
    root = ET.parse(path).getroot()
    ts = root.findall(".//Targets/Target")
    names = [_txt(t, "TargetName") for t in ts]
    if not ts:
        raise ValueError("Keil 프로젝트에 Target이 없습니다")
    t = ts[names.index(target)] if target in names else ts[0]
    notes = []
    if len(ts) > 1 and not target:
        notes.append("Keil 타깃이 여럿이라 첫 번째(%s)를 썼다: %s" % (names[0], ", ".join(names)))

    def ctl(o):
        v = o.find("TargetArmAds/Cads/VariousControls") if o is not None else None
        v = v if v is not None else (o.find("Cads/VariousControls") if o is not None else None)
        inc = []
        for p in _txt(v, "IncludePath").split(";"):
            if p.strip():
                inc += ["-I", os.path.normpath(os.path.join(base, p.strip()))]
        return _defs(_txt(v, "Define")) + inc
    com = t.find("TargetOption")
    cf = ctl(com)
    m = re.search(r'CPUTYPE\("([^"]+)"\)', _txt(com, "TargetCommonOption/Cpu"))
    cpu = CPU.get(m.group(1).lower()) if m else None
    cf += ["-mcpu=" + cpu, "-mthumb"] if cpu else []
    if not cpu:
        notes.append("CPU 종류를 알 수 없다. 설정 파일의 flags에 -mcpu를 적는다")
    if _txt(com, "TargetArmAds/Cads/uC99") == "0" and _txt(t, "uAC6") != "1":
        notes.append("C90으로 빌드하는 프로젝트다. 분석은 C11로 한다")
    res = {}
    for g in t.findall("Groups/Group"):
        if _txt(g, "GroupOption/CommonProperty/IncludeInBuild") == "0":
            continue
        gf = ctl(g.find("GroupOption/GroupArmAds")) if g.find("GroupOption/GroupArmAds") is not None else []
        for f in g.findall("Files/File"):
            if _txt(f, "FileOption/CommonProperty/IncludeInBuild") == "0":
                continue
            p = os.path.normpath(os.path.join(base, _txt(f, "FilePath")))
            if p.lower().endswith(".c"):
                fo = f.find("FileOption/FileArmAds")
                res[p] = cf + gf + (ctl(fo) if fo is not None else [])
    if t.find("..//RTE") is not None or root.find("RTE/components") is not None:
        notes.append("RTE(팩) 헤더 경로는 프로젝트 파일에 없다. 못 찾으면 include에 추가한다")
    return res, "keil", notes


def iar(path, target=None):
    base = os.path.dirname(os.path.abspath(path))
    root = ET.parse(path).getroot()
    cs = root.findall("configuration")
    names = [_txt(c, "name") for c in cs]
    if not cs:
        raise ValueError("IAR 프로젝트에 configuration이 없습니다")
    c = cs[names.index(target)] if target in names else cs[0]
    cname, notes = _txt(c, "name"), []
    if len(cs) > 1 and not target:
        notes.append("IAR 구성이 여럿이라 첫 번째(%s)를 썼다: %s" % (names[0], ", ".join(names)))

    def path_of(s):
        s = s.replace("$PROJ_DIR$", base)
        if "$" in s:
            notes.append("바꾸지 못한 경로 변수: " + s)
        return os.path.normpath(s if os.path.isabs(s) else os.path.join(base, s))

    def opts(n):
        r = []
        for st in n.findall("settings"):
            if "ICC" not in _txt(st, "name") and _txt(st, "name") != "General":
                continue
            for o in st.findall("data/option"):
                k = _txt(o, "name")
                v = [(x.text or "").strip() for x in o.findall("state") if (x.text or "").strip()]
                if k == "CCDefines":
                    r += ["-D" + x for x in v]
                elif k in ("CCIncludePath2", "newCCIncludePaths"):
                    for x in v:
                        r += ["-I", path_of(x)]
                elif k == "PreInclude" and v:
                    r += ["-include", path_of(v[0])]
        return r
    cf = opts(c)
    res = {}

    def off(n):
        return any((x.text or "").strip() == cname for x in n.findall("excluded/configuration"))

    def group(n, extra):
        if off(n):
            return
        for k in n.findall("configuration"):
            if _txt(k, "name") == cname:
                extra = extra + opts(k)
        for f in n.findall("file"):
            p = path_of(_txt(f, "name"))
            if off(f) or not p.lower().endswith(".c"):
                continue
            fx = []
            for k in f.findall("configuration"):
                if _txt(k, "name") == cname:
                    fx += opts(k)
            res[p] = extra + fx
        for g in n.findall("group"):
            group(g, extra)
    group(root, cf)
    if not any(x.startswith("-mcpu") for x in cf):
        notes.append("IAR 프로젝트에서 CPU를 알 수 없다. 설정 파일의 flags에 -mcpu를 적는다")
    return res, "iar", notes


# --- TI Code Composer Studio ---
# 값이 있는 옵션: 이름 -> 명령 옵션. CCS의 정의 파일에 있는 대응이다.
_CCS_VALUE = {k: "--%s=" % k.lower() for k in (
    "ABI", "FLOAT_SUPPORT", "CODE_STATE", "CODE_MODEL", "DATA_MODEL", "NEAR_DATA", "PLAIN_CHAR", "ENUM_TYPE",
    "WCHAR_T", "CLA_SUPPORT", "TMU_SUPPORT", "VCU_SUPPORT", "FP_MODE", "OPT_LEVEL")}
_CCS_FLAG = {"LITTLE_ENDIAN": "-me", "BIG_ENDIAN": "--big_endian", "SMALL_ENUM": "--small_enum",
             "SIGNED_CHARS": "--signed_chars", "GCC": "--gcc", "LARGE_MEMORY_MODEL": "-ml",
             "UNIFIED_MEMORY": "-mt", "MULTIBYTE_CHARS": "--multibyte_chars"}
_CCS_WORD = {"C89": "--c89", "C99": "--c99", "C11": "--c11", "KR_COMPATIBLE": "--kr_compatible",
             "RELAXED_ANSI": "--relaxed_ansi", "STRICT_ANSI": "--strict_ansi", "GCC": "--gcc"}
# 그 계열에만 있는 옵션. 다른 계열의 프로젝트에 남아 있으면 쓰지 않는다.
_CCS_ONLY = {"CODE_STATE": ("ti-arm",), "FLOAT_SUPPORT": ("ti-arm", "ti-c2000"), "CODE_MODEL": ("ti-msp430",),
             "DATA_MODEL": ("ti-msp430",), "NEAR_DATA": ("ti-msp430",), "PLAIN_CHAR": ("ti-arm", "ti-msp430"),
             "ENUM_TYPE": ("ti-arm", "ti-msp430"), "WCHAR_T": ("ti-arm", "ti-c6000"),
             "CLA_SUPPORT": ("ti-c2000",), "TMU_SUPPORT": ("ti-c2000",), "VCU_SUPPORT": ("ti-c2000",),
             "LITTLE_ENDIAN": ("ti-arm",), "BIG_ENDIAN": ("ti-c6000",), "SIGNED_CHARS": ("ti-arm",),
             "LARGE_MEMORY_MODEL": ("ti-c2000", "ti-msp430"), "UNIFIED_MEMORY": ("ti-c2000",),
             "FP_MODE": ("ti-arm", "ti-c2000", "ti-c6000")}
_CCS_FAMILY = {"C6000": "ti-c6000", "C2000": "ti-c2000", "TMS470": "ti-arm", "MSP432": "ti-arm",
               "MSP430": "ti-msp430"}


def _ccs_opts(tool):
    """컴파일러 도구의 옵션. {이름: 값 또는 [값]}"""
    r = {}
    for o in tool.findall("option"):
        k = re.search(r"compilerID\.([A-Z_0-9]+)", o.get("superClass") or o.get("id") or "")
        if not k:
            continue
        k = k.group(1)
        if (o.get("valueType") or "") in ("includePath", "definedSymbols", "stringList", "includeFiles"):
            r[k] = [x.get("value") or "" for x in o.findall("listOptionValue")]
        else:
            v = o.get("value") or ""
            r[k] = v.split("compilerID.%s." % k, 1)[-1]
    return r


def _ccs_match(rel, pats):
    """CCS의 제외 목록. 폴더 이름만 적으면 그 아래를 모두 뺀다."""
    for p in pats:
        p = p.strip("/")
        if p and (fnmatch.fnmatch(rel, p.replace("**", "*")) or rel == p or rel.startswith(p + "/")):
            return True
    return False


def ccs(path, target=None, given=None):
    """given: 설정 파일의 ti_vars. CCS가 PC마다 따로 갖는 경로 변수를 채운다."""
    base = os.path.dirname(os.path.abspath(path))
    root = ET.parse(path).getroot()
    cs = [(c, n) for c in root.iter("cconfiguration") for n in c.iter("configuration") if n.find("folderInfo") is not None]
    names = [n.get("name") or "" for _, n in cs]
    if not cs:
        raise ValueError("CCS 프로젝트에 빌드 구성이 없습니다")
    if target and target not in names:
        raise ValueError("CCS 프로젝트에 구성 %s이(가) 없습니다: %s" % (target, ", ".join(names)))
    cc, conf = cs[names.index(target)] if target else cs[0]
    cname, notes = conf.get("name") or "", []
    if len(cs) > 1 and not target:
        notes.append("CCS 구성이 여럿이라 첫 번째(%s)를 썼다: %s" % (cname, ", ".join(names)))
    chain = " ".join((t.get("superClass") or "") for t in conf.iter("toolChain"))
    m = re.search(r"buildDefinitions\.(\w+?)_(\d+[\d.]*)\.", chain)
    if not m:
        raise ValueError("CCS 프로젝트의 컴파일러를 알 수 없습니다")
    fam, want = m.group(1), m.group(2)
    clang = "TICLANG" in fam
    if not clang and fam not in _CCS_FAMILY:
        raise ValueError("지원하지 않는 CCS 컴파일러입니다: %s. compile_commands.json이 있으면 --build로 지정합니다" % fam)
    vendor = "gcc" if clang else _CCS_FAMILY[fam]
    if clang:
        notes.append(TICLANG)

    name, links, pvars = os.path.basename(base), [], {}
    pj = os.path.join(base, ".project")
    if os.path.isfile(pj):
        r = ET.parse(pj).getroot()
        name = _txt(r, "name") or name
        for v in r.findall("variableList/variable"):
            pvars[_txt(v, "name")] = re.sub(r"^file:/+(?=[A-Za-z]:)", "", unquote(_txt(v, "value")))
        for k in r.findall("linkedResources/link"):
            links.append((_txt(k, "name"), _txt(k, "type"), unquote(_txt(k, "locationURI")) or _txt(k, "location")))
    for v in cc.iter("stringMacro"):
        pvars[v.get("name")] = v.get("value") or ""
    cv = conf.find(".//option[@superClass='com.ti.ccstudio.buildDefinitions.core.OPT_CODEGEN_VERSION']")
    want = (cv.get("value") if cv is not None else "") or want
    exe = None if clang else ti.find(vendor, want, (given or {}).get("CG_TOOL_ROOT"))[0]
    pvars.update({"PROJECT_ROOT": base, "PROJECT_LOC": base, "PROJECT_DIR_PATH": base, "ProjDirPath": base,
                  "ProjName": name, "ConfigName": cname, "BuildDirectory": os.path.join(base, cname),
                  "PROJECT_BUILD_DIR": os.path.join(base, cname), "WORKSPACE_LOC": os.path.dirname(base)})
    if exe:
        h = ti.home(exe)
        pvars["CG_TOOL_ROOT"] = h
        pvars["CG_TOOL_INCLUDE_PATH"] = os.path.join(h, "include")
        b = re.match(r"(?i)(.*[\\/]ccs)[\\/]tools[\\/]compiler[\\/]", h)
        if b:
            pvars["CCS_BASE_ROOT"] = os.path.join(b.group(1), "ccs_base")
            pvars["CCS_INSTALL_DIR"] = os.path.dirname(b.group(1))
    pvars.update(given or {})
    left = []

    def sub(s, note=True):
        def one(m):
            k = m.group(1)
            w = re.match(r"workspace_loc:/?(.*)$", k)
            if w:
                q = sub(w.group(1).replace("$(", "${"), False)
                a, _, b = q.replace("\\", "/").partition("/")
                return os.path.join(base if a in (name, "") else os.path.join(os.path.dirname(base), a), b)
            if k in pvars:
                return pvars[k]
            if k.startswith("env_var:") and k[8:] in os.environ:
                return os.environ[k[8:]]
            w = re.match(r"xdc_find:([\w./]+)(?::|$)", k)
            if w:               # SYS/BIOS 패키지 폴더. 빌드에 쓰는 헤더 폴더에서 찾는다
                for q in [y for x, y in zip(rtsc, rtsc[1:]) if x == "-I"]:
                    if os.path.isdir(os.path.join(q, w.group(1).replace(".", "/"))):
                        return os.path.join(q, w.group(1).replace(".", "/"))
            w = re.match(r"PARENT-(\d+)-(\w+)$", k)
            if w and w.group(2) in pvars:
                q = sub(pvars[w.group(2)], False)
                for _ in range(int(w.group(1))):
                    q = os.path.dirname(q)
                return q
            if note and k not in left:
                left.append(k)
            return m.group()
        for _ in range(6):
            n = re.sub(r"\$\{((?:[^{}]|\{[^{}]*\})*)\}", one, s)
            if n == s:
                break
            s = n
        return s

    # SYS/BIOS 경로와 매크로는 빌드할 때 만들어지는 compiler.opt에만 있다.
    opt = []
    for q in (os.path.join(cname, "**"), os.path.join(".config", "**"), "*"):
        for f in sorted(glob.glob(os.path.join(base, q, "compiler.opt"), recursive=True)):
            opt = opt or [f]
    rtsc = []
    if opt:
        with open(opt[0], encoding="utf-8", errors="replace") as f:
            rtsc = [x for x in ti.flags(split_cmd(f.read()), os.path.dirname(opt[0])) if not x.startswith(ti.MARK)]
        notes.append("SYS/BIOS 설정을 읽었다: " + os.path.relpath(opt[0], base))

    def rtscvar(v):
        return re.match(r"^\$\{COM_TI_\w+\}$", v) is not None

    def conv(o):
        r = []
        cpu = o.get("SILICON_VERSION") or o.get("MCPU") or ""
        if clang:
            r += ["-mcpu=" + cpu, "-mthumb"] if cpu else []
        elif cpu:
            r.append(ti.MARK + ("-v" if vendor in ("ti-c2000", "ti-msp430") else "-mv") + cpu)
        for k, v in o.items():
            if k in ("INCLUDE_PATH", "DEFINE", "UNDEFINE", "PREINCLUDE"):
                for x in v:
                    if rtscvar(x):
                        if not opt:
                            sub(x)
                        continue
                    # 매크로 값은 CCS가 만든 빌드 명령에서 셸을 한 번 거친다.
                    y = " ".join(split_cmd(sub(x))) if k in ("DEFINE", "UNDEFINE") else sub(x).strip('"')
                    if "${" in y or not y:
                        continue
                    if k in ("INCLUDE_PATH", "PREINCLUDE"):
                        y = y if os.path.isabs(y) else os.path.join(base, cname, y)
                        r += ["-I" if k == "INCLUDE_PATH" else "-include", os.path.normpath(y)]
                    else:
                        r.append(("-D" if k == "DEFINE" else "-U") + y)
            elif clang or vendor not in _CCS_ONLY.get(k, (vendor,)):
                continue
            elif k in _CCS_VALUE and v and not v.startswith("_none"):
                r.append(ti.MARK + _CCS_VALUE[k] + v)
            elif k in _CCS_FLAG and v == "true":
                r.append(ti.MARK + ("--large_memory_model" if k == "LARGE_MEMORY_MODEL" and
                                    vendor == "ti-msp430" else _CCS_FLAG[k]))
            elif k in ("C_DIALECT", "LANGUAGE_MODE") and v in _CCS_WORD:
                r.append(ti.MARK + _CCS_WORD[v])
            elif k in ("OTHER_FLAGS", "CMD_FILE"):
                w = [sub(x) for x in v]
                r += ti.flags(split_cmd(" ".join(w)) if k == "OTHER_FLAGS" else ["--cmd_file=" + x for x in w],
                              os.path.join(base, cname))
        return r + rtsc

    def tool(n):
        for t in n.iter("tool"):
            if re.search(r"\.compiler\w*(\.|$)", t.get("superClass") or "") or ".compilerDebug" in (t.get("id") or ""):
                return _ccs_opts(t)
        return {}
    main, part = {}, []
    for n in list(conf.findall("folderInfo")) + list(conf.findall("fileInfo")):
        rp = (n.get("resourcePath") or "").strip("/")
        if n.tag == "folderInfo" and not rp:
            main = tool(n)
        else:
            part.append((rp, n.tag == "fileInfo", tool(n), n.get("exclude") == "true"))
    if not (main.get("SILICON_VERSION") or main.get("MCPU")):
        notes.append("CCS 프로젝트에 CPU 옵션이 없다. 설정 파일의 flags에 적는다")
    ents = [(e.get("name") or "", [x for x in (e.get("excluding") or "").split("|") if x])
            for e in conf.findall("sourceEntries/entry")] or [("", [])]

    # 프로젝트 안의 이름 -> 실제 위치
    files, skip = {}, {n.lower() for n in names} | {".git", ".settings", ".launches", ".c-check", ".metadata"}

    def walk(top, pre):
        for d, ds, fs in os.walk(top):
            r = os.path.relpath(d, top).replace("\\", "/")
            r = "" if r == "." else r + "/"
            if not r and not pre:
                ds[:] = [x for x in ds if x.lower() not in skip]
            ds[:] = [x for x in ds if x not in (".git", ".c-check")]
            for f in fs:
                if f.lower().endswith(".c"):
                    files[pre + r + f] = os.path.join(d, f)
    walk(base, "")
    for nm, kind, loc in links:
        if "virtual:" in loc:
            continue
        loc = re.sub(r"^file:/+(?=[A-Za-z]:)", "", loc)
        h = re.match(r"(PARENT-\d+-\w+|[A-Za-z_]\w+)(/.*|$)", loc)
        loc = sub("${%s}%s" % h.groups() if h else loc)
        if "${" in loc:
            continue
        if kind == "2" and os.path.isdir(loc):
            walk(loc, nm + "/")
        elif nm.lower().endswith(".c"):
            files[nm] = loc
    res = {}
    for rel, p in sorted(files.items()):
        inc = [e for e in ents if not e[0] or rel == e[0] or rel.startswith(e[0].strip("/") + "/")]
        if not any(not _ccs_match(rel[len(e[0].strip("/")) + 1:] if e[0] else rel, e[1]) for e in inc):
            continue
        o, off = dict(main), False
        for rp, one, x, ex in sorted(part, key=lambda v: len(v[0])):
            if rel == rp or (not one and rel.startswith(rp + "/")):
                o.update(x)
                off = ex
        if not off:
            res[os.path.normpath(p)] = conv(o)
    if not res:
        raise ValueError("CCS 프로젝트에 점검할 C 파일이 없습니다" + (
            ". 바꾸지 못한 경로 변수: %s. 설정 파일의 ti_vars에 값을 적습니다" % ", ".join(left) if left else ""))
    v = Vendor(vendor, want)
    for k in left:
        notes.append("바꾸지 못한 경로 변수: ${%s}. 설정 파일의 ti_vars에 값을 적거나 include, define에 추가한다" % k)
    v.left = left
    return res, v, notes


def detect(root):
    """프로젝트에서 빌드 설정 파일을 찾는다."""
    skip = {".git", "node_modules", ".c-check"}
    hit = {"compile_commands.json": [], ".uvprojx": [], ".ewp": [], ".cproject": []}
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in skip]
        if d[len(root):].count(os.sep) > 5:
            ds[:] = []
        for f in fs:
            for k in hit:
                if k == ".cproject" and not (f == k and _is_ccs(os.path.join(d, f))):
                    continue
                if f == k or (k[0] == "." and f.lower().endswith(k)):
                    hit[k].append(os.path.join(d, f))
    return hit


def _is_ccs(p):
    """.cproject는 다른 Eclipse 기반 도구도 쓴다. TI의 것만 고른다."""
    with open(p, encoding="utf-8", errors="replace") as f:
        return "com.ti.ccstudio.buildDefinitions" in f.read()
