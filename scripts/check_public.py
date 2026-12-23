#!/usr/bin/env python3
"""공개 저장소에 올리면 안 되는 내용을 찾는다. 커밋 이력도 확인한다."""
import re
import subprocess
import sys

BAD = [
    ("코딩 표준의 규칙 번호", re.compile(r"(?i)\b(?:MISRA[^\n]{0,24}?|Rule|Dir(?:ective)?|규칙)[ _-]*\d{1,2}[._-]\d{1,2}\b")),
    ("코딩 표준의 등급", re.compile(r"\b(?:Mandatory|Advisory|Disapplied)\b")),
    ("개인 이메일", re.compile(r"[\w.+-]+@(?!github\.com\b)[\w-]+\.(?:com|net|kr|org)\b")),
    ("내 PC의 경로", re.compile(r"(?i)[A-Z]:[\\/]+(?:Users[\\/]+(?!<)\w+|WORK)[\\/]")),
    ("접근 키", re.compile(r"\b(?:gh[pousr]_\w{20,}|sk-[\w-]{20,}|AKIA\w{16}|xox[bap]-\w+)|BEGIN [A-Z ]*PRIVATE KEY")),
]
NAMES = re.compile(r"(?i)(^|/)(map\.csv|rulepack/|\.c-check/|\.aitemp/|.*\.pdf$)")
SKIP = re.compile(r"^(vendor/|scripts/check_public\.py$)")


def git(*a):
    p = subprocess.run(["git", "-c", "core.quotepath=off"] + list(a), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise SystemExit("git 오류: " + p.stderr.decode("utf-8", "replace"))
    return p.stdout


def look(name, text, where):
    n = 0
    if NAMES.search(name):
        print("%s%s: 올리면 안 되는 파일" % (where, name))
        n += 1
    if SKIP.match(name):
        return n
    for i, ln in enumerate(text.split("\n"), 1):
        for t, r in BAD:
            m = r.search(ln)
            if m:
                print("%s%s:%d: %s: %s" % (where, name, i, t, m.group()[:60]))
                n += 1
    return n


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    n, seen = 0, set()
    for f in git("ls-files", "-z").decode("utf-8").split("\0"):
        if f:
            n += look(f, git("show", ":" + f).decode("utf-8", "replace"), "")
    for ln in git("rev-list", "--objects", "--all").decode("utf-8", "replace").split("\n"):
        h, _, f = ln.partition(" ")
        if f and h not in seen:
            seen.add(h)
            if git("cat-file", "-t", h).strip() == b"blob":
                n += look(f, git("cat-file", "blob", h).decode("utf-8", "replace"), "이력 ")
    log = git("log", "--all", "--format=%B").decode("utf-8", "replace")
    n += look("커밋 메시지", log, "")
    for m in sorted(set(git("log", "--all", "--format=%ae%n%ce").decode("utf-8", "replace").split())):
        if not m.endswith("@users.noreply.github.com"):
            print("커밋 작성자에 개인 이메일이 있다: ***@" + m.split("@")[-1])
            n += 1
    print("문제 %d건" % n)
    return 1 if n else 0


if __name__ == "__main__":
    sys.exit(main())
