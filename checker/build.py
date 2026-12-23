"""빌드 설정(compile_commands.json, Keil, IAR)에서 파일별 옵션을 읽는다."""
import json
import os
import re
import xml.etree.ElementTree as ET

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
    res = {}
    root = os.path.dirname(os.path.abspath(path))
    for e in db:
        base = e.get("directory") or root
        base = base if os.path.isabs(base) else os.path.join(root, base)
        a = e.get("arguments") or split_cmd(e.get("command", ""))
        p = e["file"] if os.path.isabs(e["file"]) else os.path.join(base, e["file"])
        if p.lower().endswith(".c"):
            res.setdefault(os.path.normpath(p), flags(a[1:], base))
    return res, "gcc", []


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


def detect(root):
    """프로젝트에서 빌드 설정 파일을 찾는다."""
    skip = {".git", "node_modules", ".c-check"}
    hit = {"compile_commands.json": [], ".uvprojx": [], ".ewp": []}
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in skip]
        if d[len(root):].count(os.sep) > 5:
            ds[:] = []
        for f in fs:
            for k in hit:
                if f == k or (k[0] == "." and f.lower().endswith(k)):
                    hit[k].append(os.path.join(d, f))
    return hit
