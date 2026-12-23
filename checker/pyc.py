"""실행 중인 Python에 맞는 동봉 pycparser를 고른다. 다른 모듈보다 먼저 import한다."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def choose(ver=None):
    v = tuple(ver or sys.version_info[:2])
    if v >= (3, 11):
        return "3.12"
    if v >= (3, 10):
        return "3.11"
    if v >= (3, 8):
        return "2.23"
    raise SystemExit("Python 3.8 이상이 필요합니다. 현재: %d.%d" % v[:2])


VERSION = os.environ.get("C_CHECK_PYCPARSER") or choose()
_dir = os.path.join(ROOT, "vendor", "pycparser-" + VERSION)
if not os.path.isdir(_dir):
    raise SystemExit("동봉한 pycparser가 없습니다: " + _dir)
sys.dont_write_bytecode = True
sys.path.insert(0, _dir)

import pycparser  # noqa: E402
from pycparser import c_ast, c_generator, c_parser  # noqa: E402,F401

if os.path.dirname(os.path.dirname(os.path.abspath(pycparser.__file__))) != _dir:
    raise SystemExit("다른 pycparser가 먼저 로드되었습니다: " + pycparser.__file__)


def new_parser():
    if VERSION.startswith("2."):
        # 2.x는 표 파일을 쓰려고 할 수 있으므로 막는다.
        return c_parser.CParser(lex_optimize=True, yacc_optimize=True)
    return c_parser.CParser()
