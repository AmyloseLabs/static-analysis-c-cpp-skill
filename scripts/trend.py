#!/usr/bin/env python3
"""점검 이력의 추이를 보고, 검증받은 유료 도구로 넘길 때인지 판정한다.

이력은 scan.py --record로 저장한다. 종료 코드: 0 전환 가능, 1 아직 아님, 2 판정 불가.
--no-gate를 쓰면 판정하지 않고 추이만 보여 준다.
"""
import argparse
import collections
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from checker import engine, history  # noqa: E402
from checker.common import CONF_KO, LIKELY, REVIEW, SURE  # noqa: E402

KIND = [("fixed", "고침"), ("allowed", "사유를 적고 허용"), ("scope", "점검 범위에서 빠짐"), ("new", "새로 생김"),
        ("again", "다시 생김")]


def line(r):
    return "%s  %s%s  위반 %d, 의심 %d, 검토 필요 %d, 허용 %d" % (
        r["code_date"].replace("T", " "), r["commit"][:7] or "git 없음", "+수정 중" if r["dirty"] else "",
        history.count(r, SURE), history.count(r, LIKELY), history.count(r, REVIEW), len(r["allowed"]))


def show(title, x, limit):
    print("\n## " + title)
    for k, t in KIND:
        c = collections.Counter(y[2] for y in x[k])
        if x[k]:
            print("- %s %d건 (위반 %d, 의심 %d, 검토 필요 %d)" % (t, len(x[k]), c[SURE], c[LIKELY], c[REVIEW]))
    if not any(x.values()):
        print("- 바뀐 것이 없다")
    order = {SURE: 0, LIKELY: 1, REVIEW: 2}
    for k, t in (("again", "다시 생김"), ("new", "새로 생김")):
        for y in sorted(x[k], key=lambda y: (order[y[2]], y[3], y[4]))[:limit]:
            print("  %s %s:%d %s %s" % (t, y[3], y[4], CONF_KO[y[2]], y[1]))
        if len(x[k]) > limit:
            print("  ... %s 나머지 %d건" % (t, len(x[k]) - limit))


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", help="프로젝트 폴더")
    ap.add_argument("--config", help="설정 파일(기본: .c-check.json)")
    ap.add_argument("--history", help="이력 폴더(기본: .c-check/history)")
    ap.add_argument("--limit", type=int, default=10, help="보여 줄 지적 수")
    ap.add_argument("--no-gate", action="store_true", help="판정하지 않고 추이만 본다. 위반이 남아 있어도 종료 코드는 0이다")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    try:
        cfg = engine.load_config(root, a.config)
        rs = history.load(a.history or os.path.join(root, ".c-check", "history"))
        if rs:
            cur = rs[-1]
            print("## 이력 %d개" % len(rs))
            for r in rs[-10:]:
                d = history.env_diff(r, cur)
                print("- %s%s" % (line(r), "  (지금과 다름: %s)" % ", ".join(d) if d else ""))
            same = [r for r in rs if history.same_env(r, cur)]
            if len(same) < len(rs):
                print("\n주의: %s이(가) 다른 이력 %d개는 건수를 바로 비교하지 않았다. 비교하려면 이전 커밋을 "
                      "git worktree로 꺼내 지금 스킬로 다시 저장한다(references/config.md의 '이력')." % (
                          ", ".join(sorted({x for r in rs for x in history.env_diff(r, cur)})), len(rs) - len(same)))
            if len(same) > 1:
                show("처음과 비교 (%s)" % same[0]["code_date"][:10], history.compare(same[0], cur), a.limit)
                if len(same) > 2:
                    show("직전과 비교", history.compare(same[-2], cur, same[:-2]), a.limit)
                raw = collections.Counter(cur["raw"])
                raw.subtract(same[0]["raw"])
                top = sorted(((v, k) for k, v in raw.items() if v), key=lambda x: (-abs(x[0]), x[1]))[:8]
                if top:
                    print("\n## 점검별 증감 (묶기 전 개수)")
                    for v, k in top:
                        print("- %s: %d → %d (%+d)" % (k, same[0]["raw"].get(k, 0), cur["raw"].get(k, 0), v))
        if a.no_gate:
            return 0 if rs else 2
        c, why, info = history.gate(rs, root, cfg)
    except (ValueError, OSError, KeyError) as e:
        print("오류: %s" % e)
        return 2
    print("\n## 판정: " + ("전환 가능", "아직 아님", "판정 불가")[c])
    for x in why:
        print("- " + x)
    for x in info:
        print("- 참고: " + x)
    if c == 0:
        print("- 검증받은 유료 도구에서는 위반이 더 나올 수 있다. 이 판정은 표준을 지켰다는 뜻이 아니다.")
    return c


if __name__ == "__main__":
    sys.exit(main())
