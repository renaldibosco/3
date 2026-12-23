# Sabha — agents that plan, use tools, remember, and ask before they act

**Sabha** (सभा, "council") is a small multi-agent workflow system. A **supervisor** turns a goal into a plan, **workers** carry it out with tools, a **writer** drafts the answer, and a **reviewer** checks it. A **person** approves anything that changes the world, and is asked whenever the team is not confident. Every step is saved, so a run that crashes picks up where it stopped.

It runs with no API key at all (simple rules stand in for the model, so the whole system can be tried and tested offline), and with any OpenAI-compatible model when you give it one, including through [Sarathi](https://github.com/renaldibosco/1), the gateway in repo 1.

```
            ┌──────── a person's answer (a hint, a correction) ─────────┐
            ▼                                                           │
 recall ─▶ plan ─▶ act ─▶ act ─▶ … ─▶ draft ─▶ review ──┬─ good ─▶ deliver ─▶ finish
 memory   supervisor  researcher / analyst     writer   reviewer│          writer
                      one step at a time,               ├─ weak ─▶ draft again (once)
                      saved after each                  └─ still weak ─▶ ask the person ┘

 any tool that changes the world (send an email, write a file) pauses the run
 until a person approves that exact call: who it goes to, and what it says
```

## What it shows

| Idea | Where |
|---|---|
| A graph engine with checkpoints after every node: resume after a crash without redoing finished steps | `sabha/graph.py` |
| Supervisor / researcher / analyst / writer / reviewer roles, each with its own tools | `sabha/workflow.py`, `sabha/agents.py` |
| Human in the loop: approve or refuse a tool call, answer a question, steer a weak draft | `Interrupt` in `graph.py`, `apply_answer` in `workflow.py` |
| A risky action is never repeated silently: after a crash mid-send it asks again | `_run_step` in `workflow.py` |
| Long-term memory across runs, with recall at the start and a note at the end | `sabha/memory.py` |
| A durable job queue in SQLite; two workers never take the same job | `Store.claim` in `sabha/store.py` |
| Tools that are safe by construction: an arithmetic-only calculator, a sandboxed workspace | `sabha/tools.py` |
| A web page to watch runs live and answer them, and an HTTP API | `sabha/static/index.html`, `sabha/api.py` |

## Try it (two minutes, no key needed)

```bash
pip install -e ".[dev]"
sabha run "Summarise how to deploy Koshika on Vercel and email it to sir@example.com"
```

It searches `knowledge/`, drafts an answer with a citation for each line, has it reviewed, then stops and asks before sending. Approve it and the email lands in `outbox/` as a `.eml` file (nothing really leaves your computer).

```bash
sabha serve            # http://localhost:8090: the web page, the API and a worker on one port
```

Things to try on the page (they are also buttons there):

- `What is 15% of 2400 and (42*3)/7?`: the analyst uses the calculator
- `Remember that the lab meeting is on Fridays at 3 pm`, then `When is my lab meeting?` in a new run
- `What is the warranty period for the lab centrifuge?`: nothing in the documents covers it, so the reviewer scores the draft low, it is rewritten once, and then you are asked where to look. Tell it the answer and it plans again with your hint.

## With a real model

Point Sabha at any OpenAI-compatible endpoint:

```bash
export SABHA_LLM_BASE_URL=http://localhost:8080/v1   # Sarathi (repo 1), or https://api.openai.com/v1, or Ollama's /v1
export SABHA_LLM_API_KEY=sk-demo-team
export SABHA_MODEL=smart                             # a Sarathi route, or a model name
sabha serve
```

The supervisor then writes the plan as JSON, the writer drafts from the evidence with `[s2]`-style citations, and the reviewer returns a score and a list of issues. Replies wrapped in prose or code fences are read correctly.

With [Granth](https://github.com/renaldibosco/2) (repo 2) running, set `GRANTH_URL=http://localhost:8000` and `search_docs` uses its hybrid search and cited answers instead of the small built-in BM25. The three repos then work as one system: Sabha plans and acts, Granth finds the facts, Sarathi picks a model and falls back when one fails.

## Settings

| Variable | Default | |
|---|---|---|
| `SABHA_DB` | `sabha.db` | runs, steps, questions, the job queue and memory (SQLite, WAL mode) |
| `SABHA_KNOWLEDGE` | `knowledge` | the Markdown files `search_docs` reads |
| `SABHA_LLM_BASE_URL`, `SABHA_LLM_API_KEY`, `SABHA_MODEL` | unset | use a model instead of the rules |
| `GRANTH_URL` | unset | use a Granth server for document search |

`sabha serve --no-worker` plus any number of `sabha worker` processes on the same database spreads runs across workers.

## API

| | |
|---|---|
| `POST /api/runs` `{"goal": "…"}` | start a run, returns its id |
| `GET /api/runs` | recent runs |
| `GET /api/runs/{id}` | state, every step, and any open question |
| `POST /api/runs/{id}/pending/{pid}` `{"decision": "approve" \| "reject" \| "answer", "text": "…"}` | answer a question; each can be answered once |
| `GET /api/memory`, `DELETE /api/memory/{id}` | what it remembers, and forgetting |
| `GET /api/health` | which brain is in use, and the tools |

## Tools

| Tool | Agent | Needs a person's yes |
|---|---|---|
| `search_docs` | researcher | no |
| `recall` | researcher | no |
| `calculator` | analyst | no (it parses arithmetic only, so `__import__` and `2**1000` are refused) |
| `remember` | writer | no |
| `send_email` | writer | **yes**, for that exact recipient and text |
| `write_file` | writer | **yes**, and only inside `workspace/` |

Add a tool with one `Tool(...)` line in `default_tools`. Give it `risk="approval"` and the run pauses before every call.

## Tests

```bash
pytest -q
```

15 tests, all offline: the full plan → act → draft → review flow; arithmetic routed to the analyst; an email held for approval, then sent once; a refused action not taken; an answer accepted only once; a weak draft rewritten, escalated, then fixed with the person's hint; a vague goal answered with a question first; memory across runs; a crash mid-run resumed with each tool run exactly once; a crash mid-send asking again instead of sending twice; four threads racing for 40 queued jobs with no job taken twice; the HTTP API end to end; and the model-driven brain against a fake model.

## Layout

```
sabha/
  graph.py      the engine: nodes, checkpoints, interrupts
  workflow.py   the standard run: recall → plan → act → draft → review → deliver → finish
  agents.py     RuleBrain (offline) and LLMBrain (any OpenAI-compatible model)
  tools.py      search_docs, calculator, recall, remember, send_email, write_file
  memory.py     long-term memory with hashed-feature similarity
  store.py      SQLite: runs, steps, questions, job queue, memory
  core.py       wiring, and the worker loop
  api.py        FastAPI app;  static/index.html  the web page
  cli.py        sabha serve | run | worker
knowledge/      sample documents (the READMEs of Koshika, Sarathi and Granth)
tests/
```

MIT licence. Made by Paul Renaldi.
