"""공통 자료 구조."""
import os

from .pyc import ROOT

SURE, LIKELY, REVIEW = "sure", "likely", "review"
CONF_KO = {SURE: "위반", LIKELY: "의심", REVIEW: "검토 필요"}
SEV_KO = {"H": "높음", "M": "보통", "L": "낮음"}


class Check(object):
    __slots__ = ("id", "severity", "method", "cwe", "title", "fix")

    def __init__(self, row):
        self.id, self.severity, m, c, self.title, self.fix = row
        self.method = m.split(",")
        self.cwe = [] if c == "-" else c.split(",")


def load_checks():
    res = {}
    with open(os.path.join(ROOT, "data", "checks.tsv"), encoding="utf-8") as f:
        for ln in f:
            ln = ln.rstrip("\r\n")
            if not ln or ln.startswith("#") or ln.startswith("id\t"):
                continue
            c = Check(ln.split("\t"))
            res[c.id] = c
    return res


class Finding(object):
    __slots__ = ("id", "file", "line", "col", "msg", "conf", "tool", "func", "fp", "state",
                 "cwe", "text", "trace")

    def __init__(self, id, file, line, msg="", conf=SURE, col=0, tool="self", cwe=None, trace=None):
        self.id, self.file, self.line, self.col = id, file, line, col
        self.msg, self.conf, self.tool = msg, conf, tool
        self.cwe = cwe or []
        self.func = self.fp = self.state = self.text = ""
        self.trace = trace or []


class Target(object):
    """대상 CPU의 자료형 크기(비트). gcc -dM -E에서 읽는다."""

    def __init__(self, macros=None):
        m = macros or {}

        def size(n, d):
            try:
                return int(m.get("__SIZEOF_%s__" % n, d)) * 8
            except ValueError:
                return d * 8
        self.char = 8
        self.short = size("SHORT", 2)
        self.int = size("INT", 4)
        self.long = size("LONG", 4)
        self.llong = size("LONG_LONG", 8)
        self.ptr = size("POINTER", 4)
        self.float = size("FLOAT", 4)
        self.double = size("DOUBLE", 8)
        self.ldouble = size("LONG_DOUBLE", 8)
        self.char_unsigned = "__CHAR_UNSIGNED__" in m
        self.measured = bool(m)
