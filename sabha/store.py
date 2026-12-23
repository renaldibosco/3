"""Everything durable lives in one SQLite file: runs and their checkpoints, the step log,
approvals, the job queue, and long-term memory. A run survives a crash or a restart because
its state is saved after every step."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, goal TEXT NOT NULL, status TEXT NOT NULL, node TEXT, state TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS steps (
  run_id TEXT NOT NULL, seq INTEGER NOT NULL, node TEXT NOT NULL, agent TEXT, summary TEXT NOT NULL,
  data TEXT, at REAL NOT NULL, PRIMARY KEY (run_id, seq));
CREATE TABLE IF NOT EXISTS pending (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
  status TEXT NOT NULL, response TEXT, created REAL NOT NULL, decided REAL);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, status TEXT NOT NULL,
  worker TEXT, created REAL NOT NULL, claimed REAL);
CREATE TABLE IF NOT EXISTS memories (
  id TEXT PRIMARY KEY, run_id TEXT, text TEXT NOT NULL, vec BLOB NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, id);
CREATE INDEX IF NOT EXISTS pending_run ON pending(run_id, status);
"""


class Store:
    def __init__(self, path: str | Path = "sabha.db"):
        self.path = str(path)
        self._local = threading.local()
        with self.db() as c:
            c.executescript(SCHEMA)

    def db(self) -> sqlite3.Connection:
        # one connection per thread; WAL lets the API read while a worker writes
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
        return c

    # ---- runs
    def create_run(self, goal: str, state: dict) -> str:
        rid = uuid.uuid4().hex[:12]
        now = time.time()
        self.db().execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (rid, goal, "queued", None, json.dumps(state), now, now))
        return rid

    def save_run(self, rid: str, status: str, node: str | None, state: dict) -> None:
        self.db().execute("UPDATE runs SET status=?, node=?, state=?, updated=? WHERE id=?",
                          (status, node, json.dumps(state), time.time(), rid))

    def get_run(self, rid: str) -> dict | None:
        r = self.db().execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["state"] = json.loads(d["state"])
        return d

    def list_runs(self, limit: int = 50) -> list[dict]:
        rows = self.db().execute("SELECT id, goal, status, node, created, updated FROM runs ORDER BY created DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ---- step log
    def log(self, rid: str, node: str, summary: str, agent: str | None = None, data: dict | None = None) -> int:
        c = self.db()
        seq = c.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM steps WHERE run_id=?", (rid,)).fetchone()[0]
        c.execute("INSERT INTO steps VALUES (?,?,?,?,?,?,?)", (rid, seq, node, agent, summary, json.dumps(data or {}), time.time()))
        return seq

    def steps(self, rid: str) -> list[dict]:
        rows = self.db().execute("SELECT seq, node, agent, summary, data, at FROM steps WHERE run_id=? ORDER BY seq", (rid,))
        return [{**dict(r), "data": json.loads(r["data"] or "{}")} for r in rows]

    # ---- human in the loop
    def add_pending(self, rid: str, kind: str, payload: dict) -> str:
        pid = uuid.uuid4().hex[:10]
        self.db().execute("INSERT INTO pending VALUES (?,?,?,?,?,?,?,?)", (pid, rid, kind, json.dumps(payload), "open", None, time.time(), None))
        return pid

    def open_pending(self, rid: str) -> list[dict]:
        rows = self.db().execute("SELECT * FROM pending WHERE run_id=? AND status='open' ORDER BY created", (rid,))
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def decide(self, pid: str, status: str, response: dict) -> dict | None:
        c = self.db()
        cur = c.execute("UPDATE pending SET status=?, response=?, decided=? WHERE id=? AND status='open'",
                        (status, json.dumps(response), time.time(), pid))
        if cur.rowcount == 0:
            return None
        r = c.execute("SELECT * FROM pending WHERE id=?", (pid,)).fetchone()
        return {**dict(r), "payload": json.loads(r["payload"]), "response": json.loads(r["response"])}

    # ---- queue
    def enqueue(self, rid: str) -> int:
        return self.db().execute("INSERT INTO jobs (run_id, status, created) VALUES (?, 'queued', ?)", (rid, time.time())).lastrowid

    def claim(self, worker: str) -> dict | None:
        """Atomically take the oldest queued job: two workers can never get the same one."""
        r = self.db().execute(
            "UPDATE jobs SET status='running', worker=?, claimed=? WHERE id = "
            "(SELECT id FROM jobs WHERE status='queued' ORDER BY id LIMIT 1) AND status='queued' RETURNING id, run_id",
            (worker, time.time())).fetchone()
        return dict(r) if r else None

    def finish_job(self, job_id: int, status: str = "done") -> None:
        self.db().execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))

    def requeue_stale(self, older_than_s: float = 600) -> int:
        """Jobs whose worker died mid-run go back in the queue; the run resumes from its checkpoint."""
        return self.db().execute("UPDATE jobs SET status='queued', worker=NULL WHERE status='running' AND claimed < ?",
                                 (time.time() - older_than_s,)).rowcount
