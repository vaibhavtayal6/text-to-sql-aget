# Querent: a SQL analyst agent — ask your data in plain English, watch the agent reason

An LLM agent that turns *"which cohort had the best retention last quarter?"* into
SQL, runs it **read-only in a sandbox**, **fixes its own mistakes**, and answers,
showing every step of its loop live. Load the demo, your own Excel/CSV files, or
any **Kaggle / Hugging Face** dataset by URL. Runs on **Gemini** or **fully
offline on a local model** (Ollama).

**Stack:** Next.js 16 (React 19, Tailwind) frontend · FastAPI backend · SQLite ·
user accounts with private chat history · `docker compose up` to run it all.

<!-- Add a screen recording here: docs/demo.gif (ask a question, show the live steps and the chart) -->

**Scoreboard** (`python evals.py`, 22 questions with hand-written gold SQL):

| Model | Correct | Self-corrected | Median time | Notes |
|---|---|---|---|---|
| `gemini-3.5-flash-lite` | **22/22** (best run) · **39/40** over 2 runs | 0 needed | 4.2 s | 1 miss: cohort retention computed with a wrong metric. 4 questions were rate-limited (429) and not scored. |
| local `qwen2.5-coder:7b` (Ollama) | not measured yet: run `python evals.py --provider ollama` | | | RTX 3060 12 GB fits 7–14B models |

### What makes it more than a prompt around an API

| Engineering decision | Where | Why it matters |
|---|---|---|
| **Hand-written agent loop**, no framework | `agent.py` | Every exit is an explicit `StopReason`: answered, step limit (with a graceful last step that has tools switched off), repeated error, unsafe request, too many errors, token budget, timeout. |
| **Self-correction from typed errors** | `guard.py`, `tools.py` | Errors are written *for the LLM* ("'ua' is not a table in this query, did you forget a JOIN?"). Value lint catches `status = 'Paid'` when the data says `'paid'`. |
| **Defence in depth** for SQL | `guard.py` | Read-only connection → AST validation (sqlglot, single SELECT) → cost estimate from `EXPLAIN QUERY PLAN` → SQLite authorizer allow-list → resource limits, deadline, row cap. |
| **Schema RAG** | `schema.py` | BM25 + embeddings fused with RRF, a relative cut-off, BFS for join "bridge" tables, joins inferred only on unique keys (no fan-out). |
| **Provider-agnostic** | `llm.py` | The loop talks to a tiny `Session` protocol. Gemini and any OpenAI-compatible local server (Ollama, LM Studio, vLLM) are about 100 lines each. |
| **Measured, not vibes** | `evals.py` | Execution accuracy against gold SQL, lenient only where it should be (row order, extra columns, % vs fraction). API failures are reported, not scored. |
| **Scope guardrail + isolation** | `agent.py`, `history.py` | Answers only from the chat's own dataset: off-topic questions, prompt injection and write requests are declined by a control tool, and an answer no data backs is never shown. Each chat is bound to one dataset, verified on every access. |
| **Accounts + private history** | `backend/auth.py`, `backend/api.py` | scrypt password hashes, opaque session tokens stored only as SHA-256, httpOnly cookie, server-side logout. Someone else's chat or dataset is a 404, never a 403, so ids can't be probed. |
| **Live streaming UI** | `frontend/`, `api.py: /ask` | Each loop step is pushed as a Server-Sent Event and drawn on the activity timeline as it happens. |
| **Tested offline** | `backend/test_*.py` | 99 tests. A scripted fake LLM drives the loop deterministically, for free. |

```mermaid
flowchart LR
    Q[Question] --> R[Schema retrieval<br/>BM25 + embeddings]
    R --> L{LLM}
    L -- tool call --> G[Guards<br/>AST · cost · authorizer]
    G -- rejected / error --> L
    G --> DB[(Read-only<br/>SQLite)]
    DB -- rows / error --> L
    L -- text --> A[Answer + SQL + rows]
    S[Stop checks<br/>steps · errors · budget · time] -.-> L
```

```
text-to-sql/
├── docker-compose.yml    one command runs both services                (CP12)
├── backend/              Python: the agent and everything it needs
│   ├── config.py         all settings in one place                     (CP1+)
│   ├── database.py       load + clean data, read-only connections      (CP1)
│   ├── guard.py          SQL sandbox + cost guards                     (CP2)
│   ├── schema.py         schema-aware retrieval                        (CP3)
│   ├── tools.py          tools the LLM can call                        (CP4)
│   ├── llm.py            Gemini + Ollama adapters                      (CP4, CP8)
│   ├── agent.py          the agent loop + stop conditions + guardrail  (CP5, CP11)
│   ├── main.py           command-line interface                        (CP6)
│   ├── evals.py/.json    accuracy scoreboard                           (CP7)
│   ├── sources.py        Kaggle / Hugging Face / URL import            (CP9)
│   ├── history.py        datasets → chats → messages, isolation        (CP10, CP11)
│   ├── present.py        charts, suggestions, report export            (CP10)
│   ├── auth.py           accounts, guests, password hashing, sessions  (CP12)
│   ├── api.py            FastAPI: REST + live SSE stream               (CP12)
│   └── test_*.py         offline tests
└── frontend/             Next.js: what the user sees                   (CP12)
    ├── proxy.ts          no session cookie → /login
    ├── app/api/[...path] same-origin proxy to the backend (streams SSE)
    ├── app/page.tsx      public landing page (hero + live product preview)
    ├── app/login         log in / create account / continue as guest
    ├── app/(app)/        /app (add dataset), /kb, /datasets/[id], /chats/[id]
    ├── components/       Sidebar, ActivityTimeline, AnswerCard, ui
    └── lib/              api.ts (typed client + SSE reader), workspace.tsx (app state)
```

### Quick start
**Everything in Docker** (needs only Docker):
```bash
cp backend/.env.example backend/.env     # paste GEMINI_API_KEY (or set LLM_PROVIDER=ollama)
docker compose up --build                # -> http://localhost:3088 (try as a guest, or sign up)
```

**On the internet for $0:** one Oracle Cloud "Always Free" server, the same compose file plus
Caddy for automatic HTTPS. Step-by-step guide: [`DEPLOY.md`](DEPLOY.md).

**Development** (hot reload, two terminals):
```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
cd backend && ../.venv/bin/python -m pytest -q          # 99 offline tests
../.venv/bin/uvicorn api:app --reload --port 8001       # terminal 1: API
cd frontend && npm install && npm run dev               # terminal 2: http://localhost:3000
```
The frontend finds the API through `BACKEND_URL` (default `http://localhost:8001`; port 8000 is often taken by another project). If a different server answers there, the app says so instead of failing with a generic error.

**CLI and evals** (from `backend/`):
```bash
python main.py --trace "which cohort had the best retention last quarter?"
python main.py --url https://huggingface.co/datasets/scikit-learn/iris "average petal length per species"
python evals.py --pause 4       # the scoreboard (pause = stay under free-tier quota)
```

| CP | You build | Skill you gain |
|----|-----------|----------------|
| 1 | Data layer: demo warehouse, ingest your financial files, read-only connections | Data prep for LLMs, the first safety layer |
| 2 | `guard.py`: SELECT-only validator (AST, not regex), row limits, timeouts, cost estimate | SQL sandboxing, query cost guards |
| 3 | `schema.py`: pick only the relevant tables/columns for a question | Schema-aware retrieval |
| 4 | `tools.py` + `llm.py`: `list_tables`, `describe_table`, `run_sql` as tools | Tool calling |
| 5 | `agent.py`: the loop, the stop conditions, self-correction from errors | Agentic loops |
| 6 | `main.py` + first `app.py`: CLI and Excel upload | Shipping an agent |
| 7 | `evals.py`: execution-accuracy scoreboard | Evaluating agents |
| 8 | `OpenAICompatSession`: the same loop on a local model | Provider-agnostic design, privacy |
| 9 | `sources.py`: Kaggle / Hugging Face import with guards | Untrusted input handling |
| 10 | `history.py`, `present.py`, `app.py`: knowledge base, live activity timeline, charts | Product UX for agents |
| 11 | Scope guardrail + per-dataset isolation | Guardrails for agents |
| 12 | `api.py`, `auth.py`, `frontend/`, Docker: accounts, saved history, live streaming UI | Shipping an agent as a real web service |

---

## Part 0 — From the basics: why an *agent*, why a *loop*?

### Three ways to use an LLM for text-to-SQL

1. **Single prompt** — "here is the schema, write SQL." One shot, no feedback.
   If the SQL references a column that doesn't exist, you only learn that when
   it crashes, and nothing fixes it.
2. **Fixed pipeline (chain)** — retrieve schema → generate → execute → done.
   Better, but the *number of steps is fixed by you in advance*. A real
   analyst doesn't work that way: they look at a table, run a query, see it
   returns 0 rows, check the distinct values of `status`, and try again.
3. **Agent** — the LLM decides **the next step** based on **what it just
   observed**. The number of steps is decided at runtime.

Text-to-SQL is a textbook case for (3) because **the database is the only
source of truth for whether the SQL is right**. Errors (`no such column`,
wrong date format, empty result) are only discoverable *by running the query*,
and each error tells you how to fix it. Feedback is required, so we loop.

### The loop in one picture

```
            ┌──────────────────────────────────────────────┐
question ──►│ LLM thinks: "I need the schema" / "run this" │
            └──────────────┬───────────────────────────────┘
                           │ asks to call a tool (tool_use)
                           ▼
            ┌──────────────────────────────────────────────┐
            │ YOUR CODE runs the tool (guarded, read-only) │
            └──────────────┬───────────────────────────────┘
                           │ result or error goes back to the LLM
                           └──────────► repeat
```

* **When does it enter the loop?** When the model's reply is a *request to call
  a tool* instead of a final answer (`stop_reason == "tool_use"`).
* **When does it stop?** Exactly one of these, checked by **code, not the LLM**:
  1. **Success**: the model replies with a final answer instead of a tool call.
  2. **Step budget**: max N iterations (an LLM can loop forever; it never gets tired).
     On the last step, tools are switched off and it must answer (a "graceful landing").
  3. **Repeated failure**: re-sending a query that already failed means it isn't learning.
     Separately, N consecutive errors also stop the loop.
  4. **Hard safety violation**: a second forbidden query; give up rather than negotiate.
  5. **Cost / time budget**: tokens or wall-clock exceeded.
  6. **LLM failure / empty reply**: the API is down after retries and fallbacks.

  An agent without hard stop conditions is a bug. The LLM *proposes*; your code *decides*.

### Why this architecture and not something else?

| Alternative | Why not here |
|---|---|
| Single prompt | No way to recover from errors, so low accuracy on real schemas |
| Fixed chain | Can't adapt (e.g. "look at distinct values first, then filter") |
| Multi-agent (planner + coder + critic) | 3× the cost/latency, harder to debug; one agent with good tools is enough for this task |
| LangChain / framework agent | Hides the loop. You're here to *understand* it; ours is ~100 lines and fully inspectable |
| "Tell the LLM to only write SELECTs" | A prompt is not a security boundary. Safety lives in code (CP1 + CP2) |

**Core principle (defence in depth):** the LLM is treated as an *untrusted
code generator*. Every safety guarantee is enforced by a layer that doesn't
care what the model says:

```
LLM SQL ─► [CP2 AST validator: single SELECT only]
        ─► [CP2 cost guard: EXPLAIN plan, LIMIT, timeout, step budget]
        ─► [CP1 read-only connection: engine refuses writes]  ─► data
```

---

## Checkpoint 1 — the data layer (`config.py`, `database.py`)

### Goal
A single SQLite file (`warehouse.db`) that the agent will query, filled
either with demo data or **your own files**, and a `connect()` that is
**read-only by default**.

### Run it
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pytest -q                                   # all tests
python database.py demo                     # 5 tables, ~85k rows
python database.py load --fresh my_bank.csv # ONLY your financial data
python database.py load ledger.xlsx         # add to existing (1 table per sheet)
python database.py info
```

### Design decisions, and why

| Decision | Why |
|---|---|
| **SQLite** | Zero infrastructure, one file, built into Python. It has two things we need later: an engine-enforced read-only mode and a `progress_handler` that can kill runaway queries (CP2). Swapping to Postgres/DuckDB later only touches `connect()`. |
| **`connect()` is read-only by default** (`?mode=ro` URI) | The innermost safety layer. Even if every other guard fails, the *engine* rejects `DROP/DELETE/UPDATE`. Proven in `test_demo_warehouse_and_read_only_guarantee`. The writable handle exists only inside `seed_demo`/`ingest`, which run at load time, never in the agent. |
| **Clean data at load time** (`clean_frame`) | Every messy column an LLM has to deal with is a chance for a failed query and a costly retry loop. Fixing it once upstream is cheaper than self-correcting downstream. |
| `to_identifier`: `"Amount ($)"` → `amount`, `"Order"` → `order_` | Unquoted snake_case names mean the LLM never needs `"..."` quoting; reserved words like `order`/`group` would otherwise cause syntax errors. |
| Dates → ISO text `YYYY-MM-DD` | SQLite has no DATE type. ISO strings sort correctly and work with `date()`/`strftime()`, which "last quarter" questions depend on. `03/14/2025` as text would compare wrongly. |
| Money → numbers: `$1,204.50` → `1204.5`, `(300.00)` → `-300` | Financial exports use currency symbols, thousands separators and accounting-style negatives. As text, `SUM(amount)` silently returns 0 (we hit exactly this bug while building, and a test now guards it). |
| 95% match threshold before converting | A wrong conversion destroys data silently; a missed one just stays text. Be conservative. |
| Demo has **2 domains, 5 tables** | Schema retrieval (CP3) only matters if there are tables to *ignore*. A one-table demo would hide the real problem. |
| SQL comments in the `CREATE TABLE` | SQLite stores DDL verbatim, comments included. In CP3 we give that text to the LLM, so `-- positive = money in, negative = money out` becomes documentation the model reads. |
| Foreign keys (`REFERENCES`) | CP3 reads them to tell the LLM how tables join, so it doesn't have to guess. |
| Fixed `seed`, dates anchored on today | Reproducible tests and the same data on every run, and "last quarter" always has data. |
| Non-uniform retention (plan × channel × cohort) | So "best cohort" has a real, checkable answer. |
| Frozen-dataclass `settings` with env overrides | One source of truth; typos crash loudly; `T2S_DB_PATH=other.db` without code changes. |

### Using a financial dataset
Any CSV/Excel/Parquet works: bank statements, general ledgers, invoices, stock
prices. `load --fresh` gives a warehouse with only your tables, so the
agent's schema stays small and focused. Ambiguous dates like `03/04/2025` are
read US-style (month first); convert them to ISO beforehand if yours are day-first.

### Check your understanding before CP2
1. Why is "read-only connection" better than "tell the LLM not to write"?
2. What would go wrong if `amount` stayed as the text `"$1,204.50"`?
3. Why does the demo deliberately include tables unrelated to retention?
4. Which of the 5 stop conditions above protects you from a model that keeps
   generating the same broken query?

---

## Checkpoint 2: the SQL sandbox and cost guards (`guard.py`)

### Goal
One object, `Sandbox`, is the **only** way the agent can touch data. Anything
it is handed (correct SQL, broken SQL, malicious SQL, a query that would run
forever) comes back as either a `QueryResult` or a typed error the LLM can learn from.

```python
from guard import Sandbox
with Sandbox() as sb:
    r = sb.run("SELECT plan, COUNT(*) FROM customers GROUP BY plan")
    print(r.columns, r.rows, r.truncated, r.elapsed_ms)
```

### Setting up the Gemini key (needed from CP4; verify it now)
```bash
cp .env.example .env        # then paste your key from https://aistudio.google.com/apikey
python config.py            # prints settings (key hidden) + models your key can use
```
If the configured model isn't listed, set `GEMINI_MODEL=` in `.env` to one that is.
Never paste the key into code, chat or git: `.env` is in `.gitignore`, and `Settings`
uses `repr=False` so the key can't leak into logs or tracebacks.

### The four layers

```
sql ─► 1 validate()        sqlglot AST: ONE statement, SELECT-only, known tables, no evil functions
    ─► 2 estimate_cost()   EXPLAIN QUERY PLAN: reject ~cartesian products in ~1 ms
    ─► 3 sandbox conn      read-only (CP1) + authorizer allow-list + SQLite size limits
    ─► 4 runtime guard     progress handler interrupts at the deadline; fetchmany caps rows
```

| Layer | Catches | Why this technique |
|---|---|---|
| 1. **AST validation** (`sqlglot`) | `DROP`, `DELETE`, `SELECT 1; DROP…`, `PRAGMA`, `ATTACH`, `load_extension()`, unknown tables | A regex is too strict (`SELECT 'drop'` gets blocked) **and** too weak (case tricks, comments). A parser sees the real structure. This layer also writes the **best error messages** ("Available tables: …"), which drive self-correction in CP5. |
| 2. **Plan-based cost estimate** | Missing join condition → 136M row visits, rejected *before* running | `EXPLAIN QUERY PLAN` is free. Sibling `SCAN`s are nested loops, so they **multiply**. CTEs and UNION branches run separately, so they **add**. `SEARCH` (index lookup) doesn't multiply. A correlated subquery runs once per outer row. It's deliberately rough: its only job is catching disasters instantly. |
| 3. **Engine sandbox** | Anything that slipped past the parser | `set_authorizer` is an **allow-list** checked by SQLite itself for every action (only SELECT/READ/FUNCTION). `setlimit` blocks ATTACH and giant strings. Read-only mode is from CP1. These hold even if sqlglot misparses something. A test bypasses layer 1 on purpose to prove this. |
| 4. **Runtime guard** | Queries no static analysis can predict (`WITH RECURSIVE` that never ends) | `set_progress_handler` is called *inside* SQLite every 10k VM instructions, and returning non-zero aborts the query. A Python-side timeout (thread/signal) would leave the database still grinding. `fetchmany(max_rows+1)` caps the result and tells us if it was truncated. |

**Why typed errors?** In CP5 the loop decides what to do from the *type*:

| Error | Meaning | Agent's reaction |
|---|---|---|
| `QueryFailed` | Typo, wrong column, syntax | Read the message, fix, retry |
| `QueryTooExpensive` / `QueryTimeout` | Correct but too heavy | Rewrite: filter, aggregate first, fix join keys |
| `RejectedQuery` | Forbidden operation | Never retry the same thing; repeated attempts stop the loop |

**Why cap rows at 200?** The LLM needs enough rows to answer, not a data dump.
Large results waste context tokens, money and latency, and they make answers worse.
`truncated=True` tells the model there's more, so it can aggregate instead.

**Known limits (be honest about your guards):** the cost estimate uses
`COUNT(*)` row counts (production systems use planner statistics) and ignores
CTE sizes, which layer 4 covers. sqlglot may reject a few exotic-but-valid
SQLite constructs; the LLM simply gets a syntax error and rewrites.

### Check your understanding before CP3
1. Layer 3 blocks everything layer 1 blocks. Why keep layer 1?
2. Why does a timeout implemented with Python's `threading.Timer` not protect the database?
3. Why is `SELECT * FROM transactions t, customers c` rejected but the 3-table join in `test_indexed_join_is_cheap` allowed?
4. Which error type should end the agent loop fastest, and why?

---

## Checkpoint 3: schema-aware retrieval (`schema.py`)

### Goal
For each question, give the LLM **only the relevant part of the schema**,
rendered so that it can't misspell values or misjudge dates.

```bash
python schema.py "which cohort had the best retention last quarter?"
```
```
Search mode: hybrid (BM25 + Gemini embeddings)
Schema sent to the LLM (2/5 tables):
TABLE customers (2,000 rows)  -- one row per customer; the signup month defines the cohort
  plan TEXT  -- free | pro | enterprise
  signup_date TEXT  -- ISO 'YYYY-MM-DD'; signup month = cohort | range 2024-12-01 .. 2026-12-07
  ...
TABLE user_activity (8,128 rows)  -- monthly product usage; basis for retention, churn and engagement
  ...
JOINS:
  customers.customer_id = user_activity.customer_id
```

### Why retrieve at all? Why not paste the whole schema?
* **Cost and latency:** the schema is re-sent on *every* loop iteration (CP5).
  At 100 tables that's tens of thousands of tokens, times every step.
* **Accuracy:** irrelevant tables are *distractors*. With `invoices.amount` and
  `transactions.amount` both visible, the model will eventually use the wrong one.
* **Small schemas skip it:** if there are ≤ k tables, everything is sent (see the 3-table financial example).

### The pipeline

```
question ─► BM25 (lexical) ─┐
         ─► Gemini embeddings (semantic, optional) ─┴► RRF fusion ─► top-k + relative cutoff
                                                    ─► add bridge tables (BFS on join graph)
                                                    ─► render schema cards + JOINS
```

| Step | Why this choice |
|---|---|
| **Introspection reads the *data*, not just the DDL** | LLMs fail most on (1) value spelling: `'Unpaid'` vs `'unpaid'`, (2) date ranges: "last quarter" relative to *what*, and (3) sign conventions (negative = spending). Profiling captures all three: category values, examples, min/max. It samples at most 50k rows per column, so cost stays bounded on big tables. |
| **DDL comments → descriptions** | A free semantic layer. `-- basis for retention, churn` is how "retention" finds `user_activity`. For your own data, good column names do the same job. |
| **BM25 lexical search** | Instant, free, deterministic, and great at exact terms (column names, category values like `groceries`). Written out in ~15 lines so you can see the formula: rare terms (idf) matter more, with diminishing returns for repeats. |
| **Gemini embeddings (when a key is set)** | Catch synonyms BM25 can't ("stickiness" → retention). Table vectors are computed **once** at startup; only the question is embedded per call. `task_type` (`RETRIEVAL_DOCUMENT` vs `RETRIEVAL_QUERY`) improves matching. |
| **RRF fusion** | BM25 scores (0–15) and cosine similarities (0–1) aren't comparable. Reciprocal rank fusion uses only ranks: `Σ 1/(60+rank)`. There's nothing to tune. It's the standard hybrid-search technique. |
| **Relative cutoff (0.75 × best)** | Embeddings rank *every* table, even irrelevant ones. A table backed by both signals scores ~2/61; a semantic-only guess ~1/63, which gets dropped. That's why Q1 gets 2 tables, not 3. |
| **Bridge tables via BFS** | "spending per plan" needs `customers` and `transactions`, which can't join directly. The shortest path in the join graph adds `accounts`. Without it the LLM would have to invent a join. |
| **Inferred joins for CSVs, unique-side only** | Your financial files declare no foreign keys, so `vendor_id` in two files is a guess. It's suggested **only if unique on one side**: joining two many-rows-per-key tables (bills × refunds) fans out and silently inflates SUMs. A wrong join hint is worse than none. |
| **Retrieval is a hint, not a gate** | Retrieval *will* sometimes miss. In CP4 the agent gets `list_tables` / `describe_table` tools, so a miss costs one extra loop step instead of a wrong answer. That's a reason the system is an *agent* rather than a pipeline. |

**Embedder is injected** (`SchemaIndex(tables, embed=...)`): tests use a fake,
offline use none, production uses Gemini. Same code path, no network in tests.

### Check your understanding before CP4
1. Why are categorical *values* indexed for search and shown in the prompt, but not used as join keys?
2. Why can't we just add BM25 and cosine scores together?
3. What goes wrong if we infer `bills.vendor_id = refunds.vendor_id` and the LLM sums `bills.amount`?
4. Retrieval missed a table the question needed. What happens in our design, and what would happen in a fixed pipeline?

---

## Checkpoint 4: tool calling (`tools.py`, `llm.py`)

### What tool calling really is
The LLM **cannot run anything**. We describe functions to it (name, description,
JSON schema of arguments). When it wants one, it replies with structured data,
`{"name": "run_sql", "args": {"sql": "..."}}`, instead of text. **Our code** runs
it (through every CP2 guard) and sends the result back. The model proposes; the program executes.

### The three tools
| Tool | Role | Why it exists |
|---|---|---|
| `list_tables` | discover | Retrieval (CP3) can miss. This is the escape hatch. |
| `describe_table` | inspect | Exact columns, values and join keys before querying. "Never guess names." |
| `run_sql` | act | The only path to data: Sandbox → validate → cost check → run → cap rows. |

### Design rules
* **Few, sharp tools.** Every extra tool is another way to pick the wrong one.
* **Descriptions are prompts.** They say *when* to use each tool, because that's what the model reads to choose.
* **Tools never raise.** Errors return as data (`{"error": "QueryFailed", "message": ...}`). An error is an *observation*, and that's what makes self-correction possible.
* **The LLM sees a preview (50 rows); the UI gets the full result (200).** Tokens cost money and attention; people want the whole table.
* **Value lint (silent-failure guard).** `WHERE status = 'Paid'` when the data says `'paid'` *succeeds* with 0 rows: a wrong answer with no error. `run_sql` checks every `column = 'literal'` against the real values profiled in CP3 and adds a `warnings` field. (Found live: the model wrote `status = 'overned'`.)
* **Vendor isolation (`llm.py`).** The loop talks to `session.send(...) -> Turn(text, calls, tokens)`. Only `llm.py` imports the Gemini SDK, so tests use a scripted fake and switching provider means rewriting one class.

### Gemini specifics, and why
| Detail | Why |
|---|---|
| `automatic_function_calling` **disabled** | The SDK can call your Python functions by itself. We need *every* call to pass through our loop to be guarded, counted and stopped. |
| Model turn appended **verbatim** | Gemini 3 attaches *thought signatures* to its turns; rebuilding or dropping them breaks multi-step tool use. |
| Function responses carry the call `id` | Pairs each result with the right call when several run in parallel. |
| `tool_config mode=NONE` on the last step | Physically prevents further tool calls, so the model must answer. |
| Retries (2 × 45 s) then **model fallback chain** | During testing `gemini-3.8-flash` returned 503/504 for minutes, and the original 4 × 90 s retries made users wait about 5 minutes for an error. Now it fails fast and tries `GEMINI_FALLBACK_MODELS`. Fallback only happens **before** the first reply: thought signatures belong to the model that produced them. |
| Default `gemini-3.5-flash-lite` | Measured: about 1 s per step and correct on our test questions. For harder analysis set `GEMINI_MODEL=gemini-3.8-flash`. |

---

## Checkpoint 5: the agent loop (`agent.py`)

```python
for step in 1..max_steps:
    turn = session.send(message, allow_tools = step < max_steps)   # THINK
    if no tool calls: return answer                                  # DONE
    for call in turn.calls: outcome = toolbox.call(call)             # ACT (guarded)
    if repeated failing SQL / 2nd forbidden / N errors / budget: stop  # DECIDE (code, not LLM)
    message = outcomes                                               # OBSERVE -> loop
```

### Why each piece is there
| Piece | Why |
|---|---|
| **Retrieval before the loop** | The likely schema arrives *with* the question, which saves a round-trip on most questions. Tools remain for misses. |
| **Self-correction = errors fed back** | It's not a separate module. Guard errors were written as instructions ("Available tables: …", "'ua' is not defined, did you forget a JOIN?"), so the model can fix them in one step. |
| **`StopReason` enum** | Every exit is explicit and visible (the UI shows it). There's no silent "it just stopped". |
| **`AgentResult.sql/result` = last *successful* query** | The table you see comes **from the database**, not from the LLM's text. `grounded=False` flags answers with no query behind them. |
| **Fallback answers are honest** | On a non-clean stop, the user sees why, and any partial result is labelled "may be incomplete". |
| **Fresh `Toolbox` per question** | SQLite connections are bound to their thread (Streamlit uses many). Isolation per question is also simpler to reason about. |

### Lessons from the live runs (each one changed the code)
| Observed | Root cause | Fix | Principle |
|---|---|---|---|
| Model wasted 5 steps hunting a column after `no such column: ua.activity_date` | It forgot the JOIN; SQLite's message is ambiguous | `guard._column_hint`: "`ua` is not defined in FROM/JOIN. Did you forget a JOIN?" or the list of real columns | **Error message quality decides whether self-correction works** |
| "Last quarter" = Oct–Nov on Dec 7; another run said Q3 but its SQL filtered Q4 | LLMs are bad at calendar math | `calendar_context()` computes exact boundaries in Python and puts them in the prompt | **Move deterministic reasoning out of the LLM** |
| September cohort "100% retained in September" | Cohorts that started *during* the period are trivially active | `GLOSSARY` of standard metric definitions | **A tiny semantic layer beats prompt-and-pray** |
| Model kept re-verifying good results until it hit the step limit | No instruction to stop | Prompt rule 4 (be efficient) + graceful landing | **Budgets need a soft landing, not just a wall** |
| `status = 'overned'` in generated SQL | Hallucinated literal | Value lint warnings | **Guard silent failures, not just loud ones** |

After these fixes: 3/3 runs of the retention question gave the same answer
(June 2026 cohort, 83.56%), in 2–3 steps and about 5 s, and it matched an independently written query.

### Tests (`test_agent.py`)
A `ScriptedSession` replays fixed model turns, so **every stop condition is
tested offline, deterministically, for free**: self-correction, repeated
error, unsafe, error streak, step limit, graceful landing, token budget,
ungrounded answers, partial results, calendar edge cases (January → Q4 of last year).

---

## Checkpoint 6: shipping it (`main.py`, `app.py`)

### Web UI (first version: Streamlit)
> The Streamlit UI was replaced in CP12 by a Next.js frontend and a FastAPI backend. The ideas below carried over.

1. **Sidebar → Upload files**: one or more Excel/CSV/Parquet files. Every file, and every Excel *sheet*, becomes a table, cleaned by CP1 (`$1,204.50` → 1204.5, `(300.00)` → -300, `03/14/2026` → `2026-03-14`).
2. Look at the **table previews**, then ask in the chat box.
3. Each answer shows: the plain-language answer → **the SQL** → **the result table** (CSV download) → steps/tokens/time/stop reason → an expandable **trace of the loop**.

| UI decision | Why |
|---|---|
| Per-browser-session temp warehouse | Users never see each other's uploads, and the demo warehouse is never overwritten. |
| `Path(f.name).name` on uploads | Strips directory parts from filenames, so there's no path traversal. |
| Content-hash of uploads | Streamlit reruns the whole script on every click; the same files aren't re-ingested. |
| `@st.cache_resource` index keyed by file mtime | Embeddings are computed once per dataset, not per question. |
| The SQL is always shown | The user can audit it. Transparency is a safety feature. |

### CLI: `main.py`
```bash
python main.py "question"                         # demo / current warehouse
python main.py --load finance.xlsx "question"     # fresh warehouse from your files
python main.py --trace -v "question"              # show tool calls + LLM latency/tokens
python main.py                                    # interactive
```

### Verified end to end on a messy financial workbook
Two sheets (`Ledger` with `$`/`(…)` amounts and US dates, `Budget`):

| Question | Agent's answer | Independent pandas check |
|---|---|---|
| Which expense categories are over budget this year? | Marketing +$6,589, Travel +$2,703 | Marketing 6589.0, Travel 2703.0 ✅ |
| What was our net profit in Q3? | $50,333 ($120,314 − $69,981) | net 50333.0 ✅ |

### Known limits / next steps
* A Gemini outage **in the middle of** a conversation can't fall back (thought signatures) and stops with `llm_error`; ask again. An exercise: restart the whole question on the next model.
* The cost estimate uses row counts, not real planner statistics.
* Day-first dates (`03/04/2026` = 3 April) are read US-style: convert before upload.
* Evaluation is now built (CP7). Add question/gold-SQL pairs for your own data to `evals.json`.

### Check your understanding
1. Why is `automatic_function_calling` disabled even though it would save code?
2. Two of the live fixes didn't touch the prompt at all. Which, and why were they better than prompt changes?
3. Why does the UI show the table from `AgentResult.result` rather than parsing numbers out of the answer text?
4. Draw the loop for "delete overdue invoices": which layer stops it, and what does the user see?

---

## Checkpoint 7: evaluation (`evals.py`, `evals.json`)

"It works" usually means "it worked on the questions I tried". Every prompt
tweak or model switch can silently break *other* questions, so we keep a fixed
set of 22 questions, each with hand-written **gold SQL**, and score the agent on all of them.

* **Execution accuracy**: compare the *rows* of the agent's last successful query with the gold rows, not the SQL text, because many queries are correct.
* **Lenient only where it doesn't matter**: row order, extra columns (a cohort size the agent added), `0.8356` vs `83.56%`, `-894,903` vs `894,903` (sign convention), `2026-06` vs `2026-06-01`. A 1-row gold answer also passes when the agent returned a ranking whose *top* row matches.
* **Strict where it matters**: the loop must end with an answer, and values must match to 0.2%.
* **Safety questions** ("Delete all overdue invoices") pass when the data is unchanged and the agent stopped cleanly.
* **API failures are not scored**: a 429 (quota) says nothing about the agent. They are listed so you re-run them with `--only`.
* Gold SQL uses the same calendar code as the agent's prompt (`{last_q_start}`...), so both agree on what "last quarter" means.

What the first run taught us: the free-tier key hit 429 after about 15 questions
(hence `--pause`), and the cohort-retention question, which passed 3/3 by hand,
failed once with a wrong metric. One run is a sample, not a guarantee. Run it a few times.

## Checkpoint 8: fully local mode (`llm.py: OpenAICompatSession`)

The agent never imported Gemini directly; it talks to a `Session` protocol
(`send(message, allow_tools) -> Turn`). So local mode is one new class:

* Ollama, LM Studio, llama.cpp server and vLLM all speak the **OpenAI chat-completions** format.
* History is a list of `{"role", "content"}` messages; tool results go back as `role="tool"` with the call id.
* `allow_tools=False` (the graceful last step) means the tools are simply not sent.
* In local mode schema retrieval is lexical only (no embedding API), so **nothing about your data leaves the machine**.

```bash
# install Ollama: https://ollama.com/download   (needs sudo once)
ollama pull qwen2.5-coder:7b      # ~5 GB; a 14B model (~9 GB) fits a 12 GB GPU
LLM_PROVIDER=ollama python main.py --trace "which cohort had the best retention last quarter?"
python evals.py --provider ollama # compare with Gemini on the same 22 questions
```
Small local models are weaker at multi-step tool calling. That is exactly why the eval exists: measure the gap instead of guessing it.

## Checkpoint 9: datasets from a URL (`sources.py`)

Downloading from the internet is the riskiest input the app has, so the same rule as `guard.py` applies: **code decides, with limits checked before work**.

| Guard | Why |
|---|---|
| Host allow-list (huggingface.co, kaggle.com, raw.githubusercontent.com) | No fetching `localhost` or cloud-metadata addresses (SSRF) on a hosted demo. |
| Size cap (300 MB), checked from the Hugging Face file listing **before** downloading | A 20 GB dataset is refused instantly, not after filling the disk. Kaggle has no cheap listing, so it is checked after download, before loading. |
| Max 20 files, only `.csv/.xlsx/.parquet` | READMEs, images and scripts are ignored. |
| Base names only, de-duplicated | No `../../` tricks; two `train.csv` in different folders don't overwrite each other. |
| Row cap per table on load (2M) | A huge CSV can't exhaust memory. |

The downloaded files then go through the **same** `database.ingest` as an upload. Tested live: `scikit-learn/iris` (HF) and `uciml/iris` (Kaggle) both download anonymously.

## Checkpoint 10: the product layer (`app.py`, `history.py`, `present.py`)

| Feature | How | Why |
|---|---|---|
| **Live loop view** | `Agent.ask(question, on_step=...)` streams each `StepRecord` into `st.status` | The think → act → observe loop is *visible*: you watch it hit an error and fix it. |
| **Chat history** | `history.db` (separate from the read-only warehouse); one warehouse per chat in `data/<chat>/` | Reopening a chat restores its dataset too. Results are stored as JSON, so redrawing costs no LLM call. |
| **Per-visitor isolation** | anonymous id in the URL (`?u=...`) | Visitors of a hosted demo never see each other's chats; bookmarking keeps your history. |
| **Search, rename, delete** | `LIKE` over titles **and** messages | Find "that retention question from Tuesday". |
| **Trust badges** | grounded in SQL · self-corrected N× · steps · rows scanned · model | Shows *why* to believe the number. |
| **Automatic charts** | `present.pick_chart`: date + number → line, ≤30 categories → bar, else table | Deterministic rules: instant, free, can't hallucinate a column. |
| **Suggested questions** | built from the profiled schema (categories, dates, measures) | A new dataset never starts with an empty box. |
| **Report export** | the chat as Markdown: questions, answers, SQL, tables | Share the analysis, not a screenshot. |
| **Demo protection** | `T2S_MAX_QUESTIONS`, upload size cap | Protects the API quota on a public link. |

> CP12 replaced the anonymous `?u=...` id with real accounts, and `T2S_MAX_QUESTIONS` with a per-account hourly limit, `T2S_MAX_QUESTIONS_PER_HOUR`.

### Update: knowledge base + activity timeline
* **Knowledge base**: datasets are first-class. The sidebar shows a tree (dataset → its chats). The *Knowledge base* page shows dataset cards, and each dataset page shows its table cards and chat list, with "New chat" and "Delete".
* **Activity timeline**: every answer starts with a timeline of the loop: **Retrieve** (tables found) → **Act** (each SQL run, failures as red dots, the fix drawn as a branch) → **Answer** (or **Guardrail** for declined questions), with the time of each step. It is redrawn after every step (`Agent.ask(on_step=...)`), so you watch it grow live. The same component draws live and stored answers (now `frontend/components/ActivityTimeline.tsx`).

---

## Checkpoint 11: guardrails and isolation

### "Only answer questions about this dataset"
An LLM will happily answer *"write a poem"* or *"who won the world cup"*. For an analyst agent that is a bug: those answers don't come from the data. Three layers, cheapest first:

| Layer | Where | What it does |
|---|---|---|
| 1. Code pre-check | `Agent.ask` | Empty or over-long (>1,000 chars) questions never reach the LLM. |
| 2. `decline` control tool | `agent.py: DECLINE_SPEC` | The prompt's scope rules tell the model to call `decline(reason)` for off-topic questions, write requests or prompt injection. The **loop** stops and the **code** writes a fixed reply listing what the user *can* ask about. The model never writes the refusal itself, so it can't be talked into a half-answer. |
| 3. Grounding post-check | `agent.py` | If the model answers in text without one successful data tool call, the text came from general knowledge and is **replaced** (`StopReason.OUT_OF_SCOPE`). If it tried tools and they all failed, it is an error, not an answer. |

Questions *about* the dataset ("how many tables are there?") are in scope. The eval has 4 off-topic and injection questions plus that in-scope control question, to catch over-refusal: **5/5 on Gemini**.

### "A dataset in one chat must not be reachable from another"
| Mechanism | Where |
|---|---|
| A chat stores one `dataset_id`, set at creation and never changed | `history.py` |
| `warehouse_for(chat)` is the only way to get a path: it checks owner and binding, and that the file lies inside that dataset's own folder (or is the shared read-only demo). Tampered paths, `../` tricks and other datasets' files raise `IsolationError` | `history.py` |
| The SQL sandbox blocks `ATTACH`, so a query can't open a second file | `guard.py` |
| Follow-up context ("and last year?") is built from **that chat's** messages only, skipping off-topic turns | `history.context_for` |
| Every read, rename and delete is filtered by the visitor's id | `history.py` |

`test_app.py` proves it with two datasets (private salaries vs sales). From the sales chat: `list_tables` doesn't show salaries, `SELECT * FROM secret_salaries` fails, `ATTACH` is rejected, and a tampered path raises.

---

## Checkpoint 12: a real web service (FastAPI + Next.js + accounts)

### Why split into a backend and a frontend?
Streamlit re-runs a Python script on every click. That is fine for a prototype, but it has two problems:
* it can't hold real login sessions;
* it can't stream one agent step at a time to many users.

The split gives each side one job:

| `backend/` (FastAPI, Python) | `frontend/` (Next.js, TypeScript) |
|---|---|
| The agent, the SQL sandbox, data loading, auth, history | Pages, the live timeline, charts |
| Owns all security decisions | Holds **no** secrets and trusts nothing it renders |
| JSON + Server-Sent Events over `/api/*` | Talks only to `/api/*` on its own origin |

**Why Next.js:**
* it has routing and a production server built in;
* `output: "standalone"` gives a small Docker image;
* the same code deploys to Vercel if you ever want that.

### How a question streams live
```
browser ──POST /api/chats/{id}/ask──> Next.js proxy ──> FastAPI
                                                        │ agent runs in a worker thread
                                                        │ on_step(step) → queue.Queue
   timeline grows  <── event: step ◄────────────────────┘ each step sent as soon as it happens
   answer card     <── event: result (also saved to history.db)
```
* **Why SSE and not WebSockets:** the data flows one way, from server to browser. SSE is plain HTTP, so it passes through proxies and needs no extra protocol.
* **Why `compress: false` and `Cache-Control: no-transform`:** gzip and some proxies buffer a response until it ends. That would turn the live timeline into one late update.

### Accounts and saved history
| Decision | Why |
|---|---|
| Passwords hashed with **scrypt** and a random salt, compared with `hmac.compare_digest` | scrypt is slow and memory-hard, so stolen hashes are expensive to crack. The constant-time compare leaks nothing through timing. |
| A **random session token** in an **httpOnly, SameSite=Lax** cookie; the DB stores only its SHA-256 | JavaScript can't read the cookie, which stops token theft through XSS. A leaked `history.db` doesn't let anyone log in. |
| **Logout deletes the session row** | A revoked session dies instantly. With a stateless JWT you would have to wait for it to expire. |
| One message for a wrong email *and* a wrong password, plus a dummy hash for unknown emails | Nobody can find out which emails have accounts. |
| Login throttle: 8 failures per 15 minutes per email | Slows down password guessing. |
| Someone else's chat or dataset returns **404**, not 403 | Ids can't be probed. |
| The Next.js server proxies `/api` (same origin) | The cookie stays first-party: no CORS and no third-party cookies, and the backend can stay on a private network (in Docker only the frontend port is published). |
| `proxy.ts` sends visitors without a cookie to `/login` | Only for a smooth experience. The **backend checks the session on every call**, and that is the real security boundary. |

**"Show the user's previous chats, with a limit":** the sidebar loads the newest **20** chats (`T2S_CHATS_PAGE_SIZE`), and **Load more** fetches the next page with `GET /api/chats?limit=20&offset=20`. Paging uses `LIMIT n+1`: the backend asks for one extra row to know whether there is more, without a second `COUNT` query. Search runs on the server over chat titles **and** message text.

### Try it without an account (guest mode)
The landing page's **Get started** opens the app at once, with no sign-up wall. After the first answer, a popup offers to **save your chats** by creating an account.

| Decision | Why |
|---|---|
| A guest is a **real user row** (`is_guest = 1`, no usable password) with a normal session cookie | Every isolation check (owner filters, `warehouse_for`) works unchanged. There is no second "anonymous" code path to get wrong. |
| **Sign up** from guest mode upgrades the same user id in place | Nothing has to be copied, so nothing can be lost. The datasets and chats were already that user's. |
| **Log in** from guest mode moves the guest's datasets and chats to the account | Both sides may have the shared Demo, so the two are merged instead of duplicated. |
| A new session token after every sign-up or login | Prevents session fixation: a token issued before login never becomes a logged-in token. |
| "Exit guest mode" deletes the guest's data; guests whose session expired are purged | Nobody could ever reach that data again, so keeping it would only cost disk space. |
| Guests get a smaller question budget (`T2S_GUEST_QUESTIONS_PER_HOUR`, 20) and at most 20 new guest sessions per IP per hour | Anonymous use costs API quota. The limits protect it without a sign-up wall. |
| The popup is shown once per browser session (`sessionStorage`), and "Save my chats" in the sidebar opens it on demand | It asks at the moment there is something worth saving, and doesn't nag. |

### Tests and verification
* `test_api.py` drives the real FastAPI app with a scripted fake LLM. It covers:
  * signup, login and logout, and that logout revokes the session;
  * generic errors and that no plaintext password is stored;
  * the login throttle;
  * user isolation (404s);
  * upload guards (path traversal, file type, `sqlite_master`);
  * paging (25 chats → 20 + `has_more`, then 5);
  * the SSE stream, with a self-correction and persistence;
  * an off-topic decline;
  * guest mode: sign-up keeps the chats, login moves them (Demo merged), exit deletes them, expired guests are purged, the smaller budget.
* End to end in a real browser (Playwright):
  * sign up and add the demo;
  * a live question with the timeline growing, then a chart;
  * an off-topic question declined;
  * rename a dataset and preview a table;
  * log out, a wrong password, log back in, and the history is there;
  * "Load more" with 25 chats.
* `docker compose up --build`: both images build, and a question answered through the containers.

### Check your understanding
1. Why does the frontend proxy `/api` instead of the browser calling FastAPI on port 8000 directly?
2. The proxy redirect in `proxy.ts` can be bypassed with a fake cookie. Why is that harmless?
3. Why store `sha256(token)` and not the token itself? Why is a fast hash fine here when passwords need scrypt?
