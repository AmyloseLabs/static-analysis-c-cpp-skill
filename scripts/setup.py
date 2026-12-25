#!/usr/bin/env python3
"""필요한 도구를 점검하고 설치한다.

check                  아무것도 바꾸지 않고 상태만 보여 준다
install --yes          없는 도구를 모두 설치한다 (--only로 고를 수 있다)
install-skill          스킬 폴더를 Copilot이 읽는 위치에 복사한다
verify                 결함을 넣은 예제를 실제로 점검해 동작을 확인한다
uninstall --yes        이 도구가 설치한 것만 지운다
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from checker import pyc, ti, tools  # noqa: E402

NAME = tools.SKILL
SKIP = {".git", ".aitemp", "docs", "__pycache__", ".c-check", ".gitignore", ".gitattributes"}


def catalog():
    with open(os.path.join(ROOT, "data", "tools.json"), encoding="utf-8") as f:
        return json.load(f)


def state():
    g, t = tools.find_gcc(), tools.find_tidy()
    return {
        "python": (sys.executable, "%d.%d.%d" % sys.version_info[:3]),
        "gcc": (g, tools.version(g)) if g else None,
        "clang-tidy": (t, tools.version(t)) if t else None}


def show(st):
    cat, miss = catalog(), []
    print("| 항목 | 필요성 | 상태 | 위치 또는 설치할 것 |")
    print("|---|---|---|---|")
    for k in ("python", "gcc", "clang-tidy"):
        c, s = cat[k], st[k]
        if s:
            print("| %s | %s | %s 있음 | %s |" % (k, c["need"], s[1], s[0]))
        else:
            miss.append(k)
            print("| %s | %s | 없음 | %s %s, 약 %dMB, %s |" % (
                k, c["need"], c["name"], c["version"], c["size_mb"], c["license"]))
    print("| pycparser | 필수 | %s 선택됨 | 스킬에 동봉 (이 Python에 맞는 버전) |" % pyc.VERSION)
    for f, (_, exe, _w) in ti.FAMILY.items():
        for v, r in ti.roots(f)[:1]:
            print("| %s | TI 프로젝트만 | %s 있음 | %s |" % (exe, v or "버전 모름", r))
    if st["gcc"] and not tools.has_analyzer(st["gcc"][0]):
        print("\n주의: 이 gcc는 실행 경로 분석(-fanalyzer)을 지원하지 않는다. "
              "install --yes --only gcc 로 새 버전을 따로 설치할 수 있다.")
    if miss:
        print("\n설치 위치: %s" % os.path.join(tools.home(), "tools"))
        print("관리자 권한은 필요 없고 PATH와 시스템 설정은 바꾸지 않는다.")
        for k in miss:
            print("받는 곳(%s): %s" % (k, cat[k]["url"]))
    return miss


def fetch(url, dst):
    """시스템 프록시로 받고, 실패하면 Windows의 curl로 다시 시도한다."""
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(dst, "wb") as f:
            total, n, last = int(r.headers.get("Content-Length") or 0), 0, time.time()
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                n += len(b)
                if time.time() - last > 10:
                    last = time.time()
                    print("  %d / %d MB" % (n >> 20, total >> 20), flush=True)
        return
    except OSError as e:
        first = e
    c = shutil.which("curl")
    if c and subprocess.call([c, "-sSfL", "--retry", "2", "--proxy-anyauth", "--proxy-user", ":", "-o", dst,
                              url]) == 0:
        return
    raise OSError("내려받지 못했다: %s (%s). 프록시나 방화벽에서 이 주소를 막는지 확인한다" % (url, first))


def inside(x):
    """tools 바로 아래의 실제 폴더 이름만 받는다. 절대 경로, .., 링크는 받지 않는다."""
    p = x.replace("/", "\\").split("\\")
    if len(p) != 2 or p[0] != "tools" or not re.match(r"^[A-Za-z0-9][\w.+-]*$", p[1]) or p[1].endswith("."):
        return False
    q = os.path.join(tools.home(), "tools")
    return os.path.normcase(os.path.realpath(os.path.join(q, p[1]))) == \
        os.path.normcase(os.path.join(os.path.realpath(q), p[1]))


def record(add=None):
    p = os.path.join(tools.home(), "installed.json")
    d = []
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    # 목록 파일이 잘못되어도 설치 폴더 밖은 다루지 않는다.
    d = [x for x in d if isinstance(x, str) and inside(x)]
    if add and add not in d:
        d.append(add)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    return d


def long(p):
    p = os.path.abspath(p)
    return "\\\\?\\" + p if os.name == "nt" and not p.startswith("\\\\") else p


def install(k):
    c = catalog()[k]
    base = os.path.join(tools.home(), "tools")
    dst = os.path.join(base, c["dir"])
    tmp = os.path.join(tools.home(), "download")
    os.makedirs(base, exist_ok=True)
    os.makedirs(tmp, exist_ok=True)
    z = os.path.join(tmp, os.path.basename(c["url"]))
    print("%s %s을(를) 받는다 (약 %dMB)" % (c["name"], c["version"], c["size_mb"]), flush=True)
    fetch(c["url"], z)
    h = hashlib.sha256()
    with open(z, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    if h.hexdigest() != c["sha256"]:
        os.remove(z)
        raise OSError("받은 파일의 SHA-256이 다르다. 설치하지 않았다: " + h.hexdigest())
    part = dst + ".part"
    shutil.rmtree(long(part), ignore_errors=True)
    print("  압축을 푼다", flush=True)
    with zipfile.ZipFile(z) as f:
        f.extractall(long(part))
    src = os.path.join(part, c["dir"]) if c.get("nested") else part
    shutil.rmtree(long(dst), ignore_errors=True)
    os.rename(long(src), long(dst))
    shutil.rmtree(long(part), ignore_errors=True)
    os.remove(z)
    record(os.path.join("tools", c["dir"]))
    print("  설치했다: " + dst)


def verify():
    """버전 출력이 아니라 실제 결함을 찾는지로 확인한다."""
    st = state()
    if not st["gcc"]:
        print("실패: gcc가 없다")
        return 2
    d = tempfile.mkdtemp(prefix="c-check-")
    try:
        shutil.copy(os.path.join(ROOT, "examples", "verify.c"), d)
        with open(os.path.join(d, ".c-check.json"), "w", encoding="utf-8") as f:
            json.dump({"flags": ["-mcpu=cortex-m4", "-mthumb"], "gcc": st["gcc"][0]}, f)
        c, o, e = tools.run([sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", d,
                             "--limit", "0"], 180)
        p = os.path.join(d, ".c-check", "result.json")
        if not os.path.isfile(p):
            print("실패: 점검이 끝나지 않았다\n" + o + e)
            return 2
        with open(p, encoding="utf-8") as f:
            r = json.load(f)
        got = {(x["check"], t.split(" ")[0]) for x in r["findings"] for t in x["tool"].split(", ")}
        an = {x["check"] for x in r["findings"] if "analyzer" in x["tool"]}
        want = [("원본 점검", ("octal-constant", "self") in got), ("구문 점검", ("goto-used", "self") in got),
                ("자료형 점검", ("mixed-category", "self") in got),
                ("gcc 실행 경로 분석", bool(an & {"bad-free", "use-after-free"}))]
        if st["clang-tidy"]:
            want.append(("clang-tidy", any(b == "clang-tidy" for _, b in got)))
        bad = 0
        for n, ok in want:
            print("%s: %s" % ("정상" if ok else "실패", n))
            bad += not ok
        if not st["clang-tidy"]:
            print("없음: clang-tidy (권장 항목)")
        for x in r["errors"] + [n for u in r["units"] for n in u["notes"]]:
            print("  " + x)
        return 2 if bad else 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def skill(scope, project):
    base = os.path.join(os.path.expanduser("~"), ".copilot", "skills") if scope == "user" else \
        os.path.join(os.path.abspath(project), ".github", "skills")
    dst = os.path.join(base, NAME)
    if os.path.normcase(os.path.realpath(dst)) == os.path.normcase(os.path.realpath(ROOT)):
        print("이미 설치 위치에서 실행 중이다: " + dst)
        return 0
    if os.path.isdir(os.path.join(dst, ".git")):
        print("오류: %s은(는) git으로 받은 폴더다. 그 폴더에서 git pull로 갱신한다" % dst)
        return 2
    if os.path.isdir(dst) and not os.path.isfile(os.path.join(dst, "SKILL.md")):
        print("오류: 같은 이름의 다른 폴더가 있다: " + dst)
        return 2
    new = dst + ".new"
    shutil.rmtree(new, ignore_errors=True)
    shutil.copytree(ROOT, new, ignore=lambda d, fs: [f for f in fs if f in SKIP or f.endswith(".pyc")])
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    os.rename(new, dst)
    print("스킬을 설치했다: " + dst)
    return 0


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="check",
                    choices=["check", "install", "install-skill", "verify", "uninstall"])
    ap.add_argument("--yes", action="store_true", help="승인받은 뒤에만 쓴다")
    ap.add_argument("--only", help="설치할 항목: gcc, clang-tidy")
    ap.add_argument("--scope", choices=["user", "project"], default="user")
    ap.add_argument("--project", default=".")
    a = ap.parse_args()
    if a.cmd == "verify":
        return verify()
    if a.cmd == "install-skill":
        return skill(a.scope, a.project)
    if a.cmd == "uninstall":
        d = record()
        own = os.path.join("tools", catalog()["python"]["dir"])
        if os.path.isdir(os.path.join(tools.home(), own)) and inside(own) and own not in d:
            d.append(own)
        if not d:
            print("이 도구가 설치한 것이 없다")
            return 0
        print("지울 것:\n" + "\n".join("  " + os.path.join(tools.home(), x) for x in d))
        print("번호 대응표(rulepack)와 스킬 폴더는 지우지 않는다.")
        if not a.yes:
            print("지우려면 승인받은 뒤 --yes를 붙인다.")
            return 3
        left = []
        for x in d:
            p = os.path.join(tools.home(), x)
            if os.path.normcase(sys.executable).startswith(os.path.normcase(p)):
                left.append(p)
                continue
            shutil.rmtree(long(p), ignore_errors=True)
        with open(os.path.join(tools.home(), "installed.json"), "w", encoding="utf-8") as f:
            json.dump([], f)
        for p in left:
            print("지금 실행 중인 Python이라 남겼다. 이 창을 닫고 직접 지운다: " + p)
        return 0
    st = state()
    miss = show(st)
    if a.cmd == "check":
        if miss:
            print("\n설치하려면 위 내용을 확인받은 뒤 install --yes를 실행한다.")
        return 3 if "gcc" in miss else 0
    todo = [x.strip() for x in a.only.split(",")] if a.only else miss
    bad = set(todo) - {"gcc", "clang-tidy"}
    if bad:
        print("오류: 설치할 수 없는 항목: " + ", ".join(sorted(bad)))
        return 2
    if not todo:
        print("\n설치할 것이 없다.")
        return 0
    if not a.yes:
        print("\n아직 설치하지 않았다. 위 내용을 승인받은 뒤 --yes를 붙인다.")
        return 3
    if os.name != "nt":
        print("오류: 자동 설치는 Windows만 지원한다. 패키지 관리자로 설치한다")
        return 2
    for k in todo:
        install(k)
    print("")
    show(state())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as e:
        print("오류: %s" % e)
        sys.exit(2)
