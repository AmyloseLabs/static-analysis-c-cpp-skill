#!/usr/bin/env python3
"""점검 목록을 보여 주고 AI 검토 기록을 확인한다.

show ID [ID ...]   점검의 뜻과 고치는 방법
search 낱말        점검 찾기
ai                 AI와 사람이 봐야 하는 항목
cwe [번호]         CWE-658 항목별 점검 방법
verify-review      .c-check/review.json에 적은 근거가 실제 코드와 맞는지 확인
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from checker.common import SEV_KO, load_checks  # noqa: E402

HOW = {"text": "원본 글자", "ast": "구문", "type": "자료형", "xtu": "파일 간", "gcc": "gcc", "tidy": "clang-tidy",
       "ai": "AI 검토", "human": "사람 확인", "flow": "흐름"}
CWE = {"auto-partial": "일부 형태를 자동으로 찾음", "ai": "AI 검토", "human": "사람 확인",
       "rarely-applies": "임베디드에 해당 적음"}


def show(c):
    print("%s (심각도 %s)\n  문제: %s\n  고치는 방법: %s\n  점검 수단: %s\n  관련 CWE: %s" % (
        c.id, SEV_KO[c.severity], c.title, c.fix, ", ".join(HOW[m] for m in c.method), ", ".join(c.cwe) or "없음"))


def cwes():
    with open(os.path.join(ROOT, "data", "cwe-658.tsv"), encoding="utf-8") as f:
        for ln in f:
            if ln[0] != "#" and not ln.startswith("cwe\t"):
                yield ln.rstrip("\n").split("\t")


def review(root):
    p = os.path.join(root, ".c-check", "review.json")
    if not os.path.isfile(p):
        print("오류: %s 파일이 없다" % p)
        return 2
    with open(p, encoding="utf-8-sig") as f:
        rs = json.load(f)
    from checker.engine import read
    ck, bad, n = load_checks(), [], {}
    sq = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
    for i, r in enumerate(rs, 1):
        at = "%d번째 (%s:%s)" % (i, r.get("file"), r.get("line"))
        if r.get("check") not in ck and r.get("check") != "other":
            bad.append(at + ": 없는 점검 ID " + str(r.get("check")))
        if r.get("verdict") not in ("violation", "false-positive", "unknown"):
            bad.append(at + ": verdict가 올바르지 않다")
        if not str(r.get("reason", "")).strip():
            bad.append(at + ": 이유가 없다")
        ev = r.get("evidence") or []
        if not ev:
            bad.append(at + ": 근거가 없다")
        for e in ev:
            q = os.path.realpath(os.path.join(root, str(e.get("file", ""))))
            if not q.startswith(os.path.realpath(root) + os.sep) or not os.path.isfile(q):
                bad.append(at + ": 없는 파일 " + str(e.get("file")))
                continue
            ls = read(q).replace("\r\n", "\n").split("\n")
            l = e.get("line")
            if not isinstance(l, int) or not 1 <= l <= len(ls):
                bad.append(at + ": 없는 줄 %s:%s" % (e.get("file"), l))
            elif not sq(str(e.get("text", ""))) or sq(str(e["text"])) not in sq(ls[l - 1]):
                bad.append(at + ": %s:%d의 실제 내용과 다르다: %s" % (e.get("file"), l, ls[l - 1].strip()[:80]))
        n[r.get("verdict")] = n.get(r.get("verdict"), 0) + 1
    for b in bad:
        print("틀림: " + b)
    print("검토 %d건 (위반 %d, 오탐 %d, 알 수 없음 %d), 근거 오류 %d건" % (
        len(rs), n.get("violation", 0), n.get("false-positive", 0), n.get("unknown", 0), len(bad)))
    return 1 if bad else 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "search", "ai", "cwe", "verify-review"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    ck = load_checks()
    if a.cmd == "verify-review":
        return review(os.path.abspath(a.root))
    if a.cmd == "show":
        for i in a.args:
            if i not in ck:
                print("없는 점검 ID: " + i)
                return 2
            show(ck[i])
    elif a.cmd == "search":
        w = " ".join(a.args).lower()
        for c in ck.values():
            if w in (c.id + c.title + c.fix + " ".join(c.cwe)).lower():
                print("%s: %s" % (c.id, c.title))
    elif a.cmd == "ai":
        for m, t in (("ai", "AI가 검토할 항목"), ("human", "사람이 확인할 항목")):
            print("## " + t)
            for c in ck.values():
                if m in c.method:
                    o = [HOW[x] for x in c.method if x != m]
                    print("- %s: %s%s" % (c.id, c.title, " (도구가 일부를 찾는다)" if o else ""))
    else:
        for i, n, h, c in cwes():
            if not a.args or i in [x.upper().replace("CWE-", "") for x in a.args]:
                print("CWE-%s %s: %s%s" % (i, n, CWE[h], " - " + c.replace(",", ", ") if c else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
