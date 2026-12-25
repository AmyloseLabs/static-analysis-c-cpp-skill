#!/usr/bin/env python3
"""README의 실행 화면(docs/demo.svg)을 실제 점검 결과로 만든다. 사용법: python docs/make_demo.py"""
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLOR = {"위반": "#ff7b72", "의심": "#e3b341"}


def main():
    d = os.path.join(tempfile.mkdtemp(prefix="c-check-demo-"), "firmware")
    try:
        shutil.copytree(os.path.join(ROOT, "examples", "demo", "before"), d, ignore=shutil.ignore_patterns(".c-check"))
        p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scan.py"), "--root", d],
                           stdout=subprocess.PIPE)
    finally:
        shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    if p.returncode != 1:
        raise SystemExit("예제 점검이 예상대로 끝나지 않았다: %d" % p.returncode)
    out = [("$ ", "#7ee787", "python scripts\\scan.py --root firmware")]
    for ln in p.stdout.decode("utf-8").splitlines():
        m = re.match(r"^(\S+:\d+): (위반|의심) ([\w-]+): (.*)$", ln)
        if m:
            out.append((m.group(2) + "  ", COLOR[m.group(2)], "%s  %s" % (m.group(1), m.group(3))))
            out.append(("", "sub", re.sub(r" \(.*", "", m.group(4))))
        elif ln.startswith("위반 "):
            out += [("", "", ln), ("", "", "")]
        elif ln.startswith("점검 파일"):
            out.append(("", "", re.sub(r", [\d.]+초.*", "", ln)))
    h, w = 24, 760
    t = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" '
         'aria-label="점검 실행 화면">' % (w, 62 + h * len(out), w, 62 + h * len(out)),
         '<rect width="100%" height="100%" rx="10" fill="#0d1117" stroke="#30363d"/>',
         '<circle cx="22" cy="20" r="6" fill="#ff5f56"/><circle cx="42" cy="20" r="6" fill="#ffbd2e"/>'
         '<circle cx="62" cy="20" r="6" fill="#27c93f"/>',
         '<g font-family="Consolas, \'D2Coding\', \'Malgun Gothic\', \'Noto Sans KR\', monospace" font-size="14" '
         'fill="#c9d1d9" xml:space="preserve">']
    for i, (a, c, b) in enumerate(out):
        s = '<tspan fill="%s" font-weight="bold">%s</tspan>' % (c, html.escape(a)) if a else ""
        t.append('<text x="%d" y="%d">%s%s</text>' % (66 if c == "sub" else 20, 58 + h * i, s, html.escape(b)))
    t += ["</g>", "</svg>"]
    with open(os.path.join(ROOT, "docs", "demo.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(t) + "\n")


if __name__ == "__main__":
    main()
