# Sarathi — an LLM gateway with smart fallbacks

![tests](https://github.com/renaldibosco/1/actions/workflows/ci.yml/badge.svg)

**सारथी (sarathi) = "charioteer".** Every LLM call in a company goes through one proxy that steers it: to the right model, around providers that are down, and within each team's budget.

It speaks **OpenAI's API**, so any OpenAI client, SDK or tool works by changing its `base_url`. Behind it: **Anthropic, OpenAI, Gemini, Ollama** and anything OpenAI-compatible (vLLM, Groq, LM Studio), each translated to its own API.

```
 your app ──► Sarathi ──► anthropic/claude-sonnet-5-6   ✗ 529 overloaded
 (OpenAI SDK)   │    ├──► openai/gpt-4o                  ✓ answered   (x-sarathi-fallbacks: 1)
                │    └──► ollama/llama3.1                (not needed)
                ├── team key → budget, requests/min, tokens/min
                └── /metrics → Prometheus → Grafana
```

## What it does

| | |
|---|---|
| **Routes** | Clients ask for `smart`, `fast` or `local`; you decide which models stand behind each name, in order. Or ask for one directly as `provider/model`. |
| **Retries, then falls back** | Timeouts, connection errors, 429 and 5xx are retried with exponential backoff and jitter, then the next target is tried. A 400 is *not* sent elsewhere: if the request is wrong, every provider would refuse it. |
| **Circuit breakers** | After 3 failures in a row a target is skipped for 30 s, so a dead provider stops costing every request a timeout. Then one trial call decides whether it is back. |
| **Streaming that fails safe** | It waits for the first chunk before answering, so a provider that fails early is replaced invisibly; if every target fails, the client gets a real 503, not a broken 200. |
| **Per-team keys** | Only the key's SHA-256 is stored. Each team can be limited to some routes. |
| **Budgets** | Monthly spend per team, from each response's token usage and your price table. At the limit: `402 budget_exceeded`. |
| **Rate limits** | Token buckets for requests a minute and tokens a minute. Tokens are reserved from an estimate and settled with the real count, including overage. In Redis (one Lua script, atomic) so replicas share limits; in memory without it. |
| **Observability** | Prometheus metrics for requests, attempts, fallbacks, latency, time to first token, tokens, spend, open circuits and refusals, plus a ready-made Grafana dashboard. |

## Try it in a minute (no API keys)

```bash
pip install -e ".[dev]"
cp config.example.yaml config.yaml
python -m sarathi
```

The `demo` route is `mock/fail → mock/flaky-2 → mock/echo`: built-in fake providers that fail on purpose.

```bash
curl -i localhost:8080/v1/chat/completions \
  -H "authorization: Bearer sk-demo-team" -H "content-type: application/json" \
  -d '{"model":"demo","messages":[{"role":"user","content":"Is anyone there?"}]}'
```

```
HTTP/1.1 200 OK
x-sarathi-target: mock/echo
x-sarathi-fallbacks: 2
x-sarathi-cost-usd: 0.000009
...  "content":"echo: Is anyone there?"
```

Then `curl localhost:8080/ready` shows `mock/fail` with its circuit **open**, and `/metrics` counts the fallbacks.

With real providers, set `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `GEMINI_API_KEY` (or run Ollama) and ask for `smart`. From Python:

```python
from openai import OpenAI
client = OpenAI(base_url="http://localhost:8080/v1", api_key="sk-demo-team")
client.chat.completions.create(model="smart", messages=[{"role": "user", "content": "Hi"}])
```

## The whole stack

```bash
cp config.example.yaml config.yaml
docker compose up
```

Gateway on :8080, Redis for shared limits, Prometheus on :9090, and **Grafana on :3000** with the *Sarathi gateway* dashboard already loaded: requests and outcomes, fallbacks by failing target, p50/p95 latency, time to first token, spend by team, tokens a minute, open circuits, refused requests.

## API

| Endpoint | |
|---|---|
| `POST /v1/chat/completions` | OpenAI chat format, `stream: true` supported. Response headers: `x-sarathi-target`, `x-sarathi-fallbacks`, `x-sarathi-cost-usd`, `x-sarathi-ms`. |
| `GET /v1/models` | The routes this team may use, and the targets behind them. |
| `GET /v1/usage` | This month's spend, tokens, requests and remaining budget for the calling team. |
| `GET /health`, `GET /ready` | Liveness; readiness with every circuit's state. |
| `GET /metrics` | Prometheus. |

Errors use OpenAI's shape (`{"error": {"message", "type", "code"}}`): `401 invalid_api_key`, `403 model_not_allowed`, `404 model_not_found`, `402 budget_exceeded`, `429 rate_limited` (with `retry-after`), `503 upstream_unavailable`.

## Configuration

Everything is in `config.yaml`; see [`config.example.yaml`](config.example.yaml). Provider keys come only from environment variables. The prices in the example are placeholders: set them from each provider's price page before you trust the spend figures.

## How it is built

```
sarathi/
  app.py               FastAPI: auth, limits, the chat endpoint, SSE streaming
  router.py            targets in order: retries, backoff, breakers, fallbacks, streaming fail-over
  breaker.py           closed → open → half-open, per target
  limits.py            token buckets and monthly spend: Redis (Lua) or memory
  providers/           openai_compat · anthropic · gemini · mock, each translating to OpenAI's format
  metrics.py           Prometheus names used by the dashboard
deploy/                prometheus.yml, Grafana datasource, dashboard
tests/                 21 tests: fallbacks, breakers, limits, budgets, streaming, translations
```

Design choices worth defending in an interview:

- **Only retryable errors fall back.** A 400 sent to three providers is three wasted calls and a confusing error.
- **The first chunk decides.** Before it, a stream can switch providers without the client knowing; after it, the client has seen text, so a failure ends the stream with an error event instead of splicing two models' answers together.
- **Reserve, then settle.** Token limits must be checked before the call, but the true count is only known after. The estimate is reserved, the difference is given back or charged, and overage can take the bucket below zero so the next requests wait.
- **Keys are hashed.** A leaked config file does not leak team keys.

## Tests

```bash
pytest -q
```

Providers are faked at the network layer (`httpx.MockTransport`), so the Anthropic and Gemini translations are checked against the exact requests they would send, with no keys.

---

Built by **Paul Renaldi** · MIT licence
