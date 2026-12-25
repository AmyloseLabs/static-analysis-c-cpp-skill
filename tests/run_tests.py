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
#include <stdbool.h>
static uint32_t ticks;
extern bool g_ready;
bool g_ready = false;
static const bool g_flags[2] = { true, false };
bool next_state(void);
bool next_state(void)
{
    static bool state = false;
    state = !state;
    return state && g_flags[0];
}
"""
TAIL = """uint32_t clock_now(void);
void wait_time(uint32_t limit);
void wait_time(uint32_t limit)
{
    uint32_t start = clock_now();
    while ((clock_now() - start) < limit)
    {
    }
}
void wait_event(uint32_t limit);
void wait_event(uint32_t limit)
{
    uint32_t start = clock_now();
    while ((clock_now() - start) > limit)
    {
    }
}
#define WIDTH(hi, lo) ((hi) - (lo) + 1)
int32_t same_value(int32_t a);
int32_t same_value(int32_t a)
{
    return a - a;
}
bool same_cond(int32_t a);
bool same_cond(int32_t a)
{
    return a == a;
}
int32_t same_macro(int32_t a);
int32_t same_macro(int32_t a)
{
    return WIDTH(a, a);
}
int32_t no_value(int32_t a);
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
    "gcc": ("compile_commands.json", """[{"directory": ".", "file": "main.c", "arguments": ["gcc", "-mcpu=cortex-m4",
"-mthumb", "-DFROM_PROJECT", "-Iinc", "-c", "main.c"]}]
""", {}, """__attribute__((interrupt)) void timer_entry(void)
{
    ticks++;
}
static void __disable_interrupt(void)
{
}
"""),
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
    """gcc, Keil, IAR의 프로젝트 파일과 확장 문법을 읽는지 확인한다. 실제 컴파일러와 비교하지는 않는다."""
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
        got = {f.func: f.conf for f in s.findings if f.id == "unbounded-wait"}
        if got != {"wait_time": "review", "wait_event": "likely"}:
            bad.append("%s에서 시간 대기를 잘못 나눴다: %s" % (v, got))
        with open(os.path.join(d, "main.c"), encoding="utf-8") as f:
            line = f.read().split("\n").index("    return r;") + 1
        got = {f.func: (f.id, f.conf) for f in s.findings if f.func.startswith("same_") and "redundant" in f.tool}
        want = {"same_value": ("identical-operands", "likely"), "same_cond": ("invariant-condition", "sure")}
        if v != "gcc":          # 변환한 코드에서는 매크로도 펼쳐져 보인다
            want["same_macro"] = ("identical-operands", "review")
        if s.tidy and got != want:
            bad.append("%s에서 양쪽이 같은 식을 잘못 나눴다: %s" % (v, got))
        hit = [f.line for f in s.findings if f.id == "uninitialized-read" and "clang-tidy" in f.tool]
        if s.tidy and hit != [line]:
            bad.append("%s에서 clang-tidy가 찾은 위치가 틀렸다: %s, 실제 %d" % (v, hit, line))
    return bad


def macros(tmp, gcc):
    """헤더의 쓰지 않는 매크로: 10개부터 묶고, 일부만 점검할 때는 판정하지 않는다."""
    bad = []
    d = os.path.join(tmp, "macros")

    def head(n, k):
        return "// FILE: %s.h\n#ifndef %s_H\n#define %s_H\n%s#define %s_USED 1\n#endif\n" % (
            n, n.upper(), n.upper(), "".join("#define %s_%d %d\n" % (n.upper(), i, i) for i in range(k)), n.upper())
    write(d, head("nine", 9) + head("ten", 10) + '// FILE: a.c\n#include "nine.h"\n#include "ten.h"\n' +
          "".join("#define LOCAL_%d %d\n" % (i, i) for i in range(11)) + "static int a = NINE_USED + TEN_USED;\n")

    def go(*a):
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", d, "--gcc", gcc, "--fast"] +
                       list(a), stdout=subprocess.PIPE)
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            r = json.load(f)
        c = {}
        for x in r["findings"]:
            if x["check"] == "unused-macro":
                c.setdefault(x["file"], []).append(x)
        return r, c
    r, c = go()
    if [len(c.get(x, [])) for x in ("nine.h", "ten.h", "a.c")] != [9, 1, 11]:
        bad.append("쓰지 않는 매크로를 잘못 묶었다: %s" % {k: len(v) for k, v in c.items()})
    elif "10개 (전체 11개)" not in c["ten.h"][0]["detail"] or c["ten.h"][0]["line"] != 1:
        bad.append("묶은 매크로의 개수나 위치가 틀렸다: %s" % c["ten.h"][0])
    with open(os.path.join(d, ".c-check", "unused-macros.csv"), encoding="utf-8-sig") as f:
        t = f.read().split()
    if t != ["file,line,macro"] + ["ten.h,%d,TEN_%d" % (i + 3, i) for i in range(10)]:
        bad.append("묶은 매크로의 목록이 틀렸다: %s" % t)
    # 어셈블리의 코드에서 쓰면 쓴 것이고, 주석에만 나오면 쓴 것이 아니다. C 파일의 매크로에는 적용하지 않는다.
    with open(os.path.join(d, "s.S"), "w") as f:
        f.write("  nop ; mov r0, #NINE_1 @ NINE_2\n/* NINE_4 */\n  mov r1, #LOCAL_1\n")
    with open(os.path.join(d, "s.cpp"), "w") as f:
        f.write("const char *s = \"NINE_3\"; int v = NINE_5; // NINE_6 \\\n NINE_7\n"
                "char q = '\"'; // NINE_8 \"\n")
    r, c = go()
    got = {x["detail"] for x in c.get("nine.h", [])}
    if got != {"NINE_%d" % i for i in range(9)} - {"NINE_1", "NINE_5"} or len(c.get("a.c", [])) != 11:
        bad.append("어셈블리에서 쓰는 매크로를 잘못 셌다: %s %s" % (sorted(got), len(c.get("a.c", []))))
    os.remove(os.path.join(d, "s.S"))
    os.remove(os.path.join(d, "s.cpp"))
    r, c = go(os.path.join(d, "a.c"))
    if set(c) != {"a.c"} or not any("19개를 판정하지 않았다" in x for x in r["notes"]) or \
            r["coverage"]["unused-macro"]["status"] == "점검함":
        bad.append("일부만 점검할 때 헤더의 매크로를 판정했다: %s %s" % (list(c), r["notes"]))
    return bad


def asm_pointer(tmp, gcc):
    """어셈블리가 있는 함수의 포인터는 위반으로 단정하지 않고, 빼지도 않는다."""
    d = os.path.join(tmp, "asm_pointer")
    write(d, "int f(int *p);\nint f(int *p)\n{\n    __asm__(\"nop\");\n    return 0;\n}\nint g(int *p);\nint g(int *p)\n"
          "{\n    return *p;\n}\nint h(int *p, int q);\nint h(int *p, int q)\n{\n    return *p;\n}\n"
          "int k(int q);\nint k(int q)\n{\n    __asm__(\"mov r0, q\" : : \"r\"(q), \"m\"(p));\n    return 0;\n}\nint p;\n")
    fs = scan(d, gcc).findings
    got = {f.func: f.conf for f in fs if f.id == "pointer-could-be-const"}
    got["q"] = sorted(f.func for f in fs if f.id == "unused-parameter")
    return [] if got == {"f": "review", "g": "sure", "h": "sure", "q": ["f", "h"]} else ["어셈블리가 있는 함수의 포인터 판정이 틀렸다: %s" % got]


def stable(tmp, gcc):
    """한 줄에 매크로가 여럿이어도 실행할 때마다 같은 곳에 지적을 붙인다. 아니면 기준선이 어긋난다."""
    d = os.path.join(tmp, "stable")
    names = ["M_%s" % x for x in "ABCDEFGH"]
    write(d, "".join("#define %s %d\n" % (n, 11 + i) for i, n in enumerate(names)) + "unsigned f(unsigned x);\n"
          "unsigned f(unsigned x)\n{\n" + "    x |= (%s);\n" % " | ".join(names) * 4 + "    return x;\n}\n")
    seen = set()
    for seed in "0123":
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", d, "--gcc", gcc, "--fast"],
                       stdout=subprocess.PIPE, env=dict(os.environ, PYTHONHASHSEED=seed))
        with open(os.path.join(d, ".c-check", "result.json"), encoding="utf-8") as f:
            fs = json.load(f)["findings"]
        if not any("펼친" in x["detail"] for x in fs):
            return ["매크로로 묶인 지적이 없어 순서를 확인하지 못했다"]
        seen.add(tuple(sorted(x["fingerprint"] for x in fs)))
    return ["실행할 때마다 지적이 달라진다"] if len(seen) != 1 else []


def brief(j):
    """다른 프로세스에서 예제 하나를 점검한다. (지적 ID, 내부 오류)"""
    s = scan(j[0], j[1])
    return {f.id for f in s.findings}, [x for u in s.units for x in u["notes"] if "내부 오류" in x]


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
            more = [ex.submit(f, tmp, gcc) for f in (vendors, macros, stable, asm_pointer)]
            with cf.ProcessPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2))) as px:
                res = list(px.map(brief, [(j[2], gcc) for j in jobs], chunksize=8))
            for f in more:
                bad += f.result()
        for (cid, k, d), (ids, errs) in zip(jobs, res):
            n += 1
            hit = cid in ids
            if hit != (k == "bad"):
                bad.append("%s: %s 예에서 %s" % (cid, "위반" if k == "bad" else "정상",
                                                "나오지 않았다" if k == "bad" else "나왔다"))
            bad += ["%s(%s): %s" % (cid, k, x) for x in errs]
        ck = common.load_checks()
        auto = {i for i, c in ck.items() if set(c.method) & {"text", "ast", "type", "xtu", "flow"}}
        miss = sorted(auto - {c[0] for c in cs})
        if miss:
            bad.append("시험이 없는 자체 점검: " + ", ".join(miss))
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
