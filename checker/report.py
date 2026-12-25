"""결과를 JSON, CSV, SARIF, Markdown으로 저장한다."""
import collections
import csv
import json
import os

from .common import CONF_KO, LIKELY, REVIEW, SEV_KO, SURE


def rel(s, p):
    try:
        return os.path.relpath(p, s.root).replace("\\", "/")
    except ValueError:
        return p


def rule_no(pack, edition, id):
    r = (pack or {}).get(id)
    return (r.get(edition) or "") if r else ""


def rows(s, pack, edition):
    for f in s.findings:
        c = s.checks[f.id]
        yield {"file": rel(s, f.file), "line": f.line, "column": f.col, "check": f.id,
               "standard": edition if rule_no(pack, edition, f.id) else "",
               "rule": rule_no(pack, edition, f.id),
               "category": ((pack or {}).get(f.id) or {}).get("category", "") or "",
               "cwe": " ".join(f.cwe), "severity": c.severity, "status": f.conf, "state": f.state,
               "function": f.func, "tool": f.tool, "title": c.title, "detail": f.msg, "fix": c.fix,
               "code": f.text[:160], "fingerprint": f.fp}


def save(s, out, pack, edition, meta):
    os.makedirs(out, exist_ok=True)
    rs = list(rows(s, pack, edition))
    cov = s.coverage()
    data = {"format": 1, "meta": meta, "tools": s.tool, "complete": s.complete, "notes": s.notes,
            "errors": s.errors, "findings": rs,
            "allowed": [{"file": rel(s, f.file), "line": f.line, "check": f.id, "reason": a}
                        for f, a in s.allowed],
            "units": [{"file": rel(s, u["path"]), "ok": u["ok"], "notes": u["notes"],
                       "skipped": [{"file": rel(s, a), "line": b, "reason": c} for a, b, c in u["lost"]]}
                      for u in s.units],
            "files": [rel(s, f) for f in s.files],
            "coverage": {k: {"status": a, "by": b, "rule": rule_no(pack, edition, k)}
                         for k, (a, b) in cov.items()}}
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "result.csv"), "w", encoding="utf-8-sig", newline="") as f:
        k = ["file", "line", "column", "standard", "rule", "category", "cwe", "check", "severity", "status",
             "state", "function", "tool", "title", "detail", "fix", "code", "fingerprint"]
        w = csv.DictWriter(f, k)
        w.writeheader()
        w.writerows(rs)
    if s.whole and "unused-macro" not in s.cfg.get("disable", []):
        with open(os.path.join(out, "unused-macros.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["file", "line", "macro"])
            w.writerows([rel(s, p), l, n] for p, l, n in s.idle_macros)
    with open(os.path.join(out, "result.sarif"), "w", encoding="utf-8") as f:
        json.dump(sarif(s, rs), f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write(markdown(s, rs, cov, pack, edition))
    return rs


def sarif(s, rs):
    ids = sorted({r["check"] for r in rs})
    lv = {SURE: {"H": "error", "M": "warning", "L": "note"}, LIKELY: {"H": "warning", "M": "warning", "L": "note"},
          REVIEW: {"H": "note", "M": "note", "L": "note"}}
    st = {"new": "new", "old": "unchanged"}
    res = []
    for r in rs:
        x = {"ruleId": r["check"], "ruleIndex": ids.index(r["check"]), "level": lv[r["status"]][r["severity"]],
             "message": {"text": r["title"] + (": " + r["detail"] if r["detail"] else "")},
             "locations": [{"physicalLocation": {"artifactLocation": {"uri": r["file"], "uriBaseId": "ROOT"},
                                                 "region": {"startLine": max(1, r["line"])}}}],
             "partialFingerprints": {"cCheck/v1": r["fingerprint"]},
             "properties": {"status": r["status"], "tool": r["tool"], "cwe": r["cwe"].split(),
                            "rule": r["rule"], "function": r["function"]}}
        if r["state"] in st:
            x["baselineState"] = st[r["state"]]
        res.append(x)
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "static-analysis-c-cpp-skill", "rules": [
            {"id": i, "shortDescription": {"text": s.checks[i].title},
             "help": {"text": s.checks[i].fix}} for i in ids]}},
        "originalUriBaseIds": {"ROOT": {"uri": "file:///" + s.root.replace("\\", "/").lstrip("/") + "/"}},
        "invocations": [{"executionSuccessful": bool(s.complete)}], "results": res}]}


def _cell(x):
    return str(x).replace("|", "\\|").replace("\n", " ")


def markdown(s, rs, cov, pack, edition):
    n = collections.Counter(r["status"] for r in rs)
    o = ["# C 사전 점검 결과", "",
         "이 결과는 사전 점검이다. 지적이 없다고 해서 코딩 표준을 지켰다는 뜻은 아니다.", "",
         "| 구분 | 수 |", "|---|---|"]
    for k in (SURE, LIKELY, REVIEW):
        o.append("| %s | %d |" % (CONF_KO[k], n[k]))
    o += ["| 사유를 적고 허용한 것 | %d |" % sum(1 for _, a in s.allowed if a),
          "| 점검한 파일 | %d |" % len(s.files), ""]
    if not s.complete:
        o += ["**일부 파일을 끝까지 분석하지 못했다. 아래 '분석하지 못한 부분'을 먼저 해결한다.**", ""]
    bad = [(u["path"], x) for u in s.units for x in u["notes"]] + \
        [(a, "%d번째 줄: %s" % (b, c)) for u in s.units for a, b, c in u["lost"]]
    if bad or s.errors:
        o += ["## 분석하지 못한 부분", ""]
        o += ["- " + e for e in s.errors]
        o += ["- %s: %s" % (rel(s, p), x) for p, x in dict.fromkeys(bad)] + [""]
    if s.notes:
        o += ["## 참고", ""] + ["- " + x for x in dict.fromkeys(s.notes)] + [""]
    g = collections.OrderedDict()
    for r in rs:
        g.setdefault((r["status"], r["check"]), []).append(r)
    for st in (SURE, LIKELY, REVIEW):
        ks = [k for k in g if k[0] == st]
        if not ks:
            continue
        o += ["## " + CONF_KO[st], ""]
        for k in ks:
            c = s.checks[k[1]]
            no = rule_no(pack, edition, k[1])
            tag = " · ".join(x for x in ["%s %s" % (edition, no) if no else "", " ".join(c.cwe),
                                         "심각도 " + SEV_KO[c.severity]] if x)
            o += ["### %s (%d건)" % (k[1], len(g[k])), "", "%s. %s" % (c.title, tag), "",
                  "고치는 방법: %s" % c.fix, "", "| 위치 | 내용 | 코드 |", "|---|---|---|"]
            for r in g[k][:50]:
                o.append("| %s:%d | %s | `%s` |" % (r["file"], r["line"], _cell(r["detail"]),
                                                    _cell(r["code"][:80]).replace("`", "'")))
            if len(g[k]) > 50:
                o.append("| … | 나머지 %d건은 result.csv에 있다 | |" % (len(g[k]) - 50))
            o.append("")
    if s.allowed:
        o += ["## 허용한 지적", "", "| 위치 | 점검 | 사유 |", "|---|---|---|"]
        o += ["| %s:%d | %s | %s |" % (rel(s, f.file), f.line, f.id, _cell(a) or "**사유 없음(허용하지 않음)**")
              for f, a in s.allowed] + [""]
    o += ["## 점검 현황", "", "| 상태 | 점검 수 |", "|---|---|"]
    cc = collections.Counter(a for a, _ in cov.values())
    o += ["| %s | %d |" % x for x in cc.most_common()] + [""]
    for st in ("점검 안 함", "일부 도구로만 점검", "헤더는 전체 점검에서만 확인", "AI 검토 필요", "일부 점검, AI 검토 필요", "사람 확인 필요"):
        v = [i for i, (a, _) in cov.items() if a == st]
        if v:
            o += ["- **%s**: %s" % (st, ", ".join(v))]
    return "\n".join(o) + "\n"
