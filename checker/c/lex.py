"""전처리 전 C 원본을 토큰으로 나눈다. 줄 연결을 처리하고 원래 줄·열을 보존한다."""
import bisect
import re

KEYWORDS = set(
    "auto break case char const continue default do double else enum extern float for goto if "
    "inline int long register restrict return short signed sizeof static struct switch typedef "
    "union unsigned void volatile while _Alignas _Alignof _Atomic _Bool _Complex _Generic "
    "_Imaginary _Noreturn _Static_assert _Thread_local".split())
TYPE_WORDS = set("char const double enum float int long short signed struct union unsigned void "
                 "volatile _Atomic _Bool _Complex".split())

_TOK = re.compile(r"""
  (?P<comment>/\*.*?(?:\*/|\Z)|//[^\n]*)
 |(?P<str>(?:u8|[uUL])?"(?:\\.|[^"\\\n])*")
 |(?P<chr>[uUL]?'(?:\\.|[^'\\\n])*')
 |(?P<num>\.?\d(?:[eEpP][+-]|[\w.])*)
 |(?P<id>[A-Za-z_$][\w$]*)
 |(?P<nl>\n)
 |(?P<ws>[ \t\f\v\r]+)
 |(?P<op>\.\.\.|<<=|>>=|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||[-+*/%&|^]=|\#\#|.)
""", re.X | re.S)


class Tok(object):
    __slots__ = ("kind", "text", "line", "col", "pos")

    def __init__(self, kind, text, line, col, pos):
        self.kind, self.text, self.line, self.col, self.pos = kind, text, line, col, pos

    def __repr__(self):
        return "%s:%r@%d" % (self.kind, self.text, self.line)


class Source(object):
    """파일 하나의 토큰과 전처리 지시문."""

    def __init__(self, text, path=""):
        self.path = path
        self.raw = text.replace("\r\n", "\n").replace("\r", "\n")
        self.lines = self.raw.split("\n")
        self.splices = []            # (원본 위치)
        clean, marks, last = [], [(0, 0)], 0
        n = 0
        for m in re.finditer(r"\\[ \t]*\n", self.raw):
            seg = self.raw[last:m.start()]
            clean.append(seg)
            n += len(seg)
            last = m.end()
            marks.append((n, last))
            self.splices.append(m.start())
        clean.append(self.raw[last:])
        self.clean = "".join(clean)
        self._mc = [a for a, _ in marks]
        self._mo = [b for _, b in marks]
        self._ls = [0]
        for m in re.finditer("\n", self.raw):
            self._ls.append(m.end())
        self.toks, self.comments, self.directives = [], [], []
        self.dead = []          # 꺼진 조건부 구간
        self._scan()

    def where(self, pos):
        i = bisect.bisect_right(self._mc, pos) - 1
        o = self._mo[i] + pos - self._mc[i]
        ln = bisect.bisect_right(self._ls, o) - 1
        return ln + 1, o - self._ls[ln] + 1

    def _scan(self):
        cur, start = None, True
        for m in _TOK.finditer(self.clean):
            k = m.lastgroup
            if k == "ws":
                continue
            if k == "nl":
                if cur is not None:
                    self.directives.append(cur)
                    cur = None
                start = True
                continue
            ln, col = self.where(m.start())
            t = Tok(k, m.group(), ln, col, m.start())
            if k == "comment":
                self.comments.append(t)
                continue
            if start and t.text == "#":
                cur = [t]
                start = False
                continue
            start = False
            if cur is not None:
                cur.append(t)
            else:
                self.toks.append(t)
        if cur is not None:
            self.directives.append(cur)

    def macros(self):
        """(이름 토큰, 매개변수 목록 또는 None, 본문 토큰들)"""
        for d in self.directives:
            if len(d) < 3 or d[1].text != "define":
                continue
            name, body, params = d[2], d[3:], None
            if body and body[0].text == "(" and body[0].pos == name.pos + len(name.text):
                params, i = [], 1
                while i < len(body) and body[i].text != ")":
                    if body[i].text != ",":
                        params.append(body[i].text)
                    i += 1
                body = body[i + 1:]
            yield name, params, body


def match(toks, i, o="(", c=")"):
    """toks[i]가 여는 괄호일 때 닫는 괄호의 위치."""
    d = 0
    for j in range(i, len(toks)):
        if toks[j].text == o:
            d += 1
        elif toks[j].text == c:
            d -= 1
            if d == 0:
                return j
    return len(toks) - 1
