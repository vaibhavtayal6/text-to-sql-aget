# Text-to-SQL Analyst Agent — built checkpoint by checkpoint

Ask *"which cohort had the best retention last quarter?"* → the agent finds the
relevant tables, writes SQL, runs it **read-only** in a sandbox, fixes its own
mistakes, and refuses queries that could take the database down. It works on the
built-in demo data **or on your own financial dataset** (CSV / Excel / Parquet).

```
text-to-sql/              flat on purpose: one file = one responsibility
├── .env.example          copy to .env, paste GEMINI_API_KEY     (CP2)
├── config.py             all settings in one place             (CP1+)
├── database.py           load data, read-only connections      (CP1)
├── guard.py              SQL sandbox + cost guards             (CP2)
├── schema.py             schema-aware retrieval                (CP3)
├── tools.py              tools the LLM can call                (CP4)
├── llm.py                Gemini adapter (the only vendor code) (CP4)
├── agent.py              the agent loop + stop conditions      (CP5)
├── main.py               command-line interface                (CP6)
├── app.py                web UI: upload Excel, ask, see SQL    (CP6)
└── test_*.py             one test file per module (offline)
```

### Quick start
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env            # paste GEMINI_API_KEY
python config.py                # verify the key + models
pytest -q                       # 48 offline tests
streamlit run app.py            # web UI -> http://localhost:8501
python main.py --trace "which cohort had the best retention last quarter?"
```

| CP | You build | Skill you gain |
|----|-----------|----------------|
| **1** | Data layer: demo warehouse, ingest your financial files, read-only connections | Data prep for LLMs, the first safety layer |
| 2 | `guard.py`: one-statement SELECT-only validator (AST, not regex), row limits, timeouts, cost estimate | SQL sandboxing, query cost guards |
| 3 | `schema.py`: pick only the relevant tables/columns for a question | Schema-aware retrieval |
| 4 | `tools.py` + `llm.py`: `list_tables`, `describe_table`, `run_sql` as Gemini tools | Tool calling |
| 5 | `agent.py`: the loop, the stop conditions, self-correction from errors | Agentic loops |
| 6 | `main.py` + `app.py`: CLI and web UI with Excel upload, verified on demo and financial data | Shipping an agent |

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

### Web UI: `streamlit run app.py`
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
* Evaluation: build a set of 20–50 question/expected-SQL pairs on your own data and run it on every prompt or model change. That's the next step from demo to production.

### Check your understanding
1. Why is `automatic_function_calling` disabled even though it would save code?
2. Two of the live fixes didn't touch the prompt at all. Which, and why were they better than prompt changes?
3. Why does the UI show the table from `AgentResult.result` rather than parsing numbers out of the answer text?
4. Draw the loop for "delete overdue invoices": which layer stops it, and what does the user see?
