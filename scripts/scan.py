#!/usr/bin/env python3
"""C 코드를 점검한다. 사용법: python scan.py [파일 또는 폴더 ...] [옵션]"""
import argparse
import collections
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True


def changed(root):
    """git에서 바뀐 C 파일."""
    def git(*a):
        p = subprocess.run(["git", "-C", root, "-c", "core.quotepath=off"] + list(a), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        if p.returncode:
            raise ValueError("git에서 바뀐 파일을 읽지 못했다: " + p.stderr.decode("utf-8", "replace")[:120])
        return p.stdout.decode("utf-8", "replace").split("\n")
    top = git("rev-parse", "--show-toplevel")[0].strip()
    try:
        names = git("diff", "--name-only", "--diff-filter=d", "HEAD")
    except ValueError:
        names = git("ls-files", "--full-name")          # 아직 커밋이 없는 저장소
    names += git("ls-files", "--others", "--exclude-standard", "--full-name")
    fs = [os.path.join(top, x) for x in names if x.lower().endswith((".c", ".h"))]
    return sorted({os.path.normpath(x) for x in fs if os.path.isfile(x)})


def main(argv=None):
    ap = argparse.ArgumentParser(description="C 코드 사전 점검")
    ap.add_argument("paths", nargs="*", help="파일이나 폴더. 없으면 프로젝트 전체")
    ap.add_argument("--root", default=".", help="프로젝트 폴더")
    ap.add_argument("--config", help="설정 파일(기본: .c-check.json)")
    ap.add_argument("--build", help="compile_commands.json, .uvprojx, .ewp, .cproject 중 하나")
    ap.add_argument("--edition", choices=["2012", "2023", "2025"], help="대응표에서 쓸 판본")
    ap.add_argument("--gcc", help="분석에 쓸 gcc")
    ap.add_argument("-I", dest="include", action="append", help="헤더 폴더")
    ap.add_argument("-D", dest="define", action="append", help="매크로")
    ap.add_argument("--changed", action="store_true", help="git에서 바뀐 파일만")
    ap.add_argument("--fast", action="store_true", help="실행 경로 분석을 빼고 빠르게")
    ap.add_argument("--new", action="store_true", help="기준선 이후 새로 생긴 지적만")
    ap.add_argument("--save-baseline", action="store_true", help="지금 결과를 기준선으로 저장")
    ap.add_argument("--record", action="store_true", help="전체 점검 결과를 이력으로 저장(trend.py로 비교)")
    ap.add_argument("--history", help="이력 폴더(기본: .c-check/history)")
    ap.add_argument("--only", help="점검 ID(쉼표로 구분)")
    ap.add_argument("--rulepack", help="번호 대응표 폴더")
    ap.add_argument("--out", help="결과 폴더(기본: .c-check)")
    ap.add_argument("--limit", type=int, default=30, help="화면에 보일 지적 수")
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    from checker import engine, history, report
    from checker.common import CONF_KO, SURE
    if a.record and (a.paths or a.changed or a.fast or a.only or a.new):
        print("오류: 이력은 옵션 없는 전체 점검에서만 저장한다(--fast, --changed, --only, --new, 파일 지정은 쓸 수 없다).")
        return 2
    t0 = time.time()
    root = os.path.abspath(a.root)
    try:
        cfg = engine.load_config(root, a.config)
        history.gate_config(cfg)
        paths = a.paths
        if a.changed:
            paths = changed(root)
            if not paths:
                print("바뀐 C 파일이 없다.")
                return 0
        s = engine.Scan(root, cfg, dict(build=a.build, gcc=a.gcc, include=a.include, define=a.define,
                                        fast=a.fast, jobs=a.jobs, no_cache=a.no_cache, debug=a.debug))
        s.run(paths)
    except (ValueError, OSError) as e:
        if a.debug:
            raise
        print("오류: %s" % e)
        return 2
    pack, where = engine.rulepack(a.rulepack or cfg.get("rulepack"))
    ed = a.edition or str(cfg.get("edition", "2012"))
    if pack:
        # 고른 판본에 없는 항목은 뺀다. 번호가 아예 없는 추가 점검은 남긴다.
        s.findings = [f for f in s.findings if f.id not in pack or pack[f.id].get(ed) or
                      not any(pack[f.id].get(y) for y in ("2012", "2023", "2025"))]
    else:
        s.notes.append("번호 대응표가 없어 자체 점검 ID로 표시한다")
    if a.only:
        ids = set(a.only.split(","))
        bad = ids - set(s.checks)
        if bad:
            print("오류: 없는 점검 ID: " + ", ".join(sorted(bad)))
            return 2
        s.findings = [f for f in s.findings if f.id in ids]
    out = os.path.abspath(a.out) if a.out else os.path.join(root, ".c-check")
    bl = os.path.join(out, "baseline.json")
    if os.path.isfile(bl):
        with open(bl, encoding="utf-8") as f:
            old = set(json.load(f)["fingerprints"])
        for f in s.findings:
            f.state = f.state or ("old" if f.fp in old else "new")
    elif a.new:
        print("오류: 기준선이 없다. 먼저 --save-baseline으로 저장한다.")
        return 2
    if a.save_baseline:
        if a.paths or a.changed or a.only:
            print("오류: 기준선은 전체 점검에서만 저장한다.")
            return 2
        os.makedirs(out, exist_ok=True)
        with open(bl, "w", encoding="utf-8") as f:
            json.dump({"fingerprints": sorted(f.fp for f in s.findings)}, f, indent=1)
    if a.new:
        s.findings = [f for f in s.findings if f.fp not in old]
    meta = {"edition": ed if pack else "", "rulepack": bool(pack), "fast": a.fast, "whole": s.whole,
            "date": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - t0, 1)}
    rs = report.save(s, out, pack if pack else None, ed, meta)
    n = collections.Counter(r["status"] for r in rs)
    print("점검 파일 %d개, %.1f초 (다시 쓴 결과 %d개)" % (
        len(s.files), time.time() - t0, sum(u["cached"] for u in s.units)))
    print("위반 %d, 의심 %d, 검토 필요 %d, 허용 %d" % (
        n["sure"], n["likely"], n["review"], sum(1 for _, x in s.allowed if x)))
    for r in rs[:a.limit]:
        no = " [%s]" % r["rule"] if r["rule"] else ""
        print("%s:%d: %s%s %s: %s%s" % (r["file"], r["line"], CONF_KO[r["status"]], no, r["check"], r["title"],
                                        " (" + r["detail"] + ")" if r["detail"] else ""))
    if len(rs) > a.limit:
        print("... 나머지 %d건은 결과 파일에 있다" % (len(rs) - a.limit))
    inc = [u for u in s.units if not u["ok"] or u["lost"] or u["notes"]]
    if s.errors or not s.complete:
        print("주의: 끝까지 분석하지 못한 부분이 있다.")
        for e in s.errors:
            print("  - " + e)
        for u in inc[:8]:
            for x in (u["notes"] + ["%s:%d: %s" % (report.rel(s, p), l, w) for p, l, w in u["lost"]])[:3]:
                print("  - %s: %s" % (report.rel(s, u["path"]), x))
    for x in list(dict.fromkeys(s.notes))[:8]:
        print("참고: " + x)
    print("결과: " + os.path.join(out, "report.md"))
    if a.record and s.complete:
        print("이력: " + history.save(s, os.path.abspath(a.history) if a.history else os.path.join(
            root, ".c-check", "history"), ed if pack else "", {"include": a.include, "define": a.define, "build": a.build,
                                                "rulepack": sorted(
                                                    (k, v.get(ed) or "", any(v.get(y) for y in ("2012", "2023", "2025")))
                                                    for k, v in pack.items()) if pack else None}))
    elif a.record:
        print("이력을 저장하지 않았다: 끝까지 분석하지 못했다.")
    if not s.complete:
        return 2
    return 1 if any(r["status"] == SURE for r in rs) else 0


if __name__ == "__main__":
    sys.exit(main())
