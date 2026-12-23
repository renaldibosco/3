"""Tools the agents can call. Each declares its arguments and its risk:

  safe      runs straight away (reading, searching, arithmetic, memory)
  approval  the run pauses until a person approves this exact call (anything that changes
            the world: sending a message, writing a file)
"""
from __future__ import annotations

import ast
import math
import operator
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class Tool:
    name: str
    description: str
    params: dict  # name -> description
    risk: str
    fn: Callable[..., str]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "args": self.params, "needs_approval": self.risk == "approval"}


# ---------------------------------------------------------------- calculator (no eval)
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp, "sin": math.sin, "cos": math.cos,
         "tan": math.tan, "abs": abs, "round": round, "min": min, "max": max}
CONSTS = {"pi": math.pi, "e": math.e}


def calculate(expression: str) -> str:
    """Arithmetic only: the expression is parsed and walked, never executed as Python."""
    expr = expression.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"\1/100*", expr)  # "15% of 200"

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            if isinstance(n.op, ast.Pow) and abs(ev(n.right)) > 100:
                raise ValueError("exponent too large")
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and not n.keywords:
            return FUNCS[n.func.id](*[ev(a) for a in n.args])
        if isinstance(n, ast.Name) and n.id in CONSTS:
            return CONSTS[n.id]
        raise ValueError(f"not allowed in a calculation: {ast.dump(n)[:40]}")

    value = ev(ast.parse(expr.strip(), mode="eval"))
    return f"{expression.strip()} = {round(value, 10):g}"


# ---------------------------------------------------------------- document search (BM25 over a folder)
def _tok(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 2 and w not in {"the", "and", "for", "with", "how", "what", "you", "are"}]


class Docs:
    """A small BM25 over the Markdown files in a folder, split at headings. Set GRANTH_URL to use
    a Granth server instead, for hybrid retrieval and cited answers."""

    def __init__(self, folder: str | Path = "knowledge"):
        self.passages: list[tuple[str, str]] = []  # (where, text)
        for f in sorted(Path(folder).glob("*.md")) if Path(folder).exists() else []:
            head, buf = f.stem, []
            for line in f.read_text(encoding="utf-8").splitlines():
                m = re.match(r"^#{1,4}\s+(.*)", line)
                if m:
                    if buf:
                        self.passages.append((f"{f.name} › {head}", "\n".join(buf)))
                    head, buf = m.group(1).strip(), []
                elif line.strip():
                    clean = re.sub(r"\[([^\]]+)\]\([^)]*\)|!\[[^\]]*\]\([^)]*\)|[`*|]", r"\1", line.strip())
                    buf.append(re.sub(r"^>\s*", "", clean))
            if buf:
                self.passages.append((f"{f.name} › {head}", "\n".join(buf)))
        self.toks = [_tok(w + " " + t) for w, t in self.passages]
        self.avg = sum(map(len, self.toks)) / max(1, len(self.toks))
        self.df: dict[str, int] = {}
        for t in self.toks:
            for w in set(t):
                self.df[w] = self.df.get(w, 0) + 1

    def search(self, query: str, k: int = 3) -> str:
        import os
        url = os.environ.get("GRANTH_URL")
        if url:
            import httpx
            r = httpx.post(url.rstrip("/") + "/query", json={"question": query, "k": k}, timeout=60)
            r.raise_for_status()
            d = r.json()
            return d["answer"] + "".join(f"\n[{c['n']}] {c['cite']}" for c in d["citations"])
        q, n, scores = _tok(query), len(self.toks), []
        for i, t in enumerate(self.toks):
            s = 0.0
            for w in q:
                tf = t.count(w)
                if tf:
                    idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    s += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * len(t) / self.avg))
            scores.append(s)
        best = sorted(range(n), key=lambda i: -scores[i])[:k]
        out = [f"«{self.passages[i][0]}» {self.passages[i][1][:900]}" for i in best if scores[i] > 0]
        return "\n\n".join(out) if out else "nothing in the documents matches that"


# ---------------------------------------------------------------- actions that need a person's yes
def send_email(to: str, subject: str, body: str, outbox: str | Path = "outbox") -> str:
    """Delivers to the outbox folder as an .eml file. Wire in SMTP here to send for real."""
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", to.strip(), re.I):
        raise ValueError(f"not an email address: {to!r}")
    Path(outbox).mkdir(parents=True, exist_ok=True)
    p = Path(outbox) / f"{int(time.time() * 1000)}.eml"
    p.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
    return f"email to {to} placed in {p}"


def write_file(path: str, content: str, root: str | Path = "workspace") -> str:
    base = Path(root).resolve()
    target = (base / path).resolve()
    if base not in target.parents and target != base:
        raise ValueError("files can only be written inside the workspace folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"wrote {len(content)} characters to {target.relative_to(base)}"


def default_tools(memory, docs: Docs, outbox="outbox", workspace="workspace") -> dict[str, Tool]:
    tools = [
        Tool("search_docs", "Search the team's documents for passages about a topic.", {"query": "what to look for"}, "safe",
             lambda query: docs.search(query)),
        Tool("calculator", "Exact arithmetic: + - * / ** %, sqrt, log, sin, pi. '15% of 200' works.", {"expression": "e.g. (42*3)/7"}, "safe",
             calculate),
        Tool("recall", "Look up facts remembered from earlier runs.", {"query": "what to recall"}, "safe",
             lambda query: "\n".join(m["text"] for m in memory.recall(query, 5)) or "no memories match"),
        Tool("remember", "Keep a fact for future runs.", {"fact": "one sentence"}, "safe",
             lambda fact: f"remembered ({memory.remember(fact)})"),
        Tool("send_email", "Send an email. A person must approve it first.", {"to": "address", "subject": "subject line", "body": "text"},
             "approval", lambda to, subject, body: send_email(to, subject, body, outbox)),
        Tool("write_file", "Save a file in the workspace. A person must approve it first.", {"path": "relative path", "content": "text"},
             "approval", lambda path, content: write_file(path, content, workspace)),
    ]
    return {t.name: t for t in tools}
