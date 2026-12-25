#!/usr/bin/env python3
"""이력 저장, 추이 비교, 전환 판정을 시험한다."""
import concurrent.futures as cf
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from checker import history, tools  # noqa: E402

HEAD = "#include <stdint.h>\nstatic int32_t f(int32_t a)\n{\n    int32_t r = a;\n"
TAIL = "    return r;\n}\nint main(void)\n{\n    return f(1);\n}\n"
A, B = "    r = r + 010;\n", "    r = r + 011;\n"
CLEAN = HEAD + "    r = r + 1;\n" + TAIL


class Box(object):
    """시험용 프로젝트 하나."""

    def __init__(self, tmp, name, gcc):
        self.d, self.gcc, self.bad = os.path.join(tmp, name), gcc, []
        self.name = name
        os.makedirs(self.d)
        self.config()

    def config(self, **kw):
        self.put(".c-check.json", json.dumps(dict({"flags": ["-mcpu=cortex-m4", "-mthumb"]}, **kw)))

    def put(self, n, t):
        p = os.path.join(self.d, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(t)

    def run(self, script, *a):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", script), "--root", self.d] + list(a),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout.decode("utf-8", "replace")

    def record(self, text=None):
        if text is not None:
            self.put("t.c", text)
        return self.run("scan.py", "--gcc", self.gcc, "--record")

    def saved(self, text=None):
        """이력이 저장되어야 하는 점검. 안 되면 출력을 남긴다."""
        n = len(self.files())
        c, o = self.record(text)
        self.check(len(self.files()) == n + 1, "이력이 저장되지 않았다(종료 코드 %d)" % c, o)

    def files(self):
        return sorted(glob.glob(os.path.join(self.d, ".c-check", "history", "*.json")))

    def last(self):
        return history.load(os.path.join(self.d, ".c-check", "history"))

    def edit(self, p, fn):
        with open(p, encoding="utf-8") as f:
            r = json.load(f)
        fn(r)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(r, f)

    def check(self, ok, msg, out=""):
        if not ok:
            self.bad.append("%s: %s\n%s" % (self.name, msg, out[-900:]))

    def trend(self, code, *words):
        c, o = self.run("trend.py")
        self.check(c == code and all(w in o for w in words), "종료 코드 %d와 %s가 나와야 한다(실제 %d)" % (
            code, list(words), c), o)
        return o


def flow(x):
    """고침, 다시 생김, 새로 생김, 전환 가능, 기록 뒤 변경."""
    x.trend(2, "이력이 없다")
    x.record(HEAD + A + TAIL)
    x.trend(1, "아직 아님", "위반이")
    c, o = x.record(CLEAN)
    x.check("이력:" in o, "이력을 저장하지 않았다", o)
    o = x.trend(0, "전환 가능", "고침 ", "표준을 지켰다는 뜻이 아니다")
    x.check("새로 생김" not in o, "고친 뒤에 새 지적이 있다", o)
    x.record(HEAD + A + TAIL)
    x.trend(1, "다시 생김", "다시 생긴 위반 ")
    x.record(HEAD + A + B + TAIL)
    x.trend(1, "새로 생긴 위반 ")
    x.record(CLEAN)
    x.trend(0, "전환 가능")
    x.put("t.c", CLEAN + "\n")
    x.trend(2, "판정 불가", "t.c")


def allow(x):
    """허용한 것과 끈 것은 고친 것과 따로 센다."""
    x.record(HEAD + A + B + TAIL)
    x.record(HEAD + A.replace("\n", " /* c-check: allow octal-constant 시험용 */\n") + B + TAIL)
    o = x.trend(1, "사유를 적고 허용 1건")
    x.check("고침" not in o, "허용한 것을 고친 것으로 셌다", o)
    x.config(disable=["octal-constant"])
    x.record()
    o = x.trend(0, "점검 범위에서 빠짐", "끈 점검이 있다: octal-constant")
    x.check("고침" not in o, "끈 점검을 고친 것으로 셌다", o)


def version(x):
    """스킬이나 설정이 다르면 비교하지 않는다."""
    x.record(HEAD + A + TAIL)
    x.edit(x.files()[0], lambda r: r["env"].update(skill="old"))
    x.record(CLEAN)
    o = x.trend(0, "주의: 스킬 버전", "worktree")
    x.check("고침" not in o, "버전이 다른 이력을 비교했다", o)
    x.config(define=["X=1"])
    x.record()
    x.trend(0, "점검 설정")
    x.edit(x.files()[-1], lambda r: r["env"].update(skill="old"))
    x.trend(2, "스킬이 바뀌었다")


def failed(x):
    """분석 실패, 일부 점검, 잘못된 설정."""
    x.record(CLEAN)
    n = len(x.files())
    c, o = x.record('#include "none.h"\n' + CLEAN)
    x.check(c == 2 and "이력을 저장하지 않았다" in o and len(x.files()) == n, "분석 실패를 이력에 저장했다", o)
    x.put("t.c", CLEAN)
    x.edit(os.path.join(x.d, ".c-check", "result.json"), lambda r: r["meta"].update(date="2999-01-01 00:00:00"))
    x.trend(2, "끝까지 되지 않았다")
    for a in (["--fast"], ["--changed"], ["--new"], ["--only", "octal-constant"], [os.path.join(x.d, "t.c")]):
        c, o = x.run("scan.py", "--record", *a)
        x.check(c == 2 and "전체 점검에서만" in o, "일부 점검을 이력에 저장하려 했다: %s" % a, o)
    for g in ({"likely_reduction": 120}, {"x": 1}, {"likely_reduction": True}, 3):
        x.config(gate=g)
        c, o = x.run("trend.py")
        x.check(c == 2 and "오류" in o, "잘못된 gate를 받아들였다: %s" % g, o)


def likely(x):
    """의심의 감소 기준과 검토 판정."""
    hdr = "".join("int32_t g%d(void);\n" % i for i in range(10))
    x.put("t.h", "#ifndef T_H\n#define T_H\n#include <stdint.h>\n" + hdr + "#endif\n")

    def body(n):
        return '#include "t.h"\n' + "".join("int32_t g%d(void)\n{\n    return %d;\n}\n" % (i, i) for i in range(n))
    x.record(body(10))
    n0 = history.count(x.last()[-1], "likely")
    x.check(n0 == 10 and not history.count(x.last()[-1], "sure"), "시험 코드의 지적이 예상과 다르다: %s" % (
        x.last()[-1]["findings"]))
    x.record(body(3))
    x.trend(1, "의심이 70% 줄었다")
    x.config(gate={"likely_reduction": 70})
    x.trend(0, "전환 가능")
    x.config()
    rs = [{"check": f[1], "file": f[3], "line": f[4], "verdict": "false-positive", "reason": "시험",
           "evidence": [{"file": f[3], "line": f[4], "text": "g"}]} for f in x.last()[-1]["findings"] if f[2] == "likely"]
    x.put(".c-check/review.json", json.dumps(rs))
    x.trend(0, "판정이 없는 것 0건")
    rs[0]["verdict"] = "violation"
    x.put(".c-check/review.json", json.dumps(rs))
    x.trend(1, "판정이 없는 것 1건")
    rs[0]["evidence"][0]["text"] = "없는 내용"
    x.put(".c-check/review.json", json.dumps(rs))
    x.trend(1, "근거가 코드와 맞지 않아")


def repo(x):
    """git 순서, 묶기 전 개수, 개인 경로."""
    def git(*a):
        subprocess.run(["git", "-C", x.d, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                        "commit.gpgsign=false"] + list(a), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
                       env=dict(os.environ, GIT_COMMITTER_DATE="2020-01-0%d 00:00:00 +0000" % git.day,
                                GIT_AUTHOR_DATE="2020-01-01 00:00:00 +0000"))
    git.day = 1
    git("init", "-q")
    x.put("t.h", "#ifndef T_H\n#define T_H\n" + "".join("#define M_%d %d\n" % (i, i) for i in range(12)) + "#endif\n")
    x.put("t.c", '#include "t.h"\n' + CLEAN)
    git("add", "t.c", "t.h", ".c-check.json")
    git("commit", "-qm", "1")
    git.day = 2
    x.put("t.c", '#include "t.h"\n' + CLEAN + "\n")
    git("commit", "-qam", "2")
    x.record()
    old = os.path.join(x.d + "_old")
    git("worktree", "add", "-q", old, "HEAD~1")
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", old, "--gcc", x.gcc, "--record",
                    "--history", os.path.join(x.d, ".c-check", "history")], stdout=subprocess.PIPE)
    r = x.last()
    x.check(len(r) == 2 and [y["code_date"][:4] for y in r] == ["2020", "2020"] and r[0]["date"] >= r[1]["date"] and
            not any(y["dirty"] for y in r), "커밋 순서로 정렬하지 않았다", str([(y["code_date"], y["dirty"]) for y in r]))
    x.check(r[-1]["raw"].get("unused-macro") == 12 and sum(f[1] == "unused-macro" for f in r[-1]["findings"]) == 1,
            "묶기 전 개수가 틀렸다: %s" % r[-1]["raw"])
    for p in x.files():
        with open(p, encoding="utf-8") as f:
            t = f.read().lower()
        for w in (os.path.basename(x.d).lower() + "/", os.path.expanduser("~").replace("\\", "/").lower(), ":\\\\", ":/"):
            x.check(w not in t, "이력에 경로가 있다: " + w)


def scope(x):
    """다른 파일을 빼서 없어진 지적은 고친 것이 아니다. 범위에 적은 절대 경로는 이력에 남지 않는다."""
    x.put("a.c", "#include <stdint.h>\nextern volatile int32_t v;\nvolatile int32_t v = 0;\nint main(void)\n{\n"
          "    v += 1;\n    return 0;\n}\n")
    x.put("irq.c", "#include <stdint.h>\nextern volatile int32_t v;\nvoid T_IRQHandler(void);\nvoid T_IRQHandler(void)\n"
          "{\n    v = v + 1;\n}\n")
    x.saved()
    x.config(exclude=["irq.c", x.d.replace("\\", "/") + "/none/*", "C:/secret/lib/*"])
    x.saved()
    c, o = x.run("trend.py")
    x.check("점검 범위에서 빠짐" in o and "고침" not in o, "범위를 줄인 것을 고친 것으로 셌다", o)
    with open(x.files()[-1], encoding="utf-8") as f:
        t = f.read()
    x.check("secret" not in t and x.d.replace("\\", "/") not in t and "none/*" in t, "범위의 절대 경로가 이력에 있다")
    x.config(exclude=["C:/one/irq.c"])
    x.saved()
    x.config(exclude=["C:/two/irq.c"])
    x.saved()
    r = x.last()
    x.check(r[-1]["scope"] != r[-2]["scope"], "이름이 같은 밖의 파일을 구분하지 못했다")
    n = len(r)
    for v in ("9.9", ""):
        x.put("rp/map.csv", "check_id,2012,2023,2025\nisr-nonatomic-access,%s,9.9,\n" % v)
        x.config(rulepack=os.path.join(x.d, "rp"))
        x.saved()
    r = x.last()
    x.check(len(r) == n + 2 and not history.same_env(r[-1], r[-2]), "번호 대응표가 바뀐 이력을 비교했다")


def main():
    gcc = tools.find_gcc()
    if not gcc:
        print("arm-none-eabi-gcc가 필요하다")
        return 2
    tmp, bad = tempfile.mkdtemp(prefix="c-check-trend-"), []
    try:
        fs = [flow, allow, version, failed, likely, repo, scope]
        xs = [Box(tmp, f.__name__, gcc) for f in fs]
        with cf.ThreadPoolExecutor(4) as ex:
            for r in [ex.submit(f, x) for f, x in zip(fs, xs)]:
                r.result()
        for x in xs:
            bad += x.bad
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for b in bad:
        print("실패: " + b)
    print("실패 %d건" % len(bad) if bad else "모두 통과 (%d가지 상황)" % len(fs))
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(main())
