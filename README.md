# OpsPilot

**A team of AI agents that prepares sales pitches, shows its work, and asks before it acts.**

Type "Prepare me for a pitch to Acme Corp", attach their RFP, and OpsPilot researches the company,
reads your inbox for open requests, pulls requirements out of the documents, writes a proposal,
reviews it, and drafts the follow-up email. It sends nothing until you approve it.

<!-- Record the demo (see "Recording the demo" below), save it as docs/images/demo.gif, and replace
     the line below with: ![OpsPilot demo](docs/images/demo.gif) -->
> 🎬 **Demo GIF goes here** (`docs/images/demo.gif`)

## The problem

In a small B2B sales team, the person who sells also does the research. Before each pitch they
search the web, dig through email threads, read a 40-page RFP and write a proposal, often in the
evening before the meeting. A chatbot helps with single steps, but three things keep teams from
handing over the whole job:

- **Trust.** Where did this number come from? What did the agent actually do?
- **Control.** An agent that can send email can send the wrong email.
- **Cost and quality.** What does a run cost, and did last week's prompt change make it worse?

OpsPilot is a working answer to those questions, not only to "can an LLM write a proposal".

## Features

| | |
|---|---|
| **Agent team** | A supervisor plans the task and routes it to a researcher, inbox analyst, doc analyst, writer, critic and emailer. The plan is live graph state, shown as a checklist. |
| **Self-review** | The critic scores each draft on a rubric and sends it back, at most twice. The accept decision is computed in code. |
| **Answers with sources** | Uploaded files are searched with pgvector. Answers cite file and page, and invented citations are dropped. |
| **Human approval** | Sending email pauses the run. Approve, edit or reject; the run continues from its checkpoint, even after a server restart. |
| **Tracing** | Every LLM and tool call is a nested span with input, output, model, tokens and cost, shown as a waterfall. |
| **Budgets** | Each run has a spending cap and stops cleanly when it reaches it. |
| **Model routing** | A config file picks a model per agent, with fallbacks. Override it for a single run. |
| **Memory** | Durable facts about each company are saved with embeddings and recalled next time. View and delete them in the UI. |
| **Replay** | Branch a finished run from any routing step with a different model and compare the two side by side. |
| **Evals** | 20 fixed tasks with code checks and an LLM judge. Success rate, cost and p50/p95 latency are stored and charted. |

## Architecture

```mermaid
flowchart LR
    UI["React app<br/>(nginx)"] -->|"REST + live events (SSE)"| API["FastAPI"]
    API --> Runner["Task runner"]
    CLI["Eval CLI"] --> Harness["Eval harness<br/>checks + LLM judge"]
    API --> Harness
    Harness --> Runner

    subgraph Graph["LangGraph supervisor graph"]
        direction TB
        Planner --> Recall["Recall memory"] --> Supervisor{"Supervisor<br/>(only router)"}
        Supervisor <--> Researcher
        Supervisor <--> Inbox["Inbox analyst"]
        Supervisor <--> Docs["Doc analyst"]
        Supervisor <--> Writer
        Supervisor <--> Critic
        Supervisor <--> Emailer
        Emailer -.->|"interrupt()"| Human(["Human approval"])
        Supervisor --> Finalize --> Memorize["Save memory"]
    end

    Runner --> Graph
    Graph --> Router["Model router"] --> LLMs["Groq · Gemini · OpenAI"]
    Researcher --> Web["Tavily + web pages"]
    Inbox --> Gmail["Gmail (read-only)"]
    Emailer --> Send["Gmail send<br/>(separate grant)"]

    Graph --> PG[("PostgreSQL + pgvector<br/>runs, checkpoints, approvals,<br/>costs, memory, evals")]
    Graph --> Mongo[("MongoDB<br/>trace spans, pages, emails")]
```

**One run:** the planner proposes steps and code normalises them. The supervisor takes the first
pending step, hands it to a worker, and gets control back each time. The critic can reopen the
writer's step. After every node the state is checkpointed in Postgres, which is what makes both
approvals that survive restarts and replays possible.

## Run it

You need [Docker](https://docs.docker.com/get-docker/) with Compose. No API keys are needed for the
demo.

### 1. Demo mode: no keys, no cost

```bash
cp .env.example .env
```

In `.env`, set these four values:

```ini
LLM_PROVIDER=fake
SEARCH_PROVIDER=fake
EMBEDDING_PROVIDER=fake
GMAIL_PROVIDER=fake
```

Then start it. The first build downloads images and packages; later starts take seconds.

```bash
docker compose up --build
```

Open <http://localhost:5173> and try this:

1. Press **New task**, enter **"Prepare me for a pitch to Acme Corp and send a follow-up email"**, attach any text PDF
   if you like, and press run. Watch the plan and the critic's revision.
2. The run pauses. Edit the email, then approve it. (The demo mailbox never delivers anything.)
3. Open **View trace** for the waterfall and cost of each call.
4. Press **Replay this run**, start before the writer, choose another model, then **Compare**.
5. Open **Evals** and run the suite.

In demo mode the models are scripted stand-ins. Everything around them (graph, database, approvals,
tracing, costs) is real, but the text and the eval scores say nothing about quality.

### 2. With real models

Set the providers back to the values in `.env.example` and fill in the keys you have:

| Variable | Needed for | Get it from |
|---|---|---|
| `GROQ_API_KEY` | planning, research, critic | console.groq.com |
| `GOOGLE_API_KEY` | long documents, embeddings, eval judge | aistudio.google.com |
| `OPENAI_API_KEY` | final writing (falls back to Gemini, then Groq) | platform.openai.com |
| `TAVILY_API_KEY` | web search | tavily.com |

Gmail is optional: set `GMAIL_PROVIDER=disabled` to skip it, or follow the Gmail section of
[.env.example](.env.example) and connect it under **Settings**. Models and prices are in
[backend/config/llm.toml](backend/config/llm.toml). Check the prices against your providers' pages,
because budgets and cost figures depend on them.

## Evals

```bash
docker compose exec api python -m app.evals                      # all 20 tasks
docker compose exec api python -m app.evals --list
docker compose exec api python -m app.evals --category safety
docker compose exec api python -m app.evals --label "Gemini writer" --model writer=google:gemini-2.5-pro
docker compose exec api python -m app.evals --min-success-rate 0.8   # exit code 1 below 80%
```

Each task in [backend/evals/fixtures](backend/evals/fixtures) brings its own web pages, documents,
emails and memories. The real agents run on them, so results don't change because the web did, and
nothing can be sent. A task passes only when **both** hold:

- **Code checks:** right plan, expected facts present, forbidden text absent, citations, correct
  email recipient, pause before sending, final status.
- **Judge:** an LLM scores task completion, groundedness, coverage and usefulness from 1 to 5 with
  reasons. The weighted score and the pass mark come from
  [rubric.toml](backend/evals/rubric.toml), not from the model.

The set includes conflicting sources, a question the document can't answer, instructions planted in
a web page and in an email, and a budget that is too small. The judge always uses the configured
model, even when you override the agents' models, so two runs are graded by the same judge.

With real models a full run costs at most the sum of the task budgets (about $4.75 with the
defaults) plus the judge.

## Design decisions

- **The supervisor is the only router, and routing is data.** Workers never call each other. The
  plan, each decision and its reason are in graph state, so the UI, traces and replays all read the
  same thing.
- **The model proposes, code decides.** Plan order, critic acceptance, eval passes, email recipients
  and citations are all checked or computed outside the model.
- **Approval is enforced at the tool, not in the prompt.** `send_email` refuses to run without an
  approval record that matches its exact arguments and hasn't been used. Reading and sending mail
  use separate Google grants, so the reading token cannot send.
- **Replays are branches.** The state at a checkpoint is copied into a new thread. The original is
  never changed, replays never write memory, and a replayed email needs a new approval. The
  comparison counts only the work after the branch point.
- **Evals fix the inputs, not the agents.** Only the outside world is replaced. The graph, prompts,
  routing and approval gate are the ones production uses.
- **Money in Postgres, traces in MongoDB.** Costs need exact sums; spans are large and irregular.
- **Fixed pipelines inside the workers.** The researcher is search → read → profile, not an open
  loop. That makes it cheaper, testable with a fake model, and predictable in cost.

The complete list, with reasons, is in [CLAUDE.md](CLAUDE.md#6-decisions-and-deviations-from-the-spec-keep-this-list-current).

## Known limits

- There is no login. Everyone who can reach the app shares one demo user, so don't expose it.
- Runs live inside the API process. A restart fails runs in progress; runs waiting for approval
  survive.
- A run can overshoot its budget by one LLM call, because a call's cost is known only afterwards.
- Scanned PDFs aren't supported (no OCR).

## What I'd do next

1. **Accounts and teams**, with per-user data isolation. It is the first blocker for real use.
2. **A job queue** (for example Arq or Temporal) so runs survive deploys and scale past one process.
3. **Evals in CI:** run the safety tasks on every prompt change and the full suite nightly, and
   repeat each task several times to separate regressions from noise.
4. **Calibrate the judge** against a few dozen human-graded outputs before trusting small changes.
5. **Turn real runs into fixtures** with one click when a user edits or rejects something.
6. **More gated actions** on the same approval mechanism: CRM updates and calendar invites.

## Development

```bash
cd backend && uv sync && uv run pytest     # fake models, no network, no Docker
cd frontend && npm install && npm run dev  # needs the API on port 8000
```

Tests never call paid APIs. More commands, including the Postgres test run and notes for Windows
machines that block unsigned binaries, are in [CLAUDE.md](CLAUDE.md#4-commands). The phase plan is
in [docs/PLAN.md](docs/PLAN.md).

**Recording the demo:** start demo mode, follow the five steps above with a screen recorder
(ScreenToGif, Kap or Peek), keep it under 45 seconds, and save it to `docs/images/demo.gif`.

**Stack:** Python 3.12, FastAPI, LangGraph, SQLAlchemy, PostgreSQL 16 + pgvector, MongoDB, React,
TypeScript, Tailwind, Recharts, Docker Compose.
