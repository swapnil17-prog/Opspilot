# OpsPilot — guide for Claude and contributors

OpsPilot is a portfolio-grade agentic AI platform for small B2B sales teams. A user gives a task to a
team of AI agents; the agents plan, run tools, check their own work, and pause for human approval
before risky actions.

**Current status: Phase 6 complete, all planned phases done** (see `docs/PLAN.md`). Do not start
new work beyond the plan until the owner says so.

---

## 1. Product spec

### Hero workflow (the demo must do this end to end)
User types "Prepare me for a pitch to Acme Corp" (optionally attaching PDFs). The system:
1. Planner/supervisor breaks the task into steps.
2. **Researcher**: web search + scrape the company site and news → structured company profile.
3. **Inbox analyst**: reads Gmail (read-only) for threads mentioning the company → action items.
4. **Doc analyst**: RAG over uploaded PDFs (RFPs, pricing) to answer questions.
5. **Writer** drafts a business proposal; **Critic** scores it against a rubric and sends it back
   for revision (max 2 loops).
6. Before any email is sent, the run **pauses for human approval** (approve / edit / reject), then resumes.

### Tech stack
- Backend: Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy 2 (async) + Alembic
- Agents: LangGraph (supervisor pattern, `StateGraph`), LangChain tools, LangGraph Postgres
  checkpointer, `interrupt()` for human-in-the-loop
- LLMs: langchain-groq, langchain-google-genai, langchain-openai behind one model-router module
  (cheap/fast → Groq, long docs → Gemini, final writing → OpenAI; `backend/config/llm.toml`)
- PostgreSQL 16 + pgvector: users, tasks, runs, steps, approvals, usage/costs, long-term memory, checkpoints
- MongoDB: raw trace spans, scraped pages, parsed emails/docs
- Search: Tavily. Email: Gmail API, `gmail.readonly` only; sending is a separate gated tool.
- Frontend: React + Vite + TypeScript + Tailwind, TanStack Query, React Router, Recharts; live run
  updates via Server-Sent Events.
- Docker Compose for api, web, postgres, mongo. pytest + a fake LLM so tests never hit paid APIs.

### Cross-cutting features
- **Tracing**: custom LangChain callback handler logging every LLM and tool call as nested spans
  (run → step → span) with input, output, latency, error, tokens. Stored in MongoDB.
- **Cost tracking**: same callback writes tokens and USD cost (per-model price table in config) to
  Postgres. Per-task budget cap aborts the run cleanly when exceeded.
- **Memory**: short-term = graph state; long-term = per-user, per-company facts with embeddings in
  pgvector, recalled at run start, viewable/deletable in the UI.
- **Safety**: any tool with `requires_approval=True` triggers `interrupt()`. Read-only scopes by
  default. No secrets in code; `.env.example` documents every variable.

### Frontend pages
Overview (KPIs, recent tasks, activity, agent team), New task (prompt + templates + file upload), Live run (plan checklist + streaming agent activity),
Approvals inbox, Trace viewer (waterfall with tokens/cost per span), Usage dashboard (cost over time,
by agent, by model), Memory, Evals.

---

## 2. Architecture

```
 Browser (React/Vite, served by nginx)
    │  /api/*  (nginx proxies to api:8000)
    ▼
 FastAPI (app.main) ──► /api/health, /api/tasks, /api/documents, /api/runs/{id}/events (SSE),
    │                       /api/runs/{id}/trace, /api/usage/summary, /api/approvals[/{id}/
    │                       approve|edit|reject], /api/integrations/google (OAuth, status),
    │                       /api/memories[/companies|/{id}], /api/models (router config),
    │                       /api/runs/{id}/checkpoints|replay|compare, /api/evals/{suite,runs}
    │
    ├─ services/documents.py   upload → parse (pypdf) → chunk → embed → document_chunks (pgvector)
    ├─ services/task_runner.py runs the supervisor graph in the background; records steps;
    │                          turns graph updates into run events
    ├─ services/events.py      EventBus: append-only run_events table + in-process wake-ups
    ├─ services/approvals.py   DbApprovalGuard: gated tools claim a decided, single-use approval
    ├─ services/memory.py      MemoryStore: save (dedupe) / recall (pgvector top-k) per company
    ├─ services/decisions.py   decide an approval once, then resume (used by the API and evals)
    ├─ evals/                  EvalHarness: fixtures → real runs in a sandbox → checks + judge
    ├─ llm/router.py           ModelRouter: agent → role → "provider:model" from config/llm.toml
    ├─ integrations/           gmail.py (read-only reader, sender, FakeGmail), google_oauth.py
    ├─ observability/          tracing.py (RunTracer callback: spans, cost, budget),
    │                          costs.py (price table + Decimal cost math), spans.py (span store)
    │
    │   agents/supervisor (LangGraph StateGraph, Postgres checkpointer, thread_id = run id)
    │      planner ─► recall ─► supervisor ─┬─► researcher  (subgraph: plan_queries → …
    │                 ▲           │               scrape_site → write_profile → render_report)
    │                 │           ├─► inbox_analyst (subgraph: search_inbox → extract_actions)
    │                 │           ├─► doc_analyst (subgraph: draft_questions → retrieve → answer)
    │                 │           ├─► writer
    │                 │           ├─► critic      (re-opens writer+critic steps to ask for a revision)
    │                 │           ├─► emailer     (subgraph: draft_email → send_email ⏸ interrupt())
    │                 └───────────┴── every worker returns to the supervisor
    │                             └─► finalize ─► memorize ─► END
    │
    ├─ PostgreSQL 16 + pgvector: users, tasks, task_documents, runs (+ budget/cost/tokens),
    │      steps, run_events, usage_records, approvals, oauth_credentials (encrypted tokens),
    │      memories (fact + vector(768), HNSW cosine), tasks.model_overrides,
    │      eval_runs, eval_results, tasks.eval_fixture, runs.parent_run_id/replay_from,
    │      documents, document_chunks (vector(768), HNSW cosine)
    │      + LangGraph checkpoint tables
    └─ MongoDB (PyMongo async): scraped_pages, documents (parsed page text), spans (traces),
           emails (parsed Gmail threads)
```

Key design points:
- **Routing lives in graph state.** `SupervisorState.plan` is a checklist of steps
  (`id, title, worker, status, summary, attempts`). The supervisor node is the *only* router: it
  picks the first `pending` step, marks it `running`, appends a `RouteDecision` (`to`, `step_id`,
  `reason`) to `route_log`, sets `next_worker` and returns `Command(goto=worker)`. Workers update
  their own step and always return to the supervisor. The UI renders `plan` as the checklist.
- **Plans are LLM-proposed, then normalised** (`agents/supervisor/plan.py`): each worker at most
  once in canonical order; `doc_analyst` iff documents are attached; `critic` iff `writer`.
- **Critic loop**: the critic scores a 5-criterion rubric (1–5); the overall score and the
  accept/revise decision are computed in code (`CRITIC_PASS_SCORE`, default 4.0), never taken from
  the model. To revise, it sets the writer and critic steps back to `pending` and increments
  `revision_count`; after `MAX_REVISIONS` (default 2) it accepts the latest draft.
- **Failure isolation**: a worker that raises marks its step `failed` and the run continues;
  `finalize` fails the run only if no worker produced anything. `GraphBubbleUp` (interrupts) is
  always re-raised so Phase 4 approvals work.
- **RAG**: chunks are embedded with the configured provider (fixed 768 dims, `EMBEDDING_DIM`) and
  searched with pgvector cosine distance, restricted to the task's documents. Answers cite excerpt
  labels; labels the model invents are dropped. SQLite (tests) uses a pure-Python cosine fallback.
- **Live updates**: the runner streams `stream_mode=["tasks","updates","custom"]` with
  `subgraphs=True`. Nodes emit activity via `agents/events.py::emit` (LangGraph custom stream).
  Each update becomes a typed event (`run_status, plan, route, node, activity, research,
  doc_findings, draft, critique, result, error, end`) persisted in `run_events` with a per-run
  `seq`. `GET /api/runs/{id}/events` replays after `Last-Event-ID` (or `?after=`) then follows live;
  `end` is always published before the run status flips, so streams never hang.
- **Tracing** (`observability/tracing.py`): the runner passes one `RunTracer` (LangChain
  `AsyncCallbackHandler`) in `config["callbacks"]`; it reaches every subgraph, model and tool through
  LangGraph's config propagation. Spans: one `run` (the supervisor graph), a `step` per graph node
  (a chain whose `metadata.langgraph_node == name`, nested for subgraphs), an `llm` per model call
  and a `tool` per tool call. Plumbing chains (RunnableSequence, parsers, hidden channel writes, a
  subgraph's own root chain) get no span; their children are re-parented to the nearest recorded
  ancestor, so every `parent_id` points at a real span. Agent = top-level node name
  (planner/supervisor/finalize → `supervisor`), inherited by descendants. Spans go to Mongo
  `spans` (in-memory store when `MONGO_ENABLED=false`); a sink failure is logged, never raised.
  Doc-analyst retrieval is a real LangChain tool (`search_documents`) so it gets a span.
- **Cost**: `observability/costs.py` prices each LLM call from its reported token usage
  (`usage_metadata`, else `llm_output.token_usage`) and model name: exact match, then longest
  prefix (dated snapshots), `Decimal` rounded half-up to 8 dp. Each call writes a `usage_records`
  row and a `usage` SSE event with the running total; run totals land on `runs.cost_usd` /
  `prompt_tokens` / `completion_tokens`. Run cost == sum of LLM span costs (tested).
- **Budget**: `runs.budget_usd` = `TaskCreate.budget_usd` or `DEFAULT_BUDGET_USD`. After each LLM
  call, if the total is over budget the tracer raises `BudgetExceededError` (`raise_error=True`);
  any later model start also raises before calling. `_guarded` re-raises it (like `GraphBubbleUp`),
  so it ends the graph; the runner sets status `budget_exceeded`, keeps the partial plan/draft/
  research, marks unfinished plan steps `skipped`, and publishes `error` + `end`. The one call that
  crosses the line is always paid (we can't know a call's cost before it returns).
- **Human-in-the-loop** (`agents/approvals.py::run_gated_tool`): a tool tagged
  `requires_approval=True` is never called directly; the gate calls `interrupt(ApprovalRequest)`.
  The runner sees the pending interrupt after the stream ends (`aget_state().interrupts`), writes an
  `approvals` row and sets the run `awaiting_approval` in one commit, publishes `approval`, and
  returns: nothing is held in memory; the checkpoint (thread_id = run id) is in Postgres.
  `POST /api/approvals/{id}/approve|edit|reject` decides atomically (pending → decided and
  awaiting_approval → running are conditional updates; 409 otherwise), validates edits against the
  tool's argument schema (`tools/gmail.py::GATED_TOOL_ARGS`), then `runner.resume()` streams
  `Command(resume=ApprovalDecision)` from the checkpoint. The decision lands in state
  (`approvals`, `email`). Resuming re-runs the interrupted node from its top, so the LLM draft
  lives in an earlier node (`draft_email`) and the gate node has no side effects before
  `interrupt()`. Startup only fails `queued`/`running` runs; `awaiting_approval` runs wait.
  The tracer is seeded with the run's cost/tokens and a time offset, so budget, totals and the
  waterfall continue across the pause.
- **send_email refuses without an approval record** (`services/approvals.py::DbApprovalGuard`):
  the tool takes an injected `approval_id` (hidden from model tool schemas) and must `claim` it:
  the approval must exist, be for `send_email`, be `approved`/`edited`, match the exact final
  arguments (canonical JSON), and be unused; `executed_at` is set by an atomic conditional update
  (single use). The result (message id or error) is stored on the approval.
- **Gmail is split by privilege** (`integrations/`): two OAuth grants (`oauth_credentials.purpose`
  = `gmail_read` with only `gmail.readonly`, `gmail_send` with only `gmail.send`, requested only
  when the user enables sending; never `include_granted_scopes`). A read grant that comes back
  with extra scopes is refused. `GoogleGmailReader` issues GET requests only and refuses any token
  whose scopes are not exactly `{gmail.readonly}`. Tokens are Fernet-encrypted
  (`TOKEN_ENCRYPTION_KEY`), and OAuth `state` is a sealed, 10-minute token naming user + grant.
  `GMAIL_PROVIDER=fake` uses `FakeGmail` (canned threads, `.example` addresses, an outbox that
  never delivers). The emailer only proposes recipients found in the inbox contacts.
- **Dependency injection for agents.** Graph builders take models, tools and the retriever as
  arguments (`SupervisorDeps`), so tests pass `FakeChatModel`s and fakes. Tests never use the network.
- **Model router** (`app/llm/router.py`, config in `backend/config/llm.toml`): `[agents]` maps
  each agent to a role (`fast`, `long_context`, `writer`); `[roles]` lists `"provider:model"`
  candidates in order; `[prices]` is the price table. No model names or prices are in code.
  `LLM_PROVIDER=auto` considers every real provider, a provider name restricts to it, `fake`
  uses the `fake:*` candidates. The first candidate whose key is set wins; skipping one for a
  missing key is a *fallback* (`ResolvedModel.fallback/skipped`), reported in run state
  (`models`), the activity feed and the trace. A per-run override (`TaskCreate.model_overrides`,
  `{role: "provider:model"}`, stored on `tasks`) is tried first. Env overrides on top of the file:
  `LLM_ROLE_OVERRIDES`, `MODEL_PRICE_OVERRIDES`. The runner builds each agent's model with
  `router.for_agent(name)`; `GET /api/models` shows candidates, usability and the selection.
- **Model per step in traces**: the trace API fills `SpanOut.models` for every span with the
  models used in its subtree (LLM spans: their own), and `TraceOut.models` with the router
  decisions; the waterfall has a Model column (fallbacks flagged) and a "Models used" table.
- **Long-term memory** (`services/memory.py`, `agents/memory/`): `memories` rows are per user and
  per *company key* (normalised: lowercase, legal suffixes dropped, so "Acme Corp" = "ACME
  Corporation"). Graph: `planner → recall → supervisor` and `finalize → memorize → END`.
  `recall` embeds `company + prompt` and takes the top-k (`MEMORY_TOP_K`) by pgvector cosine
  distance into `state.memories` (bumps `recall_count`); the writer and critic get them as "what
  we already know", and `finalize` appends a "From earlier runs" section listing them.
  `memorize` asks the `memory` agent's model for durable facts (`ExtractedFacts`) from the
  research profile, inbox findings and document answers only (never the generated proposal),
  telling it what is already known; `save` skips duplicates (same normalised text, or cosine ≥
  `MEMORY_DEDUPE_SIMILARITY` to a stored fact). Both nodes are best effort: failures are
  activity, not run failures (interrupts and budget aborts still propagate). Deleting a memory
  (API / Memory page) removes it from all future recall.
- **Replay** (`TaskRunner.checkpoints` / `_seed_replay`, `api/routes/replays.py`): a replay point is
  any checkpoint where the supervisor is next and a plan step is pending ("Before writer (revision
  1)"), or the start. `POST /api/runs/{id}/replay` creates a new `Run` of the *same task* with
  `parent_run_id`, `replay_from` and `model_overrides` (null in the request = the parent's). The runner
  reads the parent's state at that checkpoint, replaces `models` with this run's routing, writes it
  to the new thread with `aupdate_state(as_node="recall")` and streams from there. The parent thread
  is only read. Approvals never carry over; replays don't save memories, and don't recall what their
  parent saved. `GET /api/tasks/{id}` shows the original run unless `?run_id=` names another.
- **Compare** (`GET /api/runs/{a}/compare?with={b}`, same task only): if one run is a replay of the
  other from a checkpoint, both sides count only `usage_records` after it (`since`); time is the sum
  of LLM latencies, so waiting for approval doesn't distort it.
- **Evals** (`app/evals/` code, `backend/evals/` data): a fixture (TOML) holds the prompt, its web
  pages, documents, inbox and memories, the expected properties and the points for the judge.
  `tasks.eval_fixture` makes `default_deps_factory` use `evals/sandbox.py` in place of search,
  fetch, Gmail and memory, for replays of eval runs too; everything else is the production path.
  The harness plays the reviewer through `services/decisions.py`. Passed = every code check
  (`checks.py`) and the judge (`judge.py`: weighted score ≥ `pass_score`, no criterion below its
  `minimum`, both computed in code). A judge failure is `error`, never a pass. Results are stored
  one by one; headline numbers (`report.py`) only when the suite completes.
- **One place picks models**: `app/llm/router.py::ModelRouter` (`get_chat_model(role)` in
  `llm/models.py` is a thin wrapper).

## 3. Folder structure

```
OpsPilot/
├── CLAUDE.md               this file (keep it updated)
├── README.md
├── docker-compose.yml      api, web, postgres (pgvector/pg16), mongo
├── .env.example            every env var, no secrets
├── docs/PLAN.md            phases + acceptance criteria
├── backend/config/llm.toml model routing (agents → roles → candidates) and prices
├── backend/evals/          fixtures/*.toml (20 tasks by category), rubric.toml
├── backend/
│   ├── pyproject.toml      uv project (deps, ruff, pytest config)
│   ├── Dockerfile          python:3.12-slim + uv
│   ├── alembic.ini, alembic/   async migrations
│   ├── app/
│   │   ├── main.py         FastAPI app factory + lifespan
│   │   ├── core/config.py  pydantic-settings Settings
│   │   ├── db/             base.py, session.py, models.py
│   │   ├── mongo.py        Mongo client helpers
│   │   ├── integrations/   gmail.py (reader/sender/fake, parsing), google_oauth.py (grants, tokens)
│   │   ├── core/crypto.py  TokenCipher (Fernet) for tokens at rest and OAuth state
│   │   ├── observability/  tracing.py (RunTracer), costs.py (prices, cost math), spans.py (stores)
│   │   ├── api/            deps.py, routes/{health,tasks,documents,runs,usage,approvals,
│   │   │                   integrations}.py
│   │   ├── schemas/        Pydantic request/response models
│   │   ├── services/       task_runner.py (run, pause, resume), events.py (EventBus),
│   │   │                   documents.py (ingest + search), approvals.py (DbApprovalGuard)
│   │   ├── agents/         checkpointer.py, events.py (emit), approvals.py (run_gated_tool)
│   │   │   ├── supervisor/ graph, state, plan (normalise/update), schemas, prompts
│   │   │   ├── researcher/ graph, state, schemas, prompts, report, summaries
│   │   │   ├── doc_analyst/ graph, schemas
│   │   │   ├── inbox_analyst/ graph, schemas, prompts
│   │   │   ├── emailer/    graph (draft_email → gated send_email), schemas, prompts
│   │   │   └── memory/     nodes (recall, memorize), schemas, prompts
│   │   ├── evals/          __main__.py (CLI), harness, sandbox, checks, judge, report, suite, schemas
│   │   ├── llm/            router.py (ModelRouter), models.py, embeddings.py, fake.py, demo.py
│   │   │                   (fake script)
│   │   └── tools/          base.py (tag_tool), search.py (Tavily), scrape.py (httpx + bs4),
│   │                       gmail.py (search_gmail read-only, send_email gated)
│   └── tests/              helpers.py (fakes, make_pdf), test_* per area, test_pgvector (Docker)
└── frontend/
    ├── Dockerfile, nginx.conf
    ├── vite.config.ts      dev proxy /api → localhost:8000
    └── src/
        ├── index.css       dark theme: named color tokens, `card` / `btn-primary` / `brand-text` utilities
        ├── App.tsx         shell (sidebar, top bar, mobile menu) and routes
        ├── api/            client.ts, tasks.ts (queries), events.ts (useRunEvents SSE hook),
        │                   observability.ts (useTrace, useUsageSummary, formatters), types.ts
        ├── pages/          OverviewPage (`/`: KPIs, recent tasks, activity, agent team), NewTaskPage (`/new`) (prompt, templates, upload, budget), TaskPage (live run,
        │                   inline approval, Inbox tab), TracePage, UsagePage (lazy-loaded),
        │                   ApprovalsPage (inbox), SettingsPage (Gmail read / send grants),
        │                   MemoryPage (browse by company, search, delete), EvalsPage (trends, results,
        │                   compare suite runs), ComparePage (two runs side by side); all but New task lazy
        └── components/     RunPipeline (agent chain with live status), RunStats, ResultActions, AgentIcon,
                            KpiCard, PageHeader, TaskList, chartTheme.ts, PlanChecklist, ActivityFeed, ApprovalCard, EmailOutcomeView,
                            MemoryRunView, ModelPicker (per-run model override),
                            ReplayPanel (runs of a task, start a replay),
                            TraceWaterfall, BudgetMeter, labels.ts
                            (agent names + validated chart colors), ...
```

## 4. Commands

All backend commands run from `backend/`; frontend commands from `frontend/`.

| What | Command |
|---|---|
| Start everything | `docker compose up --build` (from repo root) → web http://localhost:5173, api http://localhost:8000/docs |
| Stop | `docker compose down` (add `-v` to wipe DB volumes) |
| Backend deps | `uv sync` |
| Backend tests | `uv run pytest` |
| Backend lint/format | `uv run ruff check .` / `uv run ruff format .` |
| Backend dev server | `uv run uvicorn app.main:app --reload` (needs postgres+mongo: `docker compose up postgres mongo`; see Windows note) |
| Rebuild just the api | `docker compose up -d --build api` |
| Check models vs migrations | `docker compose exec api alembic check` |
| Postgres-backed tests | `docker compose run --rm -e TEST_POSTGRES_URL=postgresql+psycopg://opspilot:opspilot@postgres:5432/opspilot api uv run pytest` (runs the whole suite + `test_pgvector.py`; rebuild the api image first) |
| Tests in Docker without rebuilding | `docker compose run --rm -v ./backend/app:/app/app -v ./backend/tests:/app/tests -v ./backend/config:/app/config -v ./backend/evals:/app/evals -v ./backend/alembic:/app/alembic api uv run pytest` (from repo root; use when Windows blocks the native venv, see note) |
| Run the evals | `docker compose exec api python -m app.evals` (`--list`, `--category`, `--model role=provider:model`, `--label`, `--min-success-rate`) |
| Watch a run's events | `curl -N localhost:5173/api/runs/<run_id>/events` |
| New migration | `uv run alembic revision --autogenerate -m "msg"` then `uv run alembic upgrade head` |
| Frontend deps | `npm install` |
| Frontend dev | `npm run dev` |
| Frontend lint/typecheck | `npm run lint` / `npm run typecheck` |
| Frontend build | `npm run build` |

**Windows note:** on machines with Smart App Control / WDAC enabled, Windows blocks some native
binaries: psycopg's libpq DLL (so the backend cannot reach Postgres when run natively) and
oxlint's `.node` binding (so `npm run lint` fails locally). Both work in Docker, and the web image
build runs `npm run lint`. `ruff`, `npm run typecheck` and `npm run build` work natively. Since Phase 5
the policy also blocks the backend venv's launchers and some native DLLs, so run pytest in Docker
(see "Tests in Docker without rebuilding").

Running without API keys: set `LLM_PROVIDER=fake`, `SEARCH_PROVIDER=fake`,
`EMBEDDING_PROVIDER=fake` and `GMAIL_PROVIDER=fake` in `.env` for a full demo run with canned data (this is also what tests
use). The fake script (`app/llm/demo.py`) makes the Critic request exactly one revision.

## 5. Coding conventions

- Python 3.12, full type hints, Pydantic v2 models for every API payload and every LLM structured
  output. `ruff` for lint + format (line length 100). No bare `except:`; log and re-raise or record.
- Async everywhere on the request path (SQLAlchemy `AsyncSession`, async Mongo, `httpx.AsyncClient`).
- Settings only through `app.core.config.get_settings()`; never read `os.environ` elsewhere.
  Never commit secrets; add every new variable to `.env.example`.
- Agents: one package per agent under `app/agents/`. Graph builders are pure functions taking their
  dependencies (`llm`, tools) so they are testable. Prompts live in `prompts.py`, structured output
  schemas in `schemas.py`.
- Any tool that has side effects outside OpsPilot must be marked `requires_approval=True` (Phase 4
  enforces this via `interrupt()`).
- DB schema changes only via Alembic migrations; models in `app/db/models.py`. Use portable SQLAlchemy
  types (`Uuid`, `JSON`) unless a feature needs Postgres-only types (pgvector).
- Tests: pytest + pytest-asyncio, `FakeChatModel`, fake tools, SQLite (aiosqlite) for unit tests.
  Tests must never call paid APIs or the network.
- Frontend: TypeScript strict, functional components, TanStack Query for all server state, API
  calls only via `src/api/`. Tailwind for styling; no CSS frameworks beyond it. Use the theme's color
  names (`text-ink`, `bg-surface`, `border-line`, …), not raw greys; icons come from `lucide-react`.

## 6. Decisions and deviations from the spec (keep this list current)

1. **PyMongo async (`AsyncMongoClient`) instead of motor.** Motor is deprecated (end of life May 2026);
   PyMongo's native async API is its official replacement with the same feature set.
2. **psycopg 3 as the single Postgres driver** for both SQLAlchemy (`postgresql+psycopg`) and the
   LangGraph checkpointer (which requires psycopg), instead of adding asyncpg as well.
3. **Researcher is a fixed pipeline graph**, not a free-form ReAct loop: plan queries → search →
   scrape → structured profile → markdown. Deterministic, cheap, and easy to test with a fake LLM.
   Phase 2's supervisor decides *which* workers run; each worker stays a small, testable graph.
4. **No auth yet.** A single demo user (`demo@opspilot.local`) is created on startup and owns all tasks.
   Real auth is not in the phase list; add it when the owner asks.
5. **Background execution via `asyncio` tasks inside the API process** (Phase 1). Fine for a demo;
   a worker queue can come later if needed. Runs left `running` after a restart are marked `failed`
   on startup.
6. **Unit tests use SQLite** (aiosqlite) so they run without Docker. Postgres-only features (pgvector,
   checkpointer) are exercised by the Docker smoke test; Phase 5 adds Postgres-backed tests for pgvector.
7. **`fake` providers** (`LLM_PROVIDER=fake`, `SEARCH_PROVIDER=fake`) so the whole app can be demoed
   and smoke-tested without any API keys.
8. All API routes live under `/api` so the web container can proxy one prefix.
9. **Live updates use SSE** (Phase 2). The task query keeps a slow 3 s poll only while a run is
   active, as a fallback if the stream drops; nginx proxies `/api` unbuffered.
10. **Frontend lint is oxlint** (the current Vite template default) rather than ESLint: the template
    ships TypeScript 7 (native compiler, no JS API), which typescript-eslint cannot use yet.
11. Alembic ignores tables whose names start with `checkpoint` (owned by LangGraph's checkpointer),
    so autogenerate never tries to drop them.
12. Researcher tools are LangChain tools tagged with `metadata.requires_approval` via
    `app/tools/base.py::tag_tool`; the scraper refuses private/loopback addresses (SSRF guard).
13. **Writer and Critic are single nodes, not subgraphs.** Each is one LLM call; the loop between
    them is supervisor routing, so it stays visible in `plan`/`route_log`. Researcher and Doc analyst
    are real subgraphs (multi-node).
14. **Run events in Postgres (`run_events`) + in-process notify**, rather than Redis or
    LISTEN/NOTIFY: replay-on-reconnect for free, no extra service. Streams also poll every 2 s, so
    it stays correct with several API processes, just with up to 2 s latency across processes.
15. **SSE via FastAPI's built-in `EventSourceResponse`** (includes keepalive pings) instead of
    sse-starlette. The frontend uses the browser's `EventSource`, which resends `Last-Event-ID`.
16. **Embeddings: Gemini `gemini-embedding-001` at 768 dims by default** (`EMBEDDING_PROVIDER`;
    OpenAI `text-embedding-3-small` at 768 also supported). Groq has no embeddings API.
    Changing `EMBEDDING_DIM` requires a migration and re-embedding.
17. **Uploads are ingested synchronously** in `POST /api/documents` (PDF, .txt, .md; 20 MB / 300
    pages; no OCR), and referenced from `POST /api/tasks` via `document_ids`. Fine for RFP-sized
    files; a background job is the next step if large uploads matter.
18. **No numpy**: the SQLite retrieval fallback uses pure-Python cosine, avoiding another native
    DLL that Windows Application Control could block.
19. **One `RunTracer` callback for spans, cost and budget** (the spec's "OpsPilotCallbackHandler"),
    instead of separate handlers: one place sees each LLM call's tokens, so span cost, usage rows
    and the budget check can never disagree.
20. **Model prices are a table in `config/llm.toml`** (`[prices]`, USD per 1M tokens, from public
    pricing pages at the time of writing). They change, so **verify them** and
    override or add models via `MODEL_PRICE_OVERRIDES` (JSON). Unknown models are recorded at $0 with
    `priced=false`, logged, and flagged on the Usage page, rather than failing the run.
21. **Embedding calls are not costed or budgeted** (they run at upload time and per retrieval
    query, are very cheap, and don't go through the chat-model callbacks). Only chat-model calls
    count toward the budget.
22. **Budget is checked after each call, not estimated before it**: the call that crosses the
    budget completes and is billed, so a run can overshoot by at most one call's cost.
23. **Traces in MongoDB, money in Postgres.** Spans (large, schemaless payloads truncated to
    `TRACE_PAYLOAD_CHARS`) go to Mongo; `usage_records` and run totals (exact `Numeric(14,8)`)
    stay in Postgres so the dashboard aggregates with SQL. The trace API shows both the Postgres run
    total and the span sum.
24. **The fake LLM estimates tokens** (~4 characters per token) so demo runs show realistic costs;
    the `fake-*` models have prices in `config/llm.toml`.
25. **The email step is the gated action in the hero flow.** An `emailer` worker drafts a follow-up
    email after the Critic and sends it through the approval gate. It runs only when the task asks
    for an email/follow-up (planner decision) and there is a draft; recipients come only from
    inbox contacts (or the reviewer's edit). Approving with no recipient is a 422: edit first.
26. **Gmail via plain REST (httpx)** instead of google-api-python-client: three endpoints
    (threads.list/get, messages.send) plus OAuth; no extra SDK, easy to mock with MockTransport.
27. **Separate read and send OAuth grants**, each with one scope, instead of one grant with
    incremental scopes: the read token physically cannot send. Sending is opt-in in Settings.
28. **Approve / edit / reject are three endpoints** (`POST /api/approvals/{id}/approve|edit|reject`)
    rather than one with an action field; `edit` takes `args` (only the tool's own fields).
29. **Restart tests use a durable checkpointer**: `CHECKPOINTER=sqlite` (dev dependency
    `langgraph-checkpoint-sqlite`) natively, and the real Postgres checkpointer when
    `TEST_POSTGRES_URL` is set (Docker command). The app itself always uses Postgres.
30. **Rejecting doesn't fail the run**: the run completes (`succeeded`) with
    `email.status = "rejected"`; a send error after approval marks the emailer step `failed` but
    keeps the proposal (failure isolation)
31. **Runs decided but not yet resumed when the API dies are marked failed on restart** (same rule
    as any running run); runs still awaiting a decision are untouched.
32. **Routing and prices in one TOML file** (`backend/config/llm.toml`, read with stdlib
    `tomllib`) instead of env vars per model: roles hold ordered candidate lists, which a flat env
    var can't express well. Env JSON overrides remain for deployments. `GROQ_MODEL`,
    `GOOGLE_MODEL`, `OPENAI_MODEL` and `LLM_TEMPERATURE` were removed (now in the file).
33. **`LLM_PROVIDER` default is now `auto`** (router). Excluding a provider via `LLM_PROVIDER` is
    deliberate, so it is not reported as a fallback; only a missing key is. An explicit per-run
    override that can't be used is always reported.
34. **Fake models are named per role** (`fake-fast`, `fake-long-context`, `fake-writer`, priced in
    the config) so demo traces show routing like a real setup.
35. **Memory is two graph nodes, not a worker in the plan.** Recall and extraction always run
    (when a company is known) and aren't something the planner should choose; they report as
    agent `memory` in activity, traces and usage. Recalled facts are appended to the deliverable
    ("From earlier runs") so the user can see and check what was reused.
36. **Facts come only from evidence** (research profile, inbox findings, document answers), never
    from the generated proposal, so the model's own writing can't become "fact".
37. **Memory search on the Memory page is text search** (ILIKE on every word); semantic search
    is used for recall, where relevance to the task matters.
38. **Memory dedupe is per company, at write time**: normalised text match (legal suffixes
    ignored) or cosine ≥ 0.92. Embedding providers differ, so tune `MEMORY_DEDUPE_SIMILARITY`.
39. **Windows Application Control started blocking the backend venv's launchers and native DLLs**
    during Phase 5 (`uv run pytest` fails natively). All Phase 5 tests ran in Docker; `ruff` and
    the frontend tools still run natively.
40. **Eval data is in `backend/evals/`, not a repo-root `evals/`**: the api image is built from
    `backend/`, so this puts the fixtures in the container without a second build context.
41. **Evals are hermetic**: every fixture carries its own (fictional) sources, instead of using the
    live web. Results are comparable over time and nothing can leave the machine, but evals don't
    measure search quality. Addresses in fixtures must be `.example` (validated).
42. **A replay is a new run of the same task, with the state copied to a new thread**, rather than a
    fork inside the parent's thread. Run id = thread id stays true, and the original can't change.
43. **Replay points are supervisor decisions only.** Checkpoints inside a worker aren't offered:
    they mean little to a user, and the supervisor boundary has complete state. Points after the last
    worker are left out because nothing would be redone.
44. **Eval tasks belong to the demo user but are hidden** from the task list and approvals inbox
    (`eval_fixture IS NOT NULL`), so their runs and traces open normally. Their cost, including the
    judge's (agent `judge`), does show on the Usage page, because it is real spend. The judge's
    calls aren't part of the graded run's cost or trace.
45. **The judge ignores model overrides** and uses the `judge` agent's role from the config, so runs
    with different models get the same grader. Give it a model that doesn't write the proposals.
46. **Success rate counts ungraded tasks as failures** and p50/p95 use linear interpolation. With 20
    tasks p95 is close to the slowest one or two; treat it as a hint.
47. **One API-started eval run at a time** (409 otherwise). Restarting the API marks API-started
    eval runs as failed; it also fails the task a CLI eval has in progress (decision 5).
48. **Fake models are extractive for unknown sources** (and there is a word-overlap fake judge), so
    evals work without keys. They repeat what they read, including planted instructions, so some
    fixtures are expected to fail in demo mode. The score says nothing about real models.
49. **UI follows the owner's "AgentFlow" design brief** (dark navy, purple and cyan accents, sidebar), with
    the OpsPilot name and features kept. Its Agent Creation Studio and drag-and-drop Workflow Builder
    are left out: the agent graph is fixed in code, so they would be screens that do nothing. The
    run page shows the real graph as a read-only pipeline instead. No mock data anywhere.
50. **One dark theme, no light mode.** Chart colors were re-picked for the dark card surface and checked
    with the palette validator. CSS transitions are used instead of Framer Motion, and plain markup
    instead of React Flow, because the pipeline is a simple chain. Inter is self-hosted.
