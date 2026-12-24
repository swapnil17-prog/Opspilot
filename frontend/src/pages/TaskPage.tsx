import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { useRunEvents } from '../api/events'
import { useTask } from '../api/tasks'
import { useApprovals } from '../api/approvals'
import { ApprovalCard } from '../components/ApprovalCard'
import { EmailOutcomeView } from '../components/EmailOutcomeView'
import { MemoryRunView } from '../components/MemoryRunView'
import { isActive } from '../api/types'
import { ActivityFeed } from '../components/ActivityFeed'
import { CritiqueList } from '../components/CritiqueList'
import { DocFindingsView } from '../components/DocFindingsView'
import { MarkdownView } from '../components/MarkdownView'
import { PlanChecklist } from '../components/PlanChecklist'
import { StatusBadge } from '../components/StatusBadge'
import { AGENT_LABELS } from '../components/labels'
import { BudgetMeter } from '../components/BudgetMeter'
import { formatTokens } from '../api/observability'
import { ReplayPanel } from '../components/ReplayPanel'

type Tab = 'result' | 'activity' | 'research' | 'inbox' | 'documents' | 'reviews' | 'memory'

/** Live run page: plan checklist + streaming agent activity + results, all driven by SSE. */
export function TaskPage() {
  const { taskId = '' } = useParams()
  const [params] = useSearchParams()
  const { data: task, isPending, isError, error } = useTask(taskId, params.get('run') ?? undefined)
  const run = task?.run
  const live = useRunEvents(run?.id, taskId)
  const approvals = useApprovals('all')
  const [chosenTab, setTab] = useState<Tab | null>(null)

  if (isPending) return <p className="text-sm text-slate-500">Loading…</p>
  if (isError) return <p className="text-sm text-rose-600">{error.message}</p>

  // Prefer live SSE state; fall back to the stored result for anything not streamed.
  const stored = run?.result_data
  const status = live.status ?? run?.status ?? null
  const running = isActive(status) && !live.done
  const rawPlan = live.plan.length ? live.plan : (stored?.plan ?? [])
  // Once a run has ended, steps it never finished read as skipped rather than spinning forever.
  // A run paused for approval hasn't ended: its steps keep their state.
  const plan = running || status === 'awaiting_approval'
    ? rawPlan
    : rawPlan.map((s) =>
        s.status === 'running' || s.status === 'pending'
          ? { ...s, status: 'skipped' as const, summary: s.summary ?? 'Not finished: run stopped' }
          : s,
      )
  const result = live.result ?? run?.result_markdown ?? null
  const critiques = live.critiques.length ? live.critiques : (stored?.critiques ?? [])
  const findings = live.docFindings ?? stored?.doc_findings ?? null
  const research = live.research ?? stored?.research?.report_markdown ?? null
  const inbox = live.inbox ?? stored?.inbox ?? null
  const email = live.email ?? stored?.email ?? null
  const recalled = live.memories ?? stored?.memories ?? []
  const memorySaved = live.memorySaved ?? stored?.memory_saved ?? null
  const awaiting = status === 'awaiting_approval'
  const runApprovals = (approvals.data ?? []).filter((a) => a.run_id === run?.id)
  const pendingApproval = runApprovals.find((a) => a.status === 'pending') ?? null
  const runError = live.error ?? run?.error ?? null
  const spend = live.cost ?? (run
    ? { cost: run.cost_usd, budget: run.budget_usd, tokens: run.prompt_tokens + run.completion_tokens }
    : null)
  const tab: Tab = chosenTab ?? (result ? 'result' : 'activity')

  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: 'result', label: 'Result' },
    { id: 'activity', label: 'Activity', count: live.activity.length },
    { id: 'research', label: 'Research' },
    ...(inbox ? [{ id: 'inbox' as Tab, label: 'Inbox', count: inbox.findings.action_items.length }] : []),
    { id: 'documents', label: 'Documents', count: findings?.answers.length },
    { id: 'reviews', label: 'Reviews', count: critiques.length },
    { id: 'memory', label: 'Memory', count: recalled.length },
  ]

  return (
    <div className="space-y-6">
      <div>
        <Link to="/" className="text-xs text-indigo-600 hover:underline">
          ← New task
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            {task.company ?? 'Planning…'}
          </h1>
          <StatusBadge status={status ?? null} />
          {running && live.nextWorker && live.nextWorker !== 'finalize' && (
            <span className="text-xs text-slate-500">
              Supervisor → {AGENT_LABELS[live.nextWorker] ?? live.nextWorker}
            </span>
          )}
        </div>
        <p className="mt-1 text-sm text-slate-500">{task.prompt}</p>
        {task.documents.length > 0 && (
          <p className="mt-1 text-xs text-slate-500">
            📎 {task.documents.map((d) => d.filename).join(', ')}
          </p>
        )}
        {run && spend && (
          <div className="mt-3 flex flex-wrap items-center gap-4">
            <BudgetMeter
              compact
              cost={spend.cost}
              budget={spend.budget}
              exceeded={status === 'budget_exceeded'}
            />
            <span className="text-xs text-slate-500 tabular-nums">
              {formatTokens(spend.tokens)} tokens
            </span>
            <Link
              to={`/runs/${run.id}/trace`}
              className="text-xs font-medium text-indigo-600 hover:underline"
            >
              View trace →
            </Link>
          </div>
        )}
      </div>

      {run && <ReplayPanel key={run.id} task={task} run={run} finished={!running} />}

      <div className="grid gap-6 lg:grid-cols-[17rem_1fr]">
        <aside className="h-fit rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="mb-3 text-xs font-semibold tracking-wide text-slate-500 uppercase">Plan</h2>
          <PlanChecklist plan={plan} planning={running} awaiting={awaiting} />
          {recalled.length > 0 && (
            <button
              type="button"
              onClick={() => setTab('memory')}
              className="mt-4 w-full rounded-md bg-stone-50 px-2.5 py-2 text-left text-xs text-stone-700 hover:bg-stone-100"
            >
              🧠 Recalled {recalled.length} fact{recalled.length === 1 ? '' : 's'} about{' '}
              {task.company ?? 'this company'} from earlier runs
            </button>
          )}
          {live.routes.length > 0 && (
            <details className="mt-4 border-t border-slate-100 pt-3">
              <summary className="cursor-pointer text-xs text-slate-500">
                Routing decisions ({live.routes.length})
              </summary>
              <ol className="mt-2 space-y-1.5">
                {live.routes.map((r, i) => (
                  <li key={i} className="text-xs text-slate-600">
                    <span className="font-medium">→ {AGENT_LABELS[r.to] ?? r.to}</span>: {r.reason}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </aside>

        <section className="min-w-0 rounded-lg border border-slate-200 bg-white">
          <div role="tablist" className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-slate-200 px-3">
            {tabs.map((t) => (
              <button
                key={t.id}
                role="tab"
                aria-selected={tab === t.id}
                onClick={() => setTab(t.id)}
                className={`-mb-px border-b-2 px-3 py-2.5 text-sm whitespace-nowrap ${
                  tab === t.id
                    ? 'border-indigo-600 font-medium text-slate-900'
                    : 'border-transparent text-slate-500 hover:text-slate-800'
                }`}
              >
                {t.label}
                {t.count ? <span className="ml-1.5 text-xs text-slate-400">{t.count}</span> : null}
              </button>
            ))}
          </div>

          <div className="p-6" role="tabpanel">
            {pendingApproval && (
              <div className="mb-6 rounded-lg bg-violet-50 p-3">
                <p className="mb-2 text-sm font-medium text-violet-900">
                  ⏸ The run is paused until you decide. It will continue from here, even after a
                  server restart.
                </p>
                <ApprovalCard approval={pendingApproval} showTask={false} />
              </div>
            )}
            {status === 'budget_exceeded' && (
              <div role="alert" className="mb-4 rounded-md bg-orange-50 p-3 text-sm text-orange-900">
                <p className="font-medium">$ Stopped: budget reached</p>
                <p className="mt-1 break-words">{runError}</p>
                <p className="mt-1 text-xs">
                  No further LLM calls were made. Anything finished before the stop is kept below.
                </p>
              </div>
            )}
            {status === 'failed' && runError && (
              <div role="alert" className="mb-4 rounded-md bg-rose-50 p-3 text-sm text-rose-800">
                <p className="font-medium">The run failed</p>
                <p className="mt-1 break-words">{runError}</p>
              </div>
            )}
            {tab === 'result' && email && <EmailOutcomeView email={email} />}
            {tab === 'result' &&
              (result ? (
                <MarkdownView>{result}</MarkdownView>
              ) : (
                <p className="text-sm text-slate-500">
                  {running ? 'The result will appear here when the agents finish.' : 'No result.'}
                </p>
              ))}
            {tab === 'activity' && <ActivityFeed items={live.activity} live={running} />}
            {tab === 'research' &&
              (research ? (
                <MarkdownView>{research}</MarkdownView>
              ) : (
                <p className="text-sm text-slate-500">No research yet.</p>
              ))}
            {tab === 'inbox' && inbox && <MarkdownView>{inbox.markdown}</MarkdownView>}
            {tab === 'documents' && <DocFindingsView findings={findings} />}
            {tab === 'memory' && (
              <MemoryRunView recalled={recalled} saved={memorySaved} company={task.company} />
            )}
            {tab === 'reviews' && <CritiqueList critiques={critiques} />}
          </div>
        </section>
      </div>
    </div>
  )
}
