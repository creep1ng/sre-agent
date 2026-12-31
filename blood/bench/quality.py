#!/usr/bin/env python3
"""Size, structure and escape hatches of both backends, counted by the same rules.

Comments, docstrings, blank lines, tests and fixed prompt texts are left out. Lines depend on
the width each author likes, so tokens (names, numbers, strings, operators) are the size to
compare. A decision is a branch, a loop, a match arm, a handler or a short-circuit operator.

    python3 blood/bench/quality.py [--json out.json]
"""
import ast, io, json, re, statistics, sys, tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER)


def python():
    files = sorted((ROOT / "src/sre_agent").rglob("*.py"))
    lines = tokens = 0
    functions, escapes = [], {"Any": 0, "type: ignore / noqa": 0, "except Exception": 0, "assert como guarda": 0}
    for f in files:
        source = f.read_text()
        tree = ast.parse(source)
        dead = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node, clean=False) is not None:
                dead |= set(range(node.body[0].lineno, node.body[0].end_lineno + 1))
            if f.name in ("prompt.py", "postmortem.py") and isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and node.end_lineno - node.lineno > 2:
                dead |= set(range(node.lineno, node.end_lineno + 1))
            if isinstance(node, ast.Name) and node.id == "Any":
                escapes["Any"] += 1
            if isinstance(node, ast.ExceptHandler) and (node.type is None or (isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException"))):
                escapes["except Exception"] += 1
            if isinstance(node, ast.Assert):
                escapes["assert como guarda"] += 1
        escapes["type: ignore / noqa"] += len(re.findall(r"#.*(?:type: ignore|noqa)", source))
        used = set()
        inside = 0  # An interpolated string is one token here, as it is on the other side.
        for t in tokenize.generate_tokens(io.StringIO(source).readline):
            kind = tokenize.tok_name[t.type]
            inside -= kind.endswith("STRING_END")
            counted = inside == 0 and not kind.endswith("STRING_START")
            inside += kind.endswith("STRING_START")
            if counted and t.type not in SKIP and t.start[0] not in dead:
                tokens += 1
                used |= set(range(t.start[0], t.end[0] + 1))
        lines += len(used)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                d = 1
                for x in ast.walk(node):
                    d += isinstance(x, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.match_case, ast.comprehension))
                    d += len(x.values) - 1 if isinstance(x, ast.BoolOp) else 0
                functions.append((d, node.end_lineno - node.lineno + 1, f"{f.relative_to(ROOT)}:{node.lineno} {node.name}"))
    return report(files, lines, tokens, functions, escapes)


TOKEN = re.compile(r'r(#*)".*?"\1|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_]\w*|\d[\w.]*|=>|->|\?\?|&&|\|\||[=!<>+\-*/%]=|\.\.=?|\S', re.S)


def blood():
    files = [f for f in sorted((ROOT / "blood/src").rglob("*.blood")) if f.name != "prompts.blood" and "tests" not in f.name]
    lines = tokens = 0
    functions, escapes = [], {"catch-all `_ =>` en catch": 0, "?? sobre un error": 0, "unsafe / FFI propio": 0, "trap posible (v[i])": 0}
    for f in files:
        source = f.read_text()
        source = re.sub(r"(?m)^\s*//.*$", "", source)
        while (m := re.search(r'(?m)^test "', source)):  # A test ends at its closing brace in column 0.
            source = source[:m.start()] + source[source.index("\n}", m.start()) + 2:]
        found = TOKEN.finditer(source)
        tokens += sum(1 for _ in found)
        lines += sum(1 for line in source.splitlines() if line.strip())
        escapes["catch-all `_ =>` en catch"] += len(re.findall(r"catch \{\s*_ =>|\n\s+_ => (?:fail|std\.sys|\{)", source))
        escapes["unsafe / FFI propio"] += len(re.findall(r"std\.Unsafe|extern service", source))
        escapes["trap posible (v[i])"] += len(re.findall(r"\b\w+\[[a-z]\w*\]", source))
        for m in re.finditer(r"(?m)^( *)(?:pub |priv )?fn ([\w.]+)", source):
            start = m.start()
            end = source.find("\n" + m.group(1) + "}", start)
            one = source.find("\n", start)
            body = source[start:one] if end < 0 or source[start:one].rstrip().endswith("}") else source[start:end]
            plain = re.sub(r'"(?:\\.|[^"\\])*"', '""', body)
            d = 1 + len(re.findall(r"\b(?:if|for|while|loop)\b", plain)) + len(re.findall(r"&&|\|\|", plain))
            # A closure `{ x => .. }` is no branch: only arms at the start of a line or after a comma are.
            d += len(re.findall(r"(?m)(?:^\s*|[,{] )(?:\.\w+[^\n{}]*?|\"[^\n]*?\"|_|\d+|[A-Z][\w.]+[^\n{}]*?(?:\{[^\n{}]*\})?) =>", plain))
            functions.append((d, body.count("\n") + 1, f"{f.relative_to(ROOT)}:{source[:start].count(chr(10)) + 1} {m.group(2)}"))
    del escapes["?? sobre un error"]
    return report(files, lines, tokens, functions, escapes)


def report(files, lines, tokens, functions, escapes):
    decisions = sorted(d for d, *_ in functions)
    return {"files": len(files), "lines": lines, "tokens": tokens, "functions": len(functions), "decisions_total": sum(decisions), "decisions_median": statistics.median(decisions),
            "decisions_p90": decisions[int(len(decisions) * 0.9)], "over_15": sum(d > 15 for d in decisions), "worst": sorted(functions, reverse=True)[:5], "escapes": escapes}


if __name__ == "__main__":
    out = {"python": python(), "blood": blood()}
    out["python"]["dependencies"] = len(re.findall(r"(?m)^\[\[package\]\]", (ROOT / "uv.lock").read_text()))
    out["blood"]["dependencies"] = len(re.findall(r"name:", (ROOT / "blood/package.lock").read_text()))
    for name, r in out.items():
        print(f"== {name}")
        for k, v in r.items():
            print(f"  {k}: " + (json.dumps(v, ensure_ascii=False) if k != "worst" else "".join(f"\n    {d:3} {n:4} lines  {w}" for d, n, w in v)))
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(out, indent=1, ensure_ascii=False))
