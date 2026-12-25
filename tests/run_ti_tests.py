#!/usr/bin/env python3
"""TI 컴파일러 지원을 시험한다. 설치된 컴파일러로만 하고, 없는 것은 건너뛰었다고 표시한다."""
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
from checker import build, engine, ti, tools  # noqa: E402

ID = "com.ti.ccstudio.buildDefinitions."
# 계열: CCS 이름, CPU, 옵션, (char, int, long, double, size_t, ptr, wchar_t 비트), char 부호 없음
FAM = {
    "ti-c6000": ("C6000_8.3", "6600", {"ABI": "eabi", "C_DIALECT": "C99"}, (8, 32, 32, 64, 32, 32, 16), False),
    "ti-arm": ("TMS470_18.12", "7M4", {"ABI": "eabi", "CODE_STATE": "16"}, (8, 32, 32, 64, 32, 32, 16), True),
    "ti-c2000": ("C2000_18.12", "28", {"ABI": "eabi", "FLOAT_SUPPORT": "fpu32"}, (16, 16, 32, 64, 32, 32, 32), False),
    "ti-msp430": ("MSP430_18.12", "mspx", {"ABI": "eabi", "DATA_MODEL": "small"}, (8, 16, 32, 64, 16, 16, 16), True),
}

# 같은 계열에서 자료형 크기가 달라지는 옵션
MORE = [
    ("ti-c2000", ("C2000_18.12", "28", {"ABI": "coffabi"}, (16, 16, 32, 32, 32, 32, 16), False)),
    ("ti-msp430", ("MSP430_18.12", "mspx", {"ABI": "eabi", "DATA_MODEL": "large"}, (8, 16, 32, 64, 32, 32, 16), True)),
    ("ti-msp430", ("MSP430_18.12", "mspx", {"ABI": "eabi", "DATA_MODEL": "restricted"},
                   (8, 16, 32, 64, 16, 32, 16), True)),
]


def cproject(name, cpu, opts, inc=(), dfn=(), excl="", extra=""):
    n = ID + name
    o = ['<option id="%s.compilerID.SILICON_VERSION.1" superClass="%s.compilerID.SILICON_VERSION" value="%s" '
         'valueType="%s"/>' % (n, n, cpu if "C6000" in name else n + ".compilerID.SILICON_VERSION." + cpu,
                               "string" if "C6000" in name else "enumerated")]
    for k, v in opts.items():
        o.append('<option id="%s.compilerID.%s.2" superClass="%s.compilerID.%s" value="%s.compilerID.%s.%s" '
                 'valueType="enumerated"/>' % (n, k, n, k, n, k, v))
    for k, t, vs in (("INCLUDE_PATH", "includePath", inc), ("DEFINE", "definedSymbols", dfn)):
        o.append('<option id="%s.compilerID.%s.3" superClass="%s.compilerID.%s" valueType="%s">%s</option>' % (
            n, k, n, k, t, "".join('<listOptionValue builtIn="false" value="%s"/>' % x for x in vs)))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n<cproject>'
            '<storageModule moduleId="org.eclipse.cdt.core.settings">%s</storageModule></cproject>\n' % "".join(
                '<cconfiguration id="c.%s"><storageModule moduleId="cdtBuildSystem"><configuration name="%s">'
                '<folderInfo resourcePath=""><toolChain superClass="%s.exe.%sToolchain">'
                '<tool superClass="%s.exe.compiler%s">%s</tool></toolChain></folderInfo>%s'
                '<sourceEntries><entry excluding="%s" kind="sourcePath" name=""/></sourceEntries>'
                '</configuration></storageModule></cconfiguration>' % (c, c, n, c, n, c, "".join(o), extra, excl)
                for c in ("Debug", "Release")))


PROJECT = """<?xml version="1.0" encoding="UTF-8"?>
<projectDescription><name>demo</name><linkedResources>
<link><name>shared/linked.c</name><type>1</type><locationURI>PARENT-1-PROJECT_LOC/common/linked.c</locationURI></link>
<link><name>by_variable.c</name><type>1</type><locationURI>UP/more/by_variable.c</locationURI></link>
</linkedResources><variableList><variable><name>UP</name><value>$%7BPARENT-1-PROJECT_LOC%7D</value></variable>
</variableList></projectDescription>
"""
SIZES = """#include <stdint.h>
#include <stddef.h>
#include <wchar.h>
#include "app.h"
#if !defined(FROM_PROJECT) || (LEVEL != 3)
#error "project options were not read"
#endif
struct pair { char c; double d; };
struct lpair { char c; long long d; };
#define SAME(n, e) typedef char check_##n[(e) ? 1 : -1]
"""
MAIN = {
    "ti-c6000": """#include <c6x.h>
#include <stddef.h>
#include "app.h"
far int32_t big_table[4];
#pragma DATA_SECTION(big_table, ".ext")
static uint32_t ticks;
static uint32_t by_create;
static uint32_t by_cfg;
static __int40_t total;
void *Hwi_create(int32_t number, void (*entry)(void), void *params, void *error);
static void on_create(void)
{
    by_create++;
}
void on_cfg(void);
void on_cfg(void)
{
    by_cfg++;
}
interrupt void timer_entry(void)
{
    ticks++;
}
#pragma INTERRUPT(second_entry)
void second_entry(void)
{
    ticks += 2U;
}
uint32_t app_ticks(void)
{
    total = total + (__int40_t)_sadd(1, 2);
    IER |= 2U;
    (void)Hwi_create(5, &on_create, NULL, NULL);
    return ticks + by_create + by_cfg;
}
uint32_t app_locked(void)
{
    uint32_t key = _disable_interrupts();
    ticks += 1U;
    _restore_interrupts(key);
    return ticks;
}
""",
    "ti-arm": """#include "app.h"
static uint32_t ticks;
static uint16_t far;
#pragma INTERRUPT(timer_entry)
void timer_entry(void)
{
    ticks++;
}
uint32_t app_ticks(void)
{
    far = 1U;
    ticks += far;
    return ticks;
}
uint32_t app_locked(void)
{
    uint32_t key = _disable_IRQ();
    ticks += 1U;
    _restore_interrupts(key);
    return ticks;
}
""",
    "ti-c2000": """#include "app.h"
extern cregister volatile unsigned int IER;
struct PIE_VECT { void (*TINT0)(void); };
extern struct PIE_VECT PieVectTable;
static uint32_t ticks;
#pragma CODE_SECTION(timer_entry, ".TI.ramfunc")
__interrupt void timer_entry(void)
{
    ticks++;
}
static void registered(void)
{
    ticks += 2U;
}
uint32_t app_ticks(void)
{
    __asm(" EALLOW");
    PieVectTable.TINT0 = &registered;
    __asm(" EDIS");
    IER |= 1U;
    ticks += 1U;
    return ticks;
}
uint32_t app_locked(void)
{
    __asm(" setc INTM");
    ticks += 1U;
    __asm(" clrc INTM");
    return ticks;
}
""",
    "ti-msp430": """#include <intrinsics.h>
#include "app.h"
static uint32_t ticks;
#pragma vector=20
__interrupt void timer_entry(void)
{
    ticks++;
    __bic_SR_register_on_exit(0x10);
}
uint32_t app_ticks(void)
{
    ticks += 1U;
    return ticks;
}
uint32_t app_locked(void)
{
    uint16_t key = __get_interrupt_state();
    __disable_interrupt();
    ticks += 1U;
    __set_interrupt_state(key);
    return ticks;
}
"""}
# 여러 계열에 공통인 결함과 정상 코드
FAULT = """#include <stdlib.h>
#include <stdbool.h>
#include "app.h"
static bool s_ready = false;
static const bool s_flags[2] = { true, false };
bool next_state(void);
bool next_state(void)
{
    static bool state = false;
    s_ready = !s_ready;
    state = !state;
    return state && s_ready && s_flags[0];
}
int32_t fault_mixed(uint32_t a, int32_t b)
{
    int32_t r = 0;
    if (a > (uint32_t)0U)
    {
        r = (a > b) ? 1 : 2;
    }
    return r;
}
int16_t fault_uninit(int16_t a)
{
    int16_t r;
    if (a > 0)
    {
        r = 1;
    }
    return r;
}
void fault_free(void)
{
    int16_t *p = malloc(sizeof(int16_t));
    if (p != NULL)
    {
        free(p);
        free(p);
    }
}
int16_t fault_call(void)
{
    return not_declared(1);
}
bool good_flag(const int16_t *p)
{
    bool ok = true;
    if (p == NULL)
    {
        ok = false;
    }
    return ok;
}
"""
APP_H = """#ifndef APP_H
#define APP_H
#include <stdint.h>
#include <stdbool.h>
uint32_t app_ticks(void);
uint32_t app_locked(void);
int16_t linked_value(void);
bool good_flag(const int16_t *p);
#endif
"""


def put(d, files):
    for n, t in files.items():
        p = os.path.join(d, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(t)


def sizes(v, exe):
    """자료형 크기를 TI 컴파일러가 실제로 확인하게 하는 코드."""
    c, i, lo, db, sz, pt, w = v[3]
    m = 32 if "C2000" in v[0] else 16 if "MSP430" in v[0] else 64
    s = SIZES
    for n, e, b in (("int", "int", i), ("long", "long", lo), ("double", "double", db), ("size", "size_t", sz),
                    ("ptr", "void *", pt), ("wchar", "wchar_t", w), ("pair", "struct pair", db + m),
                    ("lpair", "struct lpair", 64 + m)):
        s += "SAME(%s, sizeof(%s) == %dU);\n" % (n, e, b // c)
    s += "SAME(sign, ((char)-1 < (char)0) == %d);\n" % (not v[4])
    if exe == "cl6x":
        s += "SAME(wide, sizeof(__int40_t) == 8U);\n"
    return s


def project(d, v, fam, **kw):
    a = dict(inc=("${PROJECT_ROOT}/inc", "${CG_TOOL_ROOT}/include"), dfn=("FROM_PROJECT", "LEVEL=3",
             "TEXT=&quot;\\&quot;a b\\&quot;&quot;"), excl="old|src/skip.c")
    a.update(kw)
    put(d, {"demo/.cproject": cproject(v[0], v[1], v[2], **a), "demo/.project": PROJECT, "demo/inc/app.h": APP_H,
            "demo/src/main_isr.c": MAIN[fam], "demo/src/fault.c": FAULT,
            "demo/src/sizes.c": sizes(v, ti.FAMILY[fam][1]) + "const char *text_value(void);\nconst char *text_value"
            "(void)\n{\n    return TEXT;\n}\n",
            "demo/app.cfg": "var h = Hwi.create(6, \"&on_cfg\", p);\n",
            "demo/src/skip.c": "this is not C\n", "demo/old/old.c": "this is not C\n",
            "demo/Debug/generated.c": "this is not C\n",
            "more/by_variable.c": "static int16_t by_variable;\n".replace("int16_t", "short"),
            "common/linked.c": '#include "app.h"\nint16_t linked_value(void)\n{\n    return 1;\n}\n'})
    return os.path.join(d, "demo")


def scan(d, cfg=None, **o):
    s = engine.Scan(d, cfg or {}, dict({"jobs": 1, "no_cache": True}, **o))
    s.run([])
    return s


def checked(s, v, fam, d, no):
    """자료형 크기를 표의 값, 자체 점검기의 계산과 비교한다. TI 컴파일러는 sizes.c를 컴파일하며 확인한다."""
    t = s.target
    got = (t.char, t.int, t.long, t.double, t.size, t.ptr)
    if got != v[3][:6] or t.char_unsigned != v[4]:
        no("자료형 크기: %s" % (got,))
    # sizes.c의 상수식은 자체 점검기도 계산한다. 틀리면 음수 크기의 배열이 된다.
    from checker.c import front, sema
    pre, tg, _ = s_ti(s)
    c, pp, e = tools.run([s.gcc] + ti.pp_flags(s.ticc, pre, s.db[engine.norm(os.path.join(d, "src", "sizes.c")).lower()]
                                               [1], lambda p: False) + ["-E", "-dD", os.path.join(d, "src", "sizes.c")])
    m = sema.Sema(front.load("sizes.c", pp, lambda p: "sizes.c" not in p, None,
                             (ti.FAMILY[fam][2] + " " + ti.WORDS[fam]).split()), tg)
    n = 0
    for y in m.syms:
        if y.name and y.name.startswith("check_"):
            n += 1
            if y.t.dim != 1:
                no("자체 점검기가 계산한 크기가 TI와 다르다: %s = %s" % (y.name, y.t.dim))
    if n < 9:
        no("크기 확인을 %d개만 했다" % n)


def family(tmp, fam):
    v, bad = FAM[fam], []

    def no(x):
        bad.append("%s: %s" % (fam, x))
    d = project(os.path.join(tmp, fam), v, fam)
    before = {os.path.join(r, f) for r, _, fs in os.walk(os.path.dirname(d)) for f in fs}
    s = scan(d)
    after = {os.path.join(r, f) for r, _, fs in os.walk(os.path.dirname(d)) for f in fs if ".c-check" not in r}
    if before != after:
        no("프로젝트에 새 파일이 생겼다: %s" % sorted(after - before))
    names = sorted(os.path.basename(u["path"]) for u in s.units)
    if names != ["by_variable.c", "fault.c", "linked.c", "main_isr.c", "sizes.c"]:
        no("점검 대상이 틀렸다: %s" % names)
    for u in s.units:
        if not u["ok"] or u["lost"] or [x for x in u["notes"] if not x.startswith("참고: ")]:
            no("%s 분석이 끝나지 않았다: %s %s" % (os.path.basename(u["path"]), u["notes"], u["lost"]))
    if s.errors or not s.complete:
        no("오류: %s" % s.errors)
    checked(s, v, fam, d, no)
    hit = {(f.id, f.func) for f in s.findings}
    for w in (("mixed-category", "fault_mixed"), ("uninitialized-read", "fault_uninit"),
              ("implicit-function", "fault_call"), ("bad-free", "fault_free")):
        if w not in hit:
            no("결함을 찾지 못했다: %s" % (w,))
    if ("isr-nonatomic-access", "app_ticks") not in hit and fam != "ti-c6000":
        no("인터럽트와 함께 쓰는 변수를 찾지 못했다")
    if not any(f.id == "isr-shared-not-volatile" for f in s.findings):
        no("volatile이 없는 공유 변수를 찾지 못했다")
    if fam == "ti-c6000":
        for w in ("by_create", "by_cfg"):
            if not any(f.id == "isr-shared-not-volatile" and w in f.msg for f in s.findings):
                no("등록한 인터럽트 함수를 알아보지 못했다: " + w)
    for f in s.findings:
        if f.id == "isr-nonatomic-access" and f.func == "app_locked":
            no("인터럽트를 막은 구간을 지적했다")
        if f.func == "good_flag" and f.conf == "sure" and f.id not in ("multiple-return",):
            no("정상 코드를 지적했다: %s %s" % (f.id, f.msg))
        if f.id == "implicit-function" and f.func != "fault_call":
            no("내장 함수를 선언하지 않은 함수로 보았다: %s" % f.msg)
    if not any("clang-tidy" in x.tool for x in s.findings) and s.tidy:
        no("clang-tidy 결과가 없다")
    # 실패를 성공으로 보지 않는지 확인한다.
    sc = [sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--fast", "--jobs", "1"]

    def code(name, want, cfg=None, change=None, **kw):
        q = project(os.path.join(tmp, fam + "_" + name), v, fam, **kw)
        put(q, dict(change or {}, **{".c-check.json": json.dumps(cfg or {})}))
        p = subprocess.run(sc + ["--root", q], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        o = p.stdout.decode("utf-8", "replace")
        if p.returncode != 2 or want not in o:
            no("%s: 종료 코드 2와 '%s'가 나와야 한다: %d\n%s" % (name, want, p.returncode, o[-600:]))
    code("option", "모르는 옵션", {"flags": ["-mzz_bogus=1"]})
    code("header", "none.h", change={"src/fault.c": '#include "none.h"\nint a;\n'})
    code("variable", "SOME_SDK", inc=("${PROJECT_ROOT}/inc", "${SOME_SDK}/include"))
    code("missing", "cl", {"ti_cgt": os.path.join(tmp, "nowhere")})
    return bad


def variant(tmp, i):
    """크기만 확인한다."""
    fam, v = MORE[i]
    bad = []
    d = project(os.path.join(tmp, "more%d" % i), v, fam)
    s = scan(d, {"sources": ["src/sizes.c"]}, fast=True)

    def no(x):
        bad.append("%s %s: %s" % (fam, v[2], x))
    if not s.complete:
        no("분석이 끝나지 않았다: %s %s" % (s.errors, [u["notes"] for u in s.units]))
    checked(s, v, fam, d, no)
    return bad


def s_ti(s):
    return next(x for x in s.tis.values() if x)


def plain(tmp):
    """컴파일러가 없어도 되는 시험."""
    bad = []
    f = ti.flags(["--include_path=inc", "-Iother", '--define=A="x y"', "-DB", "--undefine=C", "-mv7M4", "--abi=eabi", "-g",
                  "--c_file=x.c", "--preinclude=p.h", "--compile_only", "-c", "-vmspx"], os.path.join(tmp, "b"))
    b = os.path.join(tmp, "b")
    want = ["-I", os.path.join(b, "inc"), "-I", os.path.join(b, "other"), '-DA="x y"', "-DB", "-UC", "ti:-mv7M4",
            "ti:--abi=eabi", "-include", os.path.join(b, "p.h"), "ti:-vmspx"]
    if f != want:
        bad.append("TI 옵션을 잘못 읽었다: %s" % f)
    if ti.bad_option(">> WARNING: invalid compiler option --x=1 (ignored)") != "--x=1":
        bad.append("모르는 옵션 경고를 알아보지 못했다")
    # 새 ARM 컴파일러는 옵션을 읽는 것만 확인한다.
    d = os.path.join(tmp, "clang")
    n = "TMS470_TICLANG_1.3"
    t = cproject(n, "x", {}, ("${PROJECT_ROOT}/inc",), ("M33",)).replace(
        "SILICON_VERSION", "MCPU").replace("MCPU.x", "MCPU.cortex-m33")
    put(d, {".cproject": t, "a.c": "int a;\n"})
    db, v, notes = build.ccs(os.path.join(d, ".cproject"))
    x = db.get(os.path.join(d, "a.c"))
    if v != "gcc" or x != ["-mcpu=cortex-m33", "-mthumb", "-I", os.path.join(d, "inc"), "-DM33"] or \
            build.TICLANG not in notes:
        bad.append("tiarmclang 프로젝트를 잘못 읽었다: %s %s" % (v, x))
    put(d, {"gnu/.cproject": t.replace(n, "MSP430_GNU_9.3"), "gnu/a.c": "int a;\n"})
    try:
        build.ccs(os.path.join(d, "gnu", ".cproject"))
        bad.append("지원하지 않는 컴파일러를 받아들였다")
    except ValueError:
        pass
    # SYS/BIOS 패키지 경로
    x = os.path.join(tmp, "xdc")
    inc = "${xdc_find:ti/posix/ccs:${ProjName}}"
    put(x, {"p/.cproject": cproject("C6000_8.3", "6600", {}, (inc,)), "p/a.c": "", "sdk/packages/ti/posix/ccs/x.h": "",
            "p/Debug/configPkg/compiler.opt": '-I"%s"' % os.path.join(x, "sdk", "packages").replace("\\", "/")})
    db, v, _ = build.ccs(os.path.join(x, "p", ".cproject"))
    if v.left or os.path.join(x, "sdk", "packages", "ti", "posix", "ccs") not in list(db.values())[0]:
        bad.append("xdc_find 경로를 찾지 못했다: %s %s" % (v.left, db))
    put(x, {"p/Debug/configPkg/compiler.opt": "-DX"})
    if len(build.ccs(os.path.join(x, "p", ".cproject"))[1].left) != 1:
        bad.append("찾지 못한 xdc_find를 알리지 않았다")
    # 폴더와 파일마다 다른 옵션, 제외, compile_commands.json
    fo = ID + "C6000_8.3.compilerID.DEFINE"
    ex = ('<fileInfo resourcePath="src/one.c"><tool superClass="%sC6000_8.3.exe.compilerDebug"><option superClass="%s" '
          'valueType="definedSymbols"><listOptionValue value="ONE"/></option></tool></fileInfo>'
          '<fileInfo resourcePath="src/off.c" exclude="true"/>' % (ID, fo))
    e = os.path.join(tmp, "part")
    put(e, {".cproject": cproject("C6000_8.3", "6600", {}, (), ("ALL",), extra=ex), "src/one.c": "", "src/two.c": "",
            "src/off.c": ""})
    db = build.ccs(os.path.join(e, ".cproject"))[0]
    g = {os.path.basename(k): [x for x in f if x.startswith("-D")] for k, f in db.items()}
    if g != {"one.c": ["-DONE"], "two.c": ["-DALL"]}:
        bad.append("파일별 옵션을 잘못 읽었다: %s" % g)
    put(e, {"compile_commands.json": json.dumps([{"directory": e, "file": "src/one.c", "command":
            '"C:/ti/ti-cgt-c2000_22.6.1.LTS/bin/cl2000.exe" -v28 -DX --include_path="a b" -c src/one.c'}])})
    db, v, _ = build.compile_commands(os.path.join(e, "compile_commands.json"))
    if v != "ti-c2000" or v.want != "22.6.1.LTS" or list(db.values()) != [
            ["ti:-v28", "-DX", "-I", os.path.join(e, "a b")]]:
        bad.append("TI의 compile_commands.json을 잘못 읽었다: %s %s" % (v, db))
    return bad


def main():
    tmp = tempfile.mkdtemp(prefix="c-check-ti-")
    bad, skip = [], []
    try:
        bad += plain(tmp)
        run = [f for f in FAM if ti.roots(f)]
        skip = [f for f in FAM if f not in run]
        if not tools.find_gcc():
            print("arm-none-eabi-gcc가 필요하다")
            return 2
        with cf.ThreadPoolExecutor(4) as ex:
            fs = [ex.submit(family, tmp, f) for f in run] + \
                [ex.submit(variant, tmp, i) for i, x in enumerate(MORE) if x[0] in run]
            for f in fs:
                bad += f.result()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("시험한 계열: %s" % (", ".join(run) or "없음"))
    if skip:
        print("건너뜀(컴파일러 없음): " + ", ".join(skip))
    for b in bad:
        print("실패: " + b)
    print("실패 %d건" % len(bad) if bad else "모두 통과")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(main())
