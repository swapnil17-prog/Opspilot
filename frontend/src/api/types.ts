// Mirrors backend/app/schemas/*.py and the supervisor state (backend/app/agents/supervisor/state.py)

export type RunStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'budget_exceeded'
  | 'awaiting_approval'
export type StepStatus = 'running' | 'waiting' | 'succeeded' | 'failed'
export type Worker = 'researcher' | 'inbox_analyst' | 'doc_analyst' | 'writer' | 'critic' | 'emailer'
export type PlanStepStatus = 'pending' | 'running' | 'done' | 'failed' | 'skipped'

export interface DocumentInfo {
  id: string
  filename: string
  content_type: string
  size_bytes: number
  page_count: number
  chunk_count: number
  status: 'ready' | 'failed'
  created_at: string
}

export interface Step {
  id: string
  position: number
  name: string
  status: StepStatus
  summary: string | null
  output: Record<string, unknown> | null
  error: string | null
  started_at: string | null
  finished_at: string | null
}

export interface PlanStep {
  id: string
  title: string
  worker: Worker
  status: PlanStepStatus
  summary: string | null
  attempts: number
}

export interface RouteDecision {
  to: Worker | 'finalize'
  step_id: string | null
  reason: string
}

export interface Critique {
  version: number
  scores: Record<string, number>
  overall: number
  passed: boolean
  decision: 'accept' | 'revise' | 'accept_max_revisions'
  strengths: string[]
  revisions: string[]
}

export interface Citation {
  chunk_id: string
  document_id: string
  filename: string
  page: number
  quote: string
}

export interface DocAnswer {
  question: string
  answer: string
  citations: Citation[]
}

export interface DocFindings {
  questions: string[]
  answers: DocAnswer[]
  markdown: string
}

export interface RunResultData {
  company: string | null
  plan: PlanStep[] | null
  route_log: RouteDecision[] | null
  research: { company: string | null; report_markdown: string | null } | null
  doc_findings: DocFindings | null
  critiques: Critique[] | null
  revision_count: number | null
  inbox?: InboxResult | null
  email?: EmailOutcome | null
  approvals?: ApprovalDecision[] | null
  memories?: RecalledMemory[] | null
  memory_saved?: MemorySaved | null
  models?: Record<string, RoutedModel> | null
}

// --- Phase 5: long-term memory, model router ---

export type ModelRole = 'fast' | 'long_context' | 'writer'

export interface RecalledMemory {
  id: string
  company: string
  fact: string
  category: string
  source_run_id: string | null
  created_at: string
  recall_count: number
  score?: number
}

export interface MemorySaved {
  saved: RecalledMemory[]
  duplicates: number
  error?: string
  skipped?: string
}

export interface MemoryItem {
  id: string
  company: string
  company_key: string
  fact: string
  category: string
  source_run_id: string | null
  source_task_id: string | null
  recall_count: number
  last_recalled_at: string | null
  created_at: string
}

export interface MemoryCompany {
  company_key: string
  company: string
  count: number
  last_updated: string
}

export interface RoutedModel {
  role: ModelRole
  provider: string
  model: string
  fallback: boolean
  overridden: boolean
  skipped: string[]
}

export interface ModelRouting {
  llm_provider: string
  agents: Record<string, ModelRole>
  roles: Record<
    ModelRole,
    { selected: string | null; candidates: { spec: string; usable: boolean; reason: string | null }[] }
  >
}

// --- Phase 4: inbox analyst, approvals, Gmail ---

export interface InboxResult {
  query: string | null
  thread_count: number
  findings: {
    summary: string
    action_items: { task: string; owner: string | null; due: string | null; thread_subject: string | null }[]
    contacts: { name: string; email: string; role: string | null }[]
  }
  markdown: string
}

export interface EmailArgs {
  to: string[]
  subject: string
  body: string
}

export interface EmailOutcome extends EmailArgs {
  status: 'sent' | 'rejected' | 'failed'
  message_id: string | null
  error: string | null
  action: 'approve' | 'edit' | 'reject' | null
  comment: string | null
}

export interface ApprovalDecision {
  approval_id: string
  action: 'approve' | 'edit' | 'reject'
  args: EmailArgs | null
  comment: string | null
}

export interface Approval {
  id: string
  run_id: string
  task_id: string
  company: string | null
  prompt: string
  tool: string
  agent: string | null
  title: string
  summary: string | null
  proposed_args: EmailArgs
  final_args: EmailArgs | null
  context: { sender_ready?: boolean; company?: string } | null
  status: 'pending' | 'approved' | 'edited' | 'rejected'
  comment: string | null
  created_at: string
  decided_at: string | null
  executed_at: string | null
  result: { status?: string; message_id?: string; error?: string } | null
}

export interface GoogleGrant {
  connected: boolean
  account_email: string | null
  scopes: string[]
}

export interface GoogleStatus {
  provider: 'google' | 'fake' | 'disabled'
  configured: boolean
  read: GoogleGrant
  send: GoogleGrant
}

export interface Run {
  id: string
  status: RunStatus
  agent: string
  result_markdown: string | null
  result_data: RunResultData | null
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  budget_usd: number
  cost_usd: number
  prompt_tokens: number
  completion_tokens: number
  parent_run_id: string | null
  replay_from: ReplayFrom | null
  steps: Step[]
}

export interface Task {
  id: string
  prompt: string
  company: string | null
  created_at: string
  documents: DocumentInfo[]
  run: Run | null
  runs: RunBrief[]
  eval_fixture: string | null
}

// --- Phase 6: replay, comparison, evals (backend routes/replays.py, schemas/evals.py) ---

export type ModelOverrides = Partial<Record<ModelRole, string>>

export interface ReplayFrom {
  checkpoint_id: string | null
  label: string
  next_worker: string
  created_at: string | null
}

export interface RunBrief {
  id: string
  task_id: string
  status: RunStatus
  created_at: string
  cost_usd: number
  parent_run_id: string | null
  replay_from: ReplayFrom | null
  model_overrides: ModelOverrides | null
}

export interface Checkpoint extends ReplayFrom {
  title: string
}

export interface AgentUsage {
  agent: string
  models: string[]
  calls: number
  tokens: number
  cost_usd: number
  llm_ms: number
}

export interface RunSide {
  run: RunBrief
  models: Record<string, RoutedModel>
  calls: number
  tokens: number
  cost_usd: number
  llm_ms: number
  by_agent: AgentUsage[]
  total_cost_usd: number
  critiques: Critique[]
  draft_version: number | null
  email: EmailOutcome | null
  result_markdown: string | null
}

export interface Comparison {
  prompt: string
  company: string | null
  since: string | null
  comparable: boolean
  a: RunSide
  b: RunSide
}

export interface EvalRunSummary {
  id: string
  label: string
  source: 'cli' | 'api'
  status: 'running' | 'completed' | 'failed'
  model_overrides: ModelOverrides | null
  config: { models: Record<string, string>; judge: string; suite_version: string; suite_size: number; pass_score: number }
  total: number
  passed: number
  errors: number
  success_rate: number | null
  avg_score: number | null
  avg_cost_usd: number | null
  total_cost_usd: number | null
  judge_cost_usd: number | null
  p50_latency_ms: number | null
  p95_latency_ms: number | null
  error: string | null
  created_at: string
  finished_at: string | null
  completed: number
}

export interface EvalResult {
  fixture_id: string
  category: string
  title: string
  status: 'pending' | 'running' | 'done' | 'error'
  passed: boolean | null
  checks: { name: string; passed: boolean; detail: string }[]
  score: number | null
  judge: {
    model: string
    scores: Record<string, number>
    reasons: Record<string, string>
    summary: string
    passed: boolean
  } | null
  cost_usd: number | null
  judge_cost_usd: number | null
  latency_ms: number | null
  error: string | null
  run_id: string | null
  task_id: string | null
}

export interface EvalRunDetail extends EvalRunSummary {
  results: EvalResult[]
}

export interface EvalSuite {
  version: string
  fixtures: { id: string; category: string; title: string; prompt: string }[]
  judge: string | null
  max_cost_usd: number
}

export interface TaskSummary {
  id: string
  prompt: string
  company: string | null
  created_at: string
  status: RunStatus | null
  cost_usd: number | null
}

// --- Phase 3: tracing and usage (backend/app/api/routes/runs.py, usage.py) ---

export type SpanKind = 'run' | 'step' | 'llm' | 'tool'

export interface Span {
  span_id: string
  parent_id: string | null
  kind: SpanKind
  name: string
  agent: string
  status: 'running' | 'ok' | 'error' | 'interrupted'
  error: string | null
  start_time: string
  end_time: string | null
  start_offset_ms: number
  latency_ms: number | null
  input: unknown
  output: unknown
  model: string | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cost_usd: number
  priced: boolean | null
  models: string[] // its own model (LLM span) or every model used below it
  metadata: Record<string, unknown>
}

export interface Trace {
  run_id: string
  task_id: string
  status: RunStatus
  error: string | null
  budget_usd: number
  cost_usd: number
  span_cost_usd: number
  prompt_tokens: number
  completion_tokens: number
  started_at: string | null
  finished_at: string | null
  models: Record<string, RoutedModel>
  spans: Span[]
}

export interface UsageBucket {
  key: string
  cost_usd: number
  prompt_tokens: number
  completion_tokens: number
  calls: number
}

export interface TopRun {
  run_id: string
  task_id: string
  company: string | null
  prompt: string
  status: RunStatus
  cost_usd: number
  budget_usd: number
  created_at: string
}

export interface UsageSummary {
  days: number
  total_cost_usd: number
  prompt_tokens: number
  completion_tokens: number
  calls: number
  runs: number
  unpriced_calls: number
  by_day: UsageBucket[]
  by_agent: UsageBucket[]
  by_model: UsageBucket[]
  top_runs: TopRun[]
}

export const isActive = (status: RunStatus | null | undefined) =>
  status === 'queued' || status === 'running'
