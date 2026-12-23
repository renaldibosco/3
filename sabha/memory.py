"""Long-term memory: facts kept from finished runs, recalled by meaning at the start of new ones.

Vectors come from feature hashing (words and word pairs into 512 buckets), so memory works
with no model and no network. Swap `embed` for a real embedding model to make recall smarter;
the table and the search stay the same.
"""
from __future__ import annotations

import hashlib
import re
import time
import uuid

import numpy as np

DIM = 512
STOP = set("a an the and or of to in on for with is are was be it this that i you we my our at by as from".split())


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9\-']*", text.lower()) if w not in STOP]


def embed(text: str) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    ws = words(text)
    for f in ws + [f"{a} {b}" for a, b in zip(ws, ws[1:])]:
        h = int(hashlib.md5(f.encode()).hexdigest()[:8], 16)
        v[h % DIM] += 1.0 if (h >> 31) & 1 else -1.0
    n = np.linalg.norm(v)
    return v / n if n else v


class Memory:
    def __init__(self, store):
        self.store = store

    def remember(self, text: str, run_id: str | None = None) -> str:
        mid = uuid.uuid4().hex[:10]
        self.store.db().execute("INSERT INTO memories VALUES (?,?,?,?,?)", (mid, run_id, text, embed(text).tobytes(), time.time()))
        return mid

    def recall(self, query: str, k: int = 3, min_sim: float = 0.15) -> list[dict]:
        rows = self.store.db().execute("SELECT id, run_id, text, vec, created FROM memories").fetchall()
        if not rows:
            return []
        q = embed(query)
        mat = np.stack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
        sims = mat @ q
        order = np.argsort(-sims)[:k]
        return [{"id": rows[i]["id"], "text": rows[i]["text"], "similarity": round(float(sims[i]), 3)} for i in order if sims[i] >= min_sim]

    def all(self) -> list[dict]:
        return [dict(r) for r in self.store.db().execute("SELECT id, run_id, text, created FROM memories ORDER BY created DESC")]

    def forget(self, mid: str) -> bool:
        return self.store.db().execute("DELETE FROM memories WHERE id=?", (mid,)).rowcount > 0
