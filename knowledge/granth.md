# Granth — RAG with hybrid search, reranking and cited answers

![tests](https://github.com/renaldibosco/2/actions/workflows/ci.yml/badge.svg)

**ग्रंथ (granth) = "book".** Ask questions over your documents and get answers that cite the exact section they came from, or an honest *"I don't know from these documents."*

Most RAG demos stop at "chat with one PDF". Granth does the parts interviewers dig into: **hybrid retrieval** (BM25 + dense vectors, fused by rank), **reranking**, **structure-aware chunking**, **grounding checks** on every answer sentence, and an **evaluation** that shows what each stage is worth.

```
 files ──► parse (md, txt, html, pdf, docx) ──► chunk by section ──┬──► BM25 index
                                                                  └──► embeddings ──► vector store
 question ──► BM25 top 30 ─┐
          └─► dense top 30 ─┴─► Reciprocal Rank Fusion ──► rerank ──► top 5 ──► answer [1][2]
                                                                                   └─ every sentence checked against its source
```

## The result

The repo ships a real test corpus, the documentation of [Koshika](https://github.com/renaldibosco/koshika) and of the [Sarathi gateway](https://github.com/renaldibosco/1), with **17 questions**, 3 of them unanswerable on purpose. With no API keys and no model downloads:

```bash
granth --index .granth ingest examples/docs
granth --index .granth eval examples/eval.jsonl
```

| mode | hit@1 | hit@3 | hit@5 | MRR | nDCG@5 |
|---|---:|---:|---:|---:|---:|
| BM25 | 0.79 | 1.00 | 1.00 | 0.88 | 0.90 |
| dense | 0.71 | 0.93 | 1.00 | 0.84 | 0.88 |
| hybrid (RRF) | 0.79 | 1.00 | 1.00 | 0.89 | 0.91 |
| **hybrid + rerank** | **0.86** | **1.00** | **1.00** | **0.93** | **0.94** |

| answers (offline, extractive) | |
|---|---:|
| contain the expected fact | 0.79 |
| sentences backed by the source they cite | **1.00** |
| unanswerable questions refused | **1.00** |
| answerable questions wrongly refused | 0.07 |

Each stage earns its place: fusion beats either list alone, and reranking puts the right passage first 86% of the time instead of 71–79%. The corpus is small, so read the numbers as a working demonstration, not a benchmark. CI runs this evaluation on every push and writes the table into the run's summary.

```text
$ granth ask "Are the sequences I paste sent to a server?"
Sequences you paste are analysed in your browser [1].
  [1] koshika-readme.md › Koshika · India's Dry Laboratory › Design notes

$ granth ask "Who won the cricket world cup final?"
I don't know from these documents.
```

## Quick start

```bash
pip install -e ".[dev]"
granth ingest my-notes/ handbook.pdf      # into .granth/
granth ask "How do I deploy it?"
granth search "deploy" --mode bm25         # see what each method retrieves, and why
granth serve                               # HTTP API on :8000
```

### Better answers with an LLM

Any OpenAI-compatible endpoint works: OpenAI, Ollama, or the [Sarathi gateway](https://github.com/renaldibosco/1) (which then adds fallbacks and budgets):

```bash
export GRANTH_LLM_BASE_URL=http://localhost:8080/v1   # Sarathi, or https://api.openai.com/v1, or http://localhost:11434/v1
export GRANTH_LLM_API_KEY=sk-demo-team
export GRANTH_LLM_MODEL=smart
granth ask "How do I deploy it?"
```

The model is told to answer only from the numbered sources and to cite them. Its answer is still checked: a sentence whose cited source doesn't contain its content words is counted as unsupported, so an invented claim lowers `supported` instead of slipping through.

### Better retrieval with trained models

```bash
pip install -e ".[models]"
granth ingest --embedder st docs/       # BAAI/bge-small-en-v1.5 embeddings
```

`CrossEncoderReranker` (BAAI/bge-reranker-base) replaces the built-in reranker when sentence-transformers is installed. Embeddings can also come from any `/embeddings` endpoint (`--embedder openai`).

## How it works

**Chunking follows the document.** Markdown, HTML and Word headings become a heading path that every chunk carries (`Koshika › Deploy on Vercel (free)`), and the heading is searched along with the text, so short sections stay findable. A chunk never crosses a section; code blocks and tables stay whole; long paragraphs split at sentence ends with one sentence of overlap. Tables become one sentence a row (`Bench: Microbe ID; What it does: 16S rRNA identification…`), so they can be both retrieved and quoted.

**Two retrievers, fused by rank.** BM25 (written out in [`bm25.py`](granth/bm25.py)) wins on exact names and codes; dense vectors win on paraphrase. Their scores aren't comparable, so Reciprocal Rank Fusion combines *ranks*: `score = Σ 1 / (60 + rank)`.

**The default embedder needs no download.** It is LSA: TF-IDF over words, word pairs and character 4-grams, reduced with SVD on your corpus. That catches spelling variants and words that appear together. A trained model is better at real synonyms; the code supports one with a flag.

**Reranking** looks at the query and each candidate together: coverage of the query's distinct terms, how close together they sit, and whether they're in the heading. The fusion score stays as a tie-breaker. Optional MMR removes near-duplicate passages.

**Refusing is a feature.** If no retrieved passage covers enough of the question, Granth says it doesn't know rather than answering from the closest wrong passage. The eval counts both kinds of mistake.

## Vector stores

| store | when | how |
|---|---|---|
| memory (default) | up to ~100k chunks | numpy matrix, exact cosine; saved with the index |
| pgvector | you already run Postgres | `PgVectorStore`: HNSW index, `<=>` cosine distance |
| Qdrant | a dedicated vector DB | `QdrantStore`: HTTP API, no client library |

`docker compose up -d` starts both databases. The tests run against the memory store; the pgvector and Qdrant adapters are written to their documented APIs but are not run in CI.

## API

| | |
|---|---|
| `POST /documents` | upload a file (multipart) |
| `POST /documents/text` | `{"text": "# markdown…", "source": "notes.md"}` |
| `GET /documents`, `DELETE /documents/{id}` | list, remove |
| `POST /query` | `{"question": "…", "k": 5, "mode": "hybrid"}` → answer, citations, and every hit with its BM25 rank, dense similarity, RRF and rerank scores |

## Evaluation file

JSON Lines, one question a line:

```json
{"q": "Which region should the Supabase project be created in?", "source": "koshika-readme.md", "section": "Turn on accounts", "contains": ["Mumbai"]}
{"q": "Who won the cricket world cup final?", "unanswerable": true}
```

`granth eval --ragas` also runs [Ragas](https://github.com/explodinggradients/ragas) (faithfulness, answer relevancy, context precision) when it's installed and an LLM is set.

## Layout

```
granth/
  documents.py   loaders: md, txt, html, pdf, docx → blocks with heading paths and pages
  chunking.py    section-aware chunks with overlap
  bm25.py        Okapi BM25
  embed.py       LSA (offline) · sentence-transformers · OpenAI-compatible
  stores.py      memory · pgvector · Qdrant
  retrieve.py    hybrid search, RRF, rerankers, MMR
  answer.py      grounded answers, citations, support check, refusal
  evals.py       hit@k, MRR, nDCG, answer metrics, optional Ragas
  index.py       build, save (JSON + npz, no pickle), open
  api.py, cli.py
examples/        the test corpus and its 17 questions
tests/           12 tests
```

---

Built by **Paul Renaldi** · MIT licence
