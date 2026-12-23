"""HTTP API and the web page for watching runs and answering them."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .core import Sabha

STATIC = Path(__file__).parent / "static"


class NewRun(BaseModel):
    goal: str


class Reply(BaseModel):
    decision: str  # approve | reject | answer
    text: str | None = None


def create_app(sabha: Sabha | None = None, worker: bool = True) -> FastAPI:
    sabha = sabha or Sabha()
    app = FastAPI(title="Sabha", version="1.0.0")
    app.state.sabha = sabha
    if worker:
        @app.on_event("startup")
        def _start():
            sabha.start_worker_thread()

        @app.on_event("shutdown")
        def _stop():
            sabha.stop()

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"ok": True, "brain": sabha.brain.name, "tools": [t.spec() for t in sabha.tools.values()]}

    @app.post("/api/runs")
    def new_run(body: NewRun):
        try:
            return {"id": sabha.start(body.goal)}
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/runs")
    def runs():
        return sabha.store.list_runs()

    @app.get("/api/runs/{rid}")
    def run(rid: str):
        v = sabha.view(rid)
        if not v:
            raise HTTPException(404, "no such run")
        return v

    @app.post("/api/runs/{rid}/pending/{pid}")
    def reply(rid: str, pid: str, body: Reply):
        try:
            return sabha.respond(rid, pid, body.decision, body.text)
        except KeyError as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/memory")
    def memory():
        return sabha.memory.all()

    @app.delete("/api/memory/{mid}")
    def forget(mid: str):
        if not sabha.memory.forget(mid):
            raise HTTPException(404, "no such memory")
        return {"forgotten": mid}

    return app
