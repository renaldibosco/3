"""Wiring: one Sabha holds the store, memory, tools and brain, and runs jobs from the queue."""
from __future__ import annotations

import os
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .agents import make_brain
from .graph import Graph
from .memory import Memory
from .store import Store
from .tools import Docs, default_tools
from .workflow import NODES, apply_answer, initial_state


@dataclass
class Ctx:
    rid: str
    store: Store
    memory: Memory
    tools: dict
    brain: object


class Sabha:
    def __init__(self, db: str | Path | None = None, knowledge: str | Path | None = None, brain=None,
                 outbox: str | Path = "outbox", workspace: str | Path = "workspace"):
        self.store = Store(db or os.environ.get("SABHA_DB", "sabha.db"))
        self.memory = Memory(self.store)
        self.docs = Docs(knowledge or os.environ.get("SABHA_KNOWLEDGE", "knowledge"))
        self.tools = default_tools(self.memory, self.docs, outbox, workspace)
        self.brain = brain or make_brain()
        self.graph = Graph(NODES, "recall")
        self._stop = threading.Event()

    # ---- what the API calls
    def start(self, goal: str) -> str:
        goal = goal.strip()
        if not goal:
            raise ValueError("say what you want done")
        rid = self.store.create_run(goal, initial_state(goal))
        self.store.log(rid, "start", goal, "human")
        self.store.enqueue(rid)
        return rid

    def respond(self, rid: str, pid: str, decision: str, text: str | None = None) -> dict:
        if decision not in ("approve", "reject", "answer"):
            raise ValueError("decision is approve, reject or answer")
        status = {"approve": "approved", "reject": "rejected", "answer": "answered"}[decision]
        p = self.store.decide(pid, status, {"decision": decision, "text": text})
        if not p or p["run_id"] != rid:
            raise KeyError("that question is not open on this run")
        run = self.store.get_run(rid)
        state = apply_answer(run["state"], p, decision, text)
        self.store.save_run(rid, "queued", run["node"], state)
        self.store.log(rid, "human", f"{status}" + (f": {text}" if text else ""), "human", {"pending": pid})
        self.store.enqueue(rid)
        return {"run": rid, "status": "queued"}

    def view(self, rid: str) -> dict | None:
        run = self.store.get_run(rid)
        if not run:
            return None
        return {**run, "steps": self.store.steps(rid), "pending": self.store.open_pending(rid)}

    # ---- the worker
    def work_once(self, name: str | None = None) -> bool:
        job = self.store.claim(name or f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}")
        if not job:
            return False
        try:
            self.graph.run(self.store, job["run_id"], Ctx(job["run_id"], self.store, self.memory, self.tools, self.brain))
            self.store.finish_job(job["id"], "done")
        except Exception:
            self.store.finish_job(job["id"], "failed")
            raise
        return True

    def work(self, poll: float = 0.4) -> None:
        last_sweep = 0.0
        while not self._stop.is_set():
            if time.time() - last_sweep > 60:
                self.store.requeue_stale()
                last_sweep = time.time()
            if not self.work_once():
                self._stop.wait(poll)

    def drain(self, limit: int = 100) -> int:
        """Run queued jobs until none are left (for tests and the CLI)."""
        n = 0
        while n < limit and self.work_once("drain"):
            n += 1
        return n

    def start_worker_thread(self) -> threading.Thread:
        t = threading.Thread(target=self.work, daemon=True, name="sabha-worker")
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
