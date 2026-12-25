"""점검 이력을 저장하고 비교한다. 이력에는 코드 내용과 개인 경로를 넣지 않는다."""
import collections
import glob
import hashlib
import json
import os
import re
import subprocess
import time

from .common import LIKELY, REVIEW, SURE
from .engine import _code_hash

FORMAT = 1
SCOPE = ("exclude", "disable", "sources")           # 점검 범위. 달라져도 비교하고, 빠진 것을 따로 센다
LOCAL = ("gate", "jobs", "gcc", "ti_cgt", "ti_vars", "rulepack")     # PC나 판정에만 관계된 값
GATE = {"likely_reduction": 80}


def digest(x):
    b = x if isinstance(x, bytes) else json.dumps(x, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(b).hexdigest()[:12]


def git(root, *a):
    try:
        p = subprocess.run(["git", "--no-optional-locks", "-C", root] + list(a), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL)
    except OSError:
        return None
    return p.stdout.decode("utf-8", "replace").strip() if p.returncode == 0 else None


def file_hash(p):
    try:
        with open(p, "rb") as f:
            return digest(f.read().replace(b"\r\n", b"\n"))
    except OSError:
        return ""


def gate_config(cfg):
    g = dict(GATE)
    x = cfg.get("gate") or {}
    if not isinstance(x, dict) or set(x) - set(GATE):
        raise ValueError("설정 파일의 gate에 모르는 항목이 있다. 쓸 수 있는 것: " + ", ".join(GATE))
    g.update(x)
    v = g["likely_reduction"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
        raise ValueError("gate의 likely_reduction은 0에서 100 사이의 수다")
    return g


def _plain(x, root):
    """설정에 적은 절대 경로를 프로젝트 기준으로 바꾼다. 밖이면 이름만 남긴다."""
    x = str(x).replace("\\", "/")
    if not re.match(r"^([A-Za-z]:|/)", x):
        return x
    r = root.replace("\\", "/").rstrip("/") + "/"
    return x[len(r):] if x.lower().startswith(r.lower()) else "<밖:%s>/%s" % (digest(x.lower())[:6], x.rsplit("/", 1)[-1])


def save(s, d, edition, more=None):
    """전체 점검 결과 하나를 저장한다."""
    def rel(p):
        try:
            return os.path.relpath(p, s.root).replace("\\", "/")
        except ValueError:          # 다른 드라이브
            return os.path.basename(p)
    files = {rel(p): file_hash(p) for p in s.files}
    cfg = {k: v for k, v in s.cfg.items() if not k.startswith("//")}
    env = {"skill": _code_hash()[:12],
           "tools": {k: v.split(" (")[0] for k, v in sorted(s.tool.items())},
           "config": digest({"cfg": {k: v for k, v in cfg.items() if k not in SCOPE + LOCAL}, "edition": edition,
                             "more": more or {}})}
    head = git(s.root, "rev-parse", "HEAD")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    dirty = head is None or bool(git(s.root, "status", "--porcelain", "--", ".", ":(exclude).c-check",
                                         ":(exclude)**/.c-check/**"))
    when = now if dirty else time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(
        int(git(s.root, "log", "-1", "--format=%ct") or time.time())))
    raw = collections.Counter()
    for f in s.findings:
        raw[f.id] += f.n
    data = {"format": FORMAT, "date": now, "code_date": when, "commit": head or "", "dirty": dirty, "env": env,
            "scope": {k: [_plain(x, s.root) for x in cfg.get(k, [])] for k in SCOPE}, "files": files,
            "lines": sum(len(t.lines) for t in s.texts.values()), "raw": dict(raw),
            "findings": [[f.fp, f.id, f.conf, rel(f.file), f.line] for f in s.findings],
            "allowed": [[f.fp, f.id, f.conf, rel(f.file), f.line, a] for f, a in s.allowed if a],
            "manual": sorted(i for i, (st, _) in s.coverage().items() if "AI 검토" in st or "사람" in st)}
    os.makedirs(d, exist_ok=True)
    base = "%s_%s" % (re.sub(r"\D", "", now)[:8] + "-" + re.sub(r"\D", "", now)[8:], (head or "nogit")[:7])
    p, i = os.path.join(d, base + ".json"), 1
    while os.path.exists(p):
        i += 1
        p = os.path.join(d, "%s_%d.json" % (base, i))
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    return p


def load(d):
    """코드의 시각 순서로 정렬한 이력."""
    res = []
    for p in glob.glob(os.path.join(d, "*.json")):
        with open(p, encoding="utf-8") as f:
            r = json.load(f)
        if r.get("format") != FORMAT:
            raise ValueError("읽을 수 없는 이력 파일이다: " + p)
        r["name"] = os.path.basename(p)
        res.append(r)
    return sorted(res, key=lambda r: (r["code_date"], r["date"], r["name"]))


def same_env(a, b):
    return a["env"] == b["env"]


def env_diff(a, b):
    k = {"skill": "스킬 버전", "tools": "도구 버전", "config": "점검 설정"}
    return [k[x] for x in k if a["env"].get(x) != b["env"].get(x)]


def by_fp(r):
    return {x[0]: x for x in r["findings"]}


def compare(old, new, before=()):
    """old에서 new로 바뀐 것. before: 더 이전의 이력(다시 생긴 지적을 찾는 데 쓴다)."""
    a, b = by_fp(old), by_fp(new)
    allow = {x[0] for x in new["allowed"]}
    off = set(new["scope"].get("disable") or [])
    # 범위를 바꾸면 그대로 둔 파일의 지적도 없어질 수 있다. 파일이 그대로면 고친 것으로 세지 않는다.
    moved = old["scope"] != new["scope"]

    def lost(x):
        return x[1] in off or x[3] not in new["files"] or (moved and old["files"].get(x[3]) == new["files"][x[3]])
    out = {"fixed": [], "allowed": [], "scope": [], "new": [], "again": []}
    for k, x in a.items():
        if k not in b:
            out["allowed" if k in allow else "scope" if lost(x) else "fixed"].append(x)
    past = {k for r in before for k in by_fp(r)}
    for k, x in b.items():
        if k not in a:
            out["again" if k in past else "new"].append(x)
    return out


def count(r, conf, key="findings"):
    return sum(1 for x in r[key] if x[2] == conf)


def stale(r, root):
    """이력을 남긴 뒤에 바뀐 파일."""
    return sorted(f for f, h in r["files"].items() if file_hash(os.path.join(root, f)) != h)


def reviewed(root):
    """근거가 확인된 '오탐' 판정. {(점검 ID, 파일, 줄)}, 오류"""
    p = os.path.join(root, ".c-check", "review.json")
    if not os.path.isfile(p):
        return set(), ""
    import sys
    from .pyc import ROOT
    c = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "checks.py"), "--root", root, "verify-review"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    if c != 0:
        return set(), "review.json의 근거가 코드와 맞지 않아 판정을 쓰지 않았다. checks.py verify-review로 확인한다"
    with open(p, encoding="utf-8-sig") as f:
        rs = json.load(f)
    return {(r["check"], r["file"].replace("\\", "/"), r["line"]) for r in rs
            if r.get("verdict") == "false-positive"}, ""


def gate(rs, root, cfg):
    """유료 도구로 넘길지 판정한다. (0 가능, 1 아직, 2 판정 불가), 이유, 참고"""
    g = gate_config(cfg)
    if not rs:
        return 2, ["이력이 없다. scan.py --record로 먼저 저장한다"], []
    cur, why, info = rs[-1], [], []
    if cur["env"]["skill"] != _code_hash()[:12]:
        return 2, ["이력을 남긴 뒤에 스킬이 바뀌었다. 다시 점검해 저장한다"], []
    ch = stale(cur, root)
    if ch:
        return 2, ["이력을 남긴 뒤에 파일 %d개가 바뀌었다(%s). 다시 점검해 저장한다" % (len(ch), ", ".join(ch[:3]))], []
    last = os.path.join(root, ".c-check", "result.json")
    if os.path.isfile(last):
        with open(last, encoding="utf-8") as f:
            r = json.load(f)
        if not r.get("complete") and r["meta"].get("whole") and r["meta"]["date"].replace(" ", "T") > cur["date"]:
            return 2, ["마지막 전체 점검이 끝까지 되지 않았다"], []
    n = count(cur, SURE)
    if n:
        why.append("위반이 %d건 남았다. 고치거나 허용 사유를 적는다" % n)
    base = next(r for r in rs if same_env(r, cur))
    if base is not cur:
        prev = [r for r in rs if same_env(r, cur)]
        x = compare(prev[-2], cur, prev[:-2])
        k = [len([y for y in x[z] if y[2] == SURE]) for z in ("new", "again")]
        if any(k):
            why.append("직전보다 새로 생긴 위반 %d건, 다시 생긴 위반 %d건이 있다" % tuple(k))
    left = [x for x in cur["findings"] if x[2] == LIKELY]
    ok, err = reviewed(root)
    if err:
        info.append(err)
    open_ = [x for x in left if (x[1], x[3], x[4]) not in ok]
    n0 = count(base, LIKELY)
    gone = [x for x in compare(base, cur)["scope"] if x[2] == LIKELY]
    pct = 100.0 * (n0 - len(left) - len(gone)) / n0 if n0 else (0.0 if left else 100.0)
    info.append("의심: 처음 %d건, 지금 %d건(판정이 없는 것 %d건), 감소 %.0f%%" % (n0, len(left), len(open_), pct))
    if gone:
        info.append("점검 범위에서 빠진 의심 %d건은 줄어든 것으로 세지 않았다" % len(gone))
    if open_ and pct < g["likely_reduction"]:
        why.append("의심이 %.0f%% 줄었다. 기준은 %g%%이다. 더 고치거나 남은 %d건에 판정을 적는다" % (
            pct, g["likely_reduction"], len(open_)))
    info.append("검토 필요 %d건, 도구만으로 판정할 수 없는 점검 %d종은 판정에 넣지 않았다" % (
        count(cur, REVIEW), len(cur["manual"])))
    if cur["scope"].get("disable"):
        info.append("끈 점검이 있다: " + ", ".join(cur["scope"]["disable"]))
    return (1 if why else 0), why, info
