"""A small graph engine for agent workflows, in the style of LangGraph.

Each node takes the run's state and returns (updates, next node). After every node the state
and the *next* node are saved, so a run that crashes resumes where it left off without redoing
finished steps. A node raises Interrupt to pause the run for a person; the same node runs
again once they have answered, and finds their answer in the state.
"""
from __future__ import annotations

import traceback
from typing import Callable

END = "__end__"


class Interrupt(Exception):
    def __init__(self, kind: str, payload: dict, agent: str = "supervisor"):
        super().__init__(kind)
        self.kind, self.payload, self.agent = kind, payload, agent


Node = Callable[[dict, object], tuple[dict, str]]


class Graph:
    def __init__(self, nodes: dict[str, Node], start: str, max_steps: int = 60):
        self.nodes, self.start, self.max_steps = nodes, start, max_steps

    def run(self, store, rid: str, ctx) -> str:
        run = store.get_run(rid)
        if run is None:
            raise KeyError(rid)
        if run["status"] in ("done", "failed"):
            return run["status"]
        state, node = run["state"], run["node"] or self.start
        state.pop("pending", None)
        store.save_run(rid, "running", node, state)
        for _ in range(self.max_steps):
            if node == END:
                store.save_run(rid, "done", END, state)
                store.log(rid, "finish", "done", "supervisor")
                return "done"
            try:
                updates, nxt = self.nodes[node](state, ctx)
            except Interrupt as it:
                pid = store.add_pending(rid, it.kind, it.payload)
                state["pending"] = {"id": pid, "kind": it.kind, **it.payload}
                store.save_run(rid, "waiting", node, state)
                store.log(rid, node, f"waiting for you: {it.payload.get('question') or it.payload.get('tool')}", it.agent,
                          {"pending": pid, **it.payload})
                return "waiting"
            except Exception as e:  # a bug or a tool error: keep the checkpoint so it can be retried
                state["error"] = f"{type(e).__name__}: {e}"
                store.save_run(rid, "failed", node, state)
                store.log(rid, node, f"failed: {e}", "supervisor", {"trace": traceback.format_exc()[-2000:]})
                return "failed"
            state.update(updates or {})
            store.save_run(rid, "running", nxt, state)  # the checkpoint: state plus where to go next
            node = nxt
        store.save_run(rid, "failed", node, {**state, "error": "too many steps"})
        return "failed"
