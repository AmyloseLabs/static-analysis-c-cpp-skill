"""설치된 컴파일러와 clang-tidy를 찾는다."""
import functools
import glob
import os
import re
import shutil
import subprocess

SKILL = "static-analysis-c-cpp-skill"
NT = os.name == "nt"


def home():
    if os.environ.get("C_CHECK_HOME"):
        return os.environ["C_CHECK_HOME"]
    b = os.environ.get("LOCALAPPDATA") if NT else os.path.expanduser("~/.local/share")
    return os.path.join(b or os.path.expanduser("~"), SKILL)


def run(cmd, timeout=120, **kw):
    """(종료 코드, 표준 출력, 표준 오류). 실행하지 못하면 코드가 None."""
    env = dict(os.environ, LC_ALL="C", LANG="C")
    if os.path.isabs(cmd[0]):       # PATH에 없는 도구도 자기 폴더의 DLL을 찾게 한다
        env["PATH"] = os.path.dirname(cmd[0]) + os.pathsep + env.get("PATH", "")
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           env=env, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "", str(e)
    d = [x.decode("utf-8", "replace").replace("\r\n", "\n") for x in (p.stdout, p.stderr)]
    return p.returncode, d[0], d[1]


def _ok(p, *a):
    return run([p] + list(a), 30)[0] == 0


def _find(name, pats):
    seen = []
    w = shutil.which(name)
    if w:
        seen.append(w)
    for p in pats:
        seen += sorted(glob.glob(os.path.expandvars(p)), reverse=True)
    for p in seen:
        if os.path.isfile(p) and _ok(p, "--version"):
            return os.path.normpath(p)
    return None


def find_gcc(prefix="arm-none-eabi-"):
    x = ".exe" if NT else ""
    n = prefix + "gcc"
    pats = [os.path.join(home(), "tools", "*", "bin", n + x)]
    if NT:
        pats += [r"C:\msys64\*\bin\\" + n + x, r"%ProgramFiles%\Arm GNU Toolchain*\*\bin\\" + n + x,
                 r"%ProgramFiles(x86)%\Arm GNU Toolchain*\*\bin\\" + n + x,
                 r"%ProgramFiles(x86)%\GNU Arm Embedded Toolchain\*\bin\\" + n + x,
                 r"C:\ST\STM32CubeIDE*\STM32CubeIDE\plugins\*gnu-tools-for-stm32*\tools\bin\\" + n + x]
    return _find(n, pats)


def find_tidy():
    x = ".exe" if NT else ""
    pats = [os.path.join(home(), "tools", "*", "clang_tidy", "data", "bin", "clang-tidy" + x)]
    if NT:
        pats += [r"%ProgramFiles%\LLVM\bin\clang-tidy.exe",
                 r"%ProgramFiles%\Microsoft Visual Studio\*\*\VC\Tools\Llvm\x64\bin\clang-tidy.exe",
                 r"%ProgramFiles(x86)%\Microsoft Visual Studio\*\*\VC\Tools\Llvm\bin\clang-tidy.exe"]
    return _find("clang-tidy", pats)


@functools.lru_cache(maxsize=None)
def version(p):
    o = run([p, "--version"], 30)[1]
    m = re.search(r"\d+\.\d+(?:\.\d+)?", o.split("\n")[0] if "gcc" in os.path.basename(p) else o)
    return m.group() if m else "?"


def gcc_info(gcc, flags):
    """(매크로 사전, 시스템 include 경로, 오류)"""
    mac, inc, err = _gcc_info(gcc, tuple(flags))
    return None if mac is None else dict(mac), list(inc), err


@functools.lru_cache(maxsize=None)
def _gcc_info(gcc, flags):
    flags = list(flags)
    c, o, e = run([gcc] + flags + ["-dM", "-E", "-x", "c", "-"], 60, input=b"")
    if c != 0:
        return None, [], e
    mac = {}
    for ln in o.split("\n"):
        p = ln.split(" ", 2)
        if len(p) >= 2 and p[0] == "#define":
            mac[p[1].split("(")[0]] = p[2] if len(p) > 2 else ""
    e2 = run([gcc] + flags + ["-v", "-E", "-x", "c", "-"], 60, input=b"")[2]
    inc = []
    m = re.search(r"search starts here:\n(.*?)End of search list", e2, re.S)
    if m:
        inc = [os.path.normpath(x.strip()) for x in m.group(1).split("\n")
               if x.startswith(" ") and x.strip()]
    return mac, inc, ""


def has_analyzer(gcc):
    """버전이 아니라 실제 결함 예제로 확인한다."""
    src = b"void *malloc(unsigned);void free(void*);int f(void){int*p=malloc(4);free(p);free(p);return 0;}"
    o = os.devnull
    c, _, e = run([gcc, "-fanalyzer", "-O0", "-x", "c", "-c", "-", "-o", o], 60, input=src)
    return "double-free" in e
