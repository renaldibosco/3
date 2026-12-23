"""The standard run, as a graph:

  recall → plan → act (one step at a time) → draft → review ─┬─ good → deliver → finish
               ↑                                ↑            ├─ weak → draft again (once)
               └──── a person's answer ─────────┴────────────┴─ still weak → ask the person

Any step whose tool changes the world pauses for approval of that exact call.
"""
from __future__ import annotations

import json
import re

from .graph import END, Interrupt

APPROVE_AT = 0.7       # reviewer score needed to go out without asking
MAX_REVISIONS = 1
MAX_ESCALATIONS = 1


def initial_state(goal: str) -> dict:
    return {"goal": goal, "memories": [], "plan": None, "evidence": [], "draft": None, "review": None, "revisions": 0,
            "feedback": [], "notes": [], "decisions": {}, "escalations": 0, "final": None, "low_confidence": False}


def for_people(draft: str) -> str:
    """The answer as a person should read it, in an email or a file: step markers become a source list."""
    sources = []
    def keep(m):
        if m.group(1) and m.group(1) not in sources:
            sources.append(m.group(1))
        return ""
    text = re.sub(r"\s*\[s\d+(?::\s*([^\]]+))?\]", keep, draft or "").strip()
    return text + ("\n\nSources: " + "; ".join(sources) if sources else "")


def _decision(state, key):
    return state["decisions"].get(key)


def recall(state, ctx):
    mems = ctx.memory.recall(state["goal"], k=3)
    ctx.store.log(ctx.rid, "recall", f"recalled {len(mems)} memories" if mems else "nothing relevant remembered", "researcher",
                  {"memories": mems})
    return {"memories": mems}, "plan"


def plan(state, ctx):
    if state["plan"] is not None:
        return {}, "act"
    p = ctx.brain.plan(state["goal"], state["memories"], state["notes"], ctx.tools)
    if p.get("ask") and not state["notes"]:
        raise Interrupt("question", {"question": p["ask"]}, "supervisor")
    steps, dropped = [], []
    first = len(state["evidence"]) + 1  # a second plan keeps counting, so citations to earlier steps stay valid
    for i, s in enumerate(p.get("steps") or [], first):
        (steps if s.get("tool") in ctx.tools else dropped).append({**s, "id": f"s{i}", "status": "todo"})
    deliver = [{**s, "id": f"d{i}", "status": "todo"} for i, s in enumerate(p.get("deliver") or [], first) if s.get("tool") in ctx.tools]
    summary = "; ".join(f"{s['id']} {s['agent']}: {s['tool']}" for s in steps + deliver) or "no tool needed"
    ctx.store.log(ctx.rid, "plan", f"plan: {summary}", "supervisor", {"steps": steps, "deliver": deliver,
                                                                       "dropped": dropped})
    return {"plan": {"steps": steps, "deliver": deliver}}, "act"


def _run_step(state, ctx, step, fill_draft=False):
    """Run one tool call, pausing for approval if it is risky. Returns the result text, or None if refused."""
    tool = ctx.tools[step["tool"]]
    args = dict(step.get("args") or {})
    if fill_draft:
        args = {k: (v.replace("{draft}", for_people(state["draft"])) if isinstance(v, str) else v) for k, v in args.items()}
    if tool.risk == "approval":
        d = _decision(state, step["id"])
        if d is None:
            raise Interrupt("approval", {"step": step["id"], "tool": tool.name, "args": args, "why": step.get("why", ""),
                                         "question": f"May I {tool.name.replace('_', ' ')}?"}, step.get("agent", "writer"))
        if d["decision"] != "approve":
            ctx.store.log(ctx.rid, "act", f"{step['id']} {tool.name}: not approved" + (f" ({d.get('text')})" if d.get("text") else ""),
                          "human", {"step": step["id"]})
            return None
        if step.get("status") == "started":
            # it may have run before a crash: never repeat a risky action without asking again
            raise Interrupt("approval", {"step": step["id"], "tool": tool.name, "args": args, "why": "it may already have run before a restart",
                                         "question": f"Run {tool.name.replace('_', ' ')} again? It may already have gone out."}, "supervisor")
        step["status"] = "started"
        ctx.store.save_run(ctx.rid, "running", "deliver" if fill_draft else "act", state)
    result = tool.fn(**args)
    ctx.store.log(ctx.rid, "act", f"{step['id']} {tool.name} → {str(result)[:160]}", step.get("agent"), {"step": step["id"], "args": args,
                                                                                                         "result": str(result)[:4000]})
    return result


def act(state, ctx):
    for step in state["plan"]["steps"]:
        if step["status"] in ("done", "skipped"):
            continue
        try:
            result = _run_step(state, ctx, step)
        except Interrupt:
            raise
        except Exception as e:  # a tool failing is evidence too: the writer and reviewer see it
            result = f"error: {e}"
        if result is None:
            step["status"] = "skipped"
        else:
            step["status"] = "done"
            state["evidence"].append({"step": step["id"], "tool": step["tool"], "args": step.get("args"), "result": result})
        return {"plan": state["plan"], "evidence": state["evidence"]}, "act"  # one step per node: a checkpoint after each
    return {}, "draft"


def draft(state, ctx):
    text = ctx.brain.write(state["goal"], state["evidence"], state["memories"], state["notes"], state["feedback"])
    ctx.store.log(ctx.rid, "draft", text[:300], "writer", {"draft": text})
    return {"draft": text}, "review"


def review(state, ctx):
    if state.get("_redo"):  # the person answered our question: plan again or rewrite, then review that
        state["_redo"] = False
        return {}, "plan" if state["plan"] is None else "draft"
    asked = "\n".join([state["goal"], *state["notes"]])  # what the person wants, including what they added later
    r = ctx.brain.review(asked, state["draft"], state["evidence"])
    verdict = "approved" if r["score"] >= APPROVE_AT else "needs work"
    ctx.store.log(ctx.rid, "review", f"score {r['score']:.2f}: {verdict}" + (f" — {'; '.join(r['issues'])}" if r["issues"] else ""),
                  "reviewer", r)
    if r["score"] >= APPROVE_AT:
        return {"review": r}, "deliver"
    if state["revisions"] < MAX_REVISIONS:
        return {"review": r, "revisions": state["revisions"] + 1, "feedback": r["issues"]}, "draft"
    if state["escalations"] < MAX_ESCALATIONS and not state.get("_answered_low"):
        raise Interrupt("question", {"question": "I'm not confident in this answer. What should I change, or where should I look?",
                                     "draft": state["draft"], "issues": r["issues"], "score": r["score"]}, "reviewer")
    # asked once already: send it, but say so
    return {"review": r, "low_confidence": True}, "deliver"


def deliver(state, ctx):
    for step in state["plan"]["deliver"]:
        if step["status"] in ("done", "skipped"):
            continue
        try:
            result = _run_step(state, ctx, step, fill_draft=True)
        except Interrupt:
            raise
        except Exception as e:  # e.g. a bad address: say so in the result instead of failing the run
            result = f"error: {e}"
            ctx.store.log(ctx.rid, "deliver", f"{step['id']} {step['tool']} failed: {e}", step.get("agent"), {"step": step["id"]})
        step["status"] = "done" if result is not None else "skipped"
        if result is not None:
            state["evidence"].append({"step": step["id"], "tool": step["tool"], "args": {"to": step["args"].get("to")}, "result": result})
        return {"plan": state["plan"], "evidence": state["evidence"]}, "deliver"
    return {}, "finish"


def finish(state, ctx):
    final = state["draft"]
    if state["low_confidence"]:
        final = "⚠ The reviewer was not confident in this answer.\n" + final
    first = final.strip().splitlines()[0][:240] if final.strip() else ""
    if state["evidence"] and not state["low_confidence"] and not any(s["tool"] == "remember" for s in state["plan"]["steps"]):
        ctx.memory.remember(f"Asked: {state['goal'][:160]} — found: {first}", ctx.rid)
    return {"final": final}, END


NODES = {"recall": recall, "plan": plan, "act": act, "draft": draft, "review": review, "deliver": deliver, "finish": finish}


def apply_answer(state: dict, pending: dict, decision: str, text: str | None) -> dict:
    """Fold a person's answer into the state before the run resumes at the node that asked."""
    p = pending["payload"]
    if pending["kind"] == "approval":
        state["decisions"][p["step"]] = {"decision": decision, "text": text}
        for s in state["plan"]["steps"] + state["plan"]["deliver"]:
            if s["id"] == p["step"] and s["status"] == "started" and decision == "approve":
                s["status"] = "todo"  # they said run it again
    else:
        if text:
            state["notes"].append(text)
        if "draft" in p:  # the reviewer asked: rewrite with their note
            state["escalations"] += 1
            state["feedback"] = [f"the person said: {text}"] if text else state["feedback"]
            state["_answered_low"] = True
            state["_redo"] = True
            if text and any(w in text.lower() for w in ("look", "search", "check", "find", "about")):
                state["plan"] = None  # they pointed somewhere new: plan again with their hint
    return state


def summary(state: dict) -> str:
    return json.dumps({k: state.get(k) for k in ("final", "low_confidence")})
