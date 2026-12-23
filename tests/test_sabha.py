import json
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from sabha.agents import LLMBrain, RuleBrain, first_json
from sabha.api import create_app
from sabha.core import Sabha
from sabha.store import Store
from sabha.tools import calculate, write_file

KNOW = Path(__file__).parent.parent / "knowledge"


@pytest.fixture
def sb(tmp_path):
    return Sabha(db=tmp_path / "s.db", knowledge=KNOW, brain=RuleBrain(), outbox=tmp_path / "outbox", workspace=tmp_path / "ws")


def run(sb, goal):
    rid = sb.start(goal)
    sb.drain()
    return rid, sb.view(rid)


def test_calculator_is_arithmetic_only():
    assert calculate("(42*3)/7") == "(42*3)/7 = 18"
    assert calculate("15% of 2400").endswith("= 360")
    assert calculate("sqrt(2)^2").endswith("= 2")
    for bad in ["__import__('os').system('ls')", "open('x')", "2**1000", "a+1"]:
        with pytest.raises(ValueError):
            calculate(bad)


def test_workspace_writes_cannot_escape(tmp_path):
    with pytest.raises(ValueError):
        write_file("../../etc/x", "no", tmp_path)
    assert "wrote 2" in write_file("notes/a.txt", "ok", tmp_path)


def test_a_question_is_planned_researched_drafted_and_reviewed(sb):
    rid, v = run(sb, "How do I deploy Koshika on Vercel?")
    assert v["status"] == "done", v["state"].get("error")
    nodes = [s["node"] for s in v["steps"]]
    for n in ["plan", "act", "draft", "review", "finish"]:
        assert n in nodes
    assert "vercel" in v["state"]["final"].lower()
    assert "[s1" in v["state"]["final"]  # cites the step it came from
    assert sb.memory.all()  # something was kept for next time


def test_arithmetic_goes_to_the_analyst(sb):
    _, v = run(sb, "What is 15% of 2400 and (42*3)/7?")
    tools = [s["tool"] for s in v["state"]["plan"]["steps"]]
    assert tools.count("calculator") == 2
    assert "= 360" in v["state"]["final"] and "= 18" in v["state"]["final"]


def test_sending_email_waits_for_a_person(sb, tmp_path):
    rid, v = run(sb, "Summarise how to deploy Koshika on Vercel and email it to sir@example.com")
    assert v["status"] == "waiting"
    (p,) = v["pending"]
    assert p["kind"] == "approval" and p["payload"]["tool"] == "send_email"
    assert p["payload"]["args"]["to"] == "sir@example.com" and "vercel" in p["payload"]["args"]["body"].lower()
    assert not (tmp_path / "outbox").exists()  # nothing sent yet
    sb.respond(rid, p["id"], "approve")
    sb.drain()
    v = sb.view(rid)
    assert v["status"] == "done"
    sent = list((tmp_path / "outbox").glob("*.eml"))
    assert len(sent) == 1
    mail = sent[0].read_text()
    assert "Vercel" in mail and "Sources: koshika.md" in mail and "[s1" not in mail  # step markers become a source list
    assert "Subject: Summarise how to deploy Koshika on Vercel" in mail


def test_a_rejected_action_is_not_taken(sb, tmp_path):
    rid, v = run(sb, "Summarise how to cite Koshika and email it to team@example.com")
    sb.respond(rid, v["pending"][0]["id"], "reject", "not yet, I'll send it myself")
    sb.drain()
    v = sb.view(rid)
    assert v["status"] == "done" and v["state"]["final"]
    assert not list((tmp_path / "outbox").glob("*.eml"))
    assert any("not approved" in s["summary"] for s in v["steps"])


def test_an_answer_can_only_be_given_once(sb):
    rid, v = run(sb, "Email a summary of Koshika's benches to sir@example.com")
    pid = v["pending"][0]["id"]
    sb.respond(rid, pid, "approve")
    with pytest.raises(KeyError):
        sb.respond(rid, pid, "approve")


def test_low_confidence_is_escalated_then_flagged(sb):
    rid, v = run(sb, "What is the warranty period for the lab centrifuge?")
    assert v["status"] == "waiting"
    (p,) = v["pending"]
    assert p["kind"] == "question" and "not confident" in p["payload"]["question"] and p["payload"]["draft"]
    reviews = [s for s in v["steps"] if s["node"] == "review" and s["summary"].startswith("score")]
    assert len(reviews) == 2  # it tried one rewrite before asking
    sb.respond(rid, p["id"], "answer", "Check the equipment register: the centrifuge warranty is 2 years")
    sb.drain()
    v = sb.view(rid)
    assert v["status"] == "done"
    assert "2 years" in v["state"]["final"]
    replans = [s for s in v["steps"] if s["node"] == "plan"]
    assert len(replans) == 2  # their hint sent it back to planning


def test_a_vague_goal_gets_a_question_first(sb):
    rid, v = run(sb, "help")
    assert v["status"] == "waiting" and v["pending"][0]["payload"]["question"].startswith("Could you say")
    sb.respond(rid, v["pending"][0]["id"], "answer", "How should I cite Koshika in a report?")
    sb.drain()
    v = sb.view(rid)
    assert v["status"] == "done" and ("zenodo" in v["state"]["final"].lower() or "doi" in v["state"]["final"].lower())


def test_memory_carries_across_runs(sb):
    _, v = run(sb, "Remember that the lab meeting is on Fridays at 3 pm")
    assert v["status"] == "done"
    _, v = run(sb, "When is my lab meeting?")
    assert "recall" in [s["tool"] for s in v["state"]["plan"]["steps"]]
    assert "Fridays" in v["state"]["final"]


class Crash(BaseException):
    """Stands in for the process dying: not an Exception, so nothing catches it."""


def test_a_crashed_run_resumes_without_redoing_steps(tmp_path):
    db = tmp_path / "s.db"
    sb = Sabha(db=db, knowledge=KNOW, brain=RuleBrain(), outbox=tmp_path / "o", workspace=tmp_path / "w")
    real = sb.brain.write
    calls = {"n": 0}

    def dying_write(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise Crash()
        return real(*a, **k)

    sb.brain.write = dying_write
    rid = sb.start("What is 15% of 2400 and how do I deploy Koshika on Vercel?")
    with pytest.raises(Crash):
        sb.drain()
    assert sb.store.get_run(rid)["status"] == "running" and sb.store.get_run(rid)["node"] == "draft"
    # a new process on the same database
    sb2 = Sabha(db=db, knowledge=KNOW, brain=sb.brain, outbox=tmp_path / "o", workspace=tmp_path / "w")
    assert sb2.store.requeue_stale(older_than_s=-1) == 1
    sb2.drain()
    v = sb2.view(rid)
    assert v["status"] == "done"
    acts = [s for s in v["steps"] if s["node"] == "act"]
    assert len(acts) == len(v["state"]["plan"]["steps"])  # each tool ran exactly once


def test_a_risky_action_is_never_repeated_silently_after_a_crash(sb, tmp_path):
    rid, v = run(sb, "Summarise how to deploy Koshika on Vercel and email it to sir@example.com")
    send = sb.tools["send_email"].fn
    state = {"crashed": False}

    def crash_once(**kw):
        if not state["crashed"]:
            state["crashed"] = True
            raise Crash()
        return send(**kw)

    sb.tools["send_email"].fn = crash_once
    sb.respond(rid, v["pending"][0]["id"], "approve")
    with pytest.raises(Crash):
        sb.drain()
    sb.store.requeue_stale(older_than_s=-1)
    sb.drain()
    v = sb.view(rid)
    assert v["status"] == "waiting" and "may already have gone out" in v["pending"][0]["payload"]["question"]
    sb.respond(rid, v["pending"][0]["id"], "approve")
    sb.drain()
    assert sb.view(rid)["status"] == "done"
    assert len(list((tmp_path / "outbox").glob("*.eml"))) == 1


def test_two_workers_never_take_the_same_job(tmp_path):
    store = Store(tmp_path / "q.db")
    for i in range(40):
        store.enqueue(f"r{i}")
    got, lock = [], threading.Lock()

    def worker(name):
        while True:
            j = store.claim(name)
            if not j:
                return
            with lock:
                got.append(j["run_id"])

    ts = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == sorted(f"r{i}" for i in range(40))


def test_api_end_to_end(sb):
    app = create_app(sb, worker=False)
    with TestClient(app) as c:
        assert "<title>" in c.get("/").text
        assert c.post("/api/runs", json={"goal": "  "}).status_code == 422
        rid = c.post("/api/runs", json={"goal": "Email how to cite Koshika to sir@example.com"}).json()["id"]
        sb.drain()
        v = c.get(f"/api/runs/{rid}").json()
        assert v["status"] == "waiting"
        pid = v["pending"][0]["id"]
        assert c.post(f"/api/runs/{rid}/pending/{pid}", json={"decision": "maybe"}).status_code == 422
        assert c.post(f"/api/runs/{rid}/pending/{pid}", json={"decision": "approve"}).status_code == 200
        assert c.post(f"/api/runs/{rid}/pending/{pid}", json={"decision": "approve"}).status_code == 409
        sb.drain()
        assert c.get(f"/api/runs/{rid}").json()["status"] == "done"
        assert c.get("/api/runs").json()[0]["id"] == rid
        mem = c.get("/api/memory").json()
        assert mem and c.delete(f"/api/memory/{mem[0]['id']}").status_code == 200


def test_llm_brain_reads_json_from_chatty_replies():
    assert first_json('Sure! ```json\n{"score": 0.8, "issues": ["a {brace} in text"]}\n``` hope it helps') == {"score": 0.8, "issues": ["a {brace} in text"]}
    replies = iter([
        'Here is the plan:\n{"ask": null, "steps": [{"agent": "analyst", "tool": "calculator", "args": {"expression": "6*7"}, "why": "math"}], "deliver": []}',
        "6*7 is 42 [s1].",
        '{"score": 0.9, "issues": []}',
    ])
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}}]})

    brain = LLMBrain(model="smart", base_url="http://gw.test/v1", api_key="k")
    brain.http = httpx.Client(transport=httpx.MockTransport(handler))
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        sb = Sabha(db=Path(d) / "s.db", knowledge=KNOW, brain=brain, outbox=Path(d) / "o", workspace=Path(d) / "w")
        rid = sb.start("What is six times seven?")
        sb.drain()
        v = sb.view(rid)
    assert v["status"] == "done" and v["state"]["final"] == "6*7 is 42 [s1]."
    assert v["state"]["evidence"][0]["result"] == "6*7 = 42"
    assert seen[0]["model"] == "smart" and "calculator" in seen[0]["messages"][0]["content"]
