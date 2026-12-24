# OpsPilot — build plan

Each phase ends with working, tested software. A phase is done only when every acceptance criterion
is checked. Work on one phase at a time; the next starts only when the owner approves.

---

## Phase 1 — Scaffold, data model, single-agent Researcher  ✅ (done)

**Scope**
- Monorepo: `backend/` (uv, FastAPI), `frontend/` (Vite React TS), `docs/`, `CLAUDE.md`, `.env.example`.
- Docker Compose: `api`, `web`, `postgres` (pgvector/pg16), `mongo`, with health checks.
- FastAPI health check reporting Postgres and Mongo connectivity.
- SQLAlchemy 2 async models `users`, `tasks`, `runs`, `steps` + first Alembic migration (also enables
  the `vector` extension). Migrations run automatically when the api container starts.
- LangGraph Researcher: plan search queries → Tavily search → scrape company site → structured
  `CompanyProfile` (Pydantic) → markdown report. Postgres checkpointer, run id = thread id.
- `POST /api/tasks` (202, runs in background), `GET /api/tasks`, `GET /api/tasks/{id}` with run status,
  steps and the markdown report. Scraped pages stored in MongoDB.
- React page: submit a task (with prompt templates), list recent tasks, view status + steps + rendered report.

**Acceptance criteria**
- [x] `docker compose up --build` starts all four services; they report healthy.
- [x] `GET /api/health` returns `{"status":"ok"}` with `postgres: ok` and `mongo: ok`.
- [x] Alembic `upgrade head` creates the tables on a fresh database.
- [x] Submitting "Prepare me for a pitch to Acme Corp" in the UI produces a run that moves
      `queued → running → succeeded` and shows a markdown company report with sources.
- [x] Each graph node is recorded as a `steps` row and shown in the UI.
- [x] `uv run pytest` passes with no network access, using the fake LLM and fake tools.
- [x] `ruff check`, `npm run lint`, `npm run typecheck` and `npm run build` pass.
- [x] Works with no API keys using `LLM_PROVIDER=fake` / `SEARCH_PROVIDER=fake`; with real keys uses
      Groq + Tavily.

## Phase 2 — Supervisor + workers, SSE live run  ✅ (done)

**Scope**
- Supervisor (planner) graph that turns the prompt into a plan (list of steps with assigned workers)
  and routes between workers via `Command`/conditional edges.
- Workers as subgraphs: Researcher (from Phase 1), Doc analyst (PDF upload → chunk → embed into
  pgvector → retrieval QA), Writer (proposal draft), Critic (rubric scoring JSON; send back to Writer,
  max 2 revisions).
- File upload endpoint; parsed docs stored in Mongo, chunks + embeddings in Postgres.
- Event bus per run; `GET /api/runs/{id}/events` streams SSE (plan, step started/finished, agent
  messages, final output). Reconnect replays past events.
- Live run page: plan checklist with live status + streaming activity feed + final proposal.

**Acceptance criteria**
- [x] Hero prompt with an attached PDF yields a plan, research, doc answers citing PDF chunks, a draft,
      at least one critic score, and a final proposal.
- [x] Critic loop stops at score ≥ threshold or after 2 revisions (tested with the fake LLM).
- [x] Live run page updates without refresh; reconnecting mid-run shows the full history.
- [x] Tests cover supervisor routing, RAG retrieval, critic loop limit, and SSE endpoint.
- [x] Supervisor routing is visible in graph state (`plan`, `next_worker`, `route_log`) and the UI
      renders the plan as a checklist.

## Phase 3 — Tracing, cost tracking, budgets ✅

**Scope**
- `OpsPilotCallbackHandler` (LangChain `AsyncCallbackHandler`): span per LLM/tool/chain call with
  parent/child ids (run → step → span), input, output, latency, error, token usage → MongoDB `spans`.
- Same handler writes `usage` rows (model, prompt/completion tokens, USD cost from a per-model price
  table in config) to Postgres.
- Per-task budget (default in config, overridable per task); exceeding it aborts the run with status
  `budget_exceeded` and a clear message.
- Trace viewer (waterfall timeline, span details, tokens and cost per span) and Usage dashboard
  (Recharts: cost over time, by agent, by model).

**Acceptance criteria**
- [x] Every LLM and tool call in a run appears as a correctly nested span with latency and tokens.
- [x] Sum of span costs equals the run's recorded cost.
- [x] A run with a tiny budget stops cleanly with `budget_exceeded`; no further LLM calls are made.
- [x] Trace viewer and Usage dashboard render real data.
- [x] Unit tests for cost computation, span nesting and budget abort.

## Phase 4 — Gmail inbox analyst, approvals (human-in-the-loop) ✅

**Scope**
- Google OAuth flow with `gmail.readonly`; tokens stored encrypted. Inbox analyst searches threads
  mentioning the company and extracts action items (parsed emails in Mongo).
- `send_email` tool marked `requires_approval=True`, using a separate `gmail.send` grant requested only
  when the user enables sending.
- Generic approval gate: any `requires_approval` tool call → `interrupt()` → `approvals` row →
  run status `awaiting_approval`. `POST /api/approvals/{id}` with approve / edit / reject resumes via
  `Command(resume=...)` from the Postgres checkpoint.
- Approvals inbox UI (list pending, preview, edit draft, decide).

**Acceptance criteria**
- [x] No email can be sent without an approval record; tested with a fake Gmail client.
- [x] Approve sends, edit sends the edited text, reject skips sending and the run completes.
- [x] A run paused for approval survives an API restart and resumes correctly.
- [x] Gmail read uses only the readonly scope.

## Phase 5 — Long-term memory, model router ✅

**Scope**
- `memories` table (user, company, fact, embedding vector, source run). Facts extracted at run end;
  top-k relevant facts recalled into state at run start.
- Model router: role → provider/model mapping in config (fast → Groq, long_context → Gemini,
  writer → OpenAI), fallbacks when a provider key is missing, per-run override.
- Memory page: browse by company, search, delete.

**Acceptance criteria**
- [x] A second run about the same company shows recalled facts in its plan/report.
- [x] Deleting a memory removes it from future recall.
- [x] Router picks models per config and falls back when a key is missing (unit tested).
- [x] pgvector similarity search tested against a real Postgres.

## Phase 6 — Evals, replay, polish ✅

**Scope**
- Eval suite: ~20 fixed tasks with expected properties; LLM judge scores success; records cost and
  latency. CLI (`uv run python -m app.evals`) and API to launch; results stored in Postgres.
- Evals page: per-run table, success rate, cost and latency charts, compare runs.
- Replay: re-run from any checkpoint of a past run with a different model.
- README with architecture diagram and a demo GIF placeholder; final cleanup.

**Acceptance criteria**
- [x] Eval suite runs end to end and reports success rate, average cost, p50/p95 latency.
- [x] Replay from a checkpoint with a different model produces a new run linked to the original.
- [x] README lets a newcomer run the demo in under 10 minutes.
