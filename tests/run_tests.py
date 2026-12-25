#!/usr/bin/env python3
"""점검마다 위반 예에서 나오고 정상 예에서 나오지 않는지 확인한다."""
import concurrent.futures as cf
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
from checker import common, engine, external, tools  # noqa: E402


def cases():
    out, cur, part = [], None, None
    with open(os.path.join(ROOT, "tests", "cases.txt"), encoding="utf-8") as f:
        for ln in f:
            if ln.startswith("== "):
                cur = [ln[3:].strip(), "", ""]
                out.append(cur)
                part = 1
            elif ln.startswith("-- good"):
                part = 2
            else:
                cur[part] += ln
    return out


def write(d, text):
    name, buf = "t.c", ""
    files = {}
    for ln in text.splitlines(True):
        if ln.startswith("// FILE: "):
            if buf.strip():
                files[name] = buf
            name, buf = ln[9:].strip(), ""
        else:
            buf += ln
    files[name] = buf
    os.makedirs(d)
    for n, b in files.items():
        with open(os.path.join(d, n), "w", encoding="utf-8", newline="\n") as f:
            f.write(b)


def scan(d, gcc):
    s = engine.Scan(d, {"flags": ["-mcpu=cortex-m4", "-mthumb"]}, {"fast": True, "jobs": 1, "no_cache": True,
                                                                  "gcc": gcc})
    s.run([])
    return s


KEIL = """<Project><Targets><Target><TargetName>T1</TargetName><TargetOption>
<TargetCommonOption><Cpu>CPUTYPE("Cortex-M4") CLOCK(1)</Cpu></TargetCommonOption>
<TargetArmAds><Cads><VariousControls><Define>FROM_PROJECT</Define><IncludePath>.\\inc</IncludePath></VariousControls></Cads>
</TargetArmAds></TargetOption><Groups><Group><Files><File><FilePath>.\\main.c</FilePath></File></Files></Group></Groups>
</Target></Targets></Project>
"""
IAR = """<project><configuration><name>Debug</name><settings><name>ICCARM</name><data>
<option><name>CCDefines</name><state>FROM_PROJECT</state></option>
<option><name>CCIncludePath2</name><state>$PROJ_DIR$\\inc</state></option></data></settings></configuration>
<file><name>$PROJ_DIR$\\main.c</name></file></project>
"""
HEAD = """#include <stdint.h>
#include "app.h"
#ifndef FROM_PROJECT
#error "project options were not read"
#endif
static uint32_t ticks;
"""
TAIL = """int32_t no_value(int32_t a);
int32_t no_value(int32_t a)
{
    int32_t r;
    if (a > 0)
    {
        r = 1;
    }
    __disable_interrupt();
    return r;
}
uint32_t app_ticks(void)
{
    ticks += 1U;
    return ticks;
}
"""
VENDOR = {
    "keil": ("p.uvprojx", KEIL, {}, """__packed struct frame { char kind; int32_t value; };
__align(8) static uint8_t area[8];
__irq void timer_entry(void)
{
    ticks++;
}
__asm int32_t add_one(int32_t a)
{
    ADDS r0, r0, #1
    BX lr
}
"""),
    "iar": ("p.ewp", IAR, {"flags": ["-mcpu=cortex-m4", "-mthumb"]}, """__no_init static uint32_t kept;
static volatile uint32_t control @ 0x20000100;
__interrupt void timer_entry(void)
{
    ticks++;
}
"""),
}


def vendors(tmp, gcc):
    """Keil과 IAR의 프로젝트 파일과 확장 문법을 읽는지 확인한다. 실제 컴파일러와 비교하지는 않는다."""
    bad = []
    for v, (name, proj, cfg, code) in VENDOR.items():
        d = os.path.join(tmp, v)
        write(d, "// FILE: %s\n%s// FILE: main.c\n%s%s%s" % (name, proj, HEAD, code, TAIL))
        os.makedirs(os.path.join(d, "inc"))
        with open(os.path.join(d, "inc", "app.h"), "w", encoding="utf-8") as f:
            f.write("#ifndef APP_H\n#define APP_H\nuint32_t app_ticks(void);\n#endif\n")
        s = engine.Scan(d, cfg, {"jobs": 1, "no_cache": True, "gcc": gcc})
        s.run([])
        if not s.complete or s.vendor != v or any(u["lost"] for u in s.units):
            bad.append("%s 프로젝트를 끝까지 분석하지 못했다: %s" % (v, [(u["notes"], u["lost"]) for u in s.units]))
        if not any(f.id == "isr-shared-not-volatile" for f in s.findings):
            bad.append("%s의 인터럽트 함수를 알아보지 못했다" % v)
        with open(os.path.join(d, "main.c"), encoding="utf-8") as f:
            line = f.read().split("\n").index("    return r;") + 1
        hit = [f.line for f in s.findings if f.id == "uninitialized-read" and "clang-tidy" in f.tool]
        if s.tidy and hit != [line]:
            bad.append("%s에서 clang-tidy가 찾은 위치가 틀렸다: %s, 실제 %d" % (v, hit, line))
    return bad


def main():
    gcc = tools.find_gcc()
    if not gcc:
        print("arm-none-eabi-gcc가 필요하다")
        return 2
    tmp = tempfile.mkdtemp(prefix="c-check-test-")
    bad, n = [], 0
    try:
        cs = cases()
        jobs = []
        for i, (cid, b, g) in enumerate(cs):
            for k, t in (("bad", b), ("good", g)):
                d = os.path.join(tmp, "%03d_%s" % (i, k))
                write(d, t)
                jobs.append((cid, k, d))
        with cf.ThreadPoolExecutor(max(2, (os.cpu_count() or 4))) as ex:
            res = list(ex.map(lambda j: scan(j[2], gcc), jobs))
        for (cid, k, d), s in zip(jobs, res):
            n += 1
            hit = any(f.id == cid for f in s.findings)
            if hit != (k == "bad"):
                bad.append("%s: %s 예에서 %s" % (cid, "위반" if k == "bad" else "정상",
                                                "나오지 않았다" if k == "bad" else "나왔다"))
            for u in s.units:
                for x in u["notes"]:
                    if "내부 오류" in x:
                        bad.append("%s(%s): %s" % (cid, k, x))
        ck = common.load_checks()
        auto = {i for i, c in ck.items() if set(c.method) & {"text", "ast", "type", "xtu", "flow"}}
        miss = sorted(auto - {c[0] for c in cs})
        if miss:
            bad.append("시험이 없는 자체 점검: " + ", ".join(miss))
        bad += vendors(tmp, gcc)
        # 억제 주석, 기준선, 종료 코드
        d = os.path.join(tmp, "cli")
        write(d, "int f(void);\nint f(void)\n{\n    int r = 010; /* c-check: allow octal-constant 시험용 */\n"
                 "    return r;\n}\n")
        sc = [sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", d, "--gcc", gcc, "--fast"]

        def cli(*a):
            return subprocess.run(sc + list(a), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        cli("--save-baseline")
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            r = json.load(f)
        if any(x["check"] == "octal-constant" for x in r["findings"]) or len(r["allowed"]) != 1:
            bad.append("억제 주석이 동작하지 않는다")
        if cli("--new").returncode != 0:
            bad.append("기준선 뒤에 새 지적이 없으면 종료 코드가 0이어야 한다")
        with open(os.path.join(d, "t.c"), "r+", encoding="utf-8") as f:
            t = f.read()
            f.seek(0)
            f.write("\n\n\n" + t + "int g(void);\nint g(void)\n{\n    return 011;\n}\n")
        if cli("--new").returncode != 1:
            bad.append("새 위반이 있으면 종료 코드가 1이어야 한다")
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            r = json.load(f)
        if {x["line"] for x in r["findings"]} - set(range(10, 16)):
            bad.append("줄이 밀린 기존 지적을 새 지적으로 보았다: %s" % [
                (x["check"], x["line"]) for x in r["findings"]])
        if r["coverage"]["use-after-free"]["status"] == "점검함":
            bad.append("--fast에서 하지 않은 실행 경로 분석을 점검함으로 표시했다")
        weak = [i for i in external.PATH_IDS if r["coverage"][i]["status"] == "점검함"]
        if weak:
            bad.append("--fast에서 점검함으로 표시했다: " + ", ".join(sorted(weak)))
        a, b = os.path.join(d, "tools", "gcc-1"), os.path.join(d, "victim")
        os.makedirs(a)
        os.makedirs(b)
        with open(os.path.join(d, "installed.json"), "w", encoding="utf-8") as f:
            json.dump([b, "tools", "tools/../victim", "victim", "tools/..", "tools/gcc-1", 3], f)
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "setup.py"), "uninstall", "--yes"],
                       stdout=subprocess.PIPE, env=dict(os.environ, C_CHECK_HOME=d))
        if os.path.isdir(a) or not os.path.isdir(b):
            bad.append("제거 범위가 잘못되었다")
        with open(os.path.join(d, "t.c"), "w", encoding="utf-8") as f:
            f.write("static int r = 010; /* c-check: allow octal-constant */\n")
        cli("--save-baseline")
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            if not any(x["check"] == "octal-constant" for x in json.load(f)["findings"]):
                bad.append("이유 없는 허용 주석을 받아들였다")
        cli("--new")
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            if json.load(f)["findings"]:
                bad.append("기준선에 있는 지적이 --new에 남았다")
        with open(os.path.join(d, "t.c"), "w", encoding="utf-8") as f:
            f.write('#include "none.h"\nint a;\n')
        if cli().returncode != 2:
            bad.append("헤더가 없으면 종료 코드가 2여야 한다")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("pycparser %s, 예제 %d개, 점검 %d종" % (engine.VERSION, n, len(cs)))
    for b in bad:
        print("실패: " + b)
    print("모두 통과" if not bad else "실패 %d건" % len(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(main())
