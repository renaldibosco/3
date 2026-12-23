"""The thinking parts: a supervisor that plans, a writer, and a reviewer.

LLMBrain uses any OpenAI-compatible endpoint (the Sarathi gateway, OpenAI, Ollama).
RuleBrain needs nothing: simple rules stand in for the model, so the whole system (plans,
tools, approvals, memory, escalation) runs and is testable offline.
"""
from __future__ import annotations

import json
import os
import re

TOOLS_FOR = {"researcher": ["search_docs", "recall"], "analyst": ["calculator"], "writer": ["send_email", "write_file", "remember"]}


def first_json(text: str) -> dict:
    """The first complete {...} object in a reply, even with prose or code fences around it."""
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = ch == "\\" and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object in the model's reply")


def _stem(w: str) -> str:
    """Just enough stemming that cite, cites, cited and citing match."""
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        w = w[:-1]
    for suf, keep in (("ing", 3), ("ed", 3), ("e", 3)):
        if w.endswith(suf) and len(w) - len(suf) >= keep:
            return w[: -len(suf)]
    return w


def _content(text: str) -> set[str]:
    stop = {"the", "and", "for", "with", "how", "what", "who", "why", "when", "does", "do", "is", "are", "a", "an", "to", "of", "in",
            "me", "my", "please", "can", "you", "it", "this", "that", "about", "tell", "find", "out", "on", "send", "email", "summary",
            "summarise", "summarize", "explain", "describe", "write", "list", "give", "show", "quick", "short", "brief", "them",
            "should", "would", "could", "will", "get", "want", "need", "know"}
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", " ", text)  # an address says who gets it, not what it is about
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in stop}


def _units(body: str) -> list[str]:
    """Candidate sentences: a short line (a list item, a quote, a citation) stays whole; a long one is split."""
    out = []
    for line in body.splitlines():
        line = line.strip().lstrip("-• ").strip()
        if line.startswith(("{", "[", "$ ", "```")) or '": ' in line:
            continue  # code and JSON are not answers
        if len(line) <= 260:
            out.append(line)
        else:
            out += [s.strip() for s in re.split(r"(?<=[.!?])(?<!\b[A-Z]\.)\s+", line)]
    return [u for u in out if len(u) > 25]


class RuleBrain:
    name = "rules"
    EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
    MATH = re.compile(r"(\d+(?:\.\d+)?\s*%\s*of\s*\d+(?:\.\d+)?|(?:sqrt\()?[\d(][\d\s.+\-*/^%()×÷]*[\d)](?:\))?)")

    def plan(self, goal: str, memories: list[dict], notes: list[str], tools: dict) -> dict:
        g = goal.lower()
        steps, deliver = [], []
        if g.startswith(("remember that", "remember:", "note that")):
            fact = re.sub(r"^(remember that|remember:|note that)\s*", "", goal, flags=re.I)
            return {"ask": None, "steps": [{"agent": "writer", "tool": "remember", "args": {"fact": fact}, "why": "you asked me to keep this"}], "deliver": []}
        for expr in self.MATH.findall(goal):
            if re.search(r"[+\-*/^%×÷]|of", expr) and re.search(r"\d", expr):
                steps.append({"agent": "analyst", "tool": "calculator", "args": {"expression": expr.strip()}, "why": "exact arithmetic"})
        if re.search(r"\b(last time|before|previous|earlier|remember|my|our)\b", g):
            steps.append({"agent": "researcher", "tool": "recall", "args": {"query": goal}, "why": "this may build on an earlier run"})
        topic = " ".join(notes[-1:]) or goal
        question_words = _content(self.EMAIL.sub("", topic))
        if not steps and len(question_words) < 2:
            return {"ask": "Could you say a little more about what you need?", "steps": [], "deliver": []}
        if question_words - {w for s in steps for w in _content(json.dumps(s["args"]))} and not (steps and all(s["tool"] == "calculator" for s in steps) and len(question_words) <= 3):
            steps.append({"agent": "researcher", "tool": "search_docs", "args": {"query": self.EMAIL.sub("", topic)}, "why": "find what the documents say"})
        if not steps:
            return {"ask": "Could you say a little more about what you need?", "steps": [], "deliver": []}
        subject = re.sub(r"[\s,]*(and\s+|then\s+)?(e-?mail|send|mail)\b.*$", "", goal, flags=re.I).strip(" .?") or goal
        if len(subject) > 70:
            subject = subject[:70].rsplit(" ", 1)[0] + "…"
        for to in self.EMAIL.findall(goal):
            deliver.append({"agent": "writer", "tool": "send_email",
                            "args": {"to": to, "subject": subject, "body": "{draft}"}, "why": "you asked for it to be sent"})
        return {"ask": None, "steps": steps, "deliver": deliver}

    def write(self, goal: str, evidence: list[dict], memories: list[dict], notes: list[str], feedback: list[str]) -> str:
        q = _content(goal + " " + " ".join(notes))
        lines, found = [], 0
        for ev in evidence:
            res = str(ev["result"])
            if ev["tool"] == "calculator":
                lines.append(f"{res} [{ev['step']}]")
                found += 1
            elif ev["tool"] in ("search_docs", "recall"):
                best = []
                for rank, chunk in enumerate(res.split("\n\n")):
                    where = re.match(r"^«([^»]*)»\s*", chunk)
                    body = chunk[where.end():] if where else chunk
                    heading = _content(where.group(1).split("›")[-1]) if where else set()
                    for u in _units(body):
                        overlap, near = len(q & _content(u)), len(q & heading)
                        # one shared word is chance; two (counting the section's heading) is a match
                        if overlap and overlap + near >= min(2, len(q)):
                            best.append((overlap + near + 0.3 / (1 + rank), u, where.group(1) if where else ev["tool"]))
                best.sort(key=lambda x: -x[0])
                top = best[0][0] if best else 0
                for _, s, src in [b for b in best if b[0] >= 0.45 * top][: 2 if not feedback else 3]:
                    lines.append(f"{s} [{ev['step']}: {src}]")
                    found += 1
            elif ev["tool"] == "remember":
                lines.append(f"Noted for next time: {ev['args'].get('fact', '')} [{ev['step']}]")
                found += 1
        if notes and not found:
            return "The documents don't cover this, but you told me: " + " ".join(notes)
        for n in notes:
            lines.append(f"(You told me: {n})")
        if not lines:
            return "I couldn't find anything to answer this with."
        return "\n".join(f"- {l}" for l in lines)

    def review(self, goal: str, draft: str, evidence: list[dict]) -> dict:
        issues = []
        d = _content(draft)
        # the goal, plus anything the person added on later lines: judge against the clearest of them
        asks = [q for q in (_content(line) for line in goal.splitlines()) if len(q) >= 2] or [_content(goal)]
        covered = max(len(q & d) / max(1, len(q)) for q in asks)
        if "couldn't find" in draft or not evidence:
            issues.append("there is no evidence behind this answer")
        if any("nothing in the documents matches" in str(e["result"]) for e in evidence):
            issues.append("the document search found nothing")
        if covered < 0.4:
            issues.append(f"the draft covers only {covered:.0%} of the question's key words")
        cites = re.findall(r"\[(s\d+)", draft)
        if evidence and not cites and "you told me" not in draft.lower():
            issues.append("no step is cited")
        score = max(0.0, min(1.0, 0.35 + 0.65 * covered - 0.3 * len(issues)))
        return {"score": round(score, 2), "issues": issues}


class LLMBrain:
    name = "llm"

    def __init__(self, model=None, base_url=None, api_key=None):
        import httpx

        self.model = model or os.environ.get("SABHA_MODEL", "smart")
        self.url = (base_url or os.environ.get("SABHA_LLM_BASE_URL", "http://localhost:8080/v1")).rstrip("/") + "/chat/completions"
        self.key = api_key or os.environ.get("SABHA_LLM_API_KEY", "")
        self.http = httpx.Client(timeout=120)

    def _ask(self, system: str, user: str, temperature: float = 0) -> str:
        r = self.http.post(self.url, headers={"authorization": f"Bearer {self.key}"},
                           json={"model": self.model, "temperature": temperature, "max_tokens": 1200,
                                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def plan(self, goal, memories, notes, tools):
        specs = json.dumps([t.spec() for t in tools.values()], indent=1)
        system = (
            "You are the supervisor of a small team: researcher (search_docs, recall), analyst (calculator), writer (remember, send_email, write_file).\n"
            "Make the shortest plan that answers the goal. Reply with JSON only:\n"
            '{"ask": null or "one question for the person, only if the goal is too unclear to start",\n'
            ' "steps": [{"agent": "...", "tool": "...", "args": {...}, "why": "..."}],\n'
            ' "deliver": [{"agent": "writer", "tool": "send_email or write_file", "args": {...}, "why": "..."}]}\n'
            "steps gather evidence before the answer is written; deliver runs after it is reviewed. In deliver args write {draft} where the answer goes.\n"
            "Use deliver only if the person asked for something to be sent or saved. Use only these tools:\n" + specs)
        mem = "\n".join(f"- {m['text']}" for m in memories) or "(none)"
        hint = "\n".join(f"- {n}" for n in notes) or "(none)"
        return first_json(self._ask(system, f"Goal: {goal}\n\nRemembered from earlier runs:\n{mem}\n\nNotes from the person:\n{hint}"))

    def write(self, goal, evidence, memories, notes, feedback):
        system = ("You are the writer. Answer the goal using only the evidence. Cite the step after each claim like [s2]. "
                  "If the evidence does not cover something, say so plainly. Be concise.")
        ev = "\n\n".join(f"[{e['step']}] {e['tool']}({json.dumps(e['args'])}):\n{e['result']}" for e in evidence)
        extra = ("\n\nThe reviewer asked you to fix:\n" + "\n".join(f"- {f}" for f in feedback)) if feedback else ""
        notes_txt = ("\n\nThe person added:\n" + "\n".join(f"- {n}" for n in notes)) if notes else ""
        return self._ask(system, f"Goal: {goal}\n\nEvidence:\n{ev}{notes_txt}{extra}").strip()

    def review(self, goal, draft, evidence):
        system = ("You are a strict reviewer. Judge whether the draft answers the goal using only the evidence, with every claim cited. "
                  'Reply with JSON only: {"score": 0.0-1.0, "issues": ["..."]}. Below 0.7 means it should not go out as it is.')
        ev = "\n\n".join(f"[{e['step']}] {e['result']}" for e in evidence)
        d = first_json(self._ask(system, f"Goal: {goal}\n\nEvidence:\n{ev}\n\nDraft:\n{draft}"))
        return {"score": float(d.get("score", 0)), "issues": list(d.get("issues", []))}


def make_brain():
    return LLMBrain() if os.environ.get("SABHA_LLM_BASE_URL") or os.environ.get("SABHA_LLM_API_KEY") else RuleBrain()
